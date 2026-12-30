"""Who is calling: shared API keys, or signed anonymous sessions.

Credentials always travel in a request header (``X-API-Key`` or
``Authorization: Bearer``), never in a cookie.  A browser will not attach
either to a request another site triggers, so there is nothing for a
cross-site form post to ride on.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass

MAX_CREDENTIAL_CHARS = 512


@dataclass(frozen=True)
class Principal:
    tenant_id: str   # the unit of isolation: every stored record carries it
    kind: str        # "key" | "session"
    label: str       # key name, or a short session fingerprint (safe to log)


class KeyRing:
    """Constant-time lookup of a presented API key."""

    def __init__(self, keys: dict[str, str]) -> None:
        self._digests = {name: hashlib.sha256(secret.encode()).digest() for name, secret in keys.items()}

    def __bool__(self) -> bool:
        return bool(self._digests)

    def match(self, presented: str | None) -> str | None:
        if not presented or len(presented) > MAX_CREDENTIAL_CHARS:
            return None
        digest = hashlib.sha256(presented.encode("utf-8", "replace")).digest()
        found: str | None = None
        # Compare against every key so the time taken does not reveal which
        # (if any) key was closest, or how many keys exist.
        for name, expected in self._digests.items():
            if hmac.compare_digest(digest, expected):
                found = name
        return found

    @staticmethod
    def principal(name: str) -> Principal:
        return Principal(tenant_id=f"k_{name}", kind="key", label=name)


class SessionSigner:
    """Issues and verifies ``lc1.<sid>.<expiry>.<signature>`` tokens.

    The token is a capability, not an identity: it proves the server minted
    this session, which is what lets the server ration how fast sessions are
    created.  It carries no user data.
    """

    PREFIX = "lc1"

    def __init__(self, secret: str | bytes, ttl_seconds: int) -> None:
        self._secret = secret.encode() if isinstance(secret, str) else secret
        if len(self._secret) < 32:
            raise ValueError("session secret must be at least 32 bytes")
        self._ttl = ttl_seconds

    def _sign(self, body: str) -> str:
        mac = hmac.new(self._secret, body.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()

    def issue(self, now: float) -> tuple[str, str, int]:
        """Return ``(token, session_id, expires_at_unix)``."""
        sid = secrets.token_urlsafe(16)
        expires = int(now) + self._ttl
        body = f"{self.PREFIX}.{sid}.{expires}"
        return f"{body}.{self._sign(body)}", sid, expires

    def verify(self, token: str | None, now: float) -> str | None:
        """Return the session id of a valid, unexpired token."""
        if not token or len(token) > MAX_CREDENTIAL_CHARS:
            return None
        parts = token.split(".")
        if len(parts) != 4 or parts[0] != self.PREFIX:
            return None
        _, sid, expires_raw, signature = parts
        if not sid or not expires_raw.isdigit():
            return None
        if not hmac.compare_digest(self._sign(f"{self.PREFIX}.{sid}.{expires_raw}"), signature):
            return None
        if int(expires_raw) <= now:
            return None
        return sid

    def pseudonym(self, value: str) -> str:
        """A stable stand-in for ``value`` (a network address) that cannot be
        reversed without the secret, so per-network counters never store it."""
        return hmac.new(self._secret, b"net:" + value.encode(), hashlib.sha256).hexdigest()[:32]

    @staticmethod
    def principal(sid: str) -> Principal:
        return Principal(tenant_id=f"s_{sid}", kind="session", label=sid[:6])


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return None
    return value.strip() or None
