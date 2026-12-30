"""The one door to the model endpoint.

Every model call the service makes — parsing batches, the summary, the
remediation, embeddings — goes through ``LLMGateway`` so that all of them
share a concurrency cap, a spend budget, credentials, timeouts, error
mapping and metrics.  Nothing else in the service opens a connection to the
endpoint.

The gateway never probes the endpoint to see whether it is up: on a
scale-to-zero GPU host a health probe is what keeps the meter running.
Health is reported from the outcome of real calls.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import httpx
import ollama

from app.metrics import Metrics
from app.settings import Settings
from app.usage import UsageTracker

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """A model call did not produce a usable response."""


class LLMUnavailable(LLMError):
    """The endpoint could not be reached."""


class LLMTimeout(LLMError):
    """The endpoint did not answer in time."""


class LLMRejected(LLMError):
    """The endpoint answered with an error status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"model endpoint returned {status}: {message[:200]}")
        self.status = status


class LLMBudgetExceeded(LLMError):
    """Today's model-call budget is spent, or the job may not use the model."""


@dataclass
class LLMContext:
    """Per-job accounting, carried implicitly to every call the job makes."""

    tenant_id: str
    job_id: str = ""
    calls: int = 0
    failures: int = 0
    budget_exhausted: bool = False
    prompt_tokens: int = 0
    output_tokens: int = 0
    by_purpose: dict[str, int] = field(default_factory=dict)


llm_context: ContextVar[LLMContext | None] = ContextVar("llm_context", default=None)
# The caller's network pseudonym, set per request by the security middleware.
# Tasks a request starts (an analysis job, a resolution) inherit it.
llm_network: ContextVar[str] = ContextVar("llm_network", default="")


@dataclass
class Completion:
    text: str
    prompt_tokens: int | None
    output_tokens: int | None


def _field(response: Any, name: str) -> Any:
    if isinstance(response, dict):
        return response.get(name)
    return getattr(response, name, None)


