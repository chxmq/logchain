import ollama
import logging
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re
import asyncio
from typing import Callable, Awaitable
from app.models import LogEntry, LogChain
from app.config import (
    OLLAMA_HOST,
    OLLAMA_MODEL,
    OLLAMA_TIMEOUT,
    OLLAMA_PARSE_TEMPERATURE,
    OLLAMA_PARSE_SEED,
    OLLAMA_NUM_CTX,
    OLLAMA_HEADERS,
)
from app._ollama import response_text
from app.prompts import PARSER_SYSTEM_PROMPT, parser_batch_prompt

logger = logging.getLogger(__name__)


@dataclass
class ParseOutcome:
    """Everything ``LogParser.parse_indexed_async`` learned about an input."""

    # (source line number, entry), sorted by line number.  A multi-line record
    # (pretty-printed JSON, collapsed backtrace) is keyed by its first line.
    indexed_entries: list[tuple[int, LogEntry]]
    parse_errors: list[str]
    total_lines: int
    # The non-empty (line number, text) pairs that were actually parsed.
    indexed_lines: list[tuple[int, str]] = field(default_factory=list)
    # first line -> (entry, source line numbers) from the LLM-free handlers
    # alone, for every line they can read, whether or not it was used.
    deterministic: dict[int, tuple[LogEntry, list[int]]] = field(default_factory=dict)

_TS_PREFIX_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)"
)
_LEVEL_RE = re.compile(r"\b(INFO|WARN|WARNING|ERROR|CRITICAL|FATAL|DEBUG)\b")
_CORR_RE = re.compile(r"\b(trace_id|request_id)=([\w.-]+)")
_COMPONENT_RE = re.compile(r"\]\s+([\w.-]+):")


def _message_overlap(message: str, raw_line: str) -> float:
    """Fraction of the parsed message's content words present in the source
    line.  Low overlap means the model invented the message (e.g. copied the
    prompt's few-shot example) instead of extracting it."""
    words = set(re.findall(r"[a-z0-9]{3,}", message.lower()))
    if not words:
        return 0.0
    raw_words = set(re.findall(r"[a-z0-9]{3,}", raw_line.lower()))
    return len(words & raw_words) / len(words)


_TS_HINT_RE = re.compile(
    r"\d{2}:\d{2}:\d{2}|\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4}|\b\w{3}\s+\d{1,2}\s+\d{2}:\d{2}"
)
_ORDER_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _assume_order_timestamp(item: dict, raw_line: str, line_no: int | str,
                            parse_errors: list[str]) -> dict:
    """Real telemetry sometimes has no per-line timestamps (alert-bot feeds,
    kubectl tables). If the MODEL returned an empty timestamp AND the source
    line truly contains none, substitute a deterministic file-order timestamp
    so the incident degrades to sequence-ordered analysis instead of crashing.
    Lines whose source DOES carry a timestamp keep strict validation: an empty
    result there is an extraction failure and must be counted as one."""
    if not isinstance(item, dict):
        return item
    if str(item.get("timestamp") or "").strip():
        return item
    if _TS_HINT_RE.search(raw_line):
        return item
    idx = int(line_no) if str(line_no).isdigit() else 0
    item = dict(item)
    item["timestamp"] = (_ORDER_EPOCH + timedelta(seconds=idx)).isoformat()
    parse_errors.append(f"line {line_no}: no timestamp in source; file-order timestamp assumed")
    return item


def _iso_fallback_entry(raw_line: str) -> LogEntry | None:
    """Deterministic extraction for the common
    ``<iso-ts> [LEVEL] component: message k=v`` shape.  Returns None when the
    line doesn't start with an ISO-8601 timestamp."""
    ts_m = _TS_PREFIX_RE.match(raw_line)
    if not ts_m:
        return None
    rest = raw_line[ts_m.end():]
    lvl_m = _LEVEL_RE.search(rest)
    comp_m = _COMPONENT_RE.search(rest)
    corr = dict()
    for key, value in _CORR_RE.findall(rest):
        corr.setdefault(key, value)
    message = _CORR_RE.sub("", rest)
    message = _LEVEL_RE.sub("", message, count=1)
    if comp_m:
        message = message.replace(comp_m.group(0), " ", 1)
    message = message.strip(" []:-\t")
    try:
        return LogEntry(
            timestamp=ts_m.group(1),
            message=message or raw_line,
            level=lvl_m.group(1) if lvl_m else "INFO",
            component=comp_m.group(1) if comp_m else "",
            trace_id=corr.get("trace_id", ""),
            request_id=corr.get("request_id", ""),
        )
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Multi-format deterministic fallback
#
# The LLM path handles the common shapes.  Real incidents also arrive as BSD
# syslog, kernel dmesg dumps, and JSON logs; when the model drops or mangles
# such a line these deterministic handlers recover it so the incident still
# yields >=1 entry.  Each handler normalises to the LogEntry schema
# (timestamp, level, component, message, correlation keys).
# ---------------------------------------------------------------------------

_MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"

# BSD syslog with an optional leading line number to strip, e.g.
#   "867 Aug 6 20:29:51 helium kernel: [2422180.1] ip6_tables: ..."
#   "Dec 13 18:59:01 fritz bundle[588687]: Redis::CommandError (...)"
_SYSLOG_RE = re.compile(
    rf"^(?:\d+\s+)?"
    rf"((?:{_MONTHS})\s+\d{{1,2}}\s+\d{{2}}:\d{{2}}:\d{{2}})\s+"   # 1: Mon DD HH:MM:SS
    rf"(\S+)\s+"                                                   # 2: host
    rf"([\w./+-]+?)(?:\[(\d+)\])?:\s*"                             # 3: tag  4: pid
    rf"(.*)$"                                                      # 5: message
)

