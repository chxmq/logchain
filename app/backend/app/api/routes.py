"""HTTP endpoints.

Identity is established by ``SecurityMiddleware`` before any handler runs;
handlers read it from ``request.state.principal`` and pass the tenant to
every storage call.  No handler accepts an analysis context, a prompt or a
tenant from the request body.
"""

from __future__ import annotations

import asyncio
import hmac
import time
from datetime import datetime, timezone

from fastapi import APIRouter, File, Form, Path, Request, Response, UploadFile
from fastapi.responses import PlainTextResponse

from app.api import schemas
from app.errors import ApiError, StorageUnavailable
from app.pipeline.docstore import ALLOWED_EXTENSIONS
from app.runtime import Runtime
from app.security.identity import Principal, bearer_token

router = APIRouter()

_UUID = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
_DOC_ID = r"^[0-9a-f]{32}$"
_READ_CHUNK = 64 * 1024
_PING_TTL_SECONDS = 5.0
POLL_INTERVAL_MS = 1500


def _runtime(request: Request) -> Runtime:
    return request.app.state.runtime


def _principal(request: Request) -> Principal:
    principal = getattr(request.state, "principal", None)
    if principal is None:       # unreachable behind the middleware; fail closed regardless
        raise ApiError(401, "unauthorized", "Authentication required")
    return principal


async def _read_capped(upload: UploadFile, limit: int) -> bytes:
    """Read an upload without ever holding more than ``limit`` bytes."""
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = await upload.read(_READ_CHUNK)
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            raise ApiError(413, "payload_too_large", f"File too large; the limit is {limit // 1024} KB")
        chunks.append(chunk)
    return b"".join(chunks)


async def _database_ok(request: Request) -> bool:
    """Ping the store, but at most once every few seconds however often
    health is asked for."""
    runtime = _runtime(request)
    cached = getattr(request.app.state, "ping_cache", None)
    now = time.monotonic()
    if cached and now - cached[0] < _PING_TTL_SECONDS:
        return cached[1]
    try:
        await asyncio.wait_for(runtime.repo.ping(), timeout=3.0)
        ok = True
    except (StorageUnavailable, asyncio.TimeoutError):
        ok = False
    request.app.state.ping_cache = (now, ok)
    return ok


# --- service ----------------------------------------------------------------------

@router.get("/", include_in_schema=False)
async def root(request: Request) -> dict[str, str]:
    return {"service": "logchain", "version": _runtime(request).settings.version, "health": "/api/health"}


@router.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
async def liveness() -> dict[str, str]:
    """The process is up.  Says nothing about its dependencies."""
    return {"status": "ok"}


@router.api_route("/readyz", methods=["GET", "HEAD"], include_in_schema=False)
async def readiness(request: Request, response: Response) -> dict[str, str]:
    """503 until the database answers, so an orchestrator can hold traffic."""
    if await _database_ok(request):
        return {"status": "ready"}
    response.status_code = 503
    return {"status": "database unavailable"}


@router.get("/api/health", response_model=schemas.HealthResponse)
async def health(request: Request) -> dict:
    runtime = _runtime(request)
    database = "ok" if await _database_ok(request) else "unavailable"
    model = runtime.llm.health()["status"]
    return {
        "status": "ok" if database == "ok" and model != "failing" else "degraded",
        "version": runtime.settings.version,
        "services": {"database": database, "model": model},
        "jobs": {"running": runtime.jobs.running, "queued": runtime.jobs.queued},
    }


@router.get("/api/config", response_model=schemas.ConfigResponse)
async def config(request: Request) -> dict:
    settings = _runtime(request).settings
    return {
        "version": settings.version,
        "auth_mode": settings.auth_mode,
        "pipeline_profile": settings.pipeline_profile,
        "limits": {
            "max_upload_bytes": settings.max_upload_bytes,
            "max_log_lines": settings.max_log_lines,
            "max_doc_files": settings.max_doc_files,
            "max_doc_bytes": settings.max_doc_bytes,
            "max_docs_request_bytes": settings.max_docs_request_bytes,
            "doc_extensions": list(ALLOWED_EXTENSIONS),
        },
        "retention": {"analysis_hours": settings.analysis_retention_hours, "doc_hours": settings.doc_retention_hours},
        "rag_min_similarity": settings.rag_min_similarity,
        "poll_interval_ms": POLL_INTERVAL_MS,
    }


@router.post("/api/session", response_model=schemas.SessionResponse, status_code=201)
async def create_session(request: Request) -> dict:
    """Mint an anonymous session (public deployments only).  The token is the
    caller's whole identity: it scopes their analyses and documents."""
    signer = await _runtime(request).get_signer()
    token, _, expires = signer.issue(time.time())
    return {"token": token, "expires_at": datetime.fromtimestamp(expires, tz=timezone.utc)}


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> PlainTextResponse:
    runtime = _runtime(request)
    expected = runtime.settings.metrics_token
    presented = bearer_token(request.headers.get("authorization")) or ""
    if not expected:
        raise ApiError(404, "not_found", "Not found")
    if not hmac.compare_digest(presented.encode(), expected.encode()):
        raise ApiError(401, "unauthorized", "A valid metrics token is required")
    return PlainTextResponse(runtime.metrics.render(), media_type="text/plain; version=0.0.4")


# --- analyses ------------------------------------------------------------------------

