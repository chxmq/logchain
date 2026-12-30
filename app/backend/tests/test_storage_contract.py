"""One behavioural contract, run against every store.

The in-memory store always runs.  The MongoDB store runs when
``TEST_MONGO_URI`` points at a disposable server (CI starts one); each test
gets its own database, dropped afterwards.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.errors import StorageUnavailable
from app.storage.base import DuplicateDocument
from app.storage.memory import MemoryRepository

MONGO_URI = os.environ.get("TEST_MONGO_URI", "")
BACKENDS = ["memory"] + (["mongo"] if MONGO_URI else [])


def now() -> datetime:
    # BSON keeps milliseconds; stay on that grid so both stores compare equal.
    return datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture(params=BACKENDS)
async def repo(request):
    if request.param == "memory":
        yield MemoryRepository()
        return
    from app.storage.mongo import MongoRepository

    name = f"logchain_test_{uuid.uuid4().hex[:12]}"
    store = MongoRepository(MONGO_URI, name, timeout_ms=3000)
    try:
        yield store
    finally:
        await store._client.drop_database(name)
        await store.close()


def analysis(tenant="t1", status="completed", minutes_ago=0, **extra):
    created = now() - timedelta(minutes=minutes_ago)
    return {"_id": str(uuid.uuid4()), "tenant_id": tenant, "status": status, "phase": status,
            "progress": {"done": 0, "total": 0}, "created_at": created, "updated_at": created, "expires_at": None,
            "file": {"name": "a.log", "bytes": 3}, "cancel_requested": False, "result": None, "resolution": None,
            "error": None, **extra}


def doc(tenant="t1", sha="a" * 64, status="ready", **extra):
    return {"_id": uuid.uuid4().hex, "tenant_id": tenant, "name": "runbook.md", "sha256": sha, "bytes": 10,
            "chunks": 1, "status": status, "created_at": now(), "expires_at": None, **extra}


def chunk(document, index=0, vector=b"\x00\x00\x80?" * 4):
    return {"_id": f"{document['_id']}:{index}", "tenant_id": document["tenant_id"], "doc_id": document["_id"],
            "source": document["name"], "chunk_idx": index, "text": f"chunk {index}", "embedding": vector,
            "expires_at": document["expires_at"]}


async def test_ping_and_settings(repo):
    await repo.ping()
    first = await repo.get_or_create_setting("session_secret", lambda: "one")
    second = await repo.get_or_create_setting("session_secret", lambda: "two")
    assert first == second == "one"


async def test_analyses_are_scoped_to_their_tenant(repo):
    mine = analysis("alice")
    await repo.create_analysis(mine)
    assert (await repo.get_analysis("alice", mine["_id"]))["file"]["name"] == "a.log"
    assert await repo.get_analysis("bob", mine["_id"]) is None
    assert await repo.list_analyses("bob", 10) == []
    assert not await repo.delete_analysis("bob", mine["_id"])
    assert await repo.request_cancel("bob", mine["_id"]) is None
    assert await repo.delete_analysis("alice", mine["_id"])
    assert await repo.get_analysis("alice", mine["_id"]) is None


async def test_updates_support_dotted_fields_and_touch_updated_at(repo):
    row = analysis(status="running", minutes_ago=5)
    await repo.create_analysis(row)
    await repo.update_analysis(row["_id"], {"progress": {"done": 3, "total": 9}, "result": {"summary": {"severity": "High"}}})
    await repo.update_analysis(row["_id"], {"result.summary.status": "ok", "resolution": {"created_at": now()}})
    stored = await repo.get_analysis("t1", row["_id"])
    assert stored["progress"] == {"done": 3, "total": 9}
    assert stored["result"]["summary"] == {"severity": "High", "status": "ok"}
    assert stored["updated_at"] > row["updated_at"]
    await repo.update_analysis("does-not-exist", {"status": "failed"})          # silently nothing


async def test_listing_is_newest_first_and_slim(repo):
    old, new = analysis(minutes_ago=10), analysis(minutes_ago=1)
    new["result"] = {"summary": {"severity": "High", "status": "ok", "points": ["x"] * 50},
                     "heuristic_root_cause": {"message": "db refused", "line": 3}, "window": {"truncated": True},
                     "timeline": [{"seq": i} for i in range(300)]}
    for row in (old, new):
        await repo.create_analysis(row)
    listing = await repo.list_analyses("t1", 10)
    assert [r["_id"] for r in listing] == [new["_id"], old["_id"]]
    assert listing[0]["result"]["summary"] == {"severity": "High", "status": "ok"}
    assert listing[0]["result"]["heuristic_root_cause"] == {"message": "db refused"}
    assert "timeline" not in listing[0]["result"]
    assert len(await repo.list_analyses("t1", 1)) == 1


async def test_pruning_keeps_the_newest_finished_and_every_active_one(repo):
    finished = [analysis(minutes_ago=m) for m in (1, 2, 3, 4)]
    running = analysis(status="running", minutes_ago=60)
    other = analysis("someone-else", minutes_ago=99)
    for row in (*finished, running, other):
        await repo.create_analysis(row)
    assert await repo.prune_analyses("t1", keep=2) == 2
    remaining = {r["_id"] for r in await repo.list_analyses("t1", 10)}
    assert remaining == {finished[0]["_id"], finished[1]["_id"], running["_id"]}
    assert await repo.get_analysis("someone-else", other["_id"]) is not None


async def test_active_count_ignores_jobs_whose_worker_stopped_reporting(repo):
    alive, dead, done = analysis(status="running"), analysis(status="queued", minutes_ago=30), analysis()
    for row in (alive, dead, done):
        await repo.create_analysis(row)
    assert await repo.count_active_analyses("t1", now() - timedelta(seconds=45)) == 1
    assert await repo.count_active_analyses("t1", now() - timedelta(hours=1)) == 2


async def test_cancel_flag(repo):
    running, done = analysis(status="running"), analysis()
    for row in (running, done):
        await repo.create_analysis(row)
    assert not await repo.cancel_requested(running["_id"])
    assert await repo.request_cancel("t1", running["_id"]) == "running"
    assert await repo.cancel_requested(running["_id"])
    assert await repo.request_cancel("t1", done["_id"]) == "completed"
    assert not await repo.cancel_requested(done["_id"])


async def test_a_tenant_cannot_hold_the_same_document_twice(repo):
    first = doc()
    await repo.insert_doc(first)
    with pytest.raises(DuplicateDocument):
        await repo.insert_doc(doc())
    await repo.insert_doc(doc(tenant="t2"))                       # another tenant may have the same file
    await repo.insert_doc(doc(sha="b" * 64))
    assert (await repo.find_doc("t1", "a" * 64))["_id"] == first["_id"]
    assert await repo.find_doc("t3", "a" * 64) is None
    assert len(await repo.list_docs("t1")) == 2


async def test_search_reads_only_ready_documents_of_the_tenant(repo):
    ready, indexing, foreign = doc(), doc(sha="b" * 64, status="indexing"), doc(tenant="t2")
    for d in (ready, indexing, foreign):
        await repo.insert_doc(d)
        await repo.insert_chunks([chunk(d, 0), chunk(d, 1)])
    rows = await repo.load_embeddings("t1")
    assert sorted(cid for cid, _ in rows) == [f"{ready['_id']}:0", f"{ready['_id']}:1"]
    assert all(isinstance(blob, bytes) and len(blob) == 16 for _, blob in rows)
    await repo.update_doc(indexing["_id"], {"status": "ready", "dim": 4})
    assert len(await repo.load_embeddings("t1")) == 4
    chunks = await repo.get_chunks("t1", [f"{ready['_id']}:1", f"{foreign['_id']}:0"])
    assert [c["text"] for c in chunks] == ["chunk 1"]             # the other tenant's chunk is not returned
    assert await repo.doc_usage("t1") == (2, 4)


async def test_deleting_a_document_removes_its_chunks(repo):
    target, keep = doc(), doc(sha="b" * 64)
    for d in (target, keep):
        await repo.insert_doc(d)
        await repo.insert_chunks([chunk(d, i) for i in range(3)])
    assert not await repo.delete_doc("t2", target["_id"])
    assert await repo.delete_doc("t1", target["_id"])
    assert await repo.doc_usage("t1") == (1, 3)
    assert await repo.find_doc("t1", "a" * 64) is None
    await repo.insert_doc(doc())                                  # and it can be indexed again


async def test_usage_counters_are_atomic_per_scope_and_day(repo):
    expires = now() + timedelta(days=3)
    assert await repo.incr_usage("t1", "2026-11-24", "analyses", 1, expires) == 1
    assert await repo.incr_usage("t1", "2026-11-24", "analyses", 2, expires) == 3
    assert await repo.incr_usage("t1", "2026-11-24", "analyses", -1, expires) == 2
    assert await repo.incr_usage("t1", "2026-11-24", "resolutions", 1, expires) == 1
    assert await repo.incr_usage("t1", "2026-11-25", "analyses", 1, expires) == 1
    assert await repo.incr_usage("t2", "2026-11-24", "analyses", 1, expires) == 1
    assert await repo.get_usage("t1", "2026-11-24") == {"analyses": 2, "resolutions": 1}
    assert await repo.get_usage("nobody", "2026-11-24") == {}


async def test_erasing_a_tenant_leaves_the_others_untouched(repo):
    for tenant in ("t1", "t2"):
        await repo.create_analysis(analysis(tenant))
        d = doc(tenant)
        await repo.insert_doc(d)
        await repo.insert_chunks([chunk(d, 0), chunk(d, 1)])
        await repo.incr_usage(tenant, "2026-11-24", "analyses", 1, now() + timedelta(days=1))
    assert await repo.delete_tenant_data("t1") == {"analyses": 1, "docs": 1, "chunks": 2}
    assert await repo.list_analyses("t1", 10) == [] and await repo.doc_usage("t1") == (0, 0)
    assert await repo.get_usage("t1", "2026-11-24") == {"analyses": 1}      # allowances survive erasure
    assert len(await repo.list_analyses("t2", 10)) == 1 and await repo.doc_usage("t2") == (1, 2)
    assert await repo.get_usage("t2", "2026-11-24") == {"analyses": 1}


async def test_expired_rows_disappear_from_the_memory_store():
    clock = [now()]
    store = MemoryRepository(clock=lambda: clock[0])
    row = analysis(expires_at=clock[0] + timedelta(hours=1))
    await store.create_analysis(row)
    assert await store.get_analysis("t1", row["_id"]) is not None
    clock[0] += timedelta(hours=2)
    assert await store.get_analysis("t1", row["_id"]) is None
    assert await store.list_analyses("t1", 10) == []


async def test_memory_store_copies_in_and_out():
    store = MemoryRepository()
    row = analysis()
    await store.create_analysis(row)
    row["file"]["name"] = "mutated-after-insert"
    fetched = await store.get_analysis("t1", row["_id"])
    fetched["file"]["name"] = "mutated-after-read"
    assert (await store.get_analysis("t1", row["_id"]))["file"]["name"] == "a.log"


async def test_an_unreachable_database_raises_the_one_storage_error():
    store = MemoryRepository()
    store.available = False
    for call in (store.ping(), store.list_docs("t"), store.get_analysis("t", "x"), store.incr_usage("t", "d", "n", 1, now())):
        with pytest.raises(StorageUnavailable):
            await call


async def test_mongo_store_fails_fast_and_never_reveals_the_uri(caplog):
    from app.storage.mongo import MongoRepository

    caplog.set_level("DEBUG")
    store = MongoRepository("mongodb://svc_user:SuperSecretPw123@127.0.0.1:9/?directConnection=true", "x", timeout_ms=300)
    try:
        for call in (store.ping(), store.list_docs("t"), store.get_or_create_setting("k", lambda: "v")):
            with pytest.raises(StorageUnavailable) as error:
                await call
            assert "SuperSecretPw123" not in str(error.value) and "svc_user" not in str(error.value)
    finally:
        await store.close()
    assert "SuperSecretPw123" not in caplog.text
    assert "mongodb://***@127.0.0.1:9" in caplog.text