# dmesg wall-clock line: "[Mon Jul  2 02:15:06 2018] msg" (asctime in brackets)
_DMESG_WALL_RE = re.compile(
    rf"^\[([A-Z][a-z]{{2}}\s+(?:{_MONTHS})\s+\d{{1,2}}\s+\d{{2}}:\d{{2}}:\d{{2}}\s+\d{{4}})\]\s?(.*)$"
)
# dmesg uptime bracket line: "[2422180.176691] msg" (no wall clock available)
_DMESG_UPTIME_RE = re.compile(r"^\[\s*(\d+\.\d+)\s*\]\s?(.*)$")

# A single kernel stack-frame / backtrace continuation line, e.g.
#   " __schedule+0x3b9/0x8f0"   " ? del_timer_sync+0x50/0x50"
# `\s*(?:\?\s*)?` accepts exactly the same strings as the earlier
# `\s*\??\s*`, but two adjacent `\s*` backtrack quadratically on a long
# whitespace run (a 4 KB line cost ~90 ms; 500 of them froze the server).
_STACK_FRAME_RE = re.compile(r"^\s*(?:\?\s*)?[\w.]+\+0x[0-9a-fA-F]+(?:/0x[0-9a-fA-F]+)?\s*$")

_LEADING_LEVEL_RE = re.compile(r"^(INFO|WARNING|WARN|ERROR|CRITICAL|FATAL|DEBUG)\b\s*:?\s*")
_DMESG_COMPONENT_RE = re.compile(r"^([a-z][\w.-]+):\s+(.*)$", re.DOTALL)


