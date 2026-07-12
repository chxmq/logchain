"""Unit tests for the deterministic multi-format fallback in log_parser.

These exercise the LLM-free path only (no Ollama required): the single-line
dispatcher ``_regex_fallback_entry`` and the multi-line-aware
``deterministic_parse``.  Sample lines are taken verbatim from the four real
incidents whose formats the LLM path used to drop (212/222/244/245).
"""
from datetime import timezone
from pathlib import Path

import pytest

from app.log_parser import (
    deterministic_parse,
    _regex_fallback_entry,
    _syslog_entry,
    _dmesg_wall_entry,
    _dmesg_uptime_entry,
    _json_entry,
    _try_json_object,
)

REAL_INCIDENTS = Path(__file__).resolve().parents[3] / "research/data/real_incidents"


def _index(*lines: str):
    return [(i, ln) for i, ln in enumerate(lines, 1)]


# ---------------------------------------------------------------------------
# (a) BSD syslog — with and without a leading line number
# ---------------------------------------------------------------------------

def test_syslog_line_numbered_kernel():
    # incident_212, line 1: leading line number must be stripped.
    raw = "867 Aug 6 20:29:51 helium kernel: [2422180.176691] ip6_tables: (C) 2000-2006 Netfilter Core Team"
    e = _syslog_entry(raw)
    assert e is not None
    assert e.component == "kernel"
    assert e.pid == ""
    assert e.timestamp.month == 8 and e.timestamp.day == 6
    assert e.timestamp.hour == 20 and e.timestamp.minute == 29
    assert "ip6_tables" in e.message
    assert "867" not in e.message  # line number stripped, not in message


def test_syslog_with_pid():
    # incident_212, line 4: proc[pid] form.
    raw = "870 Aug 6 20:29:52 helium puppet-agent[10048]: (/Stage[main]/Ferm/Service[ferm]) Failed to call refresh"
    e = _syslog_entry(raw)
    assert e is not None
    assert e.component == "puppet-agent"
    assert e.pid == "10048"
    assert "Failed to call refresh" in e.message


def test_syslog_no_line_number_double_space_day():
    # incident_212, line 7: no leading number, day padded with two spaces.
    raw = "Aug  6 20:30:32 helium kernel: [2422220.736092] nf_conntrack: table full, dropping packet."
    e = _syslog_entry(raw)
    assert e is not None
    assert e.component == "kernel"
    assert e.timestamp.day == 6 and e.timestamp.minute == 30
    assert "nf_conntrack" in e.message


def test_syslog_plain_bsd_with_bracket_pid():
    # incident_245, line 1: ordinary BSD syslog with proc[pid].
    raw = ("Dec 13 18:59:01 fritz bundle[588687]: [2eae54f0-292d-488e-8fdd-5c35873676c0] "
           "Redis::CommandError (MISCONF Redis is configured to save RDB snapshots)")
    e = _syslog_entry(raw)
    assert e is not None
    assert e.component == "bundle"
    assert e.pid == "588687"
    assert e.timestamp.month == 12 and e.timestamp.day == 13
    assert "Redis::CommandError" in e.message


# ---------------------------------------------------------------------------
# (b) dmesg — wall-clock, uptime bracket, and stack-frame collapsing
# ---------------------------------------------------------------------------

def test_dmesg_wall_clock():
    # incident_222, line 1.
    raw = "[Mon Jul  2 02:15:06 2018] hv_utils: Heartbeat IC version 3.0"
    e = _dmesg_wall_entry(raw)
    assert e is not None
    assert e.timestamp.year == 2018 and e.timestamp.month == 7 and e.timestamp.day == 2
    assert e.timestamp.tzinfo is not None
    assert e.component == "hv_utils"
    assert e.message == "Heartbeat IC version 3.0"


def test_dmesg_leading_level_stripped():
    raw = "[Mon Jul  2 02:44:01 2018] INFO: rcu_sched detected stalls on CPUs/tasks:"
    e = _dmesg_wall_entry(raw)
    assert e is not None
    assert e.level == "INFO"
    assert e.message.startswith("rcu_sched detected stalls")


def test_dmesg_uptime_bracket_gets_file_order_timestamp():
    raw = "[   14.123456] usb 1-1: new high-speed USB device number 2"
    e = _dmesg_uptime_entry(raw, line_no=5)
    assert e is not None
    # No wall clock in an uptime bracket -> deterministic file-order timestamp.
    assert e.timestamp.year == 1970
    assert e.timestamp.second == 5
    assert "new high-speed USB device" in e.message


