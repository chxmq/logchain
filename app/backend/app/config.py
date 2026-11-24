"""
Centralized configuration for the LogChain backend.

All environment-dependent values live here so they can be changed in one place.
Modules should import from this module instead of reading os.environ directly.
"""

import json
import os
from pathlib import Path

def _get_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as e:
        raise ValueError(f"Invalid integer for {name}: {raw}") from e

def _get_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as e:
        raise ValueError(f"Invalid float for {name}: {raw}") from e

def _ollama_headers() -> dict[str, str]:
    """Extra HTTP headers for an authenticated Ollama endpoint.

    ``OLLAMA_HEADERS`` is a JSON object (``{"Authorization": "Bearer ..."}``).
    ``MODAL_KEY`` + ``MODAL_SECRET`` are shorthand for Modal's proxy-auth
    headers.  With neither set this is empty and requests are unchanged.
    """
    headers: dict[str, str] = {}
    raw = os.environ.get("OLLAMA_HEADERS", "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except ValueError as e:
            raise ValueError("OLLAMA_HEADERS must be a JSON object of header names to values") from e
        if not isinstance(parsed, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()
        ):
            raise ValueError("OLLAMA_HEADERS must be a JSON object of header names to values")
        headers.update(parsed)
    modal_key = os.environ.get("MODAL_KEY", "").strip()
    modal_secret = os.environ.get("MODAL_SECRET", "").strip()
    if modal_key and modal_secret:
        headers.setdefault("Modal-Key", modal_key)
        headers.setdefault("Modal-Secret", modal_secret)
    return headers


# --- Ollama ---
OLLAMA_HOST: str = os.environ.get("OLLAMA_HOST", "http://localhost:11435")
OLLAMA_HEADERS: dict[str, str] = _ollama_headers()
OLLAMA_MODEL: str = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
EMBEDDING_MODEL: str = os.environ.get("EMBEDDING_MODEL", "nomic-embed-text")
OLLAMA_TIMEOUT: float = _get_float("OLLAMA_TIMEOUT", 30.0)
OLLAMA_TEMPERATURE: float = _get_float("OLLAMA_TEMPERATURE", 0.2)
# --- Parser determinism ---
# The log parser MUST be reproducible: which incidents parse (and therefore the
# benchmark's sample size) must not drift run-to-run.  Sampling temperature 0
# plus a fixed seed makes Ollama's decoding deterministic for a given model +
# prompt.  These are parser-only knobs so downstream RAG generation (rag.py) is
# left untouched at its own OLLAMA_TEMPERATURE.
OLLAMA_PARSE_TEMPERATURE: float = _get_float("OLLAMA_PARSE_TEMPERATURE", 0.0)
OLLAMA_PARSE_SEED: int = _get_int("OLLAMA_PARSE_SEED", 0)
# Parser batches (16 lines in, 11 JSON fields out per line) overflow Ollama's
# default 2048-token context, truncating output mid-array and failing the
# whole batch.  8192 leaves comfortable headroom.
OLLAMA_NUM_CTX: int = _get_int("OLLAMA_NUM_CTX", 8192)

# --- MongoDB ---
MONGO_URI: str = os.environ.get("MONGO_URI", "mongodb://localhost:27017/")
MONGO_TIMEOUT_MS: int = _get_int("MONGO_TIMEOUT_MS", 5000)

# --- ChromaDB ---
# Default to a stable path under app/ (parents[2] of this file), independent of the shell cwd.
# Only PersistentClient is used; no host/port — if a remote Chroma server
# is wanted later, add CHROMADB_HOST/CHROMADB_PORT here at the same time
# you wire HttpClient in database.py.
_APP_ROOT = Path(__file__).resolve().parents[2]
CHROMADB_PATH: str = os.environ.get("CHROMADB_PATH", str((_APP_ROOT / "data/chroma").resolve()))

# --- RAG ---
RAG_CHUNK_SIZE: int = _get_int("RAG_CHUNK_SIZE", 1000)
RAG_CHUNK_OVERLAP: int = _get_int("RAG_CHUNK_OVERLAP", 200)