def _parse_dmesg_datetime(s: str) -> datetime | None:
    norm = re.sub(r"\s+", " ", s.strip())
    try:
        return datetime.strptime(norm, "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_json_datetime(v) -> datetime | None:
    """Best-effort timestamp parse for a JSON log's time field: ISO-8601
    strings (including nanosecond precision and a trailing 'Z') or epoch
    seconds/milliseconds.  Returns a tz-aware datetime or None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        secs = float(v)
        if secs > 1e11:  # value is in milliseconds
            secs /= 1000.0
        try:
            return datetime.fromtimestamp(secs, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(v, str) or not v.strip():
        return None
    norm = re.sub(r"(\.\d{6})\d+", r"\1", v.strip())  # trim sub-microsecond digits
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _dmesg_message_fields(body: str) -> tuple[str, str, str]:
    """Split a dmesg/bracket message body into (level, component, message)."""
    level = "INFO"
    lvl_m = _LEADING_LEVEL_RE.match(body)
    if lvl_m:
        level = lvl_m.group(1).upper()
        if level == "WARN":
            level = "WARNING"
        body = body[lvl_m.end():]
    else:
        inner = _LEVEL_RE.search(body)
        if inner:
            level = inner.group(1)
    component = ""
    comp_m = _DMESG_COMPONENT_RE.match(body)
    if comp_m:
        component = comp_m.group(1)
        body = comp_m.group(2)
    return level, component, body.strip()


def _syslog_entry(raw_line: str, line_no: int | str = 0) -> LogEntry | None:
    m = _SYSLOG_RE.match(raw_line)
    if not m:
        return None
    ts_raw, _host, tag, pid, message = m.groups()
    ts = re.sub(r"\s+", " ", ts_raw)
    message = (message or "").strip()
    lvl_m = _LEVEL_RE.search(message)
    corr: dict[str, str] = {}
    for key, value in _CORR_RE.findall(message):
        corr.setdefault(key, value)
    try:
        return LogEntry(
            timestamp=ts,
            message=message or raw_line,
            level=lvl_m.group(1) if lvl_m else "INFO",
            component=tag or "",
            pid=pid or "",
            trace_id=corr.get("trace_id", ""),
            request_id=corr.get("request_id", ""),
        )
    except Exception:
        return None


def _dmesg_wall_entry(raw_line: str, line_no: int | str = 0) -> LogEntry | None:
    m = _DMESG_WALL_RE.match(raw_line)
    if not m:
        return None
    dt = _parse_dmesg_datetime(m.group(1))
    if dt is None:
        return None
    level, component, message = _dmesg_message_fields(m.group(2))
    try:
        return LogEntry(timestamp=dt, message=message or raw_line.strip(),
                        level=level, component=component)
    except Exception:
        return None


def _dmesg_uptime_entry(raw_line: str, line_no: int | str = 0) -> LogEntry | None:
    m = _DMESG_UPTIME_RE.match(raw_line)
    if not m:
        return None
    idx = int(line_no) if str(line_no).isdigit() else 0
    dt = _ORDER_EPOCH + timedelta(seconds=idx)
    level, component, message = _dmesg_message_fields(m.group(2))
    try:
        return LogEntry(timestamp=dt, message=message or raw_line.strip(),
                        level=level, component=component)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Alert-stream / packet-capture / vendor formats
#
# A second wave of real incidents arrives as icinga IRC alert streams, tcpdump
# packet captures, Patroni logs with an underscore date and embedded Python
# tracebacks, and Juniper router syslog (an extra slot token + a parenthesised
# module tag that the strict BSD-syslog handler can't fit).  These handlers
# recover those so the incident still yields >=1 entry.  Lines carrying only a
# wall-clock time (HH:MM:SS, no date) are anchored to the epoch date so
# time-of-day ordering is preserved, mirroring ``_ORDER_EPOCH`` usage elsewhere.
# ---------------------------------------------------------------------------

# icinga alert line.  Handles all four real shapes:
#   "18:41:46 <icinga-wm> PROBLEM - ... is CRITICAL: ..."      (206)
#   "11:04:46 <icinga-wm>\t PROBLEM - ... is CRITICAL: ..."    (209, tab)
#   "[17:01:22] <icinga-wm>\t PROBLEM - Host x is DOWN: ..."   (213, bracketed time)
#   "[2015-12-14T11:03:44Z] PROBLEM - ... is CRITICAL: ..."    (218, bracketed ISO, no bot)
_ICINGA_RE = re.compile(
    r"^\[?"
    r"(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?|\d{2}:\d{2}:\d{2})"
    r"\]?"
    r"[ \t]*(?:<(?P<bot>[+\w.-]+)>)?"
    r"[ \t]*(?P<body>.*)$"
)
_ICINGA_KIND_RE = re.compile(r"^(PROBLEM|RECOVERY|ACKNOWLEDGEMENT|ACK|DOWNTIME|FLAPPING)\b")
_ICINGA_SEV_RE = re.compile(r"\bis (CRITICAL|WARNING|UNKNOWN|OK|DOWN|UP)\b")
_ICINGA_SEV_LEVEL = {
    "CRITICAL": "ERROR", "DOWN": "ERROR", "WARNING": "WARNING",
    "UNKNOWN": "WARNING", "OK": "INFO", "UP": "INFO",
}
_ICINGA_KIND_LEVEL = {
    "PROBLEM": "ERROR", "RECOVERY": "INFO", "ACKNOWLEDGEMENT": "WARNING",
    "ACK": "WARNING", "DOWNTIME": "INFO", "FLAPPING": "WARNING",
}

# tcpdump packet line: "18:09:09.252168 IP src > dst: detail" (HH:MM:SS.micros, no date)
_TCPDUMP_RE = re.compile(r"^(?P<ts>\d{2}:\d{2}:\d{2}\.\d{1,9})\s+(?P<body>\S.*)$")
_TCPDUMP_PROTO_RE = re.compile(r"^(IP6|IP|ARP|RARP|STP|LLDP)\b")

# Patroni: "YYYY-MM-DD_HH:MM:SS host proc[pid]:  <body>" (UNDERSCORE date).
_PATRONI_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}_\d{2}:\d{2}:\d{2})\s+"
    r"(?P<host>\S+)\s+"
    r"(?P<proc>[\w./+-]+?)(?:\[(?P<pid>\d+)\])?:\s*"
    r"(?P<body>.*)$"
)
# The body of a "real" Patroni record starts with an inner "YYYY-MM-DD
# HH:MM:SS,mmm LEVEL:" stamp; continuation lines (Traceback / File / frames /
# exception class) do not.
_PATRONI_INNER_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d+\s+(\w+):\s*(.*)$", re.DOTALL
)
_TRACEBACK_START = "Traceback (most recent call last):"

# Loose BSD syslog: "<Mon DD HH:MM:SS> <host> <rest>" with no constraint on the
# rest.  Used only after the strict handler for vendor lines (Juniper) that
# carry an extra slot token and a parenthesised module tag.
_SYSLOG_LOOSE_RE = re.compile(
    rf"^(?:\d+\s+)?"
    rf"((?:{_MONTHS})\s+\d{{1,2}}\s+\d{{2}}:\d{{2}}:\d{{2}})\s+"
    rf"(\S+)\s+"
    rf"(.+)$"
)
_LEADING_TOKEN_RE = re.compile(r"^([\w.+/-]+)")


def _time_of_day_datetime(hms: str, micro: int = 0) -> datetime | None:
    """Anchor a bare HH:MM:SS[.frac] wall clock to the epoch date so ordering
    within the day and time-of-day are preserved (no source date exists)."""
    try:
        h, m, s = (int(x) for x in hms.split(":"))
        return datetime(1970, 1, 1, h, m, s, micro, tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _icinga_entry(raw_line: str, line_no: int | str = 0) -> LogEntry | None:
    m = _ICINGA_RE.match(raw_line)
    if not m:
        return None
    body = (m.group("body") or "").strip()
    bot = m.group("bot")
    kind_m = _ICINGA_KIND_RE.match(body)
    # Only accept lines that are recognisably icinga: either carry an IRC bot
    # nick, or begin with an alert verb.  This keeps tcpdump / other HH:MM:SS
    # lines from being swallowed here.
    if not bot and not kind_m:
        return None
    ts_raw = m.group("ts")
    if "-" in ts_raw or "T" in ts_raw:
        dt = _parse_json_datetime(ts_raw)
    else:
        dt = _time_of_day_datetime(ts_raw)
    if dt is None:
        return None
    sev_m = _ICINGA_SEV_RE.search(body)
    if sev_m:
        level = _ICINGA_SEV_LEVEL.get(sev_m.group(1), "INFO")
    elif kind_m:
        level = _ICINGA_KIND_LEVEL.get(kind_m.group(1), "INFO")
    else:
        level = "INFO"
    component = bot or ""
    if not component:
        host_m = re.search(r"\bon (\S+) is\b", body) or re.search(r"\bHost (\S+)\b", body)
        component = host_m.group(1) if host_m else "icinga"
    try:
        return LogEntry(timestamp=dt, message=body or raw_line.strip(),
                        level=level, component=component)
    except Exception:
        return None


def _tcpdump_entry(raw_line: str, line_no: int | str = 0) -> LogEntry | None:
    m = _TCPDUMP_RE.match(raw_line)
    if not m:
        return None
    hms, _, frac = m.group("ts").partition(".")
    dt = _time_of_day_datetime(hms, int((frac + "000000")[:6]))
    if dt is None:
        return None
    body = m.group("body").strip()
    proto_m = _TCPDUMP_PROTO_RE.match(body)
    component = proto_m.group(1) if proto_m else "tcpdump"
    try:
        return LogEntry(timestamp=dt, message=body or raw_line.strip(),
                        level="INFO", component=component)
    except Exception:
        return None


def _patroni_entry(raw_line: str, line_no: int | str = 0) -> LogEntry | None:
    m = _PATRONI_RE.match(raw_line)
    if not m:
        return None
    try:
        dt = datetime.strptime(m.group("ts"), "%Y-%m-%d_%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    body = (m.group("body") or "").strip()
    level = "INFO"
    inner = _PATRONI_INNER_RE.match(body)
    if inner:
        lvl = inner.group(1).upper()
        if lvl == "WARN":
            lvl = "WARNING"
        if lvl in {"INFO", "WARNING", "ERROR", "CRITICAL", "FATAL", "DEBUG"}:
            level = lvl
        body = inner.group(2).strip() or body
    else:
        lvl_m = _LEVEL_RE.search(body)
        if lvl_m:
            level = lvl_m.group(1)
    try:
        return LogEntry(timestamp=dt, message=body or raw_line.strip(),
                        level=level, component=m.group("proc") or "",
                        pid=m.group("pid") or "")
    except Exception:
        return None


def _syslog_loose_entry(raw_line: str, line_no: int | str = 0) -> LogEntry | None:
    m = _SYSLOG_LOOSE_RE.match(raw_line)
    if not m:
        return None
    ts_raw, _host, rest = m.groups()
    ts = re.sub(r"\s+", " ", ts_raw)
    rest = rest.strip()
    lvl_m = _LEVEL_RE.search(rest)
    token_m = _LEADING_TOKEN_RE.match(rest)
    try:
        return LogEntry(
            timestamp=ts,
            message=rest or raw_line.strip(),
            level=lvl_m.group(1) if lvl_m else "INFO",
            component=token_m.group(1) if token_m else "",
        )
    except Exception:
        return None


def _try_json_object(text: str):
    try:
        obj = json.loads(text)
    except (ValueError, TypeError):
        return None
    return obj if isinstance(obj, dict) else None


def _json_entry(obj: dict, line_no: int | str = 0) -> LogEntry | None:
    """Map a decoded JSON log object onto the LogEntry schema."""
    if not isinstance(obj, dict):
        return None
    lower = {str(k).lower(): v for k, v in obj.items()}

    def pick(*keys):
        for k in keys:
            val = lower.get(k)
            if val not in (None, "", [], {}):
                return val
        return None

    dt = _parse_json_datetime(pick("time", "timestamp", "ts", "@timestamp", "datetime", "t"))
    if dt is None:
        idx = int(line_no) if str(line_no).isdigit() else 0
        dt = _ORDER_EPOCH + timedelta(seconds=idx)
    level = pick("level", "lvl", "severity", "levelname")
    level = str(level).upper() if level is not None else "INFO"
    msg = pick("msg", "message", "text", "event")
    err = pick("error", "err", "exception")
    parts = [str(p) for p in (msg, err) if p]
    message = "; ".join(dict.fromkeys(parts)) if parts else json.dumps(obj, ensure_ascii=True)
    component = pick("component", "logger", "service", "module", "caller", "name")
    code = pick("error_code", "code", "errno")
    trace = pick("trace_id", "traceid", "trace")
    request = pick("request_id", "requestid", "req_id")
    try:
        return LogEntry(
            timestamp=dt,
            message=message,
            level=level,
            component=str(component) if component else "",
            error_code=str(code) if code is not None else "",
            trace_id=str(trace) if trace else "",
            request_id=str(request) if request else "",
        )
    except Exception:
        return None


def _regex_fallback_entry(raw_line: str, line_no: int | str = 0) -> LogEntry | None:
    """Deterministic single-line extraction for lines the LLM dropped or
    mangled.  Tries, in order: ISO-prefixed, strict BSD syslog (optionally
    line-number prefixed), dmesg wall-clock, icinga alert stream, tcpdump
    capture, Patroni underscore-date, loose BSD syslog (vendor lines the strict
    handler can't fit, e.g. Juniper), self-contained JSON (JSONL), and dmesg
    uptime bracket.  Returns None when nothing fits, so the caller records a
    parse error instead.  New handlers run AFTER the strict ones so lines that
    already parse are untouched — the additions only recover previously dropped
    lines."""
    entry = (
        _iso_fallback_entry(raw_line)
        or _syslog_entry(raw_line, line_no)
        or _dmesg_wall_entry(raw_line, line_no)
        or _icinga_entry(raw_line, line_no)
        or _tcpdump_entry(raw_line, line_no)
        or _patroni_entry(raw_line, line_no)
        or _syslog_loose_entry(raw_line, line_no)
    )
    if entry is not None:
        return entry
    stripped = raw_line.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        obj = _try_json_object(stripped)
        if obj is not None:
            entry = _json_entry(obj, line_no)
            if entry is not None:
                return entry
    return _dmesg_uptime_entry(raw_line, line_no)


def _json_line_effect(text: str, in_str: bool, esc: bool) -> tuple[bool, bool, int, bool]:
    """How one physical line moves the brace scanner.

    Given the scanner state on entry (inside a string? pending escape?) return
    ``(in_str, esc, depth_delta, opened)`` on exit, where ``opened`` says
    whether a ``{`` outside any string was seen.  The depth delta does not
    depend on the depth on entry, which is what makes it cacheable per line.
    """
    if not text:
        return in_str, esc, 0, False
    if '"' not in text and "\\" not in text:
        # No quote and no escape: the string state cannot change, and at most
        # the first character is swallowed by an escape carried over from the
        # previous line.  Counting in C keeps the common case off the slow path.
        body = text[1:] if esc else text
        if in_str:
            return True, False, 0, False
        return False, False, body.count("{") - body.count("}"), "{" in body
    depth = 0
    opened = False
    for ch in text:
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if in_str:
            if ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
            opened = True
        elif ch == "}":
            depth -= 1
    return in_str, esc, depth, opened


def _json_span(indexed_lines: list[tuple[int, str]], start: int,
               cache: dict | None = None) -> int | None:
    """Number of consecutive lines from ``start`` that form one brace-balanced
    JSON object (respecting strings/escapes), or None if it never balances.

    ``cache`` (shared across calls on the same ``indexed_lines``) memoises the
    per-line scanner effect.  Without it, a file in which every line opens an
    object that never closes re-read every remaining character once per line:
    quadratic in file size, ~19 s of CPU for a 2 MB upload."""
    depth = 0
    in_str = False
    esc = False
    started = False
    for k in range(start, len(indexed_lines)):
        key = (k, in_str, esc)
        effect = cache.get(key) if cache is not None else None
        if effect is None:
            effect = _json_line_effect(indexed_lines[k][1], in_str, esc)
            if cache is not None:
                cache[key] = effect
        in_str, esc, delta, opened = effect
        depth += delta
        started = started or opened
        if started and depth <= 0:
            return k - start + 1
    return None


def deterministic_parse(indexed_lines: list[tuple[int, str]],
                        parse_errors: list[str] | None = None,
                        spans: list[list[int]] | None = None) -> list[LogEntry]:
    """LLM-free multi-format parser used as a batch/whole-file safety net when
    the model returns nothing usable.  Handles the single-line shapes plus two
    multi-line shapes: pretty-printed JSON objects spanning several physical
    lines, and kernel backtraces whose stack frames are collapsed into the
    preceding entry.  Timestamp-less lines degrade to a deterministic
    file-order timestamp, mirroring ``_assume_order_timestamp``.

    When ``spans`` is supplied it is filled, in lock-step with the returned
    entries, with the list of source line numbers each entry consumed (one
    element per entry).  Callers use it to tell which physical lines a
    collapsed entry folded in, so a whole-file backfill can skip blocks the
    LLM already parsed instead of re-expanding a collapsed traceback."""
    if parse_errors is None:
        parse_errors = []
    entries: list[LogEntry] = []
    track_spans = spans is not None

    def _emit(entry: LogEntry, line_nos: list[int]) -> None:
        entries.append(entry)
        if track_spans:
            spans.append(line_nos)

    i = 0
    n = len(indexed_lines)
    span_cache: dict = {}
    while i < n:
        line_no, raw = indexed_lines[i]
        stripped = raw.strip()
        start_i = i  # first index consumed by the entry emitted this iteration

        # (c) JSON object — possibly pretty-printed across several lines.
        if stripped.startswith("{"):
            span = _json_span(indexed_lines, i, span_cache)
            if span:
                block = "\n".join(indexed_lines[j][1] for j in range(i, i + span))
                obj = _try_json_object(block)
                if obj is not None:
                    entry = _json_entry(obj, line_no)
                    if entry is not None:
                        _emit(entry, [indexed_lines[j][0] for j in range(i, i + span)])
                    else:
                        parse_errors.append(f"line {line_no}: JSON object had no usable fields")
                    i += span
                    continue

        # (b) dmesg wall-clock, collapsing a following run of stack frames.
        if _DMESG_WALL_RE.match(raw):
            entry = _dmesg_wall_entry(raw, line_no)
            i += 1
            frames: list[str] = []
            while i < n:
                nxt = indexed_lines[i][1]
                nm = _DMESG_WALL_RE.match(nxt)
                if nm and _STACK_FRAME_RE.match(nm.group(2)):
                    frames.append(nm.group(2).strip())
                    i += 1
                else:
                    break
            if entry is not None:
                if frames:
                    entry = entry.model_copy(
                        update={"message": " ".join([entry.message, *frames]).strip()}
                    )
                _emit(entry, [indexed_lines[k][0] for k in range(start_i, i)])
            else:
                parse_errors.append(f"line {line_no}: dmesg line failed to normalise")
            continue

        # (d) Patroni underscore-date, collapsing a following Python traceback
        # (Traceback / File / frames / exception class) into the preceding
        # entry, mirroring the dmesg stack-frame collapsing above.  The block
        # runs until the next line that carries its own inner timestamp+level.
        if _PATRONI_RE.match(raw):
            entry = _patroni_entry(raw, line_no)
            i += 1
            frames: list[str] = []
            in_tb = False
            while i < n:
                nm = _PATRONI_RE.match(indexed_lines[i][1])
                if not nm:
                    break
                body = (nm.group("body") or "").strip()
                if _PATRONI_INNER_RE.match(body):
                    break  # a new real record starts here
                if body.startswith(_TRACEBACK_START):
                    in_tb = True
                if not in_tb:
                    break  # a non-traceback record keeps its own entry
                frames.append(body)
                i += 1
            if entry is not None:
                if frames:
                    entry = entry.model_copy(
                        update={"message": " ".join([entry.message, *frames]).strip()}
                    )
                _emit(entry, [indexed_lines[k][0] for k in range(start_i, i)])
            else:
                parse_errors.append(f"line {line_no}: patroni line failed to normalise")
            continue

        # (b) dmesg uptime bracket.
        if _DMESG_UPTIME_RE.match(raw):
            entry = _dmesg_uptime_entry(raw, line_no)
            if entry is not None:
                _emit(entry, [line_no])
            else:
                parse_errors.append(f"line {line_no}: dmesg uptime line failed to normalise")
            i += 1
            continue

        # (a) BSD syslog / ISO / other single-line shapes.
        entry = _regex_fallback_entry(raw, line_no)
        if entry is not None:
            _emit(entry, [line_no])
        elif not _TS_HINT_RE.search(raw):
            # Timestamp-less free-text line: degrade to file order rather than
            # dropping it, consistent with _assume_order_timestamp's policy.
            idx = int(line_no) if str(line_no).isdigit() else 0
            lvl_m = _LEVEL_RE.search(raw)
            try:
                _emit(LogEntry(
                    timestamp=_ORDER_EPOCH + timedelta(seconds=idx),
                    message=stripped,
                    level=lvl_m.group(1) if lvl_m else "INFO",
                ), [line_no])
                parse_errors.append(
                    f"line {line_no}: no timestamp in source; file-order timestamp assumed"
                )
            except Exception:
                parse_errors.append(f"line {line_no}: no deterministic format matched")
        else:
            parse_errors.append(
                f"line {line_no}: has timestamp but no deterministic format matched"
            )
        i += 1
    return entries


class LogParser:
    def __init__(self, model: str = OLLAMA_MODEL, timeout: float = OLLAMA_TIMEOUT, batch_size: int = 16):
        try:
            self.model = model
            self.timeout = timeout
            self.batch_size = batch_size
            # OLLAMA_HEADERS is empty unless credentials for an authenticated
            # endpoint (e.g. Modal proxy auth) are configured.
            self.ollama_async_client = ollama.AsyncClient(
                host=OLLAMA_HOST, timeout=timeout, headers=OLLAMA_HEADERS or None
            )
            # Deterministic decoding: temperature 0 + a fixed seed so a given
            # (model, prompt) always yields the same parse.  Without this the
            # set of incidents that parse drifts run-to-run and destabilises the
            # benchmark's sample size.
            self.ollama_options = ollama.Options(
                temperature=OLLAMA_PARSE_TEMPERATURE,
                seed=OLLAMA_PARSE_SEED,
                num_ctx=OLLAMA_NUM_CTX,
            )
            self.system_prompt = PARSER_SYSTEM_PROMPT
        except (ConnectionError, ConnectionRefusedError) as e:
            raise ConnectionError(
                f"Failed to connect to Ollama at {OLLAMA_HOST}. "
                f"Make sure the Ollama service is running and the model '{model}' is installed. "
                f"Error: {str(e)}"
            ) from e
        except Exception as e:
            # Pydantic config errors, missing env vars, etc. are NOT connection issues —
            # let them bubble as-is so callers don't get a misleading 503.
            raise RuntimeError(
                f"Failed to initialize LogParser. Error: {str(e)}"
            ) from e
        
    def parse_log_from_file(self, log_file: str) -> LogChain:
        """
        Parse log entries from a file for CLI/experiment callers.

        Production FastAPI routes use parse_log_async directly to avoid nesting
        asyncio.run inside the server event loop.
        """
        try:
            with open(log_file, "r", encoding="utf-8", errors="replace") as f:
                log_data = f.read()

            if not log_data.strip():
                raise ValueError("Empty log file")

            return self.parse_log(log_data)

        except ValueError:
            # Re-raise validation errors as-is
            raise
        except Exception as e:
            raise RuntimeError(f"Failed to parse log file: {str(e)}") from e

    def parse_log(self, log_data: str) -> LogChain:
        """Sync entry point — used by CLI/experiment scripts only.

        Raises RuntimeError if called from within a running event loop;
        production FastAPI code paths should use ``parse_log_async``
        directly to avoid nested asyncio.run.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            raise RuntimeError(
                "parse_log() cannot run inside an active event loop; "
                "use await parse_log_async(...) instead."
            )
        try:
            return asyncio.run(self.parse_log_async(log_data))
        except ValueError:
            raise
        except RuntimeError as exc:
            raise RuntimeError(f"Failed to parse log data: {exc}") from exc

    async def parse_log_async(
        self,
        log_data: str,
        progress_callback: Callable[[int, int], Awaitable[None]] | None = None,
        concurrency: int = 4,
        source_total_lines: int | None = None,
    ) -> LogChain:
        try:
            outcome = await self.parse_indexed_async(
                log_data,
                progress_callback=progress_callback,
                concurrency=concurrency,
                source_total_lines=source_total_lines,
            )
            log_entries = [entry for _, entry in outcome.indexed_entries]

            if not log_entries:
                raise ValueError("No valid log entries found after LLM processing")
            return LogChain(
                log_chain=log_entries,
                total_lines=outcome.total_lines,
                parsed_lines=len(log_entries),
                parse_errors=outcome.parse_errors,
            )
        except ValueError:
            raise
        except Exception as e:
            raise RuntimeError(f"Failed to parse log data: {str(e)}") from e

    async def parse_indexed_async(
        self,
        log_data: str,
        progress_callback: Callable[[int, int], Awaitable[None]] | None = None,
        concurrency: int = 4,
        source_total_lines: int | None = None,
    ) -> ParseOutcome:
        """Parse and keep each entry tied to its source line.

        ``parse_log_async`` is this plus flattening into a ``LogChain``; the
        entries, their order and the ``parse_errors`` text are identical.  The
        extra detail (line numbers, the lines themselves, and what the LLM-free
        handlers alone make of each line) is what lets a caller check the
        model's output against the source instead of trusting it.
        """
        if not log_data:
            raise ValueError("Empty log data provided")

        log_data_split = log_data.split("\n")
        total_lines = source_total_lines if source_total_lines is not None else len(log_data_split)
        logger.info("[◆] Processing %d log lines", total_lines)

        parse_errors: list[str] = []
        non_empty_logs = []
        for idx, log in enumerate(log_data_split, 1):
            stripped = log.strip()
            if not stripped:
                continue
            if len(stripped) > 4096:
                parse_errors.append(f"line {idx}: line too long, truncated to 4096 chars")
                stripped = stripped[:4096]
            non_empty_logs.append((idx, stripped))
        batches = [non_empty_logs[i : i + self.batch_size] for i in range(0, len(non_empty_logs), self.batch_size)]
        logger.info("[◆] Processing %d batches (batch_size=%d)", len(batches), self.batch_size)

        semaphore = asyncio.Semaphore(concurrency)
        parsed_batches: list[list[tuple[int, LogEntry]]] = [list() for _ in batches]
        # Source line numbers that produced an entry (LLM, per-line fallback,
        # or salvage). Any non-empty line NOT in this set is backfilled below.
        covered_lines: set[int] = set()
        processed = 0

        async def _process_batch(batch_idx: int, batch: list[tuple[int, str]]) -> None:
            nonlocal processed
            async with semaphore:
                try:
                    parsed_batches[batch_idx] = await self._extract_batch_by_llm_async(
                        batch,
                        parse_errors=parse_errors,
                        covered_lines=covered_lines,
                    )
                except Exception as e:
                    logger.error("  [✗] Failed batch %d parse: %s: %s", batch_idx + 1, type(e).__name__, e)
                    parse_errors.append(
                        f"batch {batch_idx + 1} (line {batch[0][0]}): "
                        f"LLM parse failed ({type(e).__name__}: {e})"
                    )
                    # Salvage the batch deterministically instead of dropping
                    # it — otherwise a transient LLM/network error (or the LLM
                    # being unavailable) silently discards the whole incident.
                    parsed_batches[batch_idx] = self._deterministic_salvage(
                        batch, parse_errors, covered_lines, f"LLM error {type(e).__name__}"
                    )
                finally:
                    processed += 1
                    if progress_callback:
                        await progress_callback(processed, len(batches))

        await asyncio.gather(*[_process_batch(i, batch) for i, batch in enumerate(batches)])
        indexed_entries: list[tuple[int, LogEntry]] = [
            pair for batch in parsed_batches for pair in batch
        ]

        # Whole-file deterministic backfill. The LLM parses what it can; the
        # deterministic layer catches the rest. Re-parse the full input with
        # the LLM-free handlers and add only entries whose source lines the
        # LLM never covered. The disjoint check keeps a collapsed JSON object
        # or traceback whole: if the LLM parsed any of its lines the block is
        # skipped (never re-expanded), and a line the LLM handled is never
        # duplicated. No line a deterministic handler can read is dropped.
        #
        # Runs in a worker thread: it is pure CPU over the whole input, and
        # inside an event loop it would stall every other request meanwhile.
        backfill_errors: list[str] = []
        det_spans: list[list[int]] = []
        det_entries = await asyncio.to_thread(
            deterministic_parse, non_empty_logs, backfill_errors, det_spans
        )
        recovered = 0
        for entry, span in zip(det_entries, det_spans):
            if covered_lines.isdisjoint(span):
                indexed_entries.append((span[0] if span else 0, entry))
                recovered += 1
        if recovered:
            parse_errors.append(
                f"deterministic backfill recovered {recovered} line(s)/block(s) "
                f"the LLM produced no entry for"
            )

        # Merge in source order (chronological for append-only logs, and the
        # order deterministic_parse itself emits). Stable + unique line keys
        # keep the output identical run-to-run and leave already-complete
        # incidents byte-for-byte unchanged when nothing is backfilled.
        indexed_entries.sort(key=lambda pair: pair[0])
        return ParseOutcome(
            indexed_entries=indexed_entries,
            parse_errors=parse_errors,
            total_lines=total_lines,
            indexed_lines=non_empty_logs,
            deterministic={
                span[0]: (entry, span) for entry, span in zip(det_entries, det_spans) if span
            },
        )

    def _deterministic_salvage(
        self,
        indexed_batch: list[tuple[int, str]],
        parse_errors: list[str],
        covered_lines: set[int],
        reason: str,
    ) -> list[tuple[int, LogEntry]]:
        """Run the LLM-free multi-format parser over a batch the model could
        not usefully parse, and note how many lines it recovered.

        Every line in the batch is marked ``covered`` regardless of whether it
        yielded an entry: ``deterministic_parse`` already accounts for each line
        (as an entry, a collapsed continuation of one, or a recorded error), so
        the whole-file backfill must not reprocess — and risk re-expanding — any
        of them."""
        spans: list[list[int]] = []
        entries = deterministic_parse(indexed_batch, parse_errors, spans=spans)
        for line_no, _ in indexed_batch:
            covered_lines.add(line_no)
        if entries:
            parse_errors.append(
                f"batch starting line {indexed_batch[0][0]}: {reason}; "
                f"deterministic fallback recovered {len(entries)}/{len(indexed_batch)} lines"
            )
        return [
            (span[0] if span else indexed_batch[0][0], entry)
            for entry, span in zip(entries, spans)
        ]

    def _entry_from_llm_item(
        self,
        item,
        raw_line: str,
        line_no: int,
        parse_errors: list[str],
    ) -> LogEntry | None:
        """Validate one LLM output item against its source line, returning a
        usable ``LogEntry`` or ``None``.  Invalid items are rejected; an item
        whose message was invented (low overlap with the source) is replaced by
        the deterministic single-line fallback when one fits.  ``None`` means
        the caller should backfill the line deterministically."""
        try:
            item = _assume_order_timestamp(item, raw_line, line_no, parse_errors)
            entry = LogEntry.model_validate(item)
        except Exception as exc:
            logger.error("  [✗] Invalid parsed item for line %s: %s", line_no, exc)
            parse_errors.append(f"line {line_no}: invalid LLM item ({exc})")
            return None
        # Contamination guard: a parsed message whose words don't appear in its
        # source line was invented by the model. Recover deterministically.
        if _message_overlap(entry.message, raw_line) < 0.34:
            fallback = _regex_fallback_entry(raw_line, line_no)
            if fallback is not None:
                parse_errors.append(
                    f"line {line_no}: LLM message did not match source; regex fallback used"
                )
                return fallback
            parse_errors.append(
                f"line {line_no}: LLM message did not match source and no fallback fit"
            )
            return None
        logger.debug("  [✓] Parsed line %s: %s - %s...", line_no, entry.level, entry.message[:50])
        return entry

    async def _extract_batch_by_llm_async(
        self,
        indexed_batch: list[tuple[int, str]],
        parse_errors: list[str],
        covered_lines: set[int],
    ) -> list[tuple[int, LogEntry]]:
        lines = [line for _, line in indexed_batch]
        prompt = parser_batch_prompt(lines)
        response = await self.ollama_async_client.generate(
            model=self.model,
            prompt=prompt,
            system=self.system_prompt,
            options=self.ollama_options,
            format="json",
        )

        llm_text = response_text(response)
        if not llm_text:
            raise ValueError("Empty response from language model for batch")

        parsed = json.loads(llm_text)
        # Small models under format="json" strongly prefer a top-level object;
        # the prompt asks for {"entries": [...]} to work with that bias, but a
        # bare array (or any single-key object wrapping an array) is accepted.
        if isinstance(parsed, dict):
            if isinstance(parsed.get("entries"), list):
                parsed = parsed["entries"]
            elif len(parsed) == 1 and isinstance(next(iter(parsed.values())), list):
                parsed = next(iter(parsed.values()))
        if not isinstance(parsed, list):
            raise ValueError("Batch response is not a JSON array")

        # Walk the INPUT lines (not the LLM output), pairing each with the
        # positionally-aligned LLM item when one exists.  A line whose LLM item
        # is missing (the model returned fewer items), invalid, or an invented
        # message is backfilled from the same deterministic single-line handlers
        # — so no readable line is dropped just because the LLM omitted or
        # mangled it.  Lines that yield an entry are marked covered; anything
        # still unrecovered is left for the whole-file deterministic backfill.
        pairs: list[tuple[int, LogEntry]] = []
        for i, (line_no, raw_line) in enumerate(indexed_batch):
            entry: LogEntry | None = None
            if i < len(parsed):
                entry = self._entry_from_llm_item(parsed[i], raw_line, line_no, parse_errors)
            if entry is None:
                fallback = _regex_fallback_entry(raw_line, line_no)
                if fallback is not None:
                    reason = "LLM omitted output item" if i >= len(parsed) else "LLM item unusable"
                    parse_errors.append(f"line {line_no}: {reason}; regex fallback used")
                    entry = fallback
                elif i >= len(parsed):
                    parse_errors.append(f"line {line_no}: LLM omitted output item")
            if entry is not None:
                pairs.append((line_no, entry))
                covered_lines.add(line_no)
        if len(parsed) > len(indexed_batch):
            for extra_idx in range(len(indexed_batch), len(parsed)):
                parse_errors.append(
                    f"line ?: extra LLM output item at batch index {extra_idx}"
                )
        # When the model produced nothing usable for the whole batch (empty /
        # misaligned / all-invalid output), fall back to the deterministic
        # multi-format parser so alien formats still yield >=1 entry.  Batches
        # the LLM parsed fine are left untouched.
        if not pairs:
            return self._deterministic_salvage(
                indexed_batch, parse_errors, covered_lines, "LLM produced no usable entries"
            )
        return pairs
