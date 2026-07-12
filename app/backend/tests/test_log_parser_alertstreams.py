"""Unit tests for the alert-stream / packet-capture / vendor deterministic
fallback handlers in log_parser (LLM-free path only, no Ollama required).

Sample lines are taken verbatim from the real incidents whose formats the LLM
path used to drop entirely:
  - icinga IRC alert stream   -> incidents 206, 209, 213, 218
  - tcpdump packet capture    -> incident 201
  - Patroni underscore-date + Python traceback -> incident 226
  - Juniper router syslog      -> incident 217
"""
from pathlib import Path

import pytest

from app.log_parser import (
    deterministic_parse,
    _regex_fallback_entry,
    _icinga_entry,
    _tcpdump_entry,
    _patroni_entry,
    _syslog_loose_entry,
    _syslog_entry,
)

REAL_INCIDENTS = Path(__file__).resolve().parents[3] / "research/data/real_incidents"


def _index(*lines: str):
    return [(i, ln) for i, ln in enumerate(lines, 1)]


# ---------------------------------------------------------------------------
# icinga IRC alert stream (incidents 206 / 209 / 213 / 218)
# ---------------------------------------------------------------------------

def test_icinga_bare_time_problem_critical():
    # incident_206, line 2: "HH:MM:SS <icinga-wm> PROBLEM - ... is CRITICAL: ..."
    raw = ("18:42:08 <icinga-wm> PROBLEM - PyBal backends health check on lvs1015 is "
           "CRITICAL: PYBAL CRITICAL - sessionstore_8081 https://wikitech.wikimedia.org/wiki/PyBal")
    e = _icinga_entry(raw)
    assert e is not None
    assert e.level == "ERROR"                 # PROBLEM / is CRITICAL -> ERROR
    assert e.component == "icinga-wm"         # IRC bot nick
    # No source date: time-of-day anchored to the epoch date, tz-aware.
    assert e.timestamp.year == 1970 and e.timestamp.tzinfo is not None
    assert e.timestamp.hour == 18 and e.timestamp.minute == 42 and e.timestamp.second == 8
    assert "PyBal backends health check" in e.message


def test_icinga_tab_recovery_ok_is_info():
    # incident_209: tab after the bot nick, RECOVERY / is OK -> INFO.
    raw = ("11:17:01 <icinga-wm>\t RECOVERY - MariaDB Slave Lag: s5 on db1110 is OK: "
           "OK slave_sql_lag Replication lag: 59.86 seconds")
    e = _icinga_entry(raw)
    assert e is not None
    assert e.level == "INFO"
    assert e.component == "icinga-wm"
    assert e.timestamp.hour == 11 and e.timestamp.minute == 17


def test_icinga_bracketed_time_host_down_is_error():
    # incident_213: bracketed "[HH:MM:SS]" time; "is DOWN" -> ERROR.
    raw = "[17:01:22] <icinga-wm>\t PROBLEM - Host cp2036 is DOWN: PING CRITICAL - Packet loss = 100%"
    e = _icinga_entry(raw)
    assert e is not None
    assert e.level == "ERROR"
    assert e.component == "icinga-wm"
    assert e.timestamp.hour == 17 and e.timestamp.minute == 1 and e.timestamp.second == 22
    assert "Host cp2036 is DOWN" in e.message


def test_icinga_bracketed_iso_no_bot_uses_host_component():
    # incident_218: bracketed full ISO timestamp, no bot nick.
    raw = ("[2015-12-14T11:03:44Z] PROBLEM - mathoid endpoints health on sca1001 is "
           "CRITICAL: / is CRITICAL: Could not fetch url")
    e = _icinga_entry(raw)
    assert e is not None
    assert e.level == "ERROR"
    # Real ISO timestamp is preserved (not epoch-anchored).
    assert e.timestamp.year == 2015 and e.timestamp.month == 12 and e.timestamp.day == 14
    assert e.timestamp.tzinfo is not None
    # No bot -> component falls back to the parsed host/service.
    assert e.component == "sca1001"


def test_icinga_iso_recovery_ok_is_info():
    raw = "[2015-12-14T12:25:33Z] RECOVERY - mathoid endpoints health on sca1002 is OK: All endpoints are healthy"
    e = _icinga_entry(raw)
    assert e is not None
    assert e.level == "INFO"
    assert e.timestamp.year == 2015


def test_icinga_continuation_line_without_verb_is_info():
    # incident_206 wrapped continuation: bot present, no PROBLEM/RECOVERY verb.
    raw = "18:43:18 <icinga-wm> org/wiki/Event_Platform/EventGate"
    e = _icinga_entry(raw)
    assert e is not None
    assert e.level == "INFO"
    assert e.component == "icinga-wm"