class LLMGateway:
    def __init__(self, settings: Settings, usage: UsageTracker, metrics: Metrics, client: Any | None = None) -> None:
        self._settings = settings
        self._usage = usage
        self._metrics = metrics
        longest = max(settings.parse_timeout_s, settings.llm_timeout_s, settings.embed_timeout_s)
        # The transport timeout is a backstop; each call is cut off at its own
        # deadline below.
        self._client = client or ollama.AsyncClient(
            host=settings.ollama_host, timeout=longest + 5.0, headers=settings.ollama_headers or None
        )
        self._semaphore = asyncio.Semaphore(settings.llm_max_concurrency)
        self._batch_embed_supported = True
        self.last_success_at: float | None = None
        self.last_failure_at: float | None = None
        self.last_error: str = ""

    # --- health, from real traffic only -------------------------------------
    def health(self) -> dict[str, Any]:
        if self.last_success_at is None and self.last_failure_at is None:
            status = "unknown"
        elif self.last_failure_at is not None and (self.last_success_at or 0) < self.last_failure_at:
            status = "failing"
        else:
            status = "ok"
        return {"status": status, "last_error": self.last_error if status == "failing" else ""}

    # --- core call ------------------------------------------------------------
    async def _call(self, purpose: str, timeout: float, make_request) -> Any:
        ctx = llm_context.get()
        if not await self._usage.charge_llm(network=llm_network.get()):
            if ctx is not None:
                ctx.budget_exhausted = True
            self._metrics.inc("logchain_llm_calls_total", purpose=purpose, outcome="budget_exhausted")
            raise LLMBudgetExceeded("today's model-call budget is spent")
        started = time.perf_counter()
        outcome = "error"
        try:
            async with self._semaphore:
                try:
                    response = await asyncio.wait_for(make_request(), timeout)
                except (asyncio.TimeoutError, httpx.TimeoutException) as e:
                    outcome = "timeout"
                    raise LLMTimeout(f"no answer from the model endpoint within {timeout:g}s") from e
                except ollama.ResponseError as e:
                    outcome = "rejected"
                    raise LLMRejected(getattr(e, "status_code", 0) or 0, str(getattr(e, "error", e))) from e
                except (ConnectionError, httpx.TransportError, OSError) as e:
                    outcome = "unavailable"
                    raise LLMUnavailable(f"model endpoint unreachable ({type(e).__name__})") from e
            outcome = "ok"
            return response
        except LLMError as e:
            self.last_failure_at = time.time()
            self.last_error = str(e)
            if ctx is not None:
                ctx.failures += 1
            raise
        finally:
            if outcome == "ok":
                self.last_success_at = time.time()
            if ctx is not None:
                ctx.calls += 1
                ctx.by_purpose[purpose] = ctx.by_purpose.get(purpose, 0) + 1
            self._metrics.inc("logchain_llm_calls_total", purpose=purpose, outcome=outcome)
            self._metrics.inc("logchain_llm_seconds", time.perf_counter() - started, purpose=purpose)

    def _account_tokens(self, response: Any) -> tuple[int | None, int | None]:
        prompt_tokens = _field(response, "prompt_eval_count")
        output_tokens = _field(response, "eval_count")
        ctx = llm_context.get()
        if isinstance(prompt_tokens, int):
            self._metrics.inc("logchain_llm_tokens_total", prompt_tokens, kind="prompt")
            if ctx is not None:
                ctx.prompt_tokens += prompt_tokens
        if isinstance(output_tokens, int):
            self._metrics.inc("logchain_llm_tokens_total", output_tokens, kind="output")
            if ctx is not None:
                ctx.output_tokens += output_tokens
        return (prompt_tokens if isinstance(prompt_tokens, int) else None,
                output_tokens if isinstance(output_tokens, int) else None)

    # --- text generation --------------------------------------------------------
    async def raw_generate(self, *, purpose: str, timeout: float, **kwargs: Any) -> Any:
        """Forward a ``generate`` call unchanged and return the raw response."""
        response = await self._call(purpose, timeout, lambda: self._client.generate(**kwargs))
        self._account_tokens(response)
        return response

    async def generate(
        self,
        *,
        purpose: str,
        prompt: str,
        system: str | None = None,
        format: Any = None,
        options: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Completion:
        kwargs: dict[str, Any] = {"model": self._settings.ollama_model, "prompt": prompt}
        if system is not None:
            kwargs["system"] = system
        if format is not None:
            kwargs["format"] = format
        if options:
            kwargs["options"] = options
        response = await self._call(
            purpose, timeout or self._settings.llm_timeout_s, lambda: self._client.generate(**kwargs)
        )
        prompt_tokens, output_tokens = self._account_tokens(response)
        return Completion(text=str(_field(response, "response") or ""), prompt_tokens=prompt_tokens,
                          output_tokens=output_tokens)

    def parser_client(self) -> "ParserClient":
        return ParserClient(self)

    # --- embeddings ---------------------------------------------------------------
    async def embed(self, texts: list[str], *, purpose: str = "embed", batch_size: int = 32) -> list[list[float]]:
        vectors: list[list[float]] = []
        model = self._settings.embedding_model
        timeout = self._settings.embed_timeout_s
        for start in range(0, len(texts), batch_size):
            batch = texts[start:start + batch_size]
            if self._batch_embed_supported:
                try:
                    response = await self._call(
                        purpose, timeout, lambda b=batch: self._client.embed(model=model, input=b, truncate=True)
                    )
                    embeddings = _field(response, "embeddings")
                    if not isinstance(embeddings, (list, tuple)) or len(embeddings) != len(batch):
                        raise LLMError("embedding endpoint returned an unexpected number of vectors")
                    vectors.extend([list(map(float, v)) for v in embeddings])
                    continue
                except LLMRejected as e:
                    if e.status != 404:
                        raise
                    # Server predates the batch endpoint; fall back for good.
                    self._batch_embed_supported = False
            for text in batch:
                response = await self._call(
                    purpose, timeout, lambda t=text: self._client.embeddings(model=model, prompt=t)
                )
                embedding = _field(response, "embedding")
                if not isinstance(embedding, (list, tuple)) or not embedding:
                    raise LLMError("embedding endpoint returned no vector")
                vectors.append(list(map(float, embedding)))
        dims = {len(v) for v in vectors}
        if len(dims) > 1 or 0 in dims:
            raise LLMError("embedding endpoint returned vectors of inconsistent size")
        return vectors


class ParserClient:
    """What ``LogParser`` sees in place of a bare Ollama client.

    Same ``generate(**kwargs)`` call, same response object, so the parser's
    behaviour is untouched — but its calls now queue behind the shared
    concurrency cap and draw on the shared budget.  When the budget is spent
    the call raises, and the parser's own fallback takes over for that batch.
    """

    def __init__(self, gateway: LLMGateway) -> None:
        self._gateway = gateway

    async def generate(self, **kwargs: Any) -> Any:
        settings = self._gateway._settings
        if settings.pipeline_profile == "hardened":
            kwargs["options"] = _with_output_cap(kwargs.get("options"), settings.parse_max_tokens)
        return await self._gateway.raw_generate(purpose="parse", timeout=settings.parse_timeout_s, **kwargs)


def _with_output_cap(options: Any, max_tokens: int) -> Any:
    """The parser's options plus ``num_predict``, unless it set one itself.
    The benchmark profile never comes through here: its calls go out exactly
    as the experiments made them."""
    if isinstance(options, ollama.Options):
        values = options.model_dump(exclude_none=True)
        return options if "num_predict" in values else ollama.Options(**values, num_predict=max_tokens)
    values = dict(options or {})
    values.setdefault("num_predict", max_tokens)
    return values
