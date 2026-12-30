"""Tenant-scoped documentation index.

Documents, their chunks and the chunk embeddings live in the same store and
are keyed by tenant, so one caller's runbooks can never be retrieved into
another caller's answer, and "already indexed" is decided by the same data
the search reads.  Search is an exact cosine scan: a tenant's corpus is a few
hundred chunks, where brute force is both the fastest and the simplest
correct option.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from app.llm import LLMBudgetExceeded, LLMError, LLMGateway
from app.metrics import Metrics
from app.pipeline.textsplit import split_text
from app.settings import Settings
from app.storage.base import DuplicateDocument, Repository

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = (".md", ".markdown", ".txt", ".rst")
EMBEDDING_DOWN = "the embedding service is unavailable; try again shortly"
BUDGET_SPENT = "today's model budget is spent; try again after 00:00 UTC"
_STALE_INDEXING = timedelta(minutes=10)
_UNSAFE_NAME_RE = re.compile(r"[\x00-\x1f\x7f<>\"|?*]")


@dataclass
class Hit:
    chunk_id: str
    doc_id: str
    name: str
    chunk_idx: int
    text: str
    score: float


def safe_name(filename: str | None) -> str:
    """A display name: no directories, no control characters, bounded."""
    base = os.path.basename((filename or "").replace("\\", "/")).strip()
    base = _UNSAFE_NAME_RE.sub("_", base)[:200]
    return base or "unnamed"


class DocStore:
    def __init__(self, repo: Repository, llm: LLMGateway, settings: Settings, metrics: Metrics) -> None:
        self._repo = repo
        self._llm = llm
        self._settings = settings
        self._metrics = metrics

    def _expiry(self, now: datetime) -> datetime | None:
        hours = self._settings.doc_retention_hours
        return now + timedelta(hours=hours) if hours > 0 else None

    async def add(self, tenant_id: str, uploads: list[tuple[str | None, bytes]]) -> dict[str, list[dict[str, Any]]]:
        """Index each file independently and report what happened to each."""
        settings = self._settings
        indexed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        seen: set[str] = set()
        docs_used, chunks_used = await self._repo.doc_usage(tenant_id)
        endpoint_down: str | None = None

        for filename, data in uploads:
            name = safe_name(filename)
            if endpoint_down:
                rejected.append({"name": name, "reason": endpoint_down})
                continue
            if not name.lower().endswith(ALLOWED_EXTENSIONS):
                rejected.append({"name": name, "reason": "unsupported file type (use .md, .txt or .rst)"})
                continue
            if len(data) > settings.max_doc_bytes:
                rejected.append({"name": name, "reason": f"larger than {settings.max_doc_bytes // 1024} KB"})
                continue
            if b"\x00" in data:
                rejected.append({"name": name, "reason": "not a text file"})
                continue
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                rejected.append({"name": name, "reason": "not UTF-8 text"})
                continue
            text = text.strip()
            if not text:
                rejected.append({"name": name, "reason": "empty"})
                continue
            digest = hashlib.sha256(text.encode()).hexdigest()
            if digest in seen:
                skipped.append({"name": name, "reason": "same content as another file in this upload"})
                continue
            seen.add(digest)

            now = datetime.now(timezone.utc)
            existing = await self._repo.find_doc(tenant_id, digest)
            if existing is not None:
                if existing["status"] == "ready":
                    skipped.append({"name": name, "reason": f"already indexed as {existing['name']}", "doc_id": existing["_id"]})
                    continue
                if now - existing["created_at"] < _STALE_INDEXING:
                    skipped.append({"name": name, "reason": "already being indexed"})
                    continue
                # A previous attempt died half-way; clear it and start over.
                await self._repo.delete_doc(tenant_id, existing["_id"])
                docs_used -= 1

            chunks = split_text(text, settings.rag_chunk_size, settings.rag_chunk_overlap)
            if not chunks:
                rejected.append({"name": name, "reason": "empty"})
                continue
            if docs_used + 1 > settings.tenant_max_docs:
                rejected.append({"name": name, "reason": f"document limit reached ({settings.tenant_max_docs})"})
                continue
            if chunks_used + len(chunks) > settings.tenant_max_chunks:
                rejected.append({"name": name, "reason": "documentation storage limit reached; delete something first"})
                continue

            doc_id = uuid.uuid4().hex
            expires_at = self._expiry(now)
            try:
                await self._repo.insert_doc({
                    "_id": doc_id, "tenant_id": tenant_id, "name": name, "sha256": digest, "bytes": len(data),
                    "chunks": len(chunks), "status": "indexing", "created_at": now, "expires_at": expires_at,
                })
            except DuplicateDocument:
                skipped.append({"name": name, "reason": "already being indexed"})
                continue
            try:
                prefix = settings.embedding_document_prefix
                vectors = await self._llm.embed([prefix + chunk for chunk in chunks], purpose="embed_docs")
                await self._repo.insert_chunks([
                    {"_id": f"{doc_id}:{i}", "tenant_id": tenant_id, "doc_id": doc_id, "source": name, "chunk_idx": i,
                     "text": chunk, "embedding": np.asarray(vector, dtype="<f4").tobytes(), "expires_at": expires_at}
                    for i, (chunk, vector) in enumerate(zip(chunks, vectors))
                ])
                await self._repo.update_doc(doc_id, {"status": "ready", "dim": len(vectors[0])})
            except LLMError as e:
                await self._repo.delete_doc(tenant_id, doc_id)
                logger.warning("docs: embedding failed (%s)", type(e).__name__)
                endpoint_down = BUDGET_SPENT if isinstance(e, LLMBudgetExceeded) else EMBEDDING_DOWN
                rejected.append({"name": name, "reason": endpoint_down})
                continue
            except Exception:
                await self._repo.delete_doc(tenant_id, doc_id)
                raise
            docs_used += 1
            chunks_used += len(chunks)
            indexed.append({"doc_id": doc_id, "name": name, "chunks": len(chunks)})
            self._metrics.inc("logchain_docs_indexed_total")
        return {"indexed": indexed, "skipped": skipped, "rejected": rejected}

    async def search(self, tenant_id: str, query: str, top_k: int) -> tuple[list[Hit], str]:
        """Return the best-matching chunks, plus a note when something about
        the index itself needs the caller's attention."""
        rows = await self._repo.load_embeddings(tenant_id)
        if not rows:
            return [], ""
        prefix = self._settings.embedding_query_prefix
        query_vector = np.asarray((await self._llm.embed([prefix + query], purpose="embed_query"))[0], dtype="<f4")
        width = query_vector.shape[0] * 4
        usable = [(chunk_id, blob) for chunk_id, blob in rows if len(blob) == width]
        note = ""
        if len(usable) < len(rows):
            note = (f"{len(rows) - len(usable)} documentation chunk(s) were indexed with a different embedding model "
                    "and were ignored; re-upload those documents")
        if not usable:
            return [], note
        matrix = np.frombuffer(b"".join(blob for _, blob in usable), dtype="<f4").reshape(len(usable), -1)
        norms = np.linalg.norm(matrix, axis=1) * float(np.linalg.norm(query_vector))
        scores = (matrix @ query_vector) / np.where(norms == 0, 1.0, norms)
        order = np.argsort(-scores)[:top_k]
        wanted = [usable[i][0] for i in order]
        chunks = {c["_id"]: c for c in await self._repo.get_chunks(tenant_id, wanted)}
        hits = [
            Hit(chunk_id=cid, doc_id=chunks[cid]["doc_id"], name=chunks[cid]["source"],
                chunk_idx=chunks[cid]["chunk_idx"], text=chunks[cid]["text"], score=float(scores[i]))
            for i, cid in zip(order, wanted) if cid in chunks
        ]
        return hits, note
