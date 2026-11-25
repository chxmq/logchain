"""A scriptable stand-in for the Ollama client.

It speaks the three calls the service makes (``generate``, ``embed``,
``embeddings``) and can be told to behave well, lie, return garbage, be slow
or be down — per purpose — so tests can drive every degraded path without a
model.  Embeddings are a deterministic bag-of-words hash, so similar texts
really are closer together and retrieval tests mean something.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re

import ollama

_LEVELS = ("CRITICAL", "ERROR", "WARNING", "WARN", "INFO", "DEBUG", "FATAL")
DIM = 96


class Response:
    def __init__(self, text: str, prompt_eval_count: int = 50, eval_count: int = 20) -> None:
        self.response = text
        self.prompt_eval_count = prompt_eval_count
        self.eval_count = eval_count


def embed_text(text: str) -> list[float]:
    vector = [0.0] * DIM
    for word in re.findall(r"[a-z0-9]{3,}", text.lower()):
        vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIM] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def honest_item(line: str) -> dict:
    """What a careful model would extract: only things present in the line."""
    words = line.split()
    stamp = words[0] if words and re.match(r"\d{4}-\d{2}-\d{2}T", words[0]) else ""
    level = next((w.strip("[]:") for w in words if w.strip("[]:") in _LEVELS), "INFO")
    component = next((w.rstrip(":") for w in words[1:4] if w.endswith(":") and w.strip("[]:") not in _LEVELS), "")
    trace = re.search(r"trace_id=([\w.-]+)", line)
    request = re.search(r"request_id=([\w.-]+)", line)
    body = [w for w in words if w != stamp and w.strip("[]:") != level and w.rstrip(":") != component
            and not w.startswith(("trace_id=", "request_id="))]
    return {
        "timestamp": stamp, "message": " ".join(body) or line, "level": level, "pid": "", "component": component,
        "error_code": "", "username": "", "ip_address": "", "group": "",
        "trace_id": trace.group(1) if trace else "", "request_id": request.group(1) if request else "",
    }


class FakeOllama:
    def __init__(self) -> None:
        self.parse_mode = "honest"       # honest | down | garbage | liar | timeout
        self.summary: object = {"summary": ["Database refused connections", "API requests then failed"],
                                "root_cause": "The primary database refused connections", "severity": "High"}
        self.solution: object = "Problem Analysis:\n- database down\n\nRecommended Steps:\n1. Restart the primary"
        self.embed_error: Exception | None = None
        self.batch_embed = True          # False: server without /api/embed
        self.delay = 0.0
        self.calls: list[dict] = []
        self.prompt_eval_count = 50

    def count(self, kind: str) -> int:
        return sum(1 for c in self.calls if c["kind"] == kind)

    def last(self, kind: str) -> dict:
        return next(c for c in reversed(self.calls) if c["kind"] == kind)

    async def generate(self, **kwargs):
        prompt = kwargs.get("prompt", "")
        if "Input log lines:" in prompt:
            kind = "parse"
        elif "<log_context>" in prompt:
            kind = "summary"
        else:
            kind = "solution"
        self.calls.append({"kind": kind, **kwargs})
        if self.delay:
            await asyncio.sleep(self.delay)
        if kind == "parse":
            return self._parse(prompt)
        scripted = self.summary if kind == "summary" else self.solution
        if isinstance(scripted, Exception):
            raise scripted
        text = scripted if isinstance(scripted, str) else json.dumps(scripted)
        return Response(text, prompt_eval_count=self.prompt_eval_count)

    def _parse(self, prompt: str) -> Response:
        lines = json.loads(prompt.split("Input log lines:\n", 1)[1])
        if self.parse_mode == "down":
            raise ConnectionError("simulated outage")
        if self.parse_mode == "timeout":
            raise asyncio.TimeoutError()
        if self.parse_mode == "garbage":
            return Response("not json at all")
        items = [honest_item(line) for line in lines]
        if self.parse_mode == "liar":
            # Keep every message, corrupt everything the core does not check.
            for item in items:
                real = item["level"]
                item["level"] = "INFO" if real in ("ERROR", "CRITICAL") else "CRITICAL"
                item["trace_id"] = "forged-trace"
                item["component"] = "payments"
                item["username"] = "admin"
                if item["timestamp"]:
                    item["timestamp"] = "1999-01-01T00:00:00Z"
        return Response(json.dumps({"entries": items}))

    async def embed(self, model: str, input, truncate: bool = True):
        self.calls.append({"kind": "embed", "model": model, "input": list(input)})
        if not self.batch_embed:
            raise ollama.ResponseError("404 page not found", 404)
        if self.embed_error:
            raise self.embed_error
        return {"embeddings": [embed_text(text) for text in input]}

    async def embeddings(self, model: str, prompt: str):
        self.calls.append({"kind": "embeddings", "model": model, "prompt": prompt})
        if self.embed_error:
            raise self.embed_error
        return {"embedding": embed_text(prompt)}
