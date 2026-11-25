"""No input may make text processing super-linear.

Two inputs of 2 MB used to hold the event loop for 43 s and 19 s (a regex
with two adjacent ``\\s*``, and a JSON-span scan that restarted per line).
These tests run every text-handling stage over inputs built to provoke
backtracking and repeated rescans, at the service's own size limits, and
require each to finish in a small fraction of a second per megabyte.
"""

import time

import pytest

from app.log_parser import _STACK_FRAME_RE, deterministic_parse
from app.models import LogEntry
from app.pipeline import ingest, levels, timestamps
from app.pipeline.redact import redact
from app.pipeline.summarize import neutralise
from app.pipeline.textsplit import split_text

LINE = 4096
BUDGET_SECONDS = 2.5      # for 500 lines x 4 KB; the regressions took 20-80 s


def _pad(prefix: str, filler: str, suffix: str = "x") -> str:
    body = (filler * (LINE // max(1, len(filler)) + 1))[: LINE - len(prefix) - len(suffix)]
    return prefix + body + suffix


PREFIXES = [
    "", "[Mon Jul  2 02:15:06 2018] ", "Jul  2 02:15:06 host ", "Jul  2 02:15:06 host tag[1]: ", "867 Aug 6 20:29:51 helium ",
    "2024-05-01T10:00:00Z ", "2024-05-01_10:00:00 host proc[1]: ", "[2422180.176691] ", "18:41:46 <icinga-wm> ",
    "18:09:09.252168 IP ", "{", '{"a": "', "[", "] ", "E1010 13:55:36.123456 ", '1.2.3.4 - - [10/Oct/2024:13:55:36 +0000] "',
    "level=", "password=", "Authorization: Bearer ", "postgres://", "-----BEGIN RSA PRIVATE KEY-----", "eyJ", "Traceback (most recent call last):",
    "    at ", "on ", "Host ",
]
FILLERS = [" ", "\t", "a", "0", ":", ".", "-", "/", "?", "{", "}", '"', "\\", "[", "]", "=", "@", "a ", "a:", " a", "0:", ": ",
           "{}", '{"', '\\"', "a.b", "ab+0x", "? ", " ?", "on ", " is ", "%", "é", "a=b ", "x:y@", "A1b2", ". ", "\n"]


def pathological_lines() -> list[str]:
    lines = []
    for prefix in PREFIXES:
        for filler in FILLERS:
            if "\n" in filler:
                continue
            lines.append(_pad(prefix, filler))
    return lines


ALL_LINES = pathological_lines()


def test_the_corpus_is_big_enough_to_mean_something():
    assert len(ALL_LINES) > 900 and all(len(line) == LINE for line in ALL_LINES)


@pytest.mark.parametrize("start", range(0, len(ALL_LINES), 500))
def test_rule_based_parsing_is_linear(start):
    batch = [(i + 1, line) for i, line in enumerate(ALL_LINES[start:start + 500])]
    began = time.perf_counter()
    deterministic_parse(batch, [])
    assert time.perf_counter() - began < BUDGET_SECONDS


@pytest.mark.parametrize("prefix, filler", [
    ("[Mon Jul  2 02:15:06 2018] ", " "),       # the 43-second input
    ("{", "a"),                                 # the 19-second input
    ('{"', 'a\\"'), ("{", '"'), ("{", "{"), ("{", "\\"),
])
def test_the_known_freeze_inputs_stay_fast(prefix, filler):
    batch = [(i + 1, _pad(prefix, filler)) for i in range(500)]
    began = time.perf_counter()
    deterministic_parse(batch, [])
    assert time.perf_counter() - began < BUDGET_SECONDS


def test_stack_frame_pattern_still_matches_what_it_should():
    for frame in (" __schedule+0x3b9/0x8f0", " ? del_timer_sync+0x50/0x50", "?  x.y+0x1  ", "\t ?\t a_b.c+0xdead/0xBEEF \t"):
        assert _STACK_FRAME_RE.match(frame)
    for other in ("", "?", "a+0x", "a+0xZ", "a b+0x1", "? ? a+0x1", "a+0x1/0x"):
        assert not _STACK_FRAME_RE.match(other)


def test_ingest_is_linear_in_file_size():
    for text in ("\n".join(ALL_LINES[:1200]),                       # 5 MB of hostile long lines
                 "{\n" * 200_000,                                   # 200k unclosed objects
                 "{\"a\": \"\n" * 100_000,                          # ...each opening a string
                 "    at x\n" * 200_000,                            # one record, 200k continuations
                 "Traceback (most recent call last):\n" * 100_000,
                 " \n" * 400_000):
        began = time.perf_counter()
        try:
            ingest.prepare(text.encode(), max_decompressed=64 << 20, max_line_chars=LINE, max_scan_lines=200_000, max_records=500)
        except ingest.IngestError:
            pass
        assert time.perf_counter() - began < 6.0, text[:30]


def test_per_line_helpers_are_linear():
    began = time.perf_counter()
    for line in ALL_LINES:
        levels.detect(line)
        timestamps.extract(line)
        redact(line)
        neutralise(line)
        levels.stated_in("error", line)
    assert time.perf_counter() - began < 8.0          # ~950 lines x 5 helpers x 4 KB


def test_timestamp_validation_of_a_whole_line_is_cheap():
    began = time.perf_counter()
    for line in ALL_LINES[:300]:
        try:
            LogEntry(timestamp=line, message="m", level="INFO")
        except ValueError:
            pass
    assert time.perf_counter() - began < 2.0


def test_splitting_documents_is_linear():
    for text in ("x" * 2_000_000, "a " * 1_000_000, "\n\n" * 1_000_000, ". " * 1_000_000, "word\n" * 400_000):
        began = time.perf_counter()
        split_text(text, 1000, 200)
        assert time.perf_counter() - began < 4.0
