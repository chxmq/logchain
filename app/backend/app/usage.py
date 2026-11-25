"""Spend accounting.

Request-rate limits stop one client hammering the API; they do not bound
what the service costs, because one accepted upload fans out into dozens of
model calls.  The budgets here are counted in the units that cost money —
model calls and analyses — and live in the database, so they hold across
workers and survive restarts.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from app.errors import QuotaExceeded, StorageUnavailable
from app.metrics import Metrics
from app.storage.base import Repository

logger = logging.getLogger(__name__)

GLOBAL_SCOPE = "global"
_FLUSH_EVERY_CALLS = 25
_FLUSH_EVERY_SECONDS = 10.0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UsageTracker:
    def __init__(
        self,
        repo: Repository,
        *,
        daily_llm_calls: int,
        metrics: Metrics,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._repo = repo
        self._limit = daily_llm_calls
        self._metrics = metrics
        self._clock = clock
        self._lock = asyncio.Lock()
        self._day = ""
        self._base = 0          # calls already recorded in the database today
        self._pending = 0       # calls made by this process, not yet recorded
        self._last_flush = time.monotonic()

    @staticmethod
    def _day_of(now: datetime) -> str:
        return now.strftime("%Y-%m-%d")

    @staticmethod
    def _expiry(now: datetime) -> datetime:
        return now + timedelta(days=3)

    def seconds_until_reset(self) -> int:
        now = self._clock()
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return max(1, int((tomorrow - now).total_seconds()))

    # --- global model-call budget ------------------------------------------------
    async def charge_llm(self, calls: int = 1) -> bool:
        """Reserve model calls against today's global budget.

        Returns False once the budget is spent; callers then fall back to the
        model-free path rather than failing.  The count is kept in memory and
        written back in batches, so a database blip never blocks a model call
        and the hot path does not pay a round trip per call.
        """
        if self._limit <= 0:
            return True
        async with self._lock:
            now = self._clock()
            day = self._day_of(now)
            if day != self._day:
                await self._flush_locked()
                self._day, self._base, self._pending = day, 0, 0
                try:
                    self._base = (await self._repo.get_usage(GLOBAL_SCOPE, day)).get("llm_calls", 0)
                except StorageUnavailable:
                    logger.warning("usage: could not read today's model-call total; counting from zero")
            if self._base + self._pending + calls > self._limit:
                return False
            self._pending += calls
            self._metrics.set_gauge("logchain_llm_budget_used", self._base + self._pending)
            due = self._pending >= _FLUSH_EVERY_CALLS or time.monotonic() - self._last_flush >= _FLUSH_EVERY_SECONDS
            if due:
                await self._flush_locked()
            return True

    async def flush(self) -> None:
        async with self._lock:
            await self._flush_locked()

    async def _flush_locked(self) -> None:
        if not self._pending or not self._day:
            self._last_flush = time.monotonic()
            return
        try:
            total = await self._repo.incr_usage(
                GLOBAL_SCOPE, self._day, "llm_calls", self._pending, self._expiry(self._clock())
            )
        except StorageUnavailable:
            return      # keep counting in memory; try again on the next call
        self._base, self._pending = total, 0
        self._last_flush = time.monotonic()

    @property
    def llm_calls_today(self) -> int:
        return self._base + self._pending

    @property
    def llm_budget(self) -> int:
        return self._limit

    # --- per-tenant daily allowances -----------------------------------------------
    async def take(self, tenant_id: str, name: str, limit: int, *, what: str) -> None:
        """Consume one unit of a tenant's daily allowance or raise."""
        if limit <= 0:
            return
        now = self._clock()
        total = await self._repo.incr_usage(tenant_id, self._day_of(now), name, 1, self._expiry(now))
        if total > limit:
            await self._repo.incr_usage(tenant_id, self._day_of(now), name, -1, self._expiry(now))
            raise QuotaExceeded(
                "daily_quota_exceeded",
                f"Daily limit of {limit} {what} reached; it resets at 00:00 UTC",
                retry_after=self.seconds_until_reset(),
            )

    async def refund(self, tenant_id: str, name: str, limit: int) -> None:
        """Give back a unit taken for work that never started."""
        if limit <= 0:
            return
        now = self._clock()
        try:
            await self._repo.incr_usage(tenant_id, self._day_of(now), name, -1, self._expiry(now))
        except StorageUnavailable:
            logger.warning("usage: could not refund %s", name)
