"""The request gate: hosts, identity, CORS, body size, rate limits, headers."""

import socket
import threading
import time

import pytest
import uvicorn

from app.application import create_app
from app.security.identity import KeyRing, SessionSigner, bearer_token
from app.security.middleware import client_address, host_allowed
from app.security.ratelimit import RateLimiter, rate_key_for_ip
from app.storage.memory import MemoryRepository
from starlette.datastructures import Headers
from tests.conftest import API_KEY, INCIDENT, OTHER_KEY, make_settings
from tests.fakes import FakeOllama

ORIGIN = {"Origin": "https://ui.example"}


# --- key mode ----------------------------------------------------------------------

@pytest.fixture
def keyed(make_service):
    return make_service(api_keys={"default": API_KEY})


def test_api_requires_the_key(keyed):
    assert keyed.client.get("/api/analyses").status_code == 401
    assert keyed.client.get("/api/analyses", headers={"X-API-Key": "wrong" * 8}).status_code == 401
    assert keyed.client.get("/api/analyses", headers={"X-API-Key": API_KEY}).status_code == 200


@pytest.mark.parametrize("host", ["x/api/health?", "x/healthz?", "x/api/config#", "testserver/api/health?", "a b", "x@y", ""])
def test_a_crafted_host_header_cannot_reach_an_endpoint_without_the_key(keyed, host):
    """CVE-2026-48710: Starlette rebuilt request.url from Host, so
    `Host: x/api/health?` made request.url.path an exempt path.  The gate
    decides on the routed path and refuses malformed hosts outright."""
    response = keyed.client.get("/api/analyses", headers={"Host": host})
    assert response.status_code in (400, 401)
    response = keyed.client.post("/api/analyses", headers={"Host": host}, files={"file": ("a.log", b"x", "text/plain")})
    assert response.status_code in (400, 401)
    assert keyed.llm.calls == []


def test_the_host_bypass_fails_against_a_real_server():
    """Same attack over a real socket, where no test client normalises anything."""
    app = create_app(make_settings(api_keys={"default": API_KEY}, allowed_hosts=("127.0.0.1",)),
                     repo=MemoryRepository(), llm_client=FakeOllama())
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical", lifespan="on"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)

        def status(host: str, path: str = "/api/analyses") -> int:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
                conn.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
                return int(conn.makefile("rb").readline().split()[1])

        assert status(f"127.0.0.1:{port}") == 401
        assert status("x/api/health?") == 400
        assert status("x/healthz?") == 400
        assert status("evil.example") == 400                       # DNS-rebinding style host
        assert status("evil.example", "/healthz") == 200           # probes are host-agnostic
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_unknown_hosts_are_refused_but_health_probes_are_not(keyed):
    assert keyed.client.get("/api/config", headers={"Host": "evil.example"}).status_code == 400
    assert keyed.client.get("/healthz", headers={"Host": "10.0.0.7:8010"}).status_code == 200
    assert keyed.client.get("/readyz", headers={"Host": "10.0.0.7:8010"}).status_code == 200


def test_host_matching():
    allowed = ("localhost", "api.example.com", "*.onrender.com", "[::1]")
    assert host_allowed("localhost:8010", allowed)
    assert host_allowed("API.Example.com", allowed)
    assert host_allowed("demo.onrender.com", allowed)
    assert host_allowed("[::1]:8010", allowed)
    assert not host_allowed("onrender.com.evil.example", allowed)
    assert not host_allowed("api.example.com.evil", allowed)
    assert not host_allowed("localhost/x", allowed)
    assert not host_allowed(None, allowed)
    assert host_allowed("anything.example", ("*",))
    assert not host_allowed("any thing", ("*",))


