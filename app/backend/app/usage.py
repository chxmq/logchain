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


def _network_scope(network: str) -> str:
    return f"n_{network}"


class UsageTracker:
    def __init__(
        self,
        repo: Repository,
        *,
        daily_llm_calls: int,
        metrics: Metrics,
        clock: Callable[[], datetime] = _utcnow,
        network_daily_llm_calls: int = 0,
    ) -> None:
        self._repo = repo
        self._limit = daily_llm_calls
        self._network_limit = network_daily_llm_calls
        self._metrics = metrics
        self._clock = clock
        self._lock = asyncio.Lock()
        self._day = ""
        self._base = 0          # calls already recorded in the database today
        self._pending = 0       # calls made by this process, not yet recorded
        # network -> [recorded today, not yet recorded].  shortcut: one small
        # entry per network seen today, cleared at midnight UTC; bound it if a
        # deployment ever sees hundreds of thousands of networks a day.
        self._networks: dict[str, list[int]] = {}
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
    async def charge_llm(self, calls: int = 1, network: str = "") -> bool:
        """Reserve model calls against today's global budget and, when
        ``network`` (a pseudonym for the caller's address) is given, against
        that network's daily share.

        Returns False once either is spent; callers then fall back to the
        model-free path rather than failing.  The counts are kept in memory and
        written back in batches, so a database blip never blocks a model call
        and the hot path does not pay a round trip per call.
        """
        network = network if self._network_limit > 0 else ""
        if self._limit <= 0 and not network:
            return True
        async with self._lock:
            now = self._clock()
            day = self._day_of(now)
            if day != self._day:
                await self._flush_locked()
                self._day, self._base, self._pending = day, await self._recorded(GLOBAL_SCOPE, day), 0
                self._networks.clear()
            if self._limit > 0 and self._base + self._pending + calls > self._limit:
                return False
            if network:
                if network not in self._networks:
                    self._networks[network] = [await self._recorded(_network_scope(network), day), 0]
                counts = self._networks[network]
                if sum(counts) + calls > self._network_limit:
                    return False
                counts[1] += calls
            self._pending += calls
            self._metrics.set_gauge("logchain_llm_budget_used", self._base + self._pending)
            due = self._pending >= _FLUSH_EVERY_CALLS or time.monotonic() - self._last_flush >= _FLUSH_EVERY_SECONDS
            if due:
                await self._flush_locked()
            return True

    async def flush(self) -> None:
        async with self._lock:
            await self._flush_locked()

    async def _recorded(self, scope: str, day: str) -> int:
        try:
            return (await self._repo.get_usage(scope, day)).get("llm_calls", 0)
        except StorageUnavailable:
            logger.warning("usage: could not read today's model-call total; counting from zero")
            return 0

    async def _flush_locked(self) -> None:
        if self._day:
            expires = self._expiry(self._clock())
            try:
                if self._pending:
                    total = await self._repo.incr_usage(GLOBAL_SCOPE, self._day, "llm_calls", self._pending, expires)
                    self._base, self._pending = total, 0
                for network, counts in self._networks.items():
                    if counts[1]:
                        total = await self._repo.incr_usage(
                            _network_scope(network), self._day, "llm_calls", counts[1], expires)
                        counts[:] = [total, 0]
            except StorageUnavailable:
                return      # keep counting in memory; try again on the next call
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
