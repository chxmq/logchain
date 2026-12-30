"""The analysis job: upload in, stored result out.

``submit`` validates, reserves quota and queues; ``_run`` executes the
pipeline in the background and records every outcome — success, bad input,
model outage, timeout, cancellation — on the analysis record, where the
client reads it by id.  Nothing the client holds is needed to recover a
result, so a dropped connection or a closed tab loses nothing.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.context_builder import ContextBuilder
from app.errors import ApiError, QueueFull, QuotaExceeded, StorageUnavailable
from app.graph_generator import GraphGenerator
from app.jobs import JobManager
from app.llm import LLMBudgetExceeded, LLMContext, LLMError, LLMGateway, LLMTimeout, llm_context
from app.log_parser import LogParser
from app.logging_setup import safe_text
from app.metrics import Metrics
from app.models import DAG, LogChain
from app.pipeline import ingest, normalize
from app.pipeline.docstore import DocStore, safe_name
from app.pipeline.ingest import IngestError
from app.pipeline.normalize import Event
from app.pipeline.resolve import resolve as run_resolution
from app.pipeline.summarize import summarise
from app.security.identity import Principal
from app.settings import Settings
from app.storage.base import ACTIVE_STATUSES, Repository
from app.usage import UsageTracker

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 10.0
# No heartbeat for this long means the worker that owned the job is gone.
STALE_AFTER = timedelta(seconds=45)
WINDOW_MODES = ("auto", "head", "tail")
_EVENT_MESSAGE_CHARS = 300
_ERROR_LEVELS = ("ERROR", "CRITICAL", "FATAL")
_FAILED_BATCH_RE = re.compile(r"^batch \d+ \(line \d+\): LLM parse failed")

RULE_ERROR = "earliest error-level event that nothing earlier in its correlation chain leads to"
RULE_ANY_ERROR = "earliest error-level event (every error-level event has an upstream event)"
RULE_NONE = "no error-level event was found; this is simply the first event"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def build_timeline(dag: DAG, events: list[Event]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Flatten the correlation graph into time-ordered rows that point back at
    source lines, and pick the heuristic root cause by the same rule as
    ``GraphGenerator.find_root_cause`` — keeping the row, not just its text."""
    seq_of = {node.id: seq for seq, node in enumerate(dag.nodes, 1)}
    roots = set(dag.root_ids)
    timeline: list[dict[str, Any]] = []
    full_messages: list[str] = []
    for seq, node in enumerate(dag.nodes, 1):
        event = events[int(node.id.rsplit("-", 1)[1]) - 1]
        entry = node.log_entry
        timeline.append({
            "seq": seq,
            "line": event.line,
            "timestamp": None if event.ts_quality == "none" else entry.timestamp.isoformat(),
            "ts_quality": event.ts_quality,
            "level": entry.level,
            "component": entry.component[:120],
            "message": entry.message[:_EVENT_MESSAGE_CHARS],
            "trace_id": entry.trace_id[:120],
            "request_id": entry.request_id[:120],
            "parents": sorted(seq_of[p] for p in node.parent_ids if p in seq_of),
            "origin": event.origin,
            "candidate": entry.level.upper() in _ERROR_LEVELS,
            "chain_root": node.id in roots,
        })
        full_messages.append(entry.message)
    if not timeline:
        return timeline, None
    candidates = [row for row in timeline if row["candidate"]]
    chosen = next((row for row in candidates if row["chain_root"]), None)
    rule = RULE_ERROR
    if chosen is None and candidates:
        chosen, rule = candidates[0], RULE_ANY_ERROR
    if chosen is None:
        chosen, rule = timeline[seq_of.get(dag.root_id, 1) - 1], RULE_NONE
    root = {
        "seq": chosen["seq"], "line": chosen["line"], "timestamp": chosen["timestamp"], "level": chosen["level"],
        "component": chosen["component"], "message": full_messages[chosen["seq"] - 1][:1000], "rule": rule,
    }
    return timeline, root