def test_dmesg_stack_frames_collapse_into_one_entry():
    # incident_222 Call Trace block: a "Call Trace:" line followed by frames.
    lines = _index(
        "[Mon Jul  2 02:44:01 2018] Call Trace:",
        "[Mon Jul  2 02:44:01 2018]  __schedule+0x3b9/0x8f0",
        "[Mon Jul  2 02:44:01 2018]  schedule+0x36/0x80",
        "[Mon Jul  2 02:44:01 2018]  ? del_timer_sync+0x50/0x50",
        "[Mon Jul  2 02:44:01 2018]  ret_from_fork+0x25/0x30",
        "[Mon Jul  2 02:47:01 2018] INFO: rcu_sched detected stalls on CPUs/tasks:",
    )
    entries = deterministic_parse(lines, [])
    # 5 trace lines collapse to 1 entry; the trailing INFO line is separate.
    assert len(entries) == 2
    trace = entries[0]
    assert trace.message.startswith("Call Trace:")
    assert "__schedule+0x3b9/0x8f0" in trace.message
    assert "ret_from_fork+0x25/0x30" in trace.message
    assert entries[1].message.startswith("rcu_sched detected stalls")


# ---------------------------------------------------------------------------
# (c) JSON application logs — single-line JSONL and multi-line pretty objects
# ---------------------------------------------------------------------------

def test_json_single_line_object():
    raw = '{"time":"2026-04-03T22:16:07.944910324Z","level":"ERROR","msg":"boom","trace_id":"t-1"}'
    obj = _try_json_object(raw)
    assert obj is not None
    e = _json_entry(obj)
    assert e is not None
    assert e.level == "ERROR"
    assert e.message.startswith("boom")
    assert e.trace_id == "t-1"
    assert e.timestamp.year == 2026 and e.timestamp.tzinfo is not None
    # Nanosecond precision is truncated to microseconds cleanly.
    assert e.timestamp.microsecond == 944910


def test_json_multiline_pretty_object_reassembled():
    # incident_244: a single pretty-printed object spread across 7 lines.
    lines = _index(
        "{",
        '  "time": "2026-04-03T22:16:07.944910324Z",',
        '  "level": "ERROR",',
        '  "msg": "failed to set post cache item",',
        '  "uri": "at://did:plc:mhvcx2z27zq2jtb3i7f5beb7/app.bsky.feed.post/3mim4uloar22m",',
        '  "error": "dial tcp 127.32.0.1:0->127.0.0.1:11211: bind: address already in use"',
        "}",
    )
    entries = deterministic_parse(lines, [])
    assert len(entries) == 1
    e = entries[0]
    assert e.level == "ERROR"
    assert "failed to set post cache item" in e.message
    # The `error` field is folded into the message so the failure detail survives.
    assert "address already in use" in e.message


# ---------------------------------------------------------------------------
# Per-entry line-number spans (used by the whole-file LLM backfill to skip
# blocks the model already parsed instead of re-expanding collapsed ones)
# ---------------------------------------------------------------------------

def test_spans_align_one_per_entry_single_line():
    lines = _index(
        "Dec 13 18:59:01 fritz bundle[1]: hello",
        "[   20.409287] SQUASHFS error: boom",
    )
    spans: list[list[int]] = []
    entries = deterministic_parse(lines, [], spans=spans)
    assert len(spans) == len(entries) == 2
    # Each single-line entry consumed exactly its own source line number.
    assert spans == [[1], [2]]


def test_spans_cover_every_line_of_a_collapsed_json_block():
    # A pretty-printed JSON object collapses to ONE entry whose span lists all
    # seven physical line numbers — so a backfill can tell the whole block is
    # already accounted for and must not be re-expanded.
    lines = _index(
        "{",
        '  "time": "2026-04-03T22:16:07Z",',
        '  "level": "ERROR",',
        '  "msg": "boom",',
        '  "uri": "x",',
        '  "error": "y"',
        "}",
    )
    spans: list[list[int]] = []
    entries = deterministic_parse(lines, [], spans=spans)
    assert len(entries) == 1
    assert spans == [[1, 2, 3, 4, 5, 6, 7]]


