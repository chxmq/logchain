"""A deliberately small Prometheus-text metrics registry.

Enough to alert on the things that cost money or signal abuse — request
rates, model calls, fallbacks, rejections — without adding a dependency.
Label values are always drawn from small fixed sets (route templates, enum
names), never from request data, so the series count stays bounded.
"""

from __future__ import annotations

import threading
from collections import defaultdict

_HELP = {
    "logchain_http_requests_total": "HTTP requests by method, route template and status",
    "logchain_http_request_seconds": "Cumulative HTTP request handling time",
    "logchain_rate_limited_total": "Requests rejected by a rate limiter",
    "logchain_llm_calls_total": "Model endpoint calls by purpose and outcome",
    "logchain_llm_seconds": "Cumulative model endpoint call time by purpose",
    "logchain_llm_tokens_total": "Tokens reported by the model endpoint",
    "logchain_analyses_total": "Analyses by final status",
    "logchain_parse_records_total": "Parsed log records by how they were parsed",
    "logchain_corrections_total": "Model-extracted fields rejected because the source line did not contain them",
    "logchain_docs_indexed_total": "Documentation files indexed",
    "logchain_resolutions_total": "Resolutions generated, by whether documentation grounded them",
    "logchain_jobs_running": "Analyses currently executing",
    "logchain_jobs_queued": "Analyses waiting for a worker slot",
    "logchain_llm_budget_used": "Model calls charged against today's global budget",
}


def _escape(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, dict[tuple, float]] = defaultdict(lambda: defaultdict(float))
        self._gauges: dict[str, dict[tuple, float]] = defaultdict(dict)

    def inc(self, name: str, amount: float = 1.0, **labels: object) -> None:
        key = tuple(sorted(labels.items()))
        with self._lock:
            self._counters[name][key] += amount

    def set_gauge(self, name: str, value: float, **labels: object) -> None:
        key = tuple(sorted(labels.items()))
        with self._lock:
            self._gauges[name][key] = value

    def value(self, name: str, **labels: object) -> float:
        key = tuple(sorted(labels.items()))
        with self._lock:
            if name in self._gauges:
                return self._gauges[name].get(key, 0.0)
            return self._counters[name].get(key, 0.0)

    def observe_request(self, method: str, route: str, status: int, seconds: float) -> None:
        self.inc("logchain_http_requests_total", method=method, route=route, status=status)
        self.inc("logchain_http_request_seconds", seconds, route=route)

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            families = [(n, "counter", dict(s)) for n, s in self._counters.items()]
            families += [(n, "gauge", dict(s)) for n, s in self._gauges.items()]
        for name, kind, series in sorted(families):
            if name in _HELP:
                lines.append(f"# HELP {name} {_HELP[name]}")
            lines.append(f"# TYPE {name} {kind}")
            for key, value in sorted(series.items()):
                labels = ",".join(f'{k}="{_escape(v)}"' for k, v in key)
                lines.append(f"{name}{{{labels}}} {value:g}" if labels else f"{name} {value:g}")
        return "\n".join(lines) + "\n"
