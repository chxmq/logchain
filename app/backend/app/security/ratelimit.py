"""Token-bucket request limiter with a bounded number of tracked identities.

State is per process.  That is sufficient for the single-worker default; a
multi-worker deployment gets ``limit x workers`` and should put a shared
limiter (or the proxy's) in front.  Spend that has to hold across workers and
restarts is rationed separately, in the database (see ``app.usage``).
"""

from __future__ import annotations

import ipaddress
import time
from collections import OrderedDict
from typing import Callable


class RateLimiter:
    def __init__(
        self,
        per_minute: int,
        *,
        max_keys: int = 50_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.per_minute = per_minute
        self._capacity = float(per_minute)
        self._refill = per_minute / 60.0
        self._max_keys = max_keys
        self._clock = clock
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._buckets)

    def check(self, key: str, cost: float = 1.0) -> tuple[bool, float]:
        """Spend ``cost`` tokens for ``key``.

        Returns ``(allowed, retry_after_seconds)``.  A denied request spends
        nothing, so a client that backs off recovers at the refill rate.
        """
        if self.per_minute <= 0:
            return True, 0.0
        now = self._clock()
        tokens, last = self._buckets.get(key, (self._capacity, now))
        tokens = min(self._capacity, tokens + (now - last) * self._refill)
        allowed = tokens >= cost
        if allowed:
            tokens -= cost
        self._buckets[key] = (tokens, now)
        self._buckets.move_to_end(key)
        # Oldest-first eviction: memory stays bounded however many distinct
        # addresses show up, and an evicted idle identity merely starts full.
        while len(self._buckets) > self._max_keys:
            self._buckets.popitem(last=False)
        if allowed:
            return True, 0.0
        return False, (cost - tokens) / self._refill


def rate_key_for_ip(address: str) -> str:
    """Bucket an address the way an attacker can actually vary it.

    One IPv6 customer typically controls a whole /64, so limiting individual
    v6 addresses limits nothing.
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address or "unknown"
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False).network_address) + "/64"
    return str(ip)