def public_view(doc: dict[str, Any], *, now: datetime, full: bool = True) -> dict[str, Any]:
    """The client-facing shape of an analysis record."""
    status = doc.get("status", "failed")
    error = doc.get("error")
    updated = doc.get("updated_at")
    if status in ACTIVE_STATUSES and updated is not None and now - updated > STALE_AFTER:
        status = "failed"
        error = {"code": "interrupted",
                 "message": "The server stopped while this analysis was running. Please run it again."}
    view: dict[str, Any] = {
        "analysis_id": doc["_id"],
        "status": status,
        "phase": doc.get("phase"),
        "progress": doc.get("progress"),
        "created_at": doc.get("created_at"),
        "updated_at": updated,
        "expires_at": doc.get("expires_at"),
        "file": doc.get("file"),
        "error": error,
    }
    result = doc.get("result") or {}
    if full:
        view["result"] = doc.get("result")
        view["resolution"] = doc.get("resolution")
    else:
        view["severity"] = (result.get("summary") or {}).get("severity")
        view["root_cause"] = (result.get("heuristic_root_cause") or {}).get("message")
        view["truncated"] = (result.get("window") or {}).get("truncated")
        view["has_resolution"] = bool(doc.get("resolution"))
    return view


class AnalysisService:
    def __init__(
        self,
        *,
        settings: Settings,
        repo: Repository,
        llm: LLMGateway,
        parser: LogParser,
        jobs: JobManager,
        usage: UsageTracker,
        docstore: DocStore,
        metrics: Metrics,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.llm = llm
        self.parser = parser
        self.jobs = jobs
        self.usage = usage
        self.docstore = docstore
        self.metrics = metrics
        self.shutting_down = False

    # --- submit ------------------------------------------------------------------
    async def submit(
        self, principal: Principal, filename: str | None, data: bytes, window_mode: str = "auto"
    ) -> dict[str, Any]:
        settings = self.settings
        if window_mode not in WINDOW_MODES:
            raise ApiError(400, "bad_window", f"window must be one of: {', '.join(WINDOW_MODES)}")
        if len(data) > settings.max_upload_bytes:
            raise ApiError(413, "payload_too_large",
                           f"File too large; the limit is {settings.max_upload_bytes // (1024 * 1024)} MB")
        if not data.strip():
            raise ApiError(400, "empty", "The file is empty")
        if not self.jobs.has_capacity():
            raise QueueFull()

        tenant = principal.tenant_id
        now = _utcnow()
        active = await self.repo.count_active_analyses(tenant, now - STALE_AFTER)
        if active >= settings.tenant_max_active_analyses:
            raise QuotaExceeded("too_many_active",
                                f"{active} analysis(es) are already running; wait for one to finish", retry_after=15)
        await self.usage.take(tenant, "analyses", settings.tenant_daily_analyses, what="analyses")

        analysis_id = str(uuid.uuid4())
        retention = settings.analysis_retention_hours
        doc = {
            "_id": analysis_id,
            "tenant_id": tenant,
            "status": "queued",
            "phase": "queued",
            "progress": {"done": 0, "total": 0},
            "created_at": now,
            "updated_at": now,
            "expires_at": now + timedelta(hours=retention) if retention > 0 else None,
            "file": {"name": safe_name(filename), "bytes": len(data)},
            "options": {"window": window_mode, "profile": settings.pipeline_profile},
            "cancel_requested": False,
            "result": None,
            "resolution": None,
            "error": None,
        }
        try:
            await self.repo.create_analysis(doc)
            self.jobs.submit(analysis_id, lambda: self._run(analysis_id, tenant, data, window_mode))
        except BaseException:
            await self.usage.refund(tenant, "analyses", settings.tenant_daily_analyses)
            try:
                await self.repo.delete_analysis(tenant, analysis_id)
            except StorageUnavailable:
                pass
            raise
        logger.info("analysis %s queued: tenant=%s file=%s bytes=%d", analysis_id, principal.label,
                    safe_text(doc["file"]["name"]), len(data))
        try:
            await self.repo.prune_analyses(tenant, settings.tenant_max_analyses)
        except StorageUnavailable:
            pass
        return public_view(doc, now=now)

    # --- read / cancel / delete ------------------------------------------------------
    async def get(self, principal: Principal, analysis_id: str) -> dict[str, Any]:
        doc = await self.repo.get_analysis(principal.tenant_id, analysis_id)
        if doc is None:
            raise ApiError(404, "not_found", "No such analysis")
        return public_view(doc, now=_utcnow())

    async def list(self, principal: Principal, limit: int = 50) -> list[dict[str, Any]]:
        now = _utcnow()
        return [public_view(doc, now=now, full=False) for doc in await self.repo.list_analyses(principal.tenant_id, limit)]

    async def cancel(self, principal: Principal, analysis_id: str) -> dict[str, Any]:
        status = await self.repo.request_cancel(principal.tenant_id, analysis_id)
        if status is None:
            raise ApiError(404, "not_found", "No such analysis")
        if status in ACTIVE_STATUSES:
            # Immediate if this process owns the job; otherwise the owning
            # worker sees the flag on its next heartbeat.
            self.jobs.cancel(analysis_id)
        return await self.get(principal, analysis_id)

    async def delete(self, principal: Principal, analysis_id: str) -> None:
        self.jobs.cancel(analysis_id)
        if not await self.repo.delete_analysis(principal.tenant_id, analysis_id):
            raise ApiError(404, "not_found", "No such analysis")

    # --- the job ------------------------------------------------------------------------
    async def _heartbeat(self, analysis_id: str) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            try:
                await self.repo.update_analysis(analysis_id, {})
                if await self.repo.cancel_requested(analysis_id):
                    self.jobs.cancel(analysis_id)
            except StorageUnavailable:
                continue

    async def _finish(self, analysis_id: str, status: str, **fields: Any) -> None:
        self.metrics.inc("logchain_analyses_total", status=status)
        try:
            await self.repo.update_analysis(analysis_id, {"status": status, "phase": status, **fields})
        except StorageUnavailable:
            logger.error("analysis %s: could not record final status %s (database unreachable)", analysis_id, status)

    async def _run(self, analysis_id: str, tenant_id: str, data: bytes, window_mode: str) -> None:
        ctx = LLMContext(tenant_id=tenant_id, job_id=analysis_id)
        token = llm_context.set(ctx)
        # Before the wait for a slot: a queued job must report in too, or it
        # looks like one whose worker died.  Cancelling it while queued then
        # lands in the handler below and is recorded.
        heartbeat = asyncio.create_task(self._heartbeat(analysis_id))
        try:
            async with self.jobs.slot(analysis_id):
                started = time.monotonic()
                async with asyncio.timeout(self.settings.analysis_timeout_s):
                    result = await self._pipeline(analysis_id, data, window_mode, ctx)
            result["timings_ms"]["total"] = int((time.monotonic() - started) * 1000)
            await self._finish(analysis_id, "completed", result=result)
            logger.info("analysis %s completed in %.1fs (%d model calls)", analysis_id,
                        time.monotonic() - started, ctx.calls)
        except TimeoutError:
            await self._finish(analysis_id, "failed", error={
                "code": "timeout", "message": f"Analysis exceeded the {self.settings.analysis_timeout_s}s time limit"})
        except asyncio.CancelledError:
            if self.shutting_down:
                final = self._finish(analysis_id, "failed", error={
                    "code": "interrupted", "message": "The server stopped while this analysis was running. Please run it again."})
            else:
                final = self._finish(analysis_id, "cancelled")
            await asyncio.shield(final)
            raise
        except IngestError as e:
            await self._finish(analysis_id, "failed", error={"code": e.code, "message": str(e)})
        except StorageUnavailable:
            logger.error("analysis %s abandoned: database unreachable", analysis_id)
        except Exception:
            logger.exception("analysis %s failed", analysis_id)
            await self._finish(analysis_id, "failed", error={
                "code": "internal", "message": "The analysis failed unexpectedly. The error has been logged."})
        finally:
            heartbeat.cancel()
            llm_context.reset(token)

    async def _phase(self, analysis_id: str, phase: str, done: int = 0, total: int = 0) -> None:
        await self.repo.update_analysis(
            analysis_id, {"status": "running", "phase": phase, "progress": {"done": done, "total": total}}
        )

    async def _pipeline(self, analysis_id: str, data: bytes, window_mode: str, ctx: LLMContext) -> dict[str, Any]:
        settings = self.settings
        benchmark = settings.pipeline_profile == "benchmark"
        timings: dict[str, int] = {}

        def lap(name: str, since: float) -> float:
            now = time.monotonic()
            timings[name] = int((now - since) * 1000)
            return now

        mark = time.monotonic()
        await self._phase(analysis_id, "reading")
        if benchmark:
            ingested = await asyncio.to_thread(ingest.prepare_benchmark, data, max_records=settings.max_log_lines)
        else:
            ingested = await asyncio.to_thread(
                ingest.prepare, data,
                max_decompressed=settings.max_decompressed_bytes, max_line_chars=settings.max_line_chars,
                max_scan_lines=settings.max_scan_lines, max_records=settings.max_log_lines,
                window_mode=window_mode, redact_secrets=settings.redact_secrets,
            )
        records = ingested.records
        mark = lap("read", mark)

        batches = math.ceil(len(records) / self.parser.batch_size)
        await self._phase(analysis_id, "parsing", 0, batches)
        last_write = 0.0

        async def on_progress(done: int, total: int) -> None:
            # Advisory only: a failed progress write must never fail the job.
            nonlocal last_write
            now = time.monotonic()
            if done < total and now - last_write < 1.0:
                return
            last_write = now
            try:
                await self.repo.update_analysis(analysis_id, {"progress": {"done": done, "total": total}})
            except Exception:
                logger.debug("analysis %s: progress write skipped", analysis_id)

        outcome = await self.parser.parse_indexed_async(
            "\n".join(record.text for record in records),
            progress_callback=on_progress,
            concurrency=min(4, settings.llm_max_concurrency),
        )
        mark = lap("parse", mark)

        await self._phase(analysis_id, "correlating", batches, batches)
        if benchmark:
            normalised = normalize.passthrough(records, outcome)
        else:
            normalised = await asyncio.to_thread(normalize.normalise, records, outcome, now=_utcnow())
        events = normalised.events
        if not events:
            raise IngestError("unparseable", "No log entries could be read from this file")
        chain = LogChain(log_chain=[e.entry for e in events], total_lines=ingested.total_lines,
                         parsed_lines=len(events), parse_errors=[])
        dag = await asyncio.to_thread(lambda: GraphGenerator(chain).generate_dag())
        timeline, root = build_timeline(dag, events)
        legacy_chain = None
        if benchmark:
            legacy_chain = (await asyncio.to_thread(lambda: ContextBuilder(dag).build_context())).causal_chain
        mark = lap("correlate", mark)

        await self._phase(analysis_id, "summarising", batches, batches)
        summary = await summarise(self.llm, settings, timeline, root["seq"] if root else None, legacy_chain=legacy_chain)
        lap("summarise", mark)

        failed_batches = sum(1 for e in outcome.parse_errors if _FAILED_BATCH_RE.match(e))
        if ctx.budget_exhausted:
            llm_status = "budget_exhausted"
        elif batches and failed_batches >= batches:
            llm_status = "unavailable"
        elif failed_batches:
            llm_status = "degraded"
        else:
            llm_status = "ok"

        notes = list(ingested.notes) + list(normalised.notes)
        if llm_status == "budget_exhausted":
            notes.append({"code": "llm_budget_exhausted",
                          "message": "Today's model budget is spent; lines were parsed by rule only"})
        elif llm_status == "unavailable":
            notes.append({"code": "llm_unavailable",
                          "message": "The model was unreachable; every line was parsed by rule only"})
        elif llm_status == "degraded":
            notes.append({"code": "llm_degraded",
                          "message": f"The model failed on {failed_batches} of {batches} batches; "
                                     "those lines were parsed by rule"})
        if summary.context_truncated:
            notes.append({"code": "context_truncated",
                          "message": "The summary prompt filled the model's context window; some events may have been cut"})
        elif summary.lines_total and summary.lines_in_context < summary.lines_total:
            notes.append({"code": "context_selected",
                          "message": f"The model was shown {summary.lines_in_context} of {summary.lines_total} event lines "
                                     "(errors, their surroundings, and both ends of the log)"})

        stats = normalised.stats
        for origin in ("model", "rule", "verbatim", "core"):
            if stats.get(origin):
                self.metrics.inc("logchain_parse_records_total", stats[origin], origin=origin)
        rejected = stats.get("fields_rejected", 0) + stats.get("messages_rejected", 0) + stats.get("levels_corrected", 0)
        if rejected:
            self.metrics.inc("logchain_corrections_total", rejected)

        window = ingested.window
        return {
            "profile": settings.pipeline_profile,
            "input": {
                "total_lines": ingested.total_lines, "encoding": ingested.encoding, "compressed": ingested.compressed,
                "folded_lines": ingested.folded_lines, "redactions": ingested.redactions,
            },
            "window": {
                "strategy": window.strategy, "first_line": window.first_line, "last_line": window.last_line,
                "records_total": window.records_total, "records_analysed": window.records_analysed,
                "truncated": window.truncated, "anchor_line": window.anchor_line,
            },
            "parse": {
                "events": len(events), "by_model": stats.get("model", 0), "by_rule": stats.get("rule", 0),
                "verbatim": stats.get("verbatim", 0), "model_values_rejected": rejected,
                "batches": batches, "failed_batches": failed_batches, "llm_status": llm_status,
                "model_calls": ctx.calls,
            },
            "heuristic_root_cause": root,
            "summary": summary.as_dict(),
            "timeline": timeline,
            "notes": notes[:50],
            "timings_ms": timings,
        }

    # --- resolution ---------------------------------------------------------------------------
    async def resolve(self, principal: Principal, analysis_id: str) -> dict[str, Any]:
        tenant = principal.tenant_id
        doc = await self.repo.get_analysis(tenant, analysis_id)
        if doc is None:
            raise ApiError(404, "not_found", "No such analysis")
        if doc.get("status") != "completed" or not doc.get("result"):
            raise ApiError(409, "not_ready", "The analysis has not completed")
        limit = self.settings.tenant_daily_resolutions
        await self.usage.take(tenant, "resolutions", limit, what="resolutions")
        token = llm_context.set(LLMContext(tenant_id=tenant, job_id=analysis_id))
        try:
            resolution = await run_resolution(self.llm, self.docstore, self.settings, tenant, doc["result"])
        except LLMBudgetExceeded:
            await self.usage.refund(tenant, "resolutions", limit)
            raise ApiError(503, "llm_budget_exhausted", "Today's model budget is spent; try again after 00:00 UTC",
                           headers={"Retry-After": str(self.usage.seconds_until_reset())}) from None
        except LLMTimeout:
            await self.usage.refund(tenant, "resolutions", limit)
            raise ApiError(504, "llm_timeout", "The model did not answer in time; try again") from None
        except LLMError as e:
            await self.usage.refund(tenant, "resolutions", limit)
            logger.warning("resolution for %s failed: %s", analysis_id, type(e).__name__)
            raise ApiError(503, "llm_unavailable", "The model is unavailable right now; try again shortly",
                           headers={"Retry-After": "15"}) from None
        except BaseException:
            await self.usage.refund(tenant, "resolutions", limit)
            raise
        finally:
            llm_context.reset(token)
        await self.repo.update_analysis(analysis_id, {"resolution": resolution})
        self.metrics.inc("logchain_resolutions_total", grounded=str(resolution["grounded"]).lower())
        return resolution
