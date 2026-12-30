"""The storage contract.

One store holds everything the service persists — analyses, documentation,
their embeddings, usage counters — and every record carries the tenant it
belongs to.  Keeping vectors beside the documents they came from is what
makes "is this file already indexed?" a question with one answer.

Every read and write of tenant data takes the tenant id as an argument and
filters on it; there is no method that returns another tenant's record by id
alone.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Callable

ACTIVE_STATUSES = ("queued", "running")
FINISHED_STATUSES = ("completed", "failed", "cancelled")

# Fields returned by list_analyses: enough to render a history row, without
# the timeline (which can be hundreds of kilobytes).
ANALYSIS_LIST_FIELDS = (
    "status", "phase", "created_at", "updated_at", "expires_at", "file",
    "result.summary.severity", "result.summary.status", "result.heuristic_root_cause.message",
    "result.window.truncated", "error", "resolution.created_at",
)


class DuplicateDocument(Exception):
    """This tenant already has a document with the same content hash."""


class Repository(ABC):
    # --- lifecycle -------------------------------------------------------
    @abstractmethod
    async def ping(self) -> None:
        """Raise ``StorageUnavailable`` unless the store answers."""

    @abstractmethod
    async def ensure_indexes(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    # --- service settings ---------------------------------------------------
    @abstractmethod
    async def get_or_create_setting(self, name: str, factory: Callable[[], str]) -> str:
        """Return the stored value, creating it atomically on first use so
        that every worker ends up with the same one."""

    # --- analyses --------------------------------------------------------------
    @abstractmethod
    async def create_analysis(self, doc: dict[str, Any]) -> None: ...

    @abstractmethod
    async def get_analysis(self, tenant_id: str, analysis_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    async def list_analyses(self, tenant_id: str, limit: int) -> list[dict[str, Any]]:
        """Newest first, ``ANALYSIS_LIST_FIELDS`` only."""

    @abstractmethod
    async def update_analysis(self, analysis_id: str, fields: dict[str, Any]) -> None:
        """Set the given (possibly dotted) fields and bump ``updated_at``."""

    @abstractmethod
    async def delete_analysis(self, tenant_id: str, analysis_id: str) -> bool: ...

    @abstractmethod
    async def prune_analyses(self, tenant_id: str, keep: int) -> int:
        """Delete this tenant's oldest finished analyses beyond ``keep``."""

    @abstractmethod
    async def count_active_analyses(self, tenant_id: str, alive_since: datetime) -> int:
        """Queued or running analyses whose worker has reported in since
        ``alive_since`` (older ones belong to a worker that died)."""

    @abstractmethod
    async def request_cancel(self, tenant_id: str, analysis_id: str) -> str | None:
        """Flag an analysis for cancellation; return its status, or None."""

    @abstractmethod
    async def cancel_requested(self, analysis_id: str) -> bool: ...

    # --- documentation -----------------------------------------------------------
    @abstractmethod
    async def insert_doc(self, doc: dict[str, Any]) -> None:
        """Raise ``DuplicateDocument`` if (tenant_id, sha256) already exists."""

    @abstractmethod
    async def find_doc(self, tenant_id: str, sha256: str) -> dict[str, Any] | None: ...

    @abstractmethod
    async def update_doc(self, doc_id: str, fields: dict[str, Any]) -> None: ...

    @abstractmethod
    async def list_docs(self, tenant_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def delete_doc(self, tenant_id: str, doc_id: str) -> bool:
        """Remove a document and all of its chunks."""

    @abstractmethod
    async def doc_usage(self, tenant_id: str) -> tuple[int, int]:
        """``(documents, chunks)`` currently stored for the tenant."""

    @abstractmethod
    async def insert_chunks(self, chunks: list[dict[str, Any]]) -> None: ...

    @abstractmethod
    async def load_embeddings(self, tenant_id: str) -> list[tuple[str, bytes]]:
        """``(chunk_id, float32 bytes)`` for every chunk of every ready doc."""

    @abstractmethod
    async def get_chunks(self, tenant_id: str, chunk_ids: list[str]) -> list[dict[str, Any]]: ...

    # --- usage counters ----------------------------------------------------------
    @abstractmethod
    async def incr_usage(self, scope: str, day: str, name: str, amount: int, expires_at: datetime) -> int:
        """Atomically add to a per-day counter and return the new total."""

    @abstractmethod
    async def get_usage(self, scope: str, day: str) -> dict[str, int]: ...

    # --- erasure --------------------------------------------------------------------
    @abstractmethod
    async def delete_tenant_data(self, tenant_id: str) -> dict[str, int]:
        """Delete a tenant's analyses, documents and chunks; return counts by
        kind.  Usage counters stay: they hold no content, expire within days,
        and erasing them would hand back the day's allowance."""
