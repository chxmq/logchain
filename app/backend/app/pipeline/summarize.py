"""Ask the model for the narrative summary, and survive whatever it returns.

Three defects are closed here.  The prompt is fitted to the context window
instead of being silently cut by the server.  Untrusted log text cannot
close the prompt's delimiter.  And an answer in the wrong shape — or no
answer — degrades the result instead of failing an analysis whose parsing
and correlation had already succeeded.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from app.llm import LLMError, LLMGateway, LLMRejected
from app.prompts import summary_prompt
from app.settings import Settings

logger = logging.getLogger(__name__)

SEVERITIES = ("Critical", "High", "Medium", "Low")
UNKNOWN = "Unknown"

SUMMARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 6},
        "root_cause": {"type": "string"},
        "severity": {"type": "string", "enum": list(SEVERITIES)},
    },
    "required": ["summary", "root_cause", "severity"],
}

_RESERVED_TAG_RE = re.compile(r"<(?=\s?/?\s?(?:log_context|root_cause|incident_context|retrieved_documentation)\b)", re.I)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_MAX_LINE_CHARS = 300
_OUTPUT_TOKENS = 700
# Log text tokenises worse than prose (ids, hex, punctuation): budget ~2.8
# characters per token and keep a margin for the instructions and the answer.
_CHARS_PER_TOKEN = 2.8
_RESERVED_TOKENS = 1200


@dataclass
class Summary:
    status: str                      # "ok" | "unavailable" | "invalid"
    points: list[str] = field(default_factory=list)
    root_cause: str = ""
    severity: str = UNKNOWN
    detail: str = ""                 # why the status is not "ok"
    context_truncated: bool = False  # the endpoint reported a full context window
    lines_in_context: int = 0
    lines_total: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status, "points": self.points, "root_cause": self.root_cause,
            "severity": self.severity, "detail": self.detail, "context_truncated": self.context_truncated,
            "lines_in_context": self.lines_in_context, "lines_total": self.lines_total,
        }


def neutralise(text: str) -> str:
    """Make untrusted text safe to place inside one of the prompt's tagged
    blocks: it can no longer open or close a block, or hide control bytes."""
    return _RESERVED_TAG_RE.sub("&lt;", _CONTROL_RE.sub(" ", text))


def context_budget_chars(num_ctx: int) -> int:
    return max(2000, int((num_ctx - _RESERVED_TOKENS) * _CHARS_PER_TOKEN))


def render_events(timeline: list[dict[str, Any]]) -> tuple[list[str], list[int]]:
    """One compact line per event: time, level, component, message.

    Consecutive repeats of the same message collapse into one line with a
    count, so a retry storm does not crowd everything else out of the window.
    Returns the lines and, for each event, the index of the line showing it.
    """
    dates = {e["timestamp"][:10] for e in timeline if e.get("timestamp") and e["ts_quality"] not in ("none", "time_only")}
    single_day = len(dates) <= 1
    lines: list[str] = []
    line_of_event: list[int] = []
    previous_key: tuple | None = None
    repeats = 0
    for event in timeline:
        key = (event["level"], event.get("component", ""), event["message"])
        if key == previous_key:
            repeats += 1
            line_of_event.append(len(lines) - 1)
            continue
        if repeats:
            lines[-1] += f"  (repeated x{repeats + 1})"
        repeats = 0
        previous_key = key
        stamp = ""
        if event.get("timestamp") and event["ts_quality"] != "none":
            iso = event["timestamp"]
            stamp = iso[11:19] if single_day or event["ts_quality"] == "time_only" else iso[:19].replace("T", " ")
        component = f" {event['component']}:" if event.get("component") else ""
        message = event["message"]
        if len(message) > _MAX_LINE_CHARS:
            message = message[:_MAX_LINE_CHARS] + "…"
        lines.append(neutralise(f"{stamp} {event['level']}{component} {message}".strip()))
        line_of_event.append(len(lines) - 1)
    if repeats:
        lines[-1] += f"  (repeated x{repeats + 1})"
    return lines, line_of_event


def priority_lines(timeline: list[dict[str, Any]], line_of_event: list[int], root_seq: int | None, n_lines: int) -> list[int]:
    """Lines most worth keeping when the context does not fit: the heuristic
    root cause and its neighbours, every error-level event, then both ends."""
    order: list[int] = []
    if root_seq is not None and 1 <= root_seq <= len(line_of_event):
        centre = line_of_event[root_seq - 1]
        order += [centre] + [centre + d for d in (-1, 1, -2, 2, -3, 3)]
    order += [line_of_event[i] for i, e in enumerate(timeline) if e.get("candidate")][:80]
    order += list(range(5)) + list(range(max(0, n_lines - 10), n_lines))
    return order


def fit_to_budget(lines: list[str], priority: list[int], budget_chars: int) -> tuple[str, int]:
    """Choose which lines to show the model when they do not all fit.

    ``priority`` lists line indexes most worth keeping, best first.  Whatever
    budget they leave is spent on the remaining lines in order, and each gap
    is marked so the model knows something was skipped.
    """
    if sum(len(line) + 1 for line in lines) <= budget_chars:
        return "\n".join(lines), len(lines)
    chosen: set[int] = set()
    used = 0
    for index in priority:
        if index in chosen or not 0 <= index < len(lines):
            continue
        cost = len(lines[index]) + 1
        if used + cost > budget_chars:
            continue
        chosen.add(index)
        used += cost
    for index, line in enumerate(lines):
        if index in chosen:
            continue
        cost = len(line) + 1
        if used + cost > budget_chars:
            break
        chosen.add(index)
        used += cost
    out: list[str] = []
    last = -1
    for index in sorted(chosen):
        if index - last > 1:
            out.append(f"… ({index - last - 1} lines omitted) …")
        out.append(lines[index])
        last = index
    if last < len(lines) - 1:
        out.append(f"… ({len(lines) - 1 - last} lines omitted) …")
    return "\n".join(out), len(chosen)


def _clean(text: object, limit: int) -> str:
    return _CONTROL_RE.sub(" ", str(text)).strip()[:limit]


def coerce(text: str) -> Summary:
    """Accept any JSON the model might return and keep what is usable."""
    try:
        data = json.loads(text)
    except ValueError:
        lines = [_clean(line, 300) for line in text.splitlines() if line.strip()][:5]
        return Summary(status="invalid", points=lines, detail="the model did not return JSON")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    if not isinstance(data, dict):
        return Summary(status="invalid", detail="the model returned JSON of an unexpected shape")
    raw_points = data.get("summary")
    if isinstance(raw_points, str):
        raw_points = [raw_points]
    points = [_clean(p, 400) for p in raw_points if isinstance(p, (str, int, float))][:8] if isinstance(raw_points, list) else []
    points = [p for p in points if p]
    raw_cause = data.get("root_cause")
    if isinstance(raw_cause, (dict, list)):
        raw_cause = json.dumps(raw_cause, ensure_ascii=False)
    root_cause = _clean(raw_cause, 1500) if raw_cause is not None else ""
    severity = next((s for s in SEVERITIES if s.lower() == str(data.get("severity", "")).strip().lower()), UNKNOWN)
    if not points and not root_cause:
        return Summary(status="invalid", detail="the model's answer had neither a summary nor a root cause")
    return Summary(status="ok", points=points, root_cause=root_cause, severity=severity)


def heuristic_points(timeline: list[dict[str, Any]], reason: str) -> list[str]:
    """What can be said without a model, so a failed summary still shows something true."""
    errors = [e for e in timeline if e.get("candidate")]
    points = [f"Model summary unavailable ({reason}); showing the rule-based analysis only."]
    if errors:
        components = sorted({e["component"] for e in errors if e.get("component")})
        where = f" across {', '.join(components[:5])}" if components else ""
        points.append(f"{len(errors)} of {len(timeline)} analysed events are error-level{where}.")
        points.append(f"Earliest error-level event (line {errors[0]['line']}): {errors[0]['message'][:240]}")
    else:
        points.append(f"None of the {len(timeline)} analysed events is error-level.")
    return points


async def summarise(
    llm: LLMGateway,
    settings: Settings,
    timeline: list[dict[str, Any]],
    root_seq: int | None,
    *,
    legacy_chain: list[str] | None = None,
) -> Summary:
    """``legacy_chain`` selects the benchmark profile: the prompt and options
    the benchmark experiments used, byte for byte."""
    if legacy_chain is not None:
        prompt = summary_prompt("\n".join(legacy_chain))
        fmt: Any = "json"
        options: dict[str, Any] = {"temperature": settings.summary_temperature}
        shown, total = len(legacy_chain), len(legacy_chain)
    else:
        lines, line_of_event = render_events(timeline)
        context, shown = fit_to_budget(
            lines, priority_lines(timeline, line_of_event, root_seq, len(lines)),
            context_budget_chars(settings.summary_num_ctx),
        )
        total = len(lines)
        prompt = summary_prompt(context)
        fmt = SUMMARY_SCHEMA
        options = {"temperature": settings.summary_temperature, "num_ctx": settings.summary_num_ctx,
                   "num_predict": _OUTPUT_TOKENS}

    try:
        try:
            completion = await llm.generate(purpose="summary", prompt=prompt, format=fmt, options=options)
        except LLMRejected as e:
            if e.status != 400 or fmt == "json":
                raise
            # An endpoint too old for schema-constrained output.
            completion = await llm.generate(purpose="summary", prompt=prompt, format="json", options=options)
    except LLMError as e:
        logger.warning("summary unavailable: %s", e)
        reason = type(e).__name__
        return Summary(status="unavailable", points=heuristic_points(timeline, reason), detail=str(e),
                       lines_in_context=shown, lines_total=total)

    summary = coerce(completion.text)
    summary.lines_in_context, summary.lines_total = shown, total
    num_ctx = options.get("num_ctx")
    if num_ctx and completion.prompt_tokens is not None and completion.prompt_tokens >= num_ctx - 8:
        summary.context_truncated = True
    if summary.status != "ok":
        summary.points = heuristic_points(timeline, summary.detail) + summary.points[:3]
    return summary
