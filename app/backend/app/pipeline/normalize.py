"""Hold what the parser produced up against the lines it came from.

The parsing core asks a small model to fill eleven fields per line and, of
those, checks only that the message loosely overlaps the source.  Level,
timestamp, component and correlation ids were taken on trust.  That is a
correctness problem (models misread) and a security one: log lines carry
text an outsider chose — a user-agent, a username, a URL — and one such line
shares a prompt with fifteen neighbours.

Here the model's output is reduced to what it can prove:

* a field survives only if its value is literally present in its own line;
* a level survives only if the line states it; otherwise the line's own
  explicit level, or INFO;
* the timestamp is read from the line by rule whenever a rule applies;
* every record yields an event — nothing a person could read is dropped.

After this, the most a hostile line can do is describe itself.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime

from app.log_parser import ParseOutcome, _message_overlap
from app.models import LogEntry
from app.pipeline import levels, timestamps
from app.pipeline.ingest import Record

_CHECKED_FIELDS = ("pid", "error_code", "username", "ip_address", "group", "trace_id", "request_id")
_MAX_MESSAGE_CHARS = 4096


@dataclass
class Event:
    line: int            # physical line number in the uploaded file
    entry: LogEntry
    source: str          # the record text the entry was read from
    origin: str          # "model" | "rule" | "verbatim" | "core"
    ts_quality: str      # see timestamps.resolve_sequence


@dataclass
class Normalised:
    events: list[Event]
    stats: dict[str, int] = field(default_factory=dict)
    notes: list[dict[str, str]] = field(default_factory=list)


_JSON_MESSAGE_KEYS = ("msg", "message", "log", "text", "textpayload", "short_message", "@message", "event")
_FRACTION_REMNANT_RE = re.compile(r"^[,.]\d{1,9}(?=\s|$)")


def _json_message(source: str) -> str | None:
    """The human-readable text of a JSON log line, across the common shapes
    (Docker's ``log``, journald's ``MESSAGE``, GCP's ``textPayload``...)."""
    if not source.startswith("{"):
        return None
    try:
        obj = json.loads(source)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    lowered = {str(k).lower(): v for k, v in obj.items()}
    nested = lowered.get("jsonpayload")
    if isinstance(nested, dict):
        lowered = {**{str(k).lower(): v for k, v in nested.items()}, **lowered}
    for key in _JSON_MESSAGE_KEYS:
        value = lowered.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _tidy_rule_message(message: str, source: str) -> str:
    """Clean up what the core's generic handlers leave behind when the model
    is unavailable: a raw JSON dump, or the tail of a split timestamp."""
    if message.startswith("{"):
        return _json_message(source) or message
    return _FRACTION_REMNANT_RE.sub("", message).lstrip(" -:|") or message


def passthrough(records: list[Record], outcome: ParseOutcome) -> Normalised:
    """Benchmark profile: the parser's entries exactly as it produced them."""
    events = [
        Event(line=records[i - 1].line if 1 <= i <= len(records) else i, entry=entry,
              source=records[i - 1].text if 1 <= i <= len(records) else "", origin="core", ts_quality="as_parsed")
        for i, entry in outcome.indexed_entries
    ]
    return Normalised(events=events, stats={"records": len(records), "events": len(events)})


def normalise(records: list[Record], outcome: ParseOutcome, *, now: datetime) -> Normalised:
    n = len(records)
    by_line: dict[int, LogEntry] = {}
    for line_no, entry in outcome.indexed_entries:
        by_line.setdefault(line_no, entry)

    stats = {"records": n, "model": 0, "rule": 0, "verbatim": 0, "fields_rejected": 0,
             "messages_rejected": 0, "levels_corrected": 0}
    staged: list[tuple[int, LogEntry, str, str]] = []       # (record index, entry, source, origin)
    consumed: set[int] = set()

    for index in range(1, n + 1):
        if index in consumed:
            continue                    # folded into an earlier multi-line entry by the core
        record = records[index - 1]
        entry = by_line.get(index)
        if entry is None:
            # The core produced nothing for this line.  Keep it verbatim.
            staged.append((index, LogEntry(timestamp=timestamps.EPOCH, message=record.text, level="INFO"),
                           record.text, "verbatim"))
            continue
        ruled = outcome.deterministic.get(index)
        if ruled is not None and ruled[0] == entry:
            span = [k for k in ruled[1] if 1 <= k <= n]
            consumed.update(span[1:])
            staged.append((index, entry, "\n".join(records[k - 1].text for k in span), "rule"))
        else:
            staged.append((index, entry, record.text, "model"))

    evidence: list[timestamps.TimeEvidence] = []
    trusted: list[datetime | None] = []
    repaired: list[tuple[int, LogEntry, str, str]] = []

    for index, entry, source, origin in staged:
        first_line = records[index - 1].text
        updates: dict[str, object] = {}

        if origin == "model":
            for name in _CHECKED_FIELDS:
                value = getattr(entry, name).strip()
                if value and value not in source:
                    updates[name] = ""
                    stats["fields_rejected"] += 1
            component = entry.component.strip()
            if component and component.lower() not in source.lower():
                updates["component"] = ""
                stats["fields_rejected"] += 1
            # Stricter than the core's 34 %: every word of the message must
            # come from the line.  Otherwise use the line itself.
            if _message_overlap(entry.message, source) < 1.0:
                updates["message"] = _json_message(source) or source
                stats["messages_rejected"] += 1
        elif origin == "rule":
            tidied = _tidy_rule_message(entry.message, source)
            if tidied != entry.message:
                updates["message"] = tidied

        stated = levels.detect(first_line)
        if stated is None and first_line.startswith("{"):
            # A JSON wrapper with no level field (Docker's json-file driver):
            # the wrapped text may still state one ("panic: ...").
            inner = _json_message(first_line)
            stated = levels.detect(inner) if inner else None
        claimed = levels.canonical(entry.level)
        if stated is not None:
            level = stated
        elif origin == "model":
            level = claimed if claimed and levels.stated_in(entry.level, source) else levels.INFO
        else:
            level = claimed or levels.INFO
        if level != entry.level:
            updates["level"] = level
            if origin == "model" and claimed != level:
                stats["levels_corrected"] += 1

        message = str(updates.get("message", entry.message)).strip() or source
        if len(message) > _MAX_MESSAGE_CHARS:
            message = message[:_MAX_MESSAGE_CHARS]
        if message != entry.message:
            updates["message"] = message

        found = timestamps.extract(first_line)
        fallback: datetime | None = None
        if found.kind == "none" and entry.timestamp.year > 1970:
            # A format no rule here knows.  The core's own handlers are
            # trusted; the model is trusted only if the time of day it gives
            # is actually written in the line.
            if origin == "rule" or (origin == "model" and timestamps.clock_digits_in(source, entry.timestamp)):
                fallback = entry.timestamp
        evidence.append(found)
        trusted.append(fallback)
        repaired.append((index, entry.model_copy(update=updates) if updates else entry, source, origin))
        stats[origin] += 1

    resolved = timestamps.resolve_sequence(evidence, trusted, now)
    events: list[Event] = []
    qualities: dict[str, int] = {}
    for (index, entry, source, origin), (when, quality) in zip(repaired, resolved):
        if entry.timestamp != when:
            entry = entry.model_copy(update={"timestamp": when})
        qualities[quality] = qualities.get(quality, 0) + 1
        events.append(Event(line=records[index - 1].line, entry=entry, source=source, origin=origin, ts_quality=quality))
    for quality, count in qualities.items():
        stats[f"ts_{quality}"] = count

    notes: list[dict[str, str]] = []
    rejected = stats["fields_rejected"] + stats["messages_rejected"] + stats["levels_corrected"]
    if rejected:
        notes.append({
            "code": "model_output_corrected",
            "message": f"{rejected} value(s) the model reported were not present in their source line and were discarded",
        })
    if stats["verbatim"]:
        notes.append({"code": "kept_verbatim",
                      "message": f"{stats['verbatim']} line(s) matched no known format and were kept as plain text"})
    inferred = qualities.get("inferred_year", 0) + qualities.get("inferred_date", 0)
    if inferred:
        notes.append({"code": "timestamps_inferred",
                      "message": f"{inferred} timestamp(s) had no year or date on the line; "
                                 "it was inferred from neighbouring lines"})
    if qualities.get("none") or qualities.get("time_only"):
        notes.append({"code": "no_dates",
                      "message": "The log carries no dates; events are ordered by time of day and file position"})
    zoned = sum(1 for e in evidence if e.kind == "full" and e.zoned)
    unzoned = sum(1 for e in evidence if e.kind == "full" and not e.zoned)
    if zoned and unzoned:
        notes.append({"code": "mixed_timezones",
                      "message": "Some timestamps state a UTC offset and some do not; those without were read as UTC"})
    return Normalised(events=events, stats=stats, notes=notes)
