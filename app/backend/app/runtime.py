"""Everything the running service is made of, built once from ``Settings``.

No component is constructed by touching the network, so the process comes up
(and reports itself not-ready) when a dependency is down, and starts working
by itself when the dependency returns.  Tests build a ``Runtime`` with an
in-memory store and a fake model client.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from typing import Any

from app.errors import StorageUnavailable
from app.jobs import JobManager
from app.llm import LLMGateway
from app.log_parser import LogParser
from app.metrics import Metrics
from app.pipeline.analysis import AnalysisService
from app.pipeline.docstore import DocStore
from app.security.identity import KeyRing, SessionSigner
from app.security.ratelimit import RateLimiter
from app.settings import Settings
from app.storage.base import Repository
from app.storage.memory import MemoryRepository
from app.usage import UsageTracker

logger = logging.getLogger(__name__)


def build_repository(settings: Settings) -> Repository:
    if settings.storage_backend == "memory":
        logger.warning("STORAGE_BACKEND=memory: nothing is persisted and nothing is shared between workers")
        return MemoryRepository()
    from app.storage.mongo import MongoRepository

    return MongoRepository(settings.mongo_uri, settings.mongo_db, settings.mongo_timeout_ms)


class Runtime:
    def __init__(self, settings: Settings, *, repo: Repository | None = None, llm_client: Any | None = None) -> None:
        self.settings = settings
        self.metrics = Metrics()
        self.keyring = KeyRing(settings.api_keys)
        self.limiters = {
            "read": RateLimiter(settings.rate_read_per_min),
            "write": RateLimiter(settings.rate_write_per_min),
            "session": RateLimiter(settings.rate_session_per_min),
            "auth_fail": RateLimiter(settings.rate_auth_fail_per_min),
        }
        self.repo = repo or build_repository(settings)
        self.usage = UsageTracker(self.repo, daily_llm_calls=settings.daily_llm_calls, metrics=self.metrics,
                                  network_daily_llm_calls=settings.ip_daily_llm_calls)
        self.llm = LLMGateway(settings, self.usage, self.metrics, client=llm_client)
        # The parsing core, unchanged, with its model calls routed through the
        # gateway so they share its concurrency cap, budget and credentials.
        self.parser = LogParser(model=settings.ollama_model, timeout=settings.parse_timeout_s)
        self.parser.ollama_async_client = self.llm.parser_client()
        self.jobs = JobManager(
            max_concurrent=settings.max_concurrent_analyses, max_queued=settings.max_queued_analyses, metrics=self.metrics
        )
        self.docstore = DocStore(self.repo, self.llm, settings, self.metrics)
        self.analyses = AnalysisService(
            settings=settings, repo=self.repo, llm=self.llm, parser=self.parser, jobs=self.jobs,
            usage=self.usage, docstore=self.docstore, metrics=self.metrics,
        )
        self._signer: SessionSigner | None = None
        self._signer_lock = asyncio.Lock()

    async def get_signer(self) -> SessionSigner:
        """The session signer; its secret comes from ``SESSION_SECRET`` or is
        created once in the database so every worker and restart agrees."""
        if self._signer is not None:
            return self._signer
        async with self._signer_lock:
            if self._signer is None:
                secret = self.settings.session_secret or await self.repo.get_or_create_setting(
                    "session_secret", lambda: secrets.token_hex(32)
                )
                self._signer = SessionSigner(secret, self.settings.session_ttl_hours * 3600)
        return self._signer

    async def startup(self) -> None:
        try:
            await self.repo.ensure_indexes()
            if self.settings.auth_mode == "session":
                await self.get_signer()
        except StorageUnavailable as e:
            logger.error("database not reachable at startup (%s); serving 503 until it is", e)

    async def shutdown(self) -> None:
        self.analyses.shutting_down = True
        await self.jobs.shutdown()
        try:
            await self.usage.flush()
        finally:
            await self.repo.close()
