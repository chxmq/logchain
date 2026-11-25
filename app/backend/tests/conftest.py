import os
import time

# The suite never talks to a real service.  These defaults point every
# import-time setting at a dead address so that a database or model server
# that happens to be running on the developer's machine cannot be touched.
os.environ.setdefault("OLLAMA_HOST", "http://127.0.0.1:9")
os.environ.setdefault("MONGO_URI", "mongodb://127.0.0.1:9/")
for _name in ("OLLAMA_HEADERS", "MODAL_KEY", "MODAL_SECRET", "API_KEY", "API_KEYS"):
    os.environ.pop(_name, None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.application import create_app  # noqa: E402
from app.models import DAG, Context, DAGNode, LogChain, LogEntry, SummaryResponse  # noqa: E402
from app.settings import Settings  # noqa: E402
from app.storage.memory import MemoryRepository  # noqa: E402
from tests.fakes import FakeOllama  # noqa: E402

API_KEY = "k" * 40
OTHER_KEY = "o" * 40


# --- fixtures for the parsing/correlation core --------------------------------

@pytest.fixture
def make_entry():
    def _make(ts="2023-01-01 00:00:00", msg="msg", level="INFO", **kwargs) -> LogEntry:
        return LogEntry(timestamp=ts, message=msg, level=level, **kwargs)
    return _make


@pytest.fixture
def make_chain():
    def _make(*entries) -> LogChain:
        return LogChain(log_chain=list(entries), total_lines=len(entries), parsed_lines=len(entries))
    return _make


@pytest.fixture
def make_dag(make_entry):
    def _make() -> DAG:
        n1 = DAGNode(id="1", parent_ids=[], children=["2"], log_entry=make_entry(msg="DB pool exhausted", level="ERROR"))
        n2 = DAGNode(id="2", parent_ids=["1"], children=[], log_entry=make_entry(ts="2023-01-01 00:00:01", msg="Query timeout", level="ERROR"))
        return DAG(nodes=[n1, n2], root_id="1", root_cause="DB pool exhausted", leaf_ids=["2"])
    return _make


@pytest.fixture
def make_context():
    def _make() -> Context:
        return Context(
            dag_id="dag-1",
            root_cause="DB pool exhausted",
            causal_chain=["DB pool exhausted", "Query timeout"],
        )
    return _make


@pytest.fixture
def make_summary():
    def _make() -> SummaryResponse:
        return SummaryResponse(
            summary=["Restart connection pool"],
            root_cause_expln="The DB connection pool was exhausted.",
            severity="High",
        )
    return _make


# --- fixtures for the service -----------------------------------------------------

def make_settings(**overrides) -> Settings:
    base = dict(
        storage_backend="memory",
        allowed_hosts=("testserver",),
        allowed_origins=("https://ui.example",),
        rate_read_per_min=0, rate_write_per_min=0, rate_session_per_min=0, rate_auth_fail_per_min=0,
        parse_timeout_s=5.0, llm_timeout_s=5.0, embed_timeout_s=5.0,
    )
    base.update(overrides)
    return Settings(**base)


class Service:
    """A running app plus the handles a test needs to poke at it."""

    def __init__(self, client: TestClient, repo: MemoryRepository, llm: FakeOllama, settings: Settings) -> None:
        self.client = client
        self.repo = repo
        self.llm = llm
        self.settings = settings
        self.runtime = client.app.state.runtime

    def session(self) -> dict[str, str]:
        response = self.client.post("/api/session")
        assert response.status_code == 201, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    def upload(self, headers: dict[str, str], text: str | bytes, name: str = "app.log", **form):
        data = text if isinstance(text, bytes) else text.encode()
        return self.client.post("/api/analyses", headers=headers, files={"file": (name, data, "text/plain")}, data=form)

    def wait(self, headers: dict[str, str], analysis_id: str, timeout: float = 20.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            body = self.client.get(f"/api/analyses/{analysis_id}", headers=headers).json()
            if body["status"] in ("completed", "failed", "cancelled"):
                return body
            time.sleep(0.02)
        raise AssertionError(f"analysis {analysis_id} did not finish: {body}")

    def analyse(self, headers: dict[str, str], text: str | bytes, **kwargs) -> dict:
        response = self.upload(headers, text, **kwargs)
        assert response.status_code == 202, response.text
        return self.wait(headers, response.json()["analysis_id"])


@pytest.fixture
def make_service():
    opened: list[TestClient] = []

    def _make(**overrides) -> Service:
        settings = make_settings(**overrides)
        repo = MemoryRepository()
        llm = FakeOllama()
        client = TestClient(create_app(settings, repo=repo, llm_client=llm), raise_server_exceptions=False)
        client.__enter__()
        opened.append(client)
        return Service(client, repo, llm, settings)

    yield _make
    for client in opened:
        client.__exit__(None, None, None)


@pytest.fixture
def service(make_service) -> Service:
    return make_service()


INCIDENT = "\n".join([
    "2024-05-01T10:00:00Z [INFO] api: service started trace_id=t-1",
    "2024-05-01T10:00:01Z [INFO] api: accepting connections",
    "2024-05-01T10:00:05Z [ERROR] db: connection refused to primary trace_id=t-2",
    "2024-05-01T10:00:06Z [WARNING] api: retrying query trace_id=t-2",
    "2024-05-01T10:00:09Z [CRITICAL] api: all requests failing trace_id=t-2",
])