def test_icinga_rejects_non_icinga_hhmmss_line():
    # A bare HH:MM:SS line with neither bot nor alert verb must NOT be claimed
    # by the icinga handler (so tcpdump etc. reach their own handler).
    assert _icinga_entry("18:09:09.252168 IP a > b: detail") is None
    assert _icinga_entry("12:00:00 some random text without a verb") is None


# ---------------------------------------------------------------------------
# tcpdump packet capture (incident 201)
# ---------------------------------------------------------------------------

def test_tcpdump_dns_query_line():
    # incident_201, line 1: "HH:MM:SS.micros IP src > dst: detail".
    raw = ("18:09:09.252168 IP tcpdump-1565114940-8h4g5.36319 > "
           "kube-dns.kube-system.svc.cluster.local.domain: 10118+ AAAA? sample-svc. (84)")
    e = _tcpdump_entry(raw)
    assert e is not None
    assert e.level == "INFO"
    assert e.component == "IP"
    assert e.timestamp.year == 1970 and e.timestamp.tzinfo is not None
    assert e.timestamp.hour == 18 and e.timestamp.minute == 9 and e.timestamp.second == 9
    assert e.timestamp.microsecond == 252168      # sub-second precision preserved
    assert "AAAA?" in e.message


def test_tcpdump_via_dispatcher_not_swallowed_by_icinga():
    raw = ("18:09:09.277656 IP kube-dns.kube-system.svc.cluster.local.domain > "
           "tcpdump-1565114940-8h4g5.36319: 10118 NXDomain*- 0/1/0 (177)")
    e = _regex_fallback_entry(raw)
    assert e is not None
    assert e.component == "IP"
    assert "NXDomain" in e.message


# ---------------------------------------------------------------------------
# Patroni underscore-date + Python traceback collapsing (incident 226)
# ---------------------------------------------------------------------------

def test_patroni_underscore_date_error_line():
    raw = "2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:  2018-12-30 13:07:08,631 ERROR: touch_member"
    e = _patroni_entry(raw)
    assert e is not None
    assert e.level == "ERROR"                 # inner level extracted
    assert e.component == "patroni"
    assert e.pid == "43008"
    # Underscore date parsed correctly.
    assert e.timestamp.year == 2018 and e.timestamp.month == 12 and e.timestamp.day == 30
    assert e.timestamp.hour == 13 and e.timestamp.minute == 7 and e.timestamp.second == 8
    assert e.timestamp.tzinfo is not None
    assert e.message == "touch_member"        # inner timestamp+level stripped


def test_patroni_info_and_warning_levels():
    info = _patroni_entry(
        "2018-12-30_13:07:17 patroni-01-db-gprd patroni[43008]:  2018-12-30 13:07:17,562 INFO: Could not take out TTL lock"
    )
    warn = _patroni_entry(
        "2018-12-30_13:07:34 patroni-01-db-gprd patroni[43008]:  2018-12-30 13:07:34,477 WARNING: Loop time exceeded, rescheduling immediately."
    )
    assert info is not None and info.level == "INFO"
    assert warn is not None and warn.level == "WARNING"


def test_patroni_traceback_collapses_into_preceding_entry():
    # incident_226 lines 1-12: ERROR line + Python traceback, then a new INFO.
    lines = _index(
        "2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:  2018-12-30 13:07:08,631 ERROR: touch_member",
        "2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:  Traceback (most recent call last):",
        '2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:    File "/opt/patroni/lib/python3.5/site-packages/patroni/dcs/consul.py", line 358, in touch_member',
        "2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:      self._client.kv.put(self.member_path, json.dumps(data))",
        "2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:  patroni.dcs.consul.ConsulInternalError: 500 rpc error making call",
        "2018-12-30_13:07:17 patroni-01-db-gprd patroni[43008]:  2018-12-30 13:07:17,562 INFO: Could not take out TTL lock",
    )
    entries = deterministic_parse(lines, [])
    # The 4 traceback continuation lines collapse into the ERROR entry; the
    # trailing INFO line stays separate.
    assert len(entries) == 2
    err = entries[0]
    assert err.level == "ERROR"
    assert err.message.startswith("touch_member")
    assert "Traceback (most recent call last):" in err.message
    assert "ConsulInternalError" in err.message
    assert entries[1].level == "INFO"
    assert entries[1].message.startswith("Could not take out TTL lock")


