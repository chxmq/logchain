"""MongoDB implementation of the storage contract (PyMongo's asyncio API).

Nothing here blocks the event loop, and constructing the repository does not
touch the network: the service starts whether or not the database is up, and
each operation fails fast with ``StorageUnavailable`` until it is.  That is
what lets the service recover on its own once the database comes back,
instead of staying broken until someone restarts it.

Connection strings are never logged or put in exception text.
"""

from __future__ import annotations

import functools
import logging
from datetime import datetime, timezone
from typing import Any, Callable

from bson.binary import Binary
from pymongo import ASCENDING, DESCENDING, AsyncMongoClient, ReturnDocument
from pymongo.errors import ConnectionFailure, DuplicateKeyError, ExecutionTimeout, OperationFailure, PyMongoError

from app.errors import StorageUnavailable
from app.logging_setup import redact_uri
from app.storage.base import ACTIVE_STATUSES, ANALYSIS_LIST_FIELDS, FINISHED_STATUSES, DuplicateDocument, Repository

logger = logging.getLogger(__name__)

# Authentication / authorisation failures: the store is reachable but unusable.
_AUTH_CODES = {13, 18, 8000}


def _guard(fn):
    """Translate driver failures into the one error the rest of the service
    knows how to turn into a 503, and make sure indexes exist first."""

    @functools.wraps(fn)
    async def wrapper(self: "MongoRepository", *args, **kwargs):
        try:
            if not self._indexes_ready and fn.__name__ != "ensure_indexes":
                await self.ensure_indexes()
            return await fn(self, *args, **kwargs)
        except (DuplicateDocument, StorageUnavailable):
            raise
        except (ConnectionFailure, ExecutionTimeout) as e:
            raise StorageUnavailable(type(e).__name__) from e
        except OperationFailure as e:
            if e.code in _AUTH_CODES:
                raise StorageUnavailable("database rejected the configured credentials") from e
            raise

    return wrapper


