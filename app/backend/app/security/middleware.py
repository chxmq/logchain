"""The single gate every HTTP request passes through.

Written as raw ASGI middleware (not ``BaseHTTPMiddleware``) because it has to
count request-body bytes as they arrive, before the framework buffers them,
and because every decision here is made on ``scope["path"]`` — the path the
router will actually dispatch on.  ``request.url.path`` is rebuilt from the
client-controlled ``Host`` header and must never be used for an access
decision.

Order of checks: host -> rate (unauthenticated) -> identity -> rate
(authenticated) -> declared body size -> streamed body size.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import math
import re
import time
import uuid
from typing import TYPE_CHECKING

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import PayloadTooLarge, StorageUnavailable
from app.llm import llm_network
from app.logging_setup import request_id_var, valid_request_id
from app.security.identity import KeyRing, Principal, SessionSigner, bearer_token
from app.security.ratelimit import rate_key_for_ip
from app.settings import KIB

if TYPE_CHECKING:
    from app.runtime import Runtime

access_logger = logging.getLogger("app.access")

HEALTH_PATHS = frozenset({"/healthz", "/readyz", "/api/health"})
PUBLIC_PATHS = frozenset({"/", "/api/config"})
API_DOC_PATHS = frozenset({"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"})

# hostname[:port] or [ipv6][:port] — nothing that could smuggle a path,
# query, userinfo or whitespace into a URL rebuilt from this header.
_HOST_RE = re.compile(r"^(?:\[[0-9A-Fa-f:.]{2,45}\]|[A-Za-z0-9._-]{1,253})(?::\d{1,5})?$")


class _Reject(Exception):
    def __init__(self, status: int, code: str, detail: str, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self.code = code
        self.detail = detail
        self.headers = headers or {}


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def client_address(scope: Scope, headers: Headers, *, ip_header: str, proxy_hops: int) -> str:
    """The caller's address as far as it can be trusted.

    Forwarding headers are honoured only when the deployment says a proxy it
    controls sets them; otherwise anyone could pick their own identity for
    rate limiting by sending the header themselves.
    """
    if ip_header:
        value = (headers.get(ip_header) or "").split(",")[0].strip()
        if _is_ip(value):
            return value
    if proxy_hops > 0:
        chain = [p.strip() for p in ",".join(headers.getlist("x-forwarded-for")).split(",") if p.strip()]
        if len(chain) >= proxy_hops and _is_ip(chain[-proxy_hops]):
            return chain[-proxy_hops]
    client = scope.get("client")
    return client[0] if client else "unknown"


def host_allowed(host: str | None, allowed: tuple[str, ...]) -> bool:
    if not host or not _HOST_RE.fullmatch(host):
        return False
    if "*" in allowed:
        return True
    if host.startswith("["):
        name = host[: host.index("]") + 1]
    else:
        name = host.rsplit(":", 1)[0] if ":" in host else host
    name = name.lower().rstrip(".")
    for pattern in allowed:
        pattern = pattern.lower()
        if name == pattern or (pattern.startswith("*.") and name.endswith(pattern[1:])):
            return True
    return False


class SecurityMiddleware:
    def __init__(self, app: ASGIApp, runtime: "Runtime") -> None:
        self.app = app
        self.runtime = runtime

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET").upper()
        request_id = valid_request_id(headers.get("x-request-id")) or uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status = 500
        response_started = False
        forwarded_proto = (headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        secure = scope.get("scheme") == "https" or forwarded_proto == "https"

        async def send_wrapper(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                out = MutableHeaders(raw=message.setdefault("headers", []))
                out["X-Request-ID"] = request_id
                out["X-Content-Type-Options"] = "nosniff"
                out["X-Frame-Options"] = "DENY"
                out["Referrer-Policy"] = "no-referrer"
                if path not in API_DOC_PATHS:
                    # Every response here is JSON or plain text; nothing may
                    # load, run or be framed.
                    out["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
                if path.startswith("/api/") and "cache-control" not in out:
                    out["Cache-Control"] = "no-store"
                if secure:
                    out["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            await send(message)

        try:
            await self._handle(scope, receive, send_wrapper, headers, path, method)
        except _Reject as reject:
            if response_started:
                raise
            body = json.dumps({"detail": reject.detail, "code": reject.code}).encode()
            await send_wrapper({
                "type": "http.response.start",
                "status": reject.status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    *[(k.lower().encode(), v.encode()) for k, v in reject.headers.items()],
                ],
            })
            await send_wrapper({"type": "http.response.body", "body": body})
        finally:
            elapsed = time.perf_counter() - started
            route = getattr(scope.get("route"), "path", "unmatched")
            self.runtime.metrics.observe_request(method, route, status, elapsed)
            if path not in HEALTH_PATHS:
                principal = scope.get("state", {}).get("principal")
                access_logger.info(
                    "%s %s -> %d in %.0f ms (%s)", method, route, status, elapsed * 1000,
                    f"{principal.kind}:{principal.label}" if principal else "anonymous",
                )
            request_id_var.reset(token)

    async def _handle(self, scope: Scope, receive: Receive, send: Send, headers: Headers, path: str, method: str) -> None:
        settings = self.runtime.settings

        # Liveness and readiness probes come from orchestrators that address
        # the container by IP; they are exempt from host and rate checks so a
        # noisy client can never make the platform think the service is down.
        if path in HEALTH_PATHS:
            await self.app(scope, receive, send)
            return

        if not host_allowed(headers.get("host"), settings.allowed_hosts):
            raise _Reject(400, "invalid_host", "Host header is not allowed by this server (see ALLOWED_HOSTS)")

        client = client_address(
            scope, headers, ip_header=settings.client_ip_header, proxy_hops=settings.trusted_proxy_hops
        )
        ip_key = "ip:" + rate_key_for_ip(client)
        state = scope.setdefault("state", {})
        state["client_ip"] = client

        is_api = path.startswith("/api/")
        if method == "OPTIONS":
            # CORS preflights are answered by CORSMiddleware, which sits
            # outside this one; a bare OPTIONS carries no credentials.
            self._limit("read", ip_key)
        elif path in PUBLIC_PATHS or path == "/metrics" or (settings.enable_api_docs and path in API_DOC_PATHS):
            self._limit("read", ip_key)
        elif path == "/api/session":
            if settings.auth_mode != "session":
                raise _Reject(404, "not_found", "Not found")
            self._limit("session" if method == "POST" else "read", ip_key)
        elif is_api:
            principal = await self._authenticate(headers, ip_key)
            state["principal"] = principal
            if principal.kind == "session" and settings.ip_daily_llm_calls:
                # A new session costs nothing, so model calls are also counted
                # per network; the counters only ever see this keyed hash.
                llm_network.set((await self.runtime.get_signer()).pseudonym(ip_key))
            self._limit("read" if method in {"GET", "HEAD"} else "write", "t:" + principal.tenant_id)
        else:
            self._limit("read", ip_key)

        limit = self._body_limit(method, path)
        declared = headers.get("content-length")
        if declared is not None:
            if not declared.isdigit():
                raise _Reject(400, "bad_request", "Invalid Content-Length header")
            if int(declared) > limit:
                raise _Reject(413, "payload_too_large", f"Request body exceeds the {limit} byte limit")

        received = 0

        async def limited_receive() -> Message:
            # Content-Length can be absent (chunked) or simply wrong, so the
            # bytes are counted as they arrive, before anything buffers them.
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise PayloadTooLarge(limit)
            return message

        await self.app(scope, limited_receive, send)

    def _body_limit(self, method: str, path: str) -> int:
        settings = self.runtime.settings
        if method == "POST" and path == "/api/analyses":
            return settings.max_upload_bytes + 64 * KIB       # room for multipart framing
        if method == "POST" and path == "/api/docs":
            return settings.max_docs_request_bytes + 256 * KIB
        return settings.max_json_bytes

    def _limit(self, kind: str, key: str) -> None:
        allowed, retry_after = self.runtime.limiters[kind].check(key)
        if not allowed:
            self.runtime.metrics.inc("logchain_rate_limited_total", kind=kind)
            raise _Reject(
                429, "rate_limited", "Too many requests; slow down and retry",
                {"Retry-After": str(max(1, math.ceil(retry_after)))},
            )

    def _auth_failed(self, ip_key: str) -> None:
        """Count a failed attempt; once an address has made too many, stop
        even telling it whether a guess was wrong."""
        allowed, retry_after = self.runtime.limiters["auth_fail"].check(ip_key)
        if not allowed:
            self.runtime.metrics.inc("logchain_rate_limited_total", kind="auth_fail")
            raise _Reject(
                429, "too_many_attempts", "Too many failed authentication attempts",
                {"Retry-After": str(max(1, math.ceil(retry_after)))},
            )

    async def _authenticate(self, headers: Headers, ip_key: str) -> Principal:
        settings = self.runtime.settings
        if settings.auth_mode == "key":
            name = self.runtime.keyring.match(headers.get("x-api-key"))
            if name is None:
                self._auth_failed(ip_key)
                raise _Reject(
                    401, "unauthorized", "A valid X-API-Key header is required",
                    {"WWW-Authenticate": 'ApiKey realm="logchain"'},
                )
            return KeyRing.principal(name)

        try:
            signer = await self.runtime.get_signer()
        except StorageUnavailable:
            raise _Reject(503, "storage_unavailable", "Service is starting or its database is unreachable",
                          {"Retry-After": "5"}) from None
        sid = signer.verify(bearer_token(headers.get("authorization")), time.time())
        if sid is None:
            self._auth_failed(ip_key)
            raise _Reject(
                401, "session_required", "A valid session token is required (POST /api/session)",
                {"WWW-Authenticate": 'Bearer realm="logchain"'},
            )
        return SessionSigner.principal(sid)