def test_patroni_non_traceback_line_stays_its_own_entry():
    # A no-inner-timestamp line that is NOT a traceback must remain a distinct
    # entry (only Python tracebacks collapse).
    lines = _index(
        "2018-12-30_13:07:34 patroni-01-db-gprd patroni[43008]:  2018-12-30 13:07:34,657 INFO: postmaster pid=17607",
        "2018-12-30_13:07:34 patroni-01-db-gprd patroni[43008]:  localhost:5432 - no response",
    )
    entries = deterministic_parse(lines, [])
    assert len(entries) == 2
    assert entries[1].message.startswith("localhost:5432 - no response")


# ---------------------------------------------------------------------------
# Juniper router syslog (incident 217) — the strict handler can't fit it,
# the loose handler recovers it.
# ---------------------------------------------------------------------------

def test_juniper_strict_syslog_misses_but_loose_recovers():
    raw = ("Apr 25 17:32:42 cr2-eqord fpc0 MQSS(0): CHMAC0: Detected Ethernet MAC "
           "Remote Fault Delta Event for Port 5 (xe-0/1/5)")
    # Root cause: extra slot token + parenthesised module tag -> strict fails.
    assert _syslog_entry(raw) is None
    e = _syslog_loose_entry(raw)
    assert e is not None
    assert e.component == "fpc0"              # leading slot token
    assert e.timestamp.month == 4 and e.timestamp.day == 25
    assert e.timestamp.hour == 17 and e.timestamp.minute == 32
    assert e.timestamp.tzinfo is not None
    assert "MQSS(0): CHMAC0: Detected Ethernet MAC Remote Fault" in e.message


def test_juniper_via_dispatcher():
    raw = ("Apr 26 05:11:57 cr2-eqord fpc0 MQSS(0): CHMAC0: Detected Ethernet MAC "
           "Local Fault Delta Event for Port 0 (xe-0/1/0)")
    e = _regex_fallback_entry(raw)
    assert e is not None
    assert "Local Fault" in e.message


def test_loose_syslog_does_not_shadow_strict_syslog():
    # Regression: an ordinary BSD syslog line still parses via the STRICT
    # handler (tag/pid extracted), unaffected by the loose fallback.
    raw = "Dec 13 18:59:01 fritz bundle[588687]: Redis::CommandError (MISCONF)"
    e = _regex_fallback_entry(raw)
    assert e is not None
    assert e.component == "bundle" and e.pid == "588687"


# ---------------------------------------------------------------------------
# End-to-end over the real incident files (LLM-free)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "incident,min_entries",
    [
        ("incident_201", 20),   # tcpdump
        ("incident_206", 70),   # icinga bare-time
        ("incident_209", 15),   # icinga tab
        ("incident_213", 8),    # icinga bracketed time
        ("incident_217", 5),    # Juniper syslog
        ("incident_218", 4),    # icinga bracketed ISO
        ("incident_226", 30),   # Patroni + tracebacks (collapsed)
    ],
)
def test_real_incident_yields_entries_without_llm(incident, min_entries):
    path = REAL_INCIDENTS / incident / "logs.txt"
    if not path.exists():
        pytest.skip(f"{path} not present")
    raw = path.read_text(encoding="utf-8", errors="replace")
    indexed = [(i, ln.strip()) for i, ln in enumerate(raw.split("\n"), 1) if ln.strip()]
    entries = deterministic_parse(indexed, [])
    assert len(entries) >= min_entries, f"{incident}: got {len(entries)} entries"
    for e in entries:
        assert e.timestamp.tzinfo is not None  # graph sorting requires tz-aware


def test_incident_226_collapses_tracebacks_from_file():
    path = REAL_INCIDENTS / "incident_226" / "logs.txt"
    if not path.exists():
        pytest.skip("incident_226 not present")
    raw = path.read_text(encoding="utf-8", errors="replace")
    indexed = [(i, ln.strip()) for i, ln in enumerate(raw.split("\n"), 1) if ln.strip()]
    entries = deterministic_parse(indexed, [])
    # Fewer entries than lines because 4 Python tracebacks collapse.
    assert len(entries) < len(indexed)
    collapsed = [e for e in entries if "Traceback (most recent call last):" in e.message]
    assert len(collapsed) == 4


def test_real_incident_parse_is_deterministic():
    # Two consecutive LLM-free parses of every target incident are identical.
    for incident in [
        "incident_201", "incident_206", "incident_209",
        "incident_213", "incident_217", "incident_218", "incident_226",
    ]:
        path = REAL_INCIDENTS / incident / "logs.txt"
        if not path.exists():
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        indexed = [(i, ln.strip()) for i, ln in enumerate(raw.split("\n"), 1) if ln.strip()]
        a = deterministic_parse(indexed, [])
        b = deterministic_parse(indexed, [])
        assert len(a) == len(b)
        assert [e.message for e in a] == [e.message for e in b]