def test_cors_preflight_is_answered_without_credentials(keyed):
    response = keyed.client.options("/api/analyses", headers={
        **ORIGIN, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-api-key"})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://ui.example"
    assert "x-api-key" in response.headers["access-control-allow-headers"].lower()


def test_rejections_carry_cors_headers_so_the_browser_shows_the_real_error(make_service):
    service = make_service(api_keys={"default": API_KEY}, rate_read_per_min=2)
    unauthorised = service.client.get("/api/analyses", headers=ORIGIN)
    assert unauthorised.status_code == 401
    assert unauthorised.headers["access-control-allow-origin"] == "https://ui.example"
    headers = {**ORIGIN, "X-API-Key": API_KEY}
    codes = [service.client.get("/api/analyses", headers=headers) for _ in range(4)]
    limited = codes[-1]
    assert limited.status_code == 429
    assert limited.headers["access-control-allow-origin"] == "https://ui.example"
    assert int(limited.headers["retry-after"]) >= 1


def test_unlisted_origin_gets_no_cors_grant(keyed):
    response = keyed.client.get("/api/config", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


def test_wrong_key_guesses_are_throttled(make_service):
    service = make_service(api_keys={"default": API_KEY}, rate_auth_fail_per_min=5)
    codes = [service.client.get("/api/analyses", headers={"X-API-Key": f"guess-{i}" * 6}).status_code for i in range(12)]
    assert codes[:5] == [401] * 5
    assert set(codes[5:]) == {429}
    # ...without locking out the holder of the real key.
    assert service.client.get("/api/analyses", headers={"X-API-Key": API_KEY}).status_code == 200


def test_keyring_is_exact_and_named():
    ring = KeyRing({"alice": API_KEY, "bob": OTHER_KEY})
    assert ring.match(API_KEY) == "alice"
    assert ring.match(OTHER_KEY) == "bob"
    assert ring.match(API_KEY[:-1]) is None
    assert ring.match(API_KEY + "x") is None
    assert ring.match("") is None and ring.match(None) is None
    assert ring.match("x" * 10_000) is None
    assert KeyRing.principal("alice").tenant_id == "k_alice"


# --- session mode ---------------------------------------------------------------------

def test_session_tokens():
    signer = SessionSigner("s" * 64, ttl_seconds=60)
    token, sid, expires = signer.issue(now=1000.0)
    assert signer.verify(token, now=1001.0) == sid
    assert expires == 1060
    assert signer.verify(token, now=1061.0) is None                             # expired
    assert signer.verify(token[:-2] + "xx", now=1001.0) is None                 # tampered signature
    prefix, _, exp, sig = token.split(".")
    assert signer.verify(f"{prefix}.someone-else.{exp}.{sig}", now=1001.0) is None      # swapped id
    assert signer.verify(f"{prefix}.{sid}.9999999999.{sig}", now=1001.0) is None        # extended expiry
    assert SessionSigner("t" * 64, 60).verify(token, now=1001.0) is None        # other server's secret
    for junk in (None, "", "a.b.c", "lc1...", "x" * 5000):
        assert signer.verify(junk, now=1001.0) is None
    with pytest.raises(ValueError):
        SessionSigner("short", 60)


def test_bearer_parsing():
    assert bearer_token("Bearer abc") == "abc"
    assert bearer_token("bearer  abc ") == "abc"
    assert bearer_token("Basic abc") is None
    assert bearer_token("Bearer") is None and bearer_token(None) is None


def test_session_minting_is_rationed(make_service):
    service = make_service(rate_session_per_min=3)
    codes = [service.client.post("/api/session").status_code for _ in range(5)]
    assert codes == [201, 201, 201, 429, 429]


def test_session_secret_is_created_once_and_shared(make_service):
    service = make_service()
    token = service.client.post("/api/session").json()["token"]
    # A second app on the same store (another worker, or after a restart)
    # must accept the token.
    from fastapi.testclient import TestClient
    twin = create_app(service.settings, repo=service.repo, llm_client=FakeOllama())
    with TestClient(twin) as client:
        assert client.get("/api/analyses", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_session_endpoint_needs_the_database(service):
    service.runtime._signer = None
    service.repo.available = False
    response = service.client.get("/api/analyses", headers={"Authorization": "Bearer lc1.a.1.b"})
    assert response.status_code == 503
    assert response.json()["code"] == "storage_unavailable"


def test_writes_need_a_header_a_cross_site_form_cannot_send(service):
    """No cookies anywhere: a page on another site can make the browser POST
    a multipart form to this API, but cannot attach the bearer token."""
    blind = service.client.post("/api/docs", files=[("files", ("r.md", b"poison", "text/markdown"))])
    assert blind.status_code == 401
    assert "set-cookie" not in service.client.post("/api/session").headers


# --- rate limits ------------------------------------------------------------------------

def test_reads_and_writes_have_separate_allowances(make_service):
    service = make_service(rate_read_per_min=600, rate_write_per_min=2)
    headers = service.session()
    for _ in range(50):                                   # polling never eats into the write allowance
        assert service.client.get("/api/analyses", headers=headers).status_code == 200
    assert service.upload(headers, INCIDENT).status_code == 202
    assert service.client.delete("/api/data", headers=headers).status_code == 200
    assert service.upload(headers, INCIDENT).status_code == 429


def test_one_tenant_exhausting_its_limit_does_not_affect_another(make_service):
    service = make_service(rate_read_per_min=3)
    noisy, quiet = service.session(), service.session()
    assert [service.client.get("/api/analyses", headers=noisy).status_code for _ in range(5)][-1] == 429
    assert service.client.get("/api/analyses", headers=quiet).status_code == 200


def test_health_is_never_rate_limited(make_service):
    service = make_service(rate_read_per_min=1)
    assert {service.client.get("/api/health").status_code for _ in range(20)} == {200}
    assert {service.client.get("/healthz").status_code for _ in range(20)} == {200}


def test_token_bucket_refills_and_bounds_its_memory():
    now = [0.0]
    limiter = RateLimiter(60, max_keys=3, clock=lambda: now[0])
    assert all(limiter.check("a")[0] for _ in range(60))
    allowed, retry_after = limiter.check("a")
    assert not allowed and 0 < retry_after <= 1.01
    now[0] += 1.0
    assert limiter.check("a")[0]                          # one token per second came back
    for key in "bcde":
        limiter.check(key)
    assert len(limiter) == 3                              # oldest identities evicted
    assert RateLimiter(0).check("anyone") == (True, 0.0)


def test_ipv6_addresses_are_limited_by_prefix():
    assert rate_key_for_ip("2001:db8:1:2:aaaa::1") == rate_key_for_ip("2001:db8:1:2:bbbb::2")
    assert rate_key_for_ip("2001:db8:1:2::1") != rate_key_for_ip("2001:db8:1:3::1")
    assert rate_key_for_ip("::ffff:203.0.113.9") == "203.0.113.9"
    assert rate_key_for_ip("203.0.113.9") == "203.0.113.9"
    assert rate_key_for_ip("not-an-ip") == "not-an-ip"


def _scope(client="10.0.0.1"):
    return {"type": "http", "client": (client, 1234), "headers": []}


def test_forwarding_headers_are_trusted_only_when_configured():
    headers = Headers({"x-forwarded-for": "198.51.100.7, 203.0.113.9, 10.0.0.2", "cf-connecting-ip": "198.51.100.7"})
    assert client_address(_scope(), headers, ip_header="", proxy_hops=0) == "10.0.0.1"       # default: ignore them
    assert client_address(_scope(), headers, ip_header="", proxy_hops=1) == "10.0.0.2"
    assert client_address(_scope(), headers, ip_header="", proxy_hops=2) == "203.0.113.9"
    assert client_address(_scope(), headers, ip_header="CF-Connecting-IP", proxy_hops=0) == "198.51.100.7"
    spoofed = Headers({"x-forwarded-for": "not-an-ip"})
    assert client_address(_scope(), spoofed, ip_header="", proxy_hops=1) == "10.0.0.1"
    assert client_address(_scope(), Headers({}), ip_header="", proxy_hops=3) == "10.0.0.1"


# --- request bodies ------------------------------------------------------------------------

def test_declared_oversize_is_refused_before_reading(make_service):
    service = make_service(max_upload_bytes=4096)
    response = service.client.post("/api/analyses", headers={**service.session(), "Content-Length": "999999999",
                                                             "Content-Type": "multipart/form-data; boundary=x"}, content=b"")
    assert response.status_code == 413


def test_streamed_oversize_is_cut_off_without_content_length(make_service):
    service = make_service(max_upload_bytes=4096)

    def body():
        yield b"--x\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.log\"\r\n\r\n"
        for _ in range(400):
            yield b"A" * 1024

    response = service.client.post("/api/analyses", content=body(), headers={
        **service.session(), "Content-Type": "multipart/form-data; boundary=x"})
    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"


def test_json_bodies_are_small(make_service):
    service = make_service()
    headers = service.session()
    analysis_id = service.analyse(headers, INCIDENT)["analysis_id"]
    response = service.client.post(f"/api/analyses/{analysis_id}/resolution", headers=headers,
                                   json={"context": {"causal_chain": ["A" * 1_000_000]}})
    assert response.status_code == 413


def test_bad_content_length(service):
    response = service.client.post("/api/docs", headers={**service.session(), "Content-Length": "-5"}, content=b"")
    assert response.status_code in (400, 413)


# --- response hygiene ------------------------------------------------------------------------

def test_security_headers_on_every_response(service):
    for response in (service.client.get("/api/config"), service.client.get("/api/analyses"), service.client.get("/nope")):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert response.headers["referrer-policy"] == "no-referrer"
    assert service.client.get("/api/config").headers["cache-control"] == "no-store"
    https = service.client.get("/api/config", headers={"X-Forwarded-Proto": "https"})
    assert "max-age" in https.headers["strict-transport-security"]
    assert "strict-transport-security" not in service.client.get("/api/config").headers


def test_request_id_is_echoed_only_when_harmless(service):
    assert service.client.get("/api/config", headers={"X-Request-ID": "req-123_a.b"}).headers["x-request-id"] == "req-123_a.b"
    for hostile in ("A" * 3000, "a b", "x\ty", "<script>"):
        echoed = service.client.get("/api/config", headers={"X-Request-ID": hostile}).headers["x-request-id"]
        assert echoed != hostile and len(echoed) == 32


def test_api_docs_are_off_unless_enabled(make_service):
    closed = make_service()
    assert {closed.client.get(p).status_code for p in ("/docs", "/redoc", "/openapi.json")} == {404}
    opened = make_service(enable_api_docs=True)
    assert opened.client.get("/openapi.json").status_code == 200
    assert "/api/analyses" in opened.client.get("/openapi.json").json()["paths"]


def test_metrics_need_their_own_token(make_service):
    assert make_service().client.get("/metrics").status_code == 404
    service = make_service(metrics_token="m" * 32)
    assert service.client.get("/metrics").status_code == 401
    assert service.client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    service.analyse(service.session(), INCIDENT)
    text = service.client.get("/metrics", headers={"Authorization": "Bearer " + "m" * 32}).text
    assert 'logchain_analyses_total{status="completed"} 1' in text
    assert "logchain_llm_calls_total" in text and "logchain_http_requests_total" in text


def test_errors_have_one_shape_and_leak_nothing(service):
    headers = service.session()
    for response in (service.client.get("/nope"), service.client.get("/api/analyses"),
                     service.client.get("/api/analyses/bad-id", headers=headers),
                     service.client.post("/api/analyses", headers=headers)):
        body = response.json()
        assert set(body) == {"detail", "code"}, body

    async def boom(*args, **kwargs):
        raise RuntimeError("secret internal detail mongodb://user:pw@host")

    service.repo.list_analyses = boom
    response = service.client.get("/api/analyses", headers=headers)
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error", "code": "internal"}