def test_spans_cover_collapsed_dmesg_backtrace():
    lines = _index(
        "[Mon Jul  2 02:44:01 2018] Call Trace:",
        "[Mon Jul  2 02:44:01 2018]  __schedule+0x3b9/0x8f0",
        "[Mon Jul  2 02:44:01 2018]  schedule+0x36/0x80",
        "[Mon Jul  2 02:47:01 2018] INFO: rcu_sched detected stalls",
    )
    spans: list[list[int]] = []
    entries = deterministic_parse(lines, [], spans=spans)
    assert len(entries) == 2
    # 3 backtrace lines fold into entry 0; the trailing INFO line stands alone.
    assert spans == [[1, 2, 3], [4]]


# ---------------------------------------------------------------------------
# Single-line dispatcher + ISO regression
# ---------------------------------------------------------------------------

def test_regex_fallback_dispatch_across_formats():
    syslog = _regex_fallback_entry("Dec 13 18:59:01 fritz bundle[1]: hello")
    dmesg = _regex_fallback_entry("[Mon Jul  2 02:15:06 2018] hv_utils: hi")
    jsonl = _regex_fallback_entry('{"time":"2026-01-01T00:00:00Z","level":"WARN","msg":"x"}')
    assert syslog is not None and syslog.component == "bundle"
    assert dmesg is not None and dmesg.component == "hv_utils"
    assert jsonl is not None and jsonl.level == "WARN"


def test_iso_format_still_handled():
    # Regression: the original ISO path must be unchanged.
    raw = "2023-01-01T00:00:00Z [ERROR] db-service: Connection pool exhausted trace_id=req-abc123"
    e = _regex_fallback_entry(raw)
    assert e is not None
    assert e.level == "ERROR"
    assert e.component == "db-service"
    assert e.trace_id == "req-abc123"
    assert "Connection pool exhausted" in e.message


def test_unrecognized_timestampless_line_degrades_to_file_order():
    lines = _index("Monitor is DOWN: hachyderm streaming")
    errs = []
    entries = deterministic_parse(lines, errs)
    assert len(entries) == 1
    assert entries[0].timestamp.year == 1970  # file-order fallback
    assert any("file-order timestamp assumed" in e for e in errs)


# ---------------------------------------------------------------------------
# End-to-end over the real incident files (LLM-free)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("incident", ["incident_212", "incident_222", "incident_244", "incident_245"])
def test_real_incident_yields_entries_without_llm(incident):
    path = REAL_INCIDENTS / incident / "logs.txt"
    if not path.exists():
        pytest.skip(f"{path} not present")
    raw = path.read_text(encoding="utf-8", errors="replace")
    indexed = [(i, ln.strip()) for i, ln in enumerate(raw.split("\n"), 1) if ln.strip()]
    entries = deterministic_parse(indexed, [])
    assert len(entries) >= 1, f"{incident} produced no entries"
    # Every entry must carry a tz-aware timestamp (graph sorting requires it).
    for e in entries:
        assert e.timestamp.tzinfo is not None


def test_incident_222_collapses_backtrace_from_file():
    path = REAL_INCIDENTS / "incident_222" / "logs.txt"
    if not path.exists():
        pytest.skip("incident_222 not present")
    raw = path.read_text(encoding="utf-8", errors="replace")
    indexed = [(i, ln.strip()) for i, ln in enumerate(raw.split("\n"), 1) if ln.strip()]
    entries = deterministic_parse(indexed, [])
    # 34 dmesg lines but the 11-line Call Trace block collapses, so fewer entries.
    assert len(entries) < len(indexed)
    call_traces = [e for e in entries if e.message.startswith("Call Trace:")]
    assert len(call_traces) == 1
    assert "ret_from_fork+0x25/0x30" in call_traces[0].message


# ---------------------------------------------------------------------------
# Determinism knobs
# ---------------------------------------------------------------------------

def test_parser_uses_zero_temperature_and_fixed_seed():
    from app.config import OLLAMA_PARSE_TEMPERATURE, OLLAMA_PARSE_SEED
    from app.log_parser import LogParser
    assert OLLAMA_PARSE_TEMPERATURE == 0.0
    parser = LogParser()
    assert parser.ollama_options.temperature == 0.0
    assert parser.ollama_options.seed == OLLAMA_PARSE_SEED
