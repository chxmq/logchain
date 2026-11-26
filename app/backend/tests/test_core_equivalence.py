"""The parsing core must keep producing exactly what the experiments measured.

Two internals were rewritten for speed (the stack-frame pattern and the
JSON-span scan) and one method was split in two.  The originals are kept
here, verbatim, as reference implementations, and the current code is
checked against them on exhaustive and randomised inputs.  If one of these
tests fails, the benchmark numbers no longer describe the code.
"""

import itertools
import json
import random
import re

from app.log_parser import LogParser, _STACK_FRAME_RE, _json_span, deterministic_parse
from app.prompts import PARSER_SYSTEM_PROMPT, parser_batch_prompt, solution_prompt, summary_prompt

ORIGINAL_STACK_FRAME_RE = re.compile(r"^\s*\??\s*[\w.]+\+0x[0-9a-fA-F]+(?:/0x[0-9a-fA-F]+)?\s*$")


def original_json_span(indexed_lines, start):
    depth = 0
    in_str = False
    esc = False
    started = False
    for k in range(start, len(indexed_lines)):
        for ch in indexed_lines[k][1]:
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
                started = True
            elif ch == "}":
                depth -= 1
        if started and depth <= 0:
            return k - start + 1
    return None


def test_stack_frame_pattern_accepts_exactly_the_same_strings():
    alphabet = [" ", "\t", "?", "a", ".", "+", "0", "x", "/", "f"]
    for length in range(6):
        for chars in itertools.product(alphabet, repeat=length):
            text = "".join(chars)
            assert bool(_STACK_FRAME_RE.match(text)) == bool(ORIGINAL_STACK_FRAME_RE.match(text)), repr(text)
    rng = random.Random(7)
    for _ in range(20_000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
        assert bool(_STACK_FRAME_RE.match(text)) == bool(ORIGINAL_STACK_FRAME_RE.match(text)), repr(text)


def test_json_span_returns_exactly_what_the_original_scan_did():
    rng = random.Random(11)
    alphabet = ["{", "}", '"', "\\", "a", " ", ":", ","]
    for _ in range(4000):
        lines = [(i + 1, "".join(rng.choice(alphabet) for _ in range(rng.choice([0, 0, 1, 2, 3, 5, 8, 13]))))
                 for i in range(rng.randint(1, 9))]
        cache: dict = {}
        for start in range(len(lines)):
            expected = original_json_span(lines, start)
            assert _json_span(lines, start) == expected, (lines, start)
            assert _json_span(lines, start, cache) == expected, (lines, start)


def test_json_span_on_realistic_documents():
    pretty = json.dumps({"level": "error", "msg": 'quote " brace } inside', "nested": {"a": [1, {"b": "}"}]}}, indent=2)
    lines = [(i + 1, line) for i, line in enumerate(pretty.split("\n"))]
    assert _json_span(lines, 0, {}) == original_json_span(lines, 0) == len(lines)
    assert _json_span([(1, "{"), (2, '"a": 1')], 0, {}) is None
    assert _json_span([(1, '{"a": 1}'), (2, "tail")], 0, {}) == 1


def test_yearless_timestamp_parsing_is_unchanged():
    """models._strptime_yearless must accept and reject exactly what
    strptime(v, "%b %d %H:%M:%S") did, without its Python 3.13 warning."""
    import warnings
    from datetime import datetime

    from app.models import _strptime_yearless

    samples = ["Dec 31 23:59:58", "Jan  1 00:00:02", "jan 1 00:00:02", "Feb 29 10:00:00", "Feb 28 10:00:00",
               " Dec 31 23:59:58", "Dec 31 23:59:58 trailing", "Dec 32 00:00:00", "Foo 1 00:00:00", "Sep 9 9:9:9",
               "Dec31 23:59:58", "Dec\t31 23:59:58", "", "12 Dec 23:59:58", "December 31 23:59:58"]
    for sample in samples:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            try:
                expected = datetime.strptime(sample, "%b %d %H:%M:%S")
            except ValueError:
                expected = None
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            try:
                actual = _strptime_yearless(sample)
            except ValueError:
                actual = None
        assert actual == expected, sample


class _Echo:
    """Parses nothing itself: returns one well-formed item per input line."""

    async def generate(self, **kwargs):
        lines = json.loads(kwargs["prompt"].split("Input log lines:\n", 1)[1])
        items = [{"timestamp": line.split(" ")[0], "message": " ".join(line.split(" ")[2:]), "level": "INFO"} for line in lines]

        class Response:
            response = json.dumps({"entries": items})

        return Response()


async def test_parse_log_async_is_parse_indexed_async_flattened():
    text = "\n".join(
        [f"2024-05-01T10:00:{i:02d}Z [INFO] api: request {i} served" for i in range(40)]
        + ["", "{", '  "level": "error",', '  "msg": "pretty json"', "}", "free text line with no timestamp"]
    )
    parser = LogParser()
    parser.ollama_async_client = _Echo()
    chain = await parser.parse_log_async(text)
    outcome = await parser.parse_indexed_async(text)
    assert [e for _, e in outcome.indexed_entries] == chain.log_chain
    assert outcome.parse_errors == chain.parse_errors
    assert outcome.total_lines == chain.total_lines == 46
    assert chain.parsed_lines == len(chain.log_chain)
    assert [n for n, _ in outcome.indexed_entries] == sorted(n for n, _ in outcome.indexed_entries)
    # the rule-only view covers every line the rules can read, keyed by first line
    idx = [(n, line) for n, line in outcome.indexed_lines]
    spans: list[list[int]] = []
    ruled = deterministic_parse(idx, [], spans=spans)
    assert outcome.deterministic == {s[0]: (e, s) for e, s in zip(ruled, spans)}
    assert outcome.deterministic[42][1] == [42, 43, 44, 45]            # the pretty-printed object is one record


def test_prompts_are_byte_identical_to_the_measured_ones():
    """Pinned by hash: any edit to these strings changes what the model sees."""
    import hashlib

    digest = hashlib.sha256("\x1e".join([
        PARSER_SYSTEM_PROMPT, parser_batch_prompt(["a", 'b " c']), summary_prompt("x\ny"), solution_prompt("r", "c", "d"),
    ]).encode()).hexdigest()
    assert digest == PROMPT_DIGEST


PROMPT_DIGEST = "6917e0826dca00cd6272c74883e570516c793910207015d4fdf7f97abc549646"
