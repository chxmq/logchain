"""Generate remediation steps for a stored analysis.

The incident context is loaded from the stored analysis, never taken from
the request, so this cannot be used to send arbitrary text to the model.
Retrieval is scoped to the caller's own documents and gated on similarity:
a chunk that does not resemble the incident is left out, and the response
says which chunks were actually given to the model.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.llm import LLMError, LLMGateway
from app.pipeline.docstore import DocStore
from app.pipeline.summarize import context_budget_chars, fit_to_budget, neutralise, priority_lines, render_events
from app.prompts import solution_prompt
from app.settings import Settings

logger = logging.getLogger(__name__)

_QUERY_CHARS = 1500
_CHUNK_CHARS = 1200
_OUTPUT_TOKENS = 900
NO_DOCS = "(No relevant documentation was found for this incident.)"


def _query(result: dict[str, Any], *, legacy: bool) -> str:
    summary = result.get("summary") or {}
    heuristic = result.get("heuristic_root_cause") or {}
    cause = (summary.get("root_cause") or heuristic.get("message") or "").strip()
    timeline = result.get("timeline") or []
    if legacy:
        context = "\n".join(e["message"] for e in timeline)
        return f"Provide resolution steps for: {cause}\nContext: {context}"[:8000]
    # The cause, then the distinct error messages: what a runbook would be
    # written about.  Not the whole log, which only dilutes the embedding.
    errors: list[str] = []
    for event in timeline:
        if event.get("candidate") and event["message"] not in errors:
            errors.append(event["message"])
    return "\n".join([cause, *errors])[:_QUERY_CHARS]


async def resolve(
    llm: LLMGateway,
    docstore: DocStore,
    settings: Settings,
    tenant_id: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    legacy = settings.pipeline_profile == "benchmark"
    summary = result.get("summary") or {}
    heuristic = result.get("heuristic_root_cause") or {}
    cause = (summary.get("root_cause") or heuristic.get("message") or "").strip()
    timeline = result.get("timeline") or []
    if not cause and not timeline:
        raise ValueError("analysis has nothing to resolve")

    hits, index_note = await docstore.search(tenant_id, _query(result, legacy=legacy), settings.rag_top_k)
    threshold = -1.0 if legacy else settings.rag_min_similarity
    sources = [
        {"doc_id": h.doc_id, "name": h.name, "chunk": h.chunk_idx, "score": round(h.score, 4), "used": h.score >= threshold}
        for h in hits
    ]
    used = [h for h in hits if h.score >= threshold]
    if used:
        doc_context = "\n\n".join(
            f"[{n}] {neutralise(h.name)}\n{neutralise(h.text[:_CHUNK_CHARS])}" for n, h in enumerate(used, 1)
        )
    else:
        doc_context = NO_DOCS

    lines, line_of_event = render_events(timeline)
    root_seq = heuristic.get("seq") if isinstance(heuristic.get("seq"), int) else None
    # Half the window for the incident, leaving room for documentation and the answer.
    context, _ = fit_to_budget(
        lines, priority_lines(timeline, line_of_event, root_seq, len(lines)),
        context_budget_chars(settings.summary_num_ctx) // 2,
    )
    prompt = solution_prompt(root_cause=neutralise(cause[:2000]), context=context, doc_context=doc_context)

    completion = await llm.generate(
        purpose="solution", prompt=prompt,
        options={"temperature": settings.solution_temperature, "num_ctx": settings.summary_num_ctx,
                 "num_predict": _OUTPUT_TOKENS},
    )
    solution = completion.text.strip()
    if not solution:
        raise LLMError("the model returned an empty answer")
    notes = [index_note] if index_note else []
    if hits and not used:
        notes.append(
            f"{len(hits)} documentation chunk(s) were retrieved but none was similar enough to this incident "
            f"(threshold {threshold:.2f}); the steps below are not grounded in your documentation"
        )
    return {
        "root_cause": cause,
        "solution": solution[:20_000],
        "grounded": bool(used),
        "sources": sources,
        "similarity_threshold": threshold,
        "notes": notes,
        "created_at": datetime.now(timezone.utc),
    }
