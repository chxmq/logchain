"""Settings, the model gateway, spend accounting, the job runner, logging."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
import ollama
import pytest

from app.errors import QueueFull, QuotaExceeded
from app.jobs import JobManager
from app.llm import (
    LLMBudgetExceeded, LLMContext, LLMGateway, LLMRejected, LLMTimeout, LLMUnavailable, llm_context,
)
from app.logging_setup import JsonFormatter, redact_uri, request_id_var, safe_text, valid_request_id
from app.metrics import Metrics
from app.settings import Settings, SettingsError
from app.storage.memory import MemoryRepository
from app.usage import UsageTracker
from tests.conftest import API_KEY, OTHER_KEY, make_settings
from tests.fakes import FakeOllama, Response


# --- settings -----------------------------------------------------------------------

def test_defaults_for_a_public_demo_are_rationed():
    settings = Settings.from_env({})
    assert settings.auth_mode == "session"
    assert (settings.tenant_daily_analyses, settings.daily_llm_calls) == (20, 5000)
    assert settings.ip_daily_llm_calls == 1666
    assert Settings.from_env({"DAILY_LLM_CALLS": "3000"}).ip_daily_llm_calls == 1000    # follows the service budget
    assert settings.analysis_retention_hours == 72 and settings.doc_retention_hours == 168
    assert settings.enable_api_docs is False and settings.pipeline_profile == "hardened"
    assert settings.embedding_query_prefix == "search_query: "


def test_a_private_deployment_is_not_rationed_and_keeps_its_documents():
    settings = Settings.from_env({"API_KEY": API_KEY})
    assert settings.auth_mode == "key" and settings.api_keys == {"default": API_KEY}
    assert (settings.tenant_daily_analyses, settings.daily_llm_calls, settings.doc_retention_hours) == (0, 0, 0)
    assert settings.ip_daily_llm_calls == 0


def test_named_keys_and_overrides():
    settings = Settings.from_env({
        "API_KEYS": f"alice:{API_KEY}, bob:{OTHER_KEY}", "ALLOWED_HOSTS": "api.example.com", "RENDER_EXTERNAL_HOSTNAME": "x.onrender.com",
        "ALLOWED_ORIGINS": "https://a.example, https://b.example", "MAX_LOG_LINES": "2000", "TRUSTED_PROXY_HOPS": "2",
        "EMBEDDING_MODEL": "mxbai-embed-large", "MODAL_KEY": "wk-1", "MODAL_SECRET": "ws-1",
        "OLLAMA_HEADERS": '{"X-Extra": "1"}', "OLLAMA_HOST": "https://llm.example/", "PIPELINE_PROFILE": "Benchmark",
    })
    assert settings.api_keys == {"alice": API_KEY, "bob": OTHER_KEY}
    assert settings.allowed_hosts == ("api.example.com", "x.onrender.com")
    assert settings.allowed_origins == ("https://a.example", "https://b.example")
    assert settings.ollama_headers == {"X-Extra": "1", "Modal-Key": "wk-1", "Modal-Secret": "ws-1"}
    assert settings.ollama_host == "https://llm.example" and settings.pipeline_profile == "benchmark"
    assert settings.embedding_query_prefix == ""           # prefixes are a nomic-embed-text convention
    assert (settings.max_log_lines, settings.trusted_proxy_hops) == (2000, 2)


@pytest.mark.parametrize("env, needle", [
    ({"API_KEY": "s3cret"}, "too short"),
    ({"API_KEYS": "nocolon"}, "name:secret"),
    ({"API_KEYS": f"bad name:{API_KEY}"}, "must match"),
    ({"API_KEYS": f"a:{API_KEY},b:{API_KEY}"}, "share the same secret"),
    ({"API_KEY": API_KEY, "API_KEYS": f"default:{OTHER_KEY}"}, "defined twice"),
    ({"MAX_LOG_LINES": "many"}, "MAX_LOG_LINES must be an integer"),
    ({"MAX_LOG_LINES": "0"}, "MAX_LOG_LINES"),
    ({"RAG_MIN_SIMILARITY": "3"}, "RAG_MIN_SIMILARITY"),
    ({"RAG_CHUNK_SIZE": "500", "RAG_CHUNK_OVERLAP": "500"}, "smaller than"),
    ({"ENABLE_API_DOCS": "maybe"}, "ENABLE_API_DOCS"),
    ({"PIPELINE_PROFILE": "fast"}, "PIPELINE_PROFILE"),
    ({"STORAGE_BACKEND": "sqlite"}, "STORAGE_BACKEND"),
    ({"SESSION_SECRET": "short"}, "SESSION_SECRET"),
    ({"METRICS_TOKEN": "short"}, "METRICS_TOKEN"),
    ({"OLLAMA_HEADERS": "not json"}, "OLLAMA_HEADERS"),
    ({"OLLAMA_HEADERS": '["a"]'}, "OLLAMA_HEADERS"),
    ({"CLIENT_IP_HEADER": "bad header"}, "CLIENT_IP_HEADER"),
    ({"LOG_LEVEL": "LOUD"}, "LOG_LEVEL"),
])
def test_bad_configuration_fails_at_startup_naming_the_variable(env, needle):
    with pytest.raises(SettingsError) as error:
        Settings.from_env(env)
    assert needle in str(error.value)
    assert API_KEY not in str(error.value)


# --- the model gateway -----------------------------------------------------------------

def gateway(client, **overrides) -> tuple[LLMGateway, UsageTracker, Metrics]:
    settings = make_settings(**overrides)
    metrics = Metrics()
    usage = UsageTracker(MemoryRepository(), daily_llm_calls=settings.daily_llm_calls, metrics=metrics)
    return LLMGateway(settings, usage, metrics, client=client), usage, metrics


class Scripted:
    def __init__(self, outcome):
        self.outcome = outcome
        self.active = self.peak = self.calls = 0

    async def generate(self, **kwargs):
        self.calls += 1
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0.01)
            if isinstance(self.outcome, BaseException):
                raise self.outcome
            if callable(self.outcome):
                return await self.outcome(**kwargs)
            return self.outcome
        finally:
            self.active -= 1


@pytest.mark.parametrize("failure, expected", [
    (ConnectionError("refused"), LLMUnavailable),
    (httpx.ConnectError("refused"), LLMUnavailable),
    (httpx.ReadTimeout("slow"), LLMTimeout),
    (asyncio.TimeoutError(), LLMTimeout),
    (ollama.ResponseError("model not found", 404), LLMRejected),
])
async def test_every_transport_failure_maps_to_a_typed_error(failure, expected):
    llm, _, metrics = gateway(Scripted(failure))
    with pytest.raises(expected) as error:
        await llm.generate(purpose="summary", prompt="p")
    assert "refused" not in str(error.value) or expected is LLMUnavailable
    assert llm.health()["status"] == "failing"
    assert sum(v for k, v in metrics._counters["logchain_llm_calls_total"].items() if ("outcome", "ok") not in k) == 1


async def test_a_call_is_cut_off_at_its_own_deadline():
    async def slow(**kwargs):
        await asyncio.sleep(5)

    llm, _, _ = gateway(Scripted(slow))
    with pytest.raises(LLMTimeout):
        await llm.generate(purpose="summary", prompt="p", timeout=0.05)


async def test_concurrency_is_capped_across_all_callers():
    client = Scripted(Response("ok"))
    llm, _, _ = gateway(client, llm_max_concurrency=3)
    await asyncio.gather(*[llm.generate(purpose="summary", prompt="p") for _ in range(20)])
    assert client.calls == 20 and client.peak == 3


async def test_health_reflects_real_calls_only():
    client = Scripted(Response("ok"))
    llm, _, _ = gateway(client)
    assert llm.health() == {"status": "unknown", "last_error": ""}
    assert client.calls == 0                                   # asking about health never calls the endpoint
    await llm.generate(purpose="summary", prompt="p")
    assert llm.health()["status"] == "ok"
    client.outcome = ConnectionError("x")
    with pytest.raises(LLMUnavailable):
        await llm.generate(purpose="summary", prompt="p")
    assert llm.health()["status"] == "failing"
    client.outcome = Response("ok")
    await llm.generate(purpose="summary", prompt="p")
    assert llm.health()["status"] == "ok"


async def test_budget_stops_calls_before_they_are_made():
    client = Scripted(Response("ok"))
    llm, _, metrics = gateway(client, daily_llm_calls=2)
    context = LLMContext(tenant_id="t")
    token = llm_context.set(context)
    try:
        await llm.generate(purpose="summary", prompt="p")
        await llm.generate(purpose="summary", prompt="p")
        with pytest.raises(LLMBudgetExceeded):
            await llm.generate(purpose="summary", prompt="p")
    finally:
        llm_context.reset(token)
    assert client.calls == 2 and context.budget_exhausted and context.calls == 2
    assert context.prompt_tokens == 100 and context.output_tokens == 40
    assert metrics.value("logchain_llm_tokens_total", kind="prompt") == 100


async def test_parser_calls_are_forwarded_with_an_output_cap_in_the_hardened_profile():
    seen = {}

    async def record(**kwargs):
        seen.clear()
        seen.update(kwargs)
        return Response('{"entries": []}')

    llm, _, _ = gateway(Scripted(record), parse_max_tokens=2048)
    response = await llm.parser_client().generate(model="m", prompt="p", system="s", options={"seed": 0}, format="json")
    assert response.response == '{"entries": []}'
    assert seen == {"model": "m", "prompt": "p", "system": "s", "options": {"seed": 0, "num_predict": 2048}, "format": "json"}

    # The parsing core passes an ollama.Options object; the cap is added to it.
    await llm.parser_client().generate(model="m", prompt="p", options=ollama.Options(temperature=0.0, seed=0, num_ctx=8192))
    assert seen["options"].model_dump(exclude_none=True) == {"temperature": 0.0, "seed": 0, "num_ctx": 8192, "num_predict": 2048}
    # ...unless it already set one.
    await llm.parser_client().generate(model="m", prompt="p", options=ollama.Options(num_predict=99))
    assert seen["options"].num_predict == 99


async def test_benchmark_profile_parser_calls_go_out_exactly_as_measured():
    seen = {}

    async def record(**kwargs):
        seen.update(kwargs)
        return Response('{"entries": []}')

    llm, _, _ = gateway(Scripted(record), pipeline_profile="benchmark")
    options = ollama.Options(temperature=0.0, seed=0, num_ctx=8192)
    await llm.parser_client().generate(model="m", prompt="p", options=options, format="json")
    assert seen["options"] is options


async def test_embeddings_batch_and_fall_back_for_old_servers():
    fake = FakeOllama()
    llm, _, _ = gateway(fake)
    vectors = await llm.embed([f"text {i}" for i in range(70)])
    assert len(vectors) == 70 and len({len(v) for v in vectors}) == 1
    assert fake.count("embed") == 3                                         # 32 + 32 + 6

    old = FakeOllama()
    old.batch_embed = False
    llm, _, _ = gateway(old)
    assert len(await llm.embed(["a", "b", "c"])) == 3
    assert old.count("embed") == 1 and old.count("embeddings") == 3         # tried once, then per-text for good
    await llm.embed(["d"])
    assert old.count("embed") == 1


async def test_embedding_shape_errors_are_reported():
    class Short(FakeOllama):
        async def embed(self, model, input, truncate=True):
            return {"embeddings": [[0.1, 0.2]]}

    llm, _, _ = gateway(Short())
    with pytest.raises(Exception, match="unexpected number of vectors"):
        await llm.embed(["a", "b"])


# --- spend accounting -----------------------------------------------------------------------

async def test_global_budget_survives_a_restart_and_resets_at_midnight():
    repo = MemoryRepository()
    # today, not a fixed date: the store drops expired rows by the real clock
    clock = [datetime.now(timezone.utc).replace(hour=23, minute=0, second=0, microsecond=0)]
    first = UsageTracker(repo, daily_llm_calls=5, metrics=Metrics(), clock=lambda: clock[0])
    assert [await first.charge_llm() for _ in range(3)] == [True] * 3
    await first.flush()

    second = UsageTracker(repo, daily_llm_calls=5, metrics=Metrics(), clock=lambda: clock[0])      # "after a restart"
    assert [await second.charge_llm() for _ in range(3)] == [True, True, False]
    assert second.llm_calls_today == 5

    clock[0] += timedelta(hours=2)                                                                  # next UTC day
    assert await second.charge_llm() is True and second.llm_calls_today == 1


async def test_each_network_gets_its_own_share_of_the_day():
    repo = MemoryRepository()
    tracker = UsageTracker(repo, daily_llm_calls=10, network_daily_llm_calls=2, metrics=Metrics())
    assert [await tracker.charge_llm(network="a") for _ in range(3)] == [True, True, False]
    assert await tracker.charge_llm(network="b") is True
    assert tracker.llm_calls_today == 3                         # a refused call costs the service budget nothing
    await tracker.flush()
    restarted = UsageTracker(repo, daily_llm_calls=10, network_daily_llm_calls=2, metrics=Metrics())
    assert await restarted.charge_llm(network="a") is False     # the share lives in the database
    assert await restarted.charge_llm() is True                 # calls with no network are not capped by it


async def test_budget_keeps_counting_when_the_database_is_down():
    repo = MemoryRepository()
    tracker = UsageTracker(repo, daily_llm_calls=3, metrics=Metrics())
    repo.available = False
    assert [await tracker.charge_llm() for _ in range(4)] == [True, True, True, False]
    repo.available = True
    await tracker.flush()
    assert (await repo.get_usage("global", tracker._day))["llm_calls"] == 3
    assert await UsageTracker(repo, daily_llm_calls=0, metrics=Metrics()).charge_llm() is True      # 0 = unlimited


async def test_tenant_allowance_is_exact_and_refundable():
    tracker = UsageTracker(MemoryRepository(), daily_llm_calls=0, metrics=Metrics())
    await tracker.take("t1", "analyses", 2, what="analyses")
    await tracker.take("t1", "analyses", 2, what="analyses")
    with pytest.raises(QuotaExceeded) as error:
        await tracker.take("t1", "analyses", 2, what="analyses")
    assert error.value.code == "daily_quota_exceeded" and error.value.retry_after > 0
    with pytest.raises(QuotaExceeded):                             # a refused attempt must not consume anything
        await tracker.take("t1", "analyses", 2, what="analyses")
    await tracker.take("t2", "analyses", 2, what="analyses")       # other tenants are unaffected
    await tracker.refund("t1", "analyses", 2)
    await tracker.take("t1", "analyses", 2, what="analyses")
    await tracker.take("t1", "analyses", 0, what="analyses")       # 0 = unlimited, counts nothing


# --- the job runner ---------------------------------------------------------------------------

async def test_jobs_run_with_bounded_concurrency_and_queue():
    jobs = JobManager(max_concurrent=2, max_queued=2, metrics=Metrics())
    release = asyncio.Event()
    running = peak = 0
    finished = []

    def work(name):
        async def body():
            nonlocal running, peak
            async with jobs.slot(name):
                running += 1
                peak = max(peak, running)
                await release.wait()
                running -= 1
                finished.append(name)
        return body

    for name in "abcd":
        jobs.submit(name, work(name))
    with pytest.raises(QueueFull):
        jobs.submit("e", work("e"))
    await asyncio.sleep(0.02)
    assert (jobs.running, jobs.queued, peak) == (2, 2, 2)
    release.set()
    await asyncio.sleep(0.05)
    assert sorted(finished) == list("abcd") and (jobs.running, jobs.queued) == (0, 0)
    jobs.submit("f", work("f"))                                    # capacity is back
    await jobs.shutdown()


async def test_cancel_and_shutdown():
    jobs = JobManager(max_concurrent=1, max_queued=5, metrics=Metrics())
    seen = []

    def work(name):
        async def body():
            try:
                async with jobs.slot(name):
                    await asyncio.sleep(10)
            except asyncio.CancelledError:
                seen.append(name)
                raise
        return body

    jobs.submit("a", work("a"))
    jobs.submit("b", work("b"))
    await asyncio.sleep(0.02)
    assert jobs.cancel("a") is True and jobs.cancel("missing") is False
    await asyncio.sleep(0.02)
    assert seen == ["a"] and jobs.running == 1                     # b took the freed slot
    await jobs.shutdown()
    assert seen == ["a", "b"] and not jobs.has_capacity()
    with pytest.raises(QueueFull):
        jobs.submit("c", work("c"))


async def test_a_crashing_job_is_logged_not_lost(caplog):
    jobs = JobManager(max_concurrent=1, max_queued=1, metrics=Metrics())

    async def boom():
        raise RuntimeError("bookkeeping failed")

    jobs.submit("x", boom)
    await asyncio.sleep(0.02)
    assert "analysis job x crashed" in caplog.text and jobs.running == 0


# --- logging -----------------------------------------------------------------------------------

def test_connection_strings_are_redacted():
    assert redact_uri("mongodb+srv://user:p%40ss@cluster0.example.net/db?x=1") == "mongodb+srv://***@cluster0.example.net/db?x=1"
    assert redact_uri("mongodb://localhost:27017/") == "mongodb://localhost:27017/"


def test_user_text_cannot_forge_log_lines():
    assert safe_text("a\nERROR forged line\r\x1b[31m") == "a\\nERROR forged line\\r\\x1b[31m"
    assert len(safe_text("x" * 1000)) < 140


def test_request_ids():
    assert valid_request_id("abc-123_DEF.4") == "abc-123_DEF.4"
    for bad in (None, "", "a b", "x" * 65, "a\nb", "<x>"):
        assert valid_request_id(bad) is None


def test_json_log_records_carry_the_request_id():
    record = logging.LogRecord("app.x", logging.WARNING, __file__, 1, "hello %s", ("world",), None)
    token = request_id_var.set("req-9")
    try:
        record.request_id = request_id_var.get()
        payload = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert payload["message"] == "hello world" and payload["request_id"] == "req-9" and payload["level"] == "WARNING"


def test_metrics_render_as_prometheus_text():
    metrics = Metrics()
    metrics.inc("logchain_analyses_total", status="completed")
    metrics.inc("logchain_analyses_total", 2, status='we"ird\n')
    metrics.set_gauge("logchain_jobs_running", 3)
    text = metrics.render()
    assert 'logchain_analyses_total{status="completed"} 1' in text
    assert 'status="we\\"ird\\n"' in text and "logchain_jobs_running 3" in text
    assert "# TYPE logchain_analyses_total counter" in text and "# TYPE logchain_jobs_running gauge" in text
