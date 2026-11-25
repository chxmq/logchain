"""Application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import router
from app.errors import ApiError, QueueFull, QuotaExceeded, StorageUnavailable
from app.runtime import Runtime
from app.security.middleware import SecurityMiddleware
from app.settings import Settings
from app.storage.base import Repository

logger = logging.getLogger(__name__)


def _error(status: int, code: str, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"detail": detail, "code": code}, status_code=status, headers=headers)


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = exc.code if isinstance(exc, ApiError) else f"http_{exc.status_code}"
        return _error(exc.status_code, code, str(exc.detail), getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Field locations and messages only: never echo submitted values back.
        problems = "; ".join(f"{'.'.join(str(p) for p in e.get('loc', ()))}: {e.get('msg', '')}" for e in exc.errors()[:5])
        return _error(422, "validation_error", problems or "Invalid request")

    @app.exception_handler(StorageUnavailable)
    async def storage_error(request: Request, exc: StorageUnavailable) -> JSONResponse:
        logger.warning("request failed: database unavailable (%s)", exc)
        return _error(503, "storage_unavailable", "The database is unavailable; try again shortly", {"Retry-After": "5"})

    @app.exception_handler(QuotaExceeded)
    async def quota_error(request: Request, exc: QuotaExceeded) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        return _error(429, exc.code, exc.detail, headers)

    @app.exception_handler(QueueFull)
    async def busy_error(request: Request, exc: QueueFull) -> JSONResponse:
        return _error(503, "busy", "The service is at capacity; try again in a moment", {"Retry-After": "20"})

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error("unhandled error on %s %s", request.method, request.scope.get("path"), exc_info=exc)
        return _error(500, "internal", "Internal server error")


def create_app(
    settings: Settings | None = None,
    *,
    repo: Repository | None = None,
    llm_client: Any | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    runtime = Runtime(settings, repo=repo, llm_client=llm_client)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await runtime.startup()
        logger.info(
            "logchain %s ready: auth=%s profile=%s storage=%s",
            settings.version, settings.auth_mode, settings.pipeline_profile, settings.storage_backend,
        )
        try:
            yield
        finally:
            await runtime.shutdown()

    docs = settings.enable_api_docs
    app = FastAPI(
        title="LogChain API",
        description="Log analysis and incident resolution",
        version=settings.version,
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.runtime = runtime
    app.include_router(router)
    _register_error_handlers(app)

    # Added last = outermost.  CORS wraps the security gate so that its
    # rejections (401, 413, 429) still carry CORS headers and a browser shows
    # the real error, and so that preflights, which cannot carry credentials,
    # are answered before authentication.
    app.add_middleware(SecurityMiddleware, runtime=runtime)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After", "Location"],
        max_age=600,
    )
    return app
