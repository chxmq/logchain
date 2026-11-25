"""In-process store with the same observable behaviour as the Mongo one.

Used by the test suite and by ``STORAGE_BACKEND=memory`` (try the app with no
database; nothing survives a restart).  It copies on the way in and out, the
way a database would, so a test cannot pass by mutating a shared object.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Callable

from app.errors import StorageUnavailable
from app.storage.base import ACTIVE_STATUSES, ANALYSIS_LIST_FIELDS, FINISHED_STATUSES, DuplicateDocument, Repository


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _set_path(doc: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    for part in parts[:-1]:
        nxt = doc.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            doc[part] = nxt
        doc = nxt
    doc[parts[-1]] = value


def _get_path(doc: dict[str, Any], path: str) -> tuple[bool, Any]:
    cur: Any = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


class MemoryRepository(Repository):
    def __init__(self, clock: Callable[[], datetime] = _utcnow) -> None:
        self._clock = clock
        self._analyses: dict[str, dict[str, Any]] = {}
        self._docs: dict[str, dict[str, Any]] = {}
        self._chunks: dict[str, dict[str, Any]] = {}
        self._usage: dict[str, dict[str, Any]] = {}
        self._settings: dict[str, str] = {}
        self.available = True      # flip to simulate an outage

    def _check(self) -> None:
        if not self.available:
            raise StorageUnavailable("memory store marked unavailable")

    def _live(self, table: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Drop expired rows, as a TTL index would."""
        now = self._clock()
        for key in [k for k, v in table.items() if v.get("expires_at") is not None and v["expires_at"] <= now]:
            del table[key]
        return table

    # --- lifecycle ----------------------------------------------------------
    async def ping(self) -> None:
        self._check()

    async def ensure_indexes(self) -> None:
        self._check()

    async def close(self) -> None:
        return None

    async def get_or_create_setting(self, name: str, factory: Callable[[], str]) -> str:
        self._check()
        if name not in self._settings:
            self._settings[name] = factory()
        return self._settings[name]

    # --- analyses -------------------------------------------------------------
    async def create_analysis(self, doc: dict[str, Any]) -> None:
        self._check()
        self._analyses[doc["_id"]] = copy.deepcopy(doc)

    async def get_analysis(self, tenant_id: str, analysis_id: str) -> dict[str, Any] | None:
        self._check()
        doc = self._live(self._analyses).get(analysis_id)
        if doc is None or doc["tenant_id"] != tenant_id:
            return None
        return copy.deepcopy(doc)

    async def list_analyses(self, tenant_id: str, limit: int) -> list[dict[str, Any]]:
        self._check()
        rows = [d for d in self._live(self._analyses).values() if d["tenant_id"] == tenant_id]
        rows.sort(key=lambda d: d["created_at"], reverse=True)
        out = []
        for doc in rows[:limit]:
            slim: dict[str, Any] = {"_id": doc["_id"], "tenant_id": doc["tenant_id"]}
            for path in ANALYSIS_LIST_FIELDS:
                found, value = _get_path(doc, path)
                if found:
                    _set_path(slim, path, copy.deepcopy(value))
            out.append(slim)
        return out

    async def update_analysis(self, analysis_id: str, fields: dict[str, Any]) -> None:
        self._check()
        doc = self._analyses.get(analysis_id)
        if doc is None:
            return
        for path, value in fields.items():
            _set_path(doc, path, copy.deepcopy(value))
        doc["updated_at"] = self._clock()

    async def delete_analysis(self, tenant_id: str, analysis_id: str) -> bool:
        self._check()
        doc = self._analyses.get(analysis_id)
        if doc is None or doc["tenant_id"] != tenant_id:
            return False
        del self._analyses[analysis_id]
        return True

    async def prune_analyses(self, tenant_id: str, keep: int) -> int:
        self._check()
        finished = [d for d in self._live(self._analyses).values()
                    if d["tenant_id"] == tenant_id and d["status"] in FINISHED_STATUSES]
        finished.sort(key=lambda d: d["created_at"], reverse=True)
        doomed = finished[keep:]
        for doc in doomed:
            del self._analyses[doc["_id"]]
        return len(doomed)

    async def count_active_analyses(self, tenant_id: str, alive_since: datetime) -> int:
        self._check()
        return sum(
            1 for d in self._live(self._analyses).values()
            if d["tenant_id"] == tenant_id and d["status"] in ACTIVE_STATUSES and d["updated_at"] >= alive_since
        )

    async def request_cancel(self, tenant_id: str, analysis_id: str) -> str | None:
        self._check()
        doc = self._live(self._analyses).get(analysis_id)
        if doc is None or doc["tenant_id"] != tenant_id:
            return None
        if doc["status"] in ACTIVE_STATUSES:
            doc["cancel_requested"] = True
        return doc["status"]

    async def cancel_requested(self, analysis_id: str) -> bool:
        self._check()
        doc = self._analyses.get(analysis_id)
        return bool(doc and doc.get("cancel_requested"))

    # --- documentation ----------------------------------------------------------
    async def insert_doc(self, doc: dict[str, Any]) -> None:
        self._check()
        for other in self._live(self._docs).values():
            if other["tenant_id"] == doc["tenant_id"] and other["sha256"] == doc["sha256"]:
                raise DuplicateDocument(other["_id"])
        self._docs[doc["_id"]] = copy.deepcopy(doc)

    async def find_doc(self, tenant_id: str, sha256: str) -> dict[str, Any] | None:
        self._check()
        for doc in self._live(self._docs).values():
            if doc["tenant_id"] == tenant_id and doc["sha256"] == sha256:
                return copy.deepcopy(doc)
        return None

    async def update_doc(self, doc_id: str, fields: dict[str, Any]) -> None:
        self._check()
        doc = self._docs.get(doc_id)
        if doc is not None:
            for path, value in fields.items():
                _set_path(doc, path, copy.deepcopy(value))

    async def list_docs(self, tenant_id: str) -> list[dict[str, Any]]:
        self._check()
        rows = [copy.deepcopy(d) for d in self._live(self._docs).values() if d["tenant_id"] == tenant_id]
        rows.sort(key=lambda d: d["created_at"], reverse=True)
        return rows

    async def delete_doc(self, tenant_id: str, doc_id: str) -> bool:
        self._check()
        doc = self._docs.get(doc_id)
        if doc is None or doc["tenant_id"] != tenant_id:
            return False
        for key in [k for k, c in self._chunks.items() if c["doc_id"] == doc_id]:
            del self._chunks[key]
        del self._docs[doc_id]
        return True

    async def doc_usage(self, tenant_id: str) -> tuple[int, int]:
        self._check()
        docs = sum(1 for d in self._live(self._docs).values() if d["tenant_id"] == tenant_id)
        chunks = sum(1 for c in self._live(self._chunks).values() if c["tenant_id"] == tenant_id)
        return docs, chunks

    async def insert_chunks(self, chunks: list[dict[str, Any]]) -> None:
        self._check()
        for chunk in chunks:
            self._chunks[chunk["_id"]] = copy.deepcopy(chunk)

    async def load_embeddings(self, tenant_id: str) -> list[tuple[str, bytes]]:
        self._check()
        ready = {d["_id"] for d in self._live(self._docs).values()
                 if d["tenant_id"] == tenant_id and d["status"] == "ready"}
        return [(c["_id"], bytes(c["embedding"])) for c in self._live(self._chunks).values()
                if c["tenant_id"] == tenant_id and c["doc_id"] in ready]

    async def get_chunks(self, tenant_id: str, chunk_ids: list[str]) -> list[dict[str, Any]]:
        self._check()
        wanted = set(chunk_ids)
        return [copy.deepcopy(c) for c in self._chunks.values() if c["_id"] in wanted and c["tenant_id"] == tenant_id]

    # --- usage ------------------------------------------------------------------
    async def incr_usage(self, scope: str, day: str, name: str, amount: int, expires_at: datetime) -> int:
        self._check()
        row = self._live(self._usage).setdefault(
            f"{day}:{scope}", {"scope": scope, "day": day, "counters": {}, "expires_at": expires_at}
        )
        row["counters"][name] = row["counters"].get(name, 0) + amount
        return row["counters"][name]

    async def get_usage(self, scope: str, day: str) -> dict[str, int]:
        self._check()
        row = self._live(self._usage).get(f"{day}:{scope}")
        return dict(row["counters"]) if row else {}

    # --- erasure ------------------------------------------------------------------
    async def delete_tenant_data(self, tenant_id: str) -> dict[str, int]:
        self._check()
        counts = {}
        for name, table in (("analyses", self._analyses), ("docs", self._docs), ("chunks", self._chunks)):
            keys = [k for k, v in table.items() if v["tenant_id"] == tenant_id]
            for key in keys:
                del table[key]
            counts[name] = len(keys)
        for key in [k for k, v in self._usage.items() if v["scope"] == tenant_id]:
            del self._usage[key]
        return counts
