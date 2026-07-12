import json
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.log_parser import LogParser


def _llm_payload(line_no: int) -> dict:
    return {
        "timestamp": f"2023-01-01T00:00:{line_no:02d}",
        "message": f"line {line_no}",
        "level": "INFO",
        "pid": "1234",
        "component": "",
        "error_code": "",
        "username": "",
        "ip_address": "",
        "group": "",
        "trace_id": "",
        "request_id": "",
    }


@pytest.fixture
def mock_ollama():
    with patch("ollama.Client") as mock_client, patch("ollama.AsyncClient") as mock_async:
        mock_resp = Mock()
        mock_resp.response = json.dumps([_llm_payload(0)])
        mock_async.return_value.generate = AsyncMock(return_value=mock_resp)
        yield mock_client, mock_async


@pytest.mark.asyncio
async def test_parse_valid_log(mock_ollama):
    parser = LogParser()
    # Input line whose content matches the mocked LLM message ("line 0"),
    # so the contamination guard accepts the LLM's extraction as-is.
    result = await parser.parse_log_async("2023-01-01 INFO line 0")
    assert len(result.log_chain) == 1
    assert result.log_chain[0].message == "line 0"


@pytest.mark.asyncio
async def test_invented_message_triggers_regex_fallback(mock_ollama):
    """An LLM message unrelated to the source line (e.g. a copied few-shot
    example) must be replaced by the deterministic regex fallback."""
    parser = LogParser()
    raw = "2023-01-01T00:00:00Z [ERROR] db-service: Connection pool exhausted trace_id=req-abc123"
    result = await parser.parse_log_async(raw)
    assert len(result.log_chain) == 1
    entry = result.log_chain[0]
    assert "Connection pool exhausted" in entry.message
    assert entry.level == "ERROR"
    assert entry.component == "db-service"
    assert entry.trace_id == "req-abc123"
    assert any("fallback" in e for e in result.parse_errors)


@pytest.mark.asyncio
async def test_empty_log_raises(mock_ollama):
    parser = LogParser()
    with pytest.raises(ValueError):
        await parser.parse_log_async("")


@pytest.mark.asyncio
async def test_multi_batch_parsing():
    """30 lines → at least 2 batches (batch_size=16)."""
    with patch("ollama.Client"), patch("ollama.AsyncClient") as mock_async:
        # Each batch returns matching number of items
        async def _fake_generate(model, prompt, system, options, format):
            # parser_batch_prompt embeds the input list as JSON; we don't
            # introspect the prompt but echo plausible items
            line_count = prompt.count('"line ')
            if line_count == 0:
                # Fallback: count newlines in the embedded array
                line_count = max(1, prompt.count("\n  \"") )
            payload = [_llm_payload(i) for i in range(line_count)]
            return Mock(response=json.dumps(payload))

        mock_async.return_value.generate = AsyncMock(side_effect=_fake_generate)
        parser = LogParser()
        log_data = "\n".join(f"line {i}" for i in range(30))
        result = await parser.parse_log_async(log_data)
        # Both batches should produce entries (non-empty)
        assert len(result.log_chain) >= 1
        assert len(result.parse_errors) == 0


@pytest.mark.asyncio
async def test_one_batch_failure_records_per_line_errors():
    """Failing batch produces parse_errors for every line in that batch."""
    with patch("ollama.Client"), patch("ollama.AsyncClient") as mock_async:
        call = {"n": 0}

        async def _fake_generate(**_):
            call["n"] += 1
            if call["n"] == 1:
                raise RuntimeError("boom on batch 1")
            return Mock(response=json.dumps([_llm_payload(0)]))

        mock_async.return_value.generate = AsyncMock(side_effect=_fake_generate)
        parser = LogParser()
        log_data = "\n".join(f"line {i}" for i in range(20))
        result = await parser.parse_log_async(log_data)
        assert len(result.parse_errors) > 0
        assert any("boom" in err for err in result.parse_errors)


def test_parse_log_inside_event_loop_raises(mock_ollama):
    """sync parse_log should refuse to run inside an active asyncio loop."""
    import asyncio

    async def _runner():
        parser = LogParser()
        return parser.parse_log("hello")

    with pytest.raises(RuntimeError, match="cannot run inside an active event loop"):
        asyncio.run(_runner())


# ---------------------------------------------------------------------------
# Whole-file deterministic backfill: no readable input line is dropped just
# because the LLM omitted, invalidated, or mangled it.  These mock Ollama, so
# the LLM output is fully controlled (no live model needed).
# ---------------------------------------------------------------------------

def _mock_llm(response_obj):
    """Patch ollama so every batch returns ``response_obj`` (a dict/list)."""
    from unittest.mock import AsyncMock, Mock, patch

    async def _gen(**_):
        return Mock(response=json.dumps(response_obj))

    ctx_client = patch("ollama.Client")
    ctx_async = patch("ollama.AsyncClient")
    return ctx_client, ctx_async, _gen