class MongoRepository(Repository):
    def __init__(self, uri: str, db_name: str, timeout_ms: int) -> None:
        self._client: AsyncMongoClient = AsyncMongoClient(
            uri,
            serverSelectionTimeoutMS=timeout_ms,
            connectTimeoutMS=timeout_ms,
            socketTimeoutMS=max(timeout_ms * 4, 20_000),
            tz_aware=True,
            appname="logchain",
        )
        self._db = self._client[db_name]
        self._analyses = self._db["analyses"]
        self._docs = self._db["docs"]
        self._chunks = self._db["doc_chunks"]
        self._usage = self._db["usage"]
        self._settings = self._db["settings"]
        self._indexes_ready = False
        logger.info("MongoDB store configured: %s db=%s", redact_uri(uri), db_name)

    # --- lifecycle ----------------------------------------------------------
    async def ping(self) -> None:
        try:
            await self._client.admin.command("ping")
        except PyMongoError as e:
            raise StorageUnavailable(type(e).__name__) from e

    @_guard
    async def ensure_indexes(self) -> None:
        if self._indexes_ready:
            return
        await self._analyses.create_index([("tenant_id", ASCENDING), ("created_at", DESCENDING)])
        await self._analyses.create_index([("tenant_id", ASCENDING), ("status", ASCENDING), ("updated_at", ASCENDING)])
        await self._docs.create_index([("tenant_id", ASCENDING), ("sha256", ASCENDING)], unique=True)
        await self._chunks.create_index([("tenant_id", ASCENDING), ("doc_id", ASCENDING)])
        # expireAfterSeconds=0: a row is removed once its own expires_at
        # passes; rows without the field are kept until deleted.
        for collection in (self._analyses, self._docs, self._chunks, self._usage):
            await collection.create_index("expires_at", expireAfterSeconds=0)
        self._indexes_ready = True

    async def close(self) -> None:
        await self._client.close()

    @_guard
    async def get_or_create_setting(self, name: str, factory: Callable[[], str]) -> str:
        doc = await self._settings.find_one_and_update(
            {"_id": name},
            {"$setOnInsert": {"value": factory()}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return doc["value"]

    # --- analyses -------------------------------------------------------------
    @_guard
    async def create_analysis(self, doc: dict[str, Any]) -> None:
        await self._analyses.insert_one(dict(doc))

    @_guard
    async def get_analysis(self, tenant_id: str, analysis_id: str) -> dict[str, Any] | None:
        return await self._analyses.find_one({"_id": analysis_id, "tenant_id": tenant_id})

    @_guard
    async def list_analyses(self, tenant_id: str, limit: int) -> list[dict[str, Any]]:
        projection = {path: 1 for path in ANALYSIS_LIST_FIELDS}
        projection["tenant_id"] = 1
        cursor = self._analyses.find({"tenant_id": tenant_id}, projection).sort("created_at", DESCENDING).limit(limit)
        return await cursor.to_list(length=limit)

    @_guard
    async def update_analysis(self, analysis_id: str, fields: dict[str, Any]) -> None:
        await self._analyses.update_one(
            {"_id": analysis_id}, {"$set": {**fields, "updated_at": datetime.now(timezone.utc)}}
        )

    @_guard
    async def delete_analysis(self, tenant_id: str, analysis_id: str) -> bool:
        result = await self._analyses.delete_one({"_id": analysis_id, "tenant_id": tenant_id})
        return result.deleted_count == 1

    @_guard
    async def prune_analyses(self, tenant_id: str, keep: int) -> int:
        cursor = (
            self._analyses.find({"tenant_id": tenant_id, "status": {"$in": list(FINISHED_STATUSES)}}, {"_id": 1})
            .sort("created_at", DESCENDING)
            .skip(keep)
        )
        ids = [row["_id"] async for row in cursor]
        if not ids:
            return 0
        result = await self._analyses.delete_many({"_id": {"$in": ids}, "tenant_id": tenant_id})
        return result.deleted_count

    @_guard
    async def count_active_analyses(self, tenant_id: str, alive_since: datetime) -> int:
        return await self._analyses.count_documents(
            {"tenant_id": tenant_id, "status": {"$in": list(ACTIVE_STATUSES)}, "updated_at": {"$gte": alive_since}}
        )

    @_guard
    async def request_cancel(self, tenant_id: str, analysis_id: str) -> str | None:
        doc = await self._analyses.find_one_and_update(
            {"_id": analysis_id, "tenant_id": tenant_id, "status": {"$in": list(ACTIVE_STATUSES)}},
            {"$set": {"cancel_requested": True}},
            projection={"status": 1},
        )
        if doc is not None:
            return doc["status"]
        doc = await self._analyses.find_one({"_id": analysis_id, "tenant_id": tenant_id}, {"status": 1})
        return doc["status"] if doc else None

    @_guard
    async def cancel_requested(self, analysis_id: str) -> bool:
        doc = await self._analyses.find_one({"_id": analysis_id}, {"cancel_requested": 1})
        return bool(doc and doc.get("cancel_requested"))

    # --- documentation ----------------------------------------------------------
    @_guard
    async def insert_doc(self, doc: dict[str, Any]) -> None:
        try:
            await self._docs.insert_one(dict(doc))
        except DuplicateKeyError as e:
            raise DuplicateDocument(doc["sha256"]) from e

    @_guard
    async def find_doc(self, tenant_id: str, sha256: str) -> dict[str, Any] | None:
        return await self._docs.find_one({"tenant_id": tenant_id, "sha256": sha256})

    @_guard
    async def update_doc(self, doc_id: str, fields: dict[str, Any]) -> None:
        await self._docs.update_one({"_id": doc_id}, {"$set": fields})

    @_guard
    async def list_docs(self, tenant_id: str) -> list[dict[str, Any]]:
        cursor = self._docs.find({"tenant_id": tenant_id}).sort("created_at", DESCENDING)
        return await cursor.to_list(length=10_000)

    @_guard
    async def delete_doc(self, tenant_id: str, doc_id: str) -> bool:
        await self._chunks.delete_many({"tenant_id": tenant_id, "doc_id": doc_id})
        result = await self._docs.delete_one({"_id": doc_id, "tenant_id": tenant_id})
        return result.deleted_count == 1

    @_guard
    async def doc_usage(self, tenant_id: str) -> tuple[int, int]:
        docs = await self._docs.count_documents({"tenant_id": tenant_id})
        chunks = await self._chunks.count_documents({"tenant_id": tenant_id})
        return docs, chunks

    @_guard
    async def insert_chunks(self, chunks: list[dict[str, Any]]) -> None:
        if not chunks:
            return
        rows = [{**chunk, "embedding": Binary(bytes(chunk["embedding"]))} for chunk in chunks]
        await self._chunks.insert_many(rows, ordered=False)

    @_guard
    async def load_embeddings(self, tenant_id: str) -> list[tuple[str, bytes]]:
        ready = [row["_id"] async for row in self._docs.find({"tenant_id": tenant_id, "status": "ready"}, {"_id": 1})]
        if not ready:
            return []
        cursor = self._chunks.find({"tenant_id": tenant_id, "doc_id": {"$in": ready}}, {"embedding": 1})
        return [(row["_id"], bytes(row["embedding"])) async for row in cursor]

    @_guard
    async def get_chunks(self, tenant_id: str, chunk_ids: list[str]) -> list[dict[str, Any]]:
        cursor = self._chunks.find({"_id": {"$in": chunk_ids}, "tenant_id": tenant_id}, {"embedding": 0})
        return await cursor.to_list(length=len(chunk_ids))

    # --- usage ------------------------------------------------------------------
    @_guard
    async def incr_usage(self, scope: str, day: str, name: str, amount: int, expires_at: datetime) -> int:
        doc = await self._usage.find_one_and_update(
            {"_id": f"{day}:{scope}"},
            {"$inc": {f"counters.{name}": amount},
             "$setOnInsert": {"scope": scope, "day": day, "expires_at": expires_at}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return int(doc["counters"][name])

    @_guard
    async def get_usage(self, scope: str, day: str) -> dict[str, int]:
        doc = await self._usage.find_one({"_id": f"{day}:{scope}"})
        return {k: int(v) for k, v in (doc or {}).get("counters", {}).items()}

    # --- erasure ------------------------------------------------------------------
    @_guard
    async def delete_tenant_data(self, tenant_id: str) -> dict[str, int]:
        analyses = await self._analyses.delete_many({"tenant_id": tenant_id})
        chunks = await self._chunks.delete_many({"tenant_id": tenant_id})
        docs = await self._docs.delete_many({"tenant_id": tenant_id})
        await self._usage.delete_many({"scope": tenant_id})
        return {"analyses": analyses.deleted_count, "docs": docs.deleted_count, "chunks": chunks.deleted_count}
