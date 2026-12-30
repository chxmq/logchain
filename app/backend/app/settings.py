"""Typed, validated service configuration.

Every knob of the web service lives here and is read once, at startup, from
the environment.  A bad value fails the process immediately with a message
naming the variable, instead of surfacing later as a confusing 500.

(``app.config`` still exists: it holds the handful of constants the parsing
pipeline and the research scripts import directly.)
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, replace
from typing import Mapping

MIB = 1024 * 1024
KIB = 1024

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}
_KEY_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
MIN_API_KEY_LENGTH = 24


class SettingsError(ValueError):
    """An environment variable holds a value the service cannot run with."""


def _int(env: Mapping[str, str], name: str, default: int, *, minimum: int = 0, maximum: int | None = None) -> int:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as e:
        raise SettingsError(f"{name} must be an integer, got {raw!r}") from e
    if value < minimum or (maximum is not None and value > maximum):
        bound = f">= {minimum}" if maximum is None else f"between {minimum} and {maximum}"
        raise SettingsError(f"{name} must be {bound}, got {value}")
    return value


def _float(env: Mapping[str, str], name: str, default: float, *, minimum: float = 0.0, maximum: float | None = None) -> float:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError as e:
        raise SettingsError(f"{name} must be a number, got {raw!r}") from e
    if value < minimum or (maximum is not None and value > maximum):
        bound = f">= {minimum}" if maximum is None else f"between {minimum} and {maximum}"
        raise SettingsError(f"{name} must be {bound}, got {value}")
    return value


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise SettingsError(f"{name} must be one of 1/0/true/false, got {raw!r}")


def _csv(env: Mapping[str, str], name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = env.get(name)
    if raw is None:
        return default
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _api_keys(env: Mapping[str, str]) -> dict[str, str]:
    """``API_KEYS="alice:<secret>,ci:<secret>"`` and/or ``API_KEY=<secret>``.

    Each name becomes its own workspace: data is shared between everyone who
    holds that key and invisible to holders of the others.
    """
    keys: dict[str, str] = {}
    single = env.get("API_KEY", "").strip()
    if single:
        keys["default"] = single
    for item in _csv(env, "API_KEYS", ()):
        name, sep, secret = item.partition(":")
        name, secret = name.strip(), secret.strip()
        if not sep or not secret:
            raise SettingsError("API_KEYS entries must look like name:secret")
        if not _KEY_NAME_RE.match(name):
            raise SettingsError(f"API_KEYS name {name!r} must match [A-Za-z0-9_-]{{1,32}}")
        if name in keys:
            raise SettingsError(f"API key name {name!r} is defined twice")
        keys[name] = secret
    for name, secret in keys.items():
        if len(secret) < MIN_API_KEY_LENGTH:
            raise SettingsError(
                f"API key {name!r} is too short ({len(secret)} chars; minimum {MIN_API_KEY_LENGTH}). "
                "Generate one with: openssl rand -hex 32"
            )
    if len(set(keys.values())) != len(keys):
        raise SettingsError("two API key names share the same secret")
    return keys


def ollama_headers(env: Mapping[str, str]) -> dict[str, str]:
    """Extra HTTP headers for an authenticated model endpoint: ``OLLAMA_HEADERS``
    (a JSON object), plus ``MODAL_KEY`` + ``MODAL_SECRET`` as shorthand for
    Modal's proxy-auth headers.  Also used by ``app.config`` for the research
    scripts, so both read credentials the same way."""
    headers: dict[str, str] = {}
    raw = env.get("OLLAMA_HEADERS", "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except ValueError as e:
            raise SettingsError("OLLAMA_HEADERS must be a JSON object of header names to values") from e
        if not isinstance(parsed, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()):
            raise SettingsError("OLLAMA_HEADERS must be a JSON object of header names to values")
        headers.update(parsed)
    modal_key = env.get("MODAL_KEY", "").strip()
    modal_secret = env.get("MODAL_SECRET", "").strip()
    if modal_key and modal_secret:
        headers.setdefault("Modal-Key", modal_key)
        headers.setdefault("Modal-Secret", modal_secret)
    return headers


@dataclass(frozen=True)
class Settings:
    version: str = "0.2.0"

    # --- who may call --------------------------------------------------------
    # With at least one key the service is private ("key" mode): every request
    # must carry X-API-Key and each key name is a shared workspace.  With none
    # it is a public demo ("session" mode): the server hands each browser a
    # signed anonymous session and isolates and rations every session.
    api_keys: dict[str, str] = field(default_factory=dict)
    session_secret: str = ""          # empty: generated once and kept in the database
    session_ttl_hours: int = 24 * 30

    # --- network -------------------------------------------------------------
    allowed_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "[::1]", "backend")
    client_ip_header: str = ""        # e.g. CF-Connecting-IP when the edge sets it
    trusted_proxy_hops: int = 0       # or: how many proxies append to X-Forwarded-For
    enable_api_docs: bool = False

    # --- request size ---------------------------------------------------------
    max_upload_bytes: int = 5 * MIB
    max_decompressed_bytes: int = 20 * MIB
    max_scan_lines: int = 200_000
    max_log_lines: int = 500
    max_line_chars: int = 4096
    max_doc_files: int = 20
    max_doc_bytes: int = 2 * MIB
    max_docs_request_bytes: int = 10 * MIB
    max_json_bytes: int = 64 * KIB

    # --- request rate, per identity per minute (0 disables) -------------------
    rate_read_per_min: int = 240
    rate_write_per_min: int = 20
    rate_session_per_min: int = 6
    rate_auth_fail_per_min: int = 10

    # --- work in flight --------------------------------------------------------
    max_concurrent_analyses: int = 2
    max_queued_analyses: int = 8
    tenant_max_active_analyses: int = 2
    analysis_timeout_s: int = 900

    # --- budgets (0 = unlimited) ------------------------------------------------
    tenant_daily_analyses: int = 0
    tenant_daily_resolutions: int = 0
    # Public mode only: model calls per network address per day.  A new
    # session costs nothing, so without this one client can open sessions
    # until the service-wide budget is gone.
    ip_daily_llm_calls: int = 0
    daily_llm_calls: int = 0
    tenant_max_analyses: int = 50
    tenant_max_docs: int = 100
    tenant_max_chunks: int = 2000

    # --- retention (0 = keep until deleted) --------------------------------------
    analysis_retention_hours: int = 24 * 30
    doc_retention_hours: int = 0

    # --- model endpoint ------------------------------------------------------------
    ollama_host: str = "http://localhost:11435"
    ollama_headers: dict[str, str] = field(default_factory=dict)
    ollama_model: str = "llama3.2:3b"
    embedding_model: str = "nomic-embed-text"
    parse_timeout_s: float = 30.0
    llm_timeout_s: float = 90.0
    embed_timeout_s: float = 30.0
    llm_max_concurrency: int = 4
    # Output-token cap on each parsing call (hardened profile).  A healthy
    # 16-line batch answers in ~2,000 tokens; a small model that falls into
    # repetition otherwise generates until the deadline, on a metered GPU.
    parse_max_tokens: int = 3072
    summary_num_ctx: int = 8192
    summary_temperature: float = 0.2
    solution_temperature: float = 0.1
    embedding_query_prefix: str = "search_query: "
    embedding_document_prefix: str = "search_document: "

    # --- pipeline --------------------------------------------------------------------
    # "hardened": model output is checked against the source lines, levels and
    #   timestamps are repaired, secrets are redacted, long logs are windowed
    #   around the first failure.
    # "benchmark": the pipeline exactly as the benchmark experiments ran it,
    #   with only the service-level protections around it.
    pipeline_profile: str = "hardened"
    redact_secrets: bool = True
    rag_top_k: int = 5
    rag_min_similarity: float = 0.5
    rag_chunk_size: int = 1000
    rag_chunk_overlap: int = 200

    # --- storage -----------------------------------------------------------------------
    storage_backend: str = "mongo"    # or "memory" (nothing survives a restart)
    mongo_uri: str = "mongodb://localhost:27017/"
    mongo_db: str = "log_analysis"
    mongo_timeout_ms: int = 5000

    # --- observability -------------------------------------------------------------------
    log_json: bool = True
    log_level: str = "INFO"
    metrics_token: str = ""           # empty: /metrics is not served

    @property
    def auth_mode(self) -> str:
        return "key" if self.api_keys else "session"

    def with_overrides(self, **changes) -> "Settings":
        return replace(self, **changes)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        keys = _api_keys(env)
        public = not keys
        base = cls()

        hosts = list(_csv(env, "ALLOWED_HOSTS", base.allowed_hosts))
        render_host = env.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
        if render_host and render_host not in hosts:
            hosts.append(render_host)

        profile = env.get("PIPELINE_PROFILE", base.pipeline_profile).strip().lower()
        if profile not in {"hardened", "benchmark"}:
            raise SettingsError(f"PIPELINE_PROFILE must be 'hardened' or 'benchmark', got {profile!r}")
        backend = env.get("STORAGE_BACKEND", base.storage_backend).strip().lower()
        if backend not in {"mongo", "memory"}:
            raise SettingsError(f"STORAGE_BACKEND must be 'mongo' or 'memory', got {backend!r}")
        level = env.get("LOG_LEVEL", base.log_level).strip().upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise SettingsError(f"LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR, got {level!r}")
        metrics_token = env.get("METRICS_TOKEN", "").strip()
        if metrics_token and len(metrics_token) < MIN_API_KEY_LENGTH:
            raise SettingsError(f"METRICS_TOKEN must be at least {MIN_API_KEY_LENGTH} characters")
        session_secret = env.get("SESSION_SECRET", "").strip()
        if session_secret and len(session_secret) < 32:
            raise SettingsError("SESSION_SECRET must be at least 32 characters (openssl rand -hex 32)")
        header = env.get("CLIENT_IP_HEADER", "").strip()
        if header and not re.fullmatch(r"[A-Za-z0-9-]{1,64}", header):
            raise SettingsError(f"CLIENT_IP_HEADER is not a valid header name: {header!r}")

        embedding_model = env.get("EMBEDDING_MODEL", base.embedding_model).strip() or base.embedding_model
        # nomic-embed-text is trained with task prefixes; other models are not.
        nomic = embedding_model.split(":")[0].startswith("nomic-embed-text")
        chunk_size = _int(env, "RAG_CHUNK_SIZE", base.rag_chunk_size, minimum=100, maximum=8000)
        chunk_overlap = _int(env, "RAG_CHUNK_OVERLAP", base.rag_chunk_overlap, minimum=0)
        if chunk_overlap >= chunk_size:
            raise SettingsError("RAG_CHUNK_OVERLAP must be smaller than RAG_CHUNK_SIZE")
        daily_llm_calls = _int(env, "DAILY_LLM_CALLS", 5000 if public else 0)

        return cls(
            api_keys=keys,
            session_secret=session_secret,
            session_ttl_hours=_int(env, "SESSION_TTL_HOURS", base.session_ttl_hours, minimum=1),
            allowed_origins=_csv(env, "ALLOWED_ORIGINS", base.allowed_origins),
            allowed_hosts=tuple(hosts),
            client_ip_header=header,
            trusted_proxy_hops=_int(env, "TRUSTED_PROXY_HOPS", 0, maximum=8),
            enable_api_docs=_bool(env, "ENABLE_API_DOCS", False),
            max_upload_bytes=_int(env, "MAX_UPLOAD_BYTES", base.max_upload_bytes, minimum=KIB, maximum=100 * MIB),
            max_decompressed_bytes=_int(
                env, "MAX_DECOMPRESSED_BYTES", base.max_decompressed_bytes, minimum=KIB, maximum=400 * MIB),
            max_scan_lines=_int(env, "MAX_SCAN_LINES", base.max_scan_lines, minimum=100),
            max_log_lines=_int(env, "MAX_LOG_LINES", base.max_log_lines, minimum=1, maximum=20_000),
            max_doc_files=_int(env, "MAX_DOC_FILES", base.max_doc_files, minimum=1, maximum=500),
            max_doc_bytes=_int(env, "MAX_DOC_BYTES", base.max_doc_bytes, minimum=KIB),
            max_docs_request_bytes=_int(env, "MAX_DOCS_REQUEST_BYTES", base.max_docs_request_bytes, minimum=KIB),
            max_json_bytes=_int(env, "MAX_JSON_BYTES", base.max_json_bytes, minimum=KIB),
            rate_read_per_min=_int(env, "RATE_READ_PER_MINUTE", base.rate_read_per_min),
            rate_write_per_min=_int(env, "RATE_WRITE_PER_MINUTE", base.rate_write_per_min),
            rate_session_per_min=_int(env, "RATE_SESSION_PER_MINUTE", base.rate_session_per_min),
            rate_auth_fail_per_min=_int(env, "RATE_AUTH_FAIL_PER_MINUTE", base.rate_auth_fail_per_min),
            max_concurrent_analyses=_int(env, "MAX_CONCURRENT_ANALYSES", base.max_concurrent_analyses, minimum=1, maximum=64),
            max_queued_analyses=_int(env, "MAX_QUEUED_ANALYSES", base.max_queued_analyses, maximum=1000),
            tenant_max_active_analyses=_int(env, "TENANT_MAX_ACTIVE_ANALYSES", base.tenant_max_active_analyses, minimum=1),
            analysis_timeout_s=_int(env, "ANALYSIS_TIMEOUT_SECONDS", base.analysis_timeout_s, minimum=10),
            # A public demo is rationed by default; a private deployment is not.
            tenant_daily_analyses=_int(env, "TENANT_DAILY_ANALYSES", 20 if public else 0),
            tenant_daily_resolutions=_int(env, "TENANT_DAILY_RESOLUTIONS", 40 if public else 0),
            # A third: one address cannot spend the day alone, and several
            # people behind one office or carrier address still fit.
            ip_daily_llm_calls=_int(env, "IP_DAILY_LLM_CALLS", daily_llm_calls // 3 if public else 0),
            daily_llm_calls=daily_llm_calls,
            tenant_max_analyses=_int(env, "TENANT_MAX_ANALYSES", base.tenant_max_analyses, minimum=1),
            tenant_max_docs=_int(env, "TENANT_MAX_DOCS", 20 if public else base.tenant_max_docs, minimum=1),
            tenant_max_chunks=_int(env, "TENANT_MAX_CHUNKS", 500 if public else base.tenant_max_chunks, minimum=1),
            analysis_retention_hours=_int(env, "ANALYSIS_RETENTION_HOURS", 72 if public else base.analysis_retention_hours),
            doc_retention_hours=_int(env, "DOC_RETENTION_HOURS", 24 * 7 if public else 0),
            ollama_host=(env.get("OLLAMA_HOST", base.ollama_host).strip() or base.ollama_host).rstrip("/"),
            ollama_headers=ollama_headers(env),
            ollama_model=env.get("OLLAMA_MODEL", base.ollama_model).strip() or base.ollama_model,
            embedding_model=embedding_model,
            parse_timeout_s=_float(env, "OLLAMA_TIMEOUT", base.parse_timeout_s, minimum=1.0),
            llm_timeout_s=_float(env, "LLM_TIMEOUT", base.llm_timeout_s, minimum=1.0),
            embed_timeout_s=_float(env, "EMBED_TIMEOUT", base.embed_timeout_s, minimum=1.0),
            llm_max_concurrency=_int(env, "LLM_MAX_CONCURRENCY", base.llm_max_concurrency, minimum=1, maximum=256),
            parse_max_tokens=_int(env, "PARSE_MAX_TOKENS", base.parse_max_tokens, minimum=256, maximum=32_768),
            summary_num_ctx=_int(env, "SUMMARY_NUM_CTX", base.summary_num_ctx, minimum=1024, maximum=262_144),
            summary_temperature=_float(env, "OLLAMA_TEMPERATURE", base.summary_temperature, maximum=2.0),
            solution_temperature=_float(env, "SOLUTION_TEMPERATURE", base.solution_temperature, maximum=2.0),
            embedding_query_prefix=env.get("EMBEDDING_QUERY_PREFIX", base.embedding_query_prefix if nomic else ""),
            embedding_document_prefix=env.get("EMBEDDING_DOCUMENT_PREFIX", base.embedding_document_prefix if nomic else ""),
            pipeline_profile=profile,
            redact_secrets=_bool(env, "REDACT_SECRETS", True),
            rag_top_k=_int(env, "RAG_TOP_K", base.rag_top_k, minimum=1, maximum=20),
            rag_min_similarity=_float(env, "RAG_MIN_SIMILARITY", base.rag_min_similarity, minimum=-1.0, maximum=1.0),
            rag_chunk_size=chunk_size,
            rag_chunk_overlap=chunk_overlap,
            storage_backend=backend,
            mongo_uri=env.get("MONGO_URI", base.mongo_uri).strip() or base.mongo_uri,
            mongo_db=env.get("MONGO_DB", base.mongo_db).strip() or base.mongo_db,
            mongo_timeout_ms=_int(env, "MONGO_TIMEOUT_MS", base.mongo_timeout_ms, minimum=100),
            log_json=_bool(env, "LOG_JSON", True),
            log_level=level,
            metrics_token=metrics_token,
        )