@pytest.mark.asyncio
async def test_backfill_recovers_llm_dropped_free_text_line():
    """The LLM returns an entry for line 1 only and omits a timestamp-less
    free-text line 2.  The per-line regex fallback can't read it, so the
    whole-file deterministic backfill must recover it (file-order degrade)."""
    from unittest.mock import AsyncMock, patch

    line1 = "2023-01-01T00:00:00Z [ERROR] svc: pool exhausted here"
    line2 = "mw1320: undefined option foobar baz"
    item1 = {"timestamp": "2023-01-01T00:00:00Z", "message": "pool exhausted here", "level": "ERROR"}
    ctx_client, ctx_async, gen = _mock_llm({"entries": [item1]})
    with ctx_client, ctx_async as mock_async:
        mock_async.return_value.generate = AsyncMock(side_effect=gen)
        parser = LogParser()
        result = await parser.parse_log_async(f"{line1}\n{line2}")

    assert len(result.log_chain) == 2
    messages = [e.message for e in result.log_chain]
    assert any("pool exhausted here" in m for m in messages)
    assert any("undefined option foobar" in m for m in messages)
    assert any("backfill recovered" in e for e in result.parse_errors)


@pytest.mark.asyncio
async def test_invalid_llm_item_recovered_by_deterministic_handler():
    """incident_003 shape: the LLM returns an item whose timestamp is invalid
    (bare time-of-day + Z).  It must not be silently dropped — the deterministic
    icinga handler recovers the line."""
    from unittest.mock import AsyncMock, patch

    raw = "18:42:45 <icinga-wm> PROBLEM - Host db1075 is DOWN: PING CRITICAL - Packet loss = 100%"
    bad_item = {"timestamp": "18:42:45Z", "message": "PROBLEM - Host db1075 is DOWN", "level": "ERROR"}
    ctx_client, ctx_async, gen = _mock_llm({"entries": [bad_item]})
    with ctx_client, ctx_async as mock_async:
        mock_async.return_value.generate = AsyncMock(side_effect=gen)
        parser = LogParser()
        result = await parser.parse_log_async(raw)

    assert len(result.log_chain) == 1
    entry = result.log_chain[0]
    assert "Host db1075 is DOWN" in entry.message
    assert entry.level == "ERROR"
    assert any("invalid LLM item" in e for e in result.parse_errors)


@pytest.mark.asyncio
async def test_multiline_json_not_reexpanded_by_backfill():
    """A pretty-printed JSON object spanning 7 lines must stay ONE entry even
    when the LLM output is unusable — the backfill collapses it, never
    re-expands its continuation lines into separate fragment entries."""
    from unittest.mock import AsyncMock, patch

    block = (
        "{\n"
        '  "time": "2026-04-03T22:16:07Z",\n'
        '  "level": "ERROR",\n'
        '  "msg": "failed to set post cache item",\n'
        '  "uri": "at://x",\n'
        '  "error": "address already in use"\n'
        "}"
    )
    # LLM invents an unrelated message → contamination guard rejects it, so no
    # LLM entry survives and the deterministic salvage/backfill takes over.
    ctx_client, ctx_async, gen = _mock_llm({"entries": [{"timestamp": "2026-04-03T22:16:07Z", "message": "unrelated hallucination", "level": "INFO"}]})
    with ctx_client, ctx_async as mock_async:
        mock_async.return_value.generate = AsyncMock(side_effect=gen)
        parser = LogParser()
        result = await parser.parse_log_async(block)

    assert len(result.log_chain) == 1
    assert "failed to set post cache item" in result.log_chain[0].message


@pytest.mark.asyncio
async def test_backfill_is_deterministic_across_runs():
    """Same input + fixed LLM output => byte-identical log chains, including
    the backfilled lines and their merge order."""
    from unittest.mock import AsyncMock, patch

    line1 = "2023-01-01T00:00:00Z [ERROR] svc: pool exhausted here"
    line2 = "mw1320: undefined option foobar baz"
    line3 = "Sep 22 18:40:38 db1 mysqld[1]: cannot connect to server here"
    item1 = {"timestamp": "2023-01-01T00:00:00Z", "message": "pool exhausted here", "level": "ERROR"}
    log = f"{line1}\n{line2}\n{line3}"

    def _sig(chain):
        return [(e.timestamp.isoformat(), e.level, e.component, e.message) for e in chain]

    sigs = []
    for _ in range(3):
        ctx_client, ctx_async, gen = _mock_llm({"entries": [item1]})
        with ctx_client, ctx_async as mock_async:
            mock_async.return_value.generate = AsyncMock(side_effect=gen)
            parser = LogParser()
            result = await parser.parse_log_async(log)
        sigs.append(_sig(result.log_chain))

    assert sigs[0] == sigs[1] == sigs[2]
    assert len(sigs[0]) == 3  # all three lines represented
