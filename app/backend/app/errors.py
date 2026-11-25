"""Errors that cross the HTTP boundary.

Every error body has the same shape, ``{"detail": <human text>, "code":
<stable machine code>}``, so a client can branch on ``code`` and show
``detail`` without parsing prose.
"""

from __future__ import annotations

from starlette.exceptions import HTTPException


class ApiError(HTTPException):
    def __init__(self, status_code: int, code: str, detail: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.code = code


class PayloadTooLarge(ApiError):
    def __init__(self, limit_bytes: int) -> None:
        super().__init__(413, "payload_too_large", f"Request body exceeds the {limit_bytes} byte limit")


class StorageUnavailable(Exception):
    """The database cannot be reached right now.  Maps to 503."""


class QuotaExceeded(Exception):
    """The caller has used up an allowance.  Maps to 429."""

    def __init__(self, code: str, detail: str, retry_after: int | None = None) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.retry_after = retry_after


class QueueFull(Exception):
    """Too much work is already queued.  Maps to 503 with Retry-After."""
