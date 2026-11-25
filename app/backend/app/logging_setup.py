"""Structured logging with a per-request id, and helpers that keep secrets
and user-supplied text out of the log stream."""

from __future__ import annotations

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import datetime, timezone

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_URI_CREDENTIALS_RE = re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*://)[^/@\s]*@")


def valid_request_id(value: str | None) -> str | None:
    """Accept a caller-supplied id only if it is short and inert."""
    if value and _REQUEST_ID_RE.match(value):
        return value
    return None


def redact_uri(uri: str) -> str:
    """``mongodb://user:pass@host/db`` -> ``mongodb://***@host/db``."""
    return _URI_CREDENTIALS_RE.sub(lambda m: m.group("scheme") + "***@", uri)


def safe_text(value: object, limit: int = 120) -> str:
    """Render user-controlled text for a log line: one line, bounded, no
    control characters that could forge a second record."""
    text = str(value)
    if len(text) > limit:
        text = text[:limit] + "…"
    return text.encode("unicode_escape").decode("ascii")


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(json_logs: bool, level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_RequestIdFilter())
    if json_logs:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s [%(request_id)s] %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    # These libraries log full request URLs at INFO; ours can carry endpoints
    # we would rather not broadcast, and the volume drowns everything else.
    for noisy in ("httpx", "httpcore", "pymongo"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # uvicorn installs its own handlers and format.  Route its messages
    # through ours, and drop its access log: the security gate writes one
    # structured line per request, with the request id and the route template
    # rather than the raw URL.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