@router.post("/api/analyses", response_model=schemas.Analysis, status_code=202)
async def create_analysis(
    request: Request,
    response: Response,
    file: UploadFile | None = File(None, description="A log file (plain text or gzip)"),
    text: str | None = Form(None, description="Log text, as an alternative to a file"),
    window: str = Form("auto", description="Which part of a long log to analyse: auto, head or tail"),
) -> dict:
    """Queue a log for analysis.  Returns at once; poll the returned id."""
    runtime = _runtime(request)
    if (file is None) == (text is None):
        raise ApiError(400, "bad_request", "Send exactly one of: a 'file' upload or a 'text' field")
    if file is not None:
        data = await _read_capped(file, runtime.settings.max_upload_bytes)
        name = file.filename
    else:
        data = (text or "").encode("utf-8")
        name = "pasted-log.txt"
    view = await runtime.analyses.submit(_principal(request), name, data, window)
    response.headers["Location"] = f"/api/analyses/{view['analysis_id']}"
    return view


@router.get("/api/analyses", response_model=schemas.AnalysisList)
async def list_analyses(request: Request) -> dict:
    return {"analyses": await _runtime(request).analyses.list(_principal(request))}


@router.get("/api/analyses/{analysis_id}", response_model=schemas.Analysis)
async def get_analysis(request: Request, analysis_id: str = Path(pattern=_UUID)) -> dict:
    return await _runtime(request).analyses.get(_principal(request), analysis_id)


@router.post("/api/analyses/{analysis_id}/cancel", response_model=schemas.Analysis)
async def cancel_analysis(request: Request, analysis_id: str = Path(pattern=_UUID)) -> dict:
    return await _runtime(request).analyses.cancel(_principal(request), analysis_id)


@router.delete("/api/analyses/{analysis_id}", status_code=204)
async def delete_analysis(request: Request, analysis_id: str = Path(pattern=_UUID)) -> Response:
    await _runtime(request).analyses.delete(_principal(request), analysis_id)
    return Response(status_code=204)


@router.post("/api/analyses/{analysis_id}/resolution", response_model=schemas.Resolution)
async def create_resolution(request: Request, analysis_id: str = Path(pattern=_UUID)) -> dict:
    """Generate remediation steps from the stored analysis and the caller's
    own documentation.  Abandoning the request stops the model call."""
    runtime = _runtime(request)
    task = asyncio.create_task(runtime.analyses.resolve(_principal(request), analysis_id))
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=1.0)
            if done:
                return task.result()
            if await request.is_disconnected():
                task.cancel()
                raise ApiError(499, "client_closed", "Client closed the request")
    except asyncio.CancelledError:
        task.cancel()
        raise


# --- documentation ---------------------------------------------------------------------

@router.get("/api/docs", response_model=schemas.DocList)
async def list_docs(request: Request) -> dict:
    runtime = _runtime(request)
    tenant = _principal(request).tenant_id
    docs = await runtime.repo.list_docs(tenant)
    used_docs, used_chunks = await runtime.repo.doc_usage(tenant)
    return {
        "docs": [
            {"doc_id": d["_id"], "name": d["name"], "bytes": d["bytes"], "chunks": d["chunks"], "status": d["status"],
             "created_at": d["created_at"], "expires_at": d.get("expires_at")}
            for d in docs
        ],
        "usage": {"docs": used_docs, "chunks": used_chunks, "max_docs": runtime.settings.tenant_max_docs,
                  "max_chunks": runtime.settings.tenant_max_chunks},
    }


@router.post("/api/docs", response_model=schemas.DocUploadResult)
async def upload_docs(request: Request, files: list[UploadFile] = File(...)) -> dict:
    """Index documentation for the caller's own use in resolutions."""
    runtime = _runtime(request)
    settings = runtime.settings
    if len(files) > settings.max_doc_files:
        raise ApiError(413, "too_many_files", f"At most {settings.max_doc_files} files per upload")
    uploads: list[tuple[str | None, bytes]] = []
    for upload in files:
        # One byte over the per-file cap is enough for the store to reject it
        # by name without this request buffering the whole thing.
        chunk = await upload.read(settings.max_doc_bytes + 1)
        uploads.append((upload.filename, chunk))
    result = await runtime.docstore.add(_principal(request).tenant_id, uploads)
    if not result["indexed"] and not result["skipped"] and result["rejected"] and all(
        "embedding service" in r["reason"] for r in result["rejected"]
    ):
        raise ApiError(503, "llm_unavailable", "The embedding service is unavailable; try again shortly",
                       headers={"Retry-After": "15"})
    return result


@router.delete("/api/docs/{doc_id}", status_code=204)
async def delete_doc(request: Request, doc_id: str = Path(pattern=_DOC_ID)) -> Response:
    if not await _runtime(request).repo.delete_doc(_principal(request).tenant_id, doc_id):
        raise ApiError(404, "not_found", "No such document")
    return Response(status_code=204)


# --- erasure -------------------------------------------------------------------------------

@router.delete("/api/data", response_model=schemas.DeletedData)
async def delete_my_data(request: Request) -> dict:
    """Delete every analysis and document stored for the caller."""
    runtime = _runtime(request)
    principal = _principal(request)
    for item in await runtime.analyses.list(principal, limit=1000):
        runtime.jobs.cancel(item["analysis_id"])
    return await runtime.repo.delete_tenant_data(principal.tenant_id)
