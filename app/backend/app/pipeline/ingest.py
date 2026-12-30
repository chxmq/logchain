"""Turn an uploaded file into the bounded list of log records to analyse.

Decode (gzip, BOMs, UTF-16), join multi-line records, choose which part of a
long log to read, redact credentials.  Everything here is a single pass with
hard caps, so the cost of an upload is bounded by its size and nothing else.
"""

from __future__ import annotations

import json
import re
import zlib
from dataclasses import dataclass, field

from app.log_parser import _json_line_effect
from app.pipeline.redact import redact

GZIP_MAGIC = b"\x1f\x8b"
_CONTROL_BYTES = bytes(b for b in range(32) if b not in (9, 10, 13, 27)) + b"\x7f"
_JSON_BLOCK_MAX_LINES = 200
_JSON_BLOCK_MAX_CHARS = 65_536
_JSON_BLOCK_ATTEMPTS = 64          # failed multi-line attempts tolerated per file
_FOLD_MAX_LINES = 60

_MON = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
# "This line begins a new record": a timestamp-shaped prefix.
_STARTS_RECORD_RE = re.compile(
    rf"^[\[<(]?(?:\d{{4}}[-/.]\d{{2}}[-/.]\d{{2}}|\d{{2}}:\d{{2}}:\d{{2}}|(?:{_MON})\s{{1,2}}\d{{1,2}}\s\d{{2}}:"
    rf"|\d{{2}}/(?:{_MON})/\d{{4}}|[IWEFD]\d{{4}} \d{{2}}:|1\d{{9}}(?:\.\d{{1,6}})?\s|\d{{6}} \d{{6}}"
    rf"|(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s)"
)
_TRACEBACK_OPENERS = (
    "Traceback (most recent call last):",
    "During handling of the above exception",
    "The above exception was the direct cause",
)
_CONTINUATION_PREFIXES = ("Caused by:", "Suppressed:", "... ")
_FRAME_RE = re.compile(r"^(?:at\s[\w$.<>]{1,200}\(|File \"|\.\.\. \d{1,6} more)")

# Where a long log most likely goes wrong: explicit severity first, then
# failure vocabulary.  Used only to choose which window to read.
_STRONG_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:ERROR|ERR|FATAL|CRITICAL|CRIT|PANIC|SEVERE|EMERG|ALERT)(?![A-Za-z0-9_])"
    r"|Traceback \(most recent call last\)|Exception\b"
    r"|(?i:(?:level|severity|lvl)\"?\s?[=:]\s?\"?(?:error|err|fatal|critical|panic|5\d|6\d)(?![A-Za-z0-9]))"
    r"|(?i:(?:^|[\s\]])(?:error|fatal|panic)\s?:)"
    r"|^[EF]\d{4} \d{2}:"
    r"|\"\s5\d{2}\s(?:\d{1,12}|-)(?:\s|$)"
)
_WEAK_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:fail(?:ed|ure|ing)?|refused|timed out|timeout|denied|unavailable|killed|"
    r"out of memory|oom|segfault|crash(?:ed)?|unreachable|exhausted)(?![A-Za-z0-9_])"
)


class IngestError(ValueError):
    """The upload cannot be analysed; ``code`` is stable, the message is for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Record:
    line: int          # 1-based number of the record's first physical line
    text: str
    lines: int = 1     # physical lines folded into this record


@dataclass
class Window:
    strategy: str              # "all" | "around_first_error" | "tail" | "head"
    first_line: int
    last_line: int
    records_total: int
    records_analysed: int
    truncated: bool
    anchor_line: int | None = None


@dataclass
class Ingested:
    records: list[Record]
    window: Window
    total_lines: int
    scanned_lines: int
    encoding: str
    compressed: bool
    folded_lines: int = 0
    long_lines: int = 0
    redactions: int = 0
    notes: list[dict[str, str]] = field(default_factory=list)


# --- decoding ---------------------------------------------------------------

def _gunzip(data: bytes, limit: int) -> bytes:
    """Decompress at most ``limit`` bytes; a larger payload is refused rather
    than inflated (a few kilobytes of gzip can expand to gigabytes).  Every
    member is read: ``gzip -c >> app.log.gz`` appends a new one each time."""
    out = bytearray()
    try:
        while data[:2] == GZIP_MAGIC and len(out) <= limit:
            decompressor = zlib.decompressobj(wbits=31)
            out += decompressor.decompress(data, limit + 1 - len(out))
            while decompressor.unconsumed_tail and len(out) <= limit:
                out += decompressor.decompress(decompressor.unconsumed_tail, limit + 1 - len(out))
            data = decompressor.unused_data
    except zlib.error as e:
        raise IngestError("bad_gzip", "The file looks gzip-compressed but could not be decompressed") from e
    if len(out) > limit:
        raise IngestError("too_large", f"Decompressed log exceeds the {limit // (1024 * 1024)} MB limit")
    return bytes(out)


def decode_bytes(data: bytes, *, max_decompressed: int) -> tuple[str, str, bool]:
    """Return ``(text, encoding, was_compressed)`` or raise ``IngestError``."""
    compressed = data[:2] == GZIP_MAGIC
    if compressed:
        data = _gunzip(data, max_decompressed)
    if not data.strip():
        raise IngestError("empty", "The file is empty")

    for bom, encoding in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"),
                          (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            try:
                return data.decode(encoding), encoding, compressed
            except UnicodeDecodeError as e:
                raise IngestError("bad_encoding", f"The file has a {encoding} byte-order mark but is not valid {encoding}") from e

    sample = data[:4096]
    nul_ratio = sample.count(0) / len(sample)
    if nul_ratio > 0.2:
        # Every other byte NUL: UTF-16 without a byte-order mark (common for
        # Windows tools).  Which bytes are NUL says which endianness; NULs in
        # both positions is just binary.
        even = sample[0::2].count(0) / max(1, len(sample[0::2]))
        odd = sample[1::2].count(0) / max(1, len(sample[1::2]))
        if min(even, odd) > 0.1 or max(even, odd) < 0.6:
            raise IngestError("not_text", "The file does not look like a text log (binary content)")
        encoding = "utf-16-le" if odd > even else "utf-16-be"
        try:
            return data.decode(encoding), encoding, compressed
        except UnicodeDecodeError as e:
            raise IngestError("not_text", "The file does not look like a text log") from e
    # Control bytes that text never contains (tab, newlines and ESC excluded).
    control = sum(sample.count(b) for b in _CONTROL_BYTES)
    if nul_ratio > 0.01 or control / len(sample) > 0.05:
        raise IngestError("not_text", "The file does not look like a text log (binary content)")
    try:
        return data.decode("utf-8"), "utf-8", compressed
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
        if text.count("�") > max(8, len(text) // 50):
            # Mostly-valid UTF-8 with a few bad bytes is a normal log; this is not.
            return data.decode("latin-1"), "latin-1", compressed
        return text, "utf-8 (invalid bytes replaced)", compressed


# --- multi-line records --------------------------------------------------------

def split_records(text: str, *, max_line_chars: int, max_scan_lines: int) -> tuple[list[Record], int, int, int, int]:
    """Group physical lines into logical records.

    Returns ``(records, total_lines, scanned_lines, folded_lines, long_lines)``.
    Stack traces and pretty-printed JSON arrive as many lines but are one
    event; left unjoined, each frame becomes its own timestamp-less "event".
    """
    lines = text.splitlines()
    total = len(lines)
    scanned = min(total, max_scan_lines)
    records: list[Record] = []
    folded = long_lines = 0
    json_attempts = _JSON_BLOCK_ATTEMPTS

    first_line = 0
    parts: list[str] = []
    chars = 0
    count = 0
    omitted = 0
    in_traceback = False

    def flush() -> None:
        nonlocal parts, chars, count, omitted, first_line
        if not parts:
            return
        body = " | ".join(parts)
        if omitted:
            body += f" | … (+{omitted} more lines)"
        records.append(Record(line=first_line, text=body, lines=count))
        parts, chars, count, omitted = [], 0, 0, 0

    i = 0
    while i < scanned:
        raw = lines[i]
        i += 1
        stripped = raw.strip()
        if not stripped:
            continue
        stripped = stripped.replace("\x00", "")
        if not stripped:
            continue
        indented = raw[:1] in (" ", "\t")

        continuation = False
        if parts:
            if stripped.startswith(_TRACEBACK_OPENERS):
                continuation = True
                in_traceback = stripped.startswith(_TRACEBACK_OPENERS[0]) or in_traceback
            elif indented:
                continuation = not _STARTS_RECORD_RE.match(stripped)
            elif in_traceback:
                # The first flush-left line after a Python traceback's frames
                # is the exception itself.
                continuation = not _STARTS_RECORD_RE.match(stripped)
                in_traceback = False
            elif stripped.startswith(_CONTINUATION_PREFIXES) or _FRAME_RE.match(stripped):
                continuation = True

        if continuation:
            count += 1
            folded += 1
            if count > _FOLD_MAX_LINES or chars + len(stripped) + 3 > max_line_chars:
                omitted += 1
            else:
                parts.append(stripped)
                chars += len(stripped) + 3
            continue

        flush()
        in_traceback = False

        if stripped.startswith("{") and json_attempts > 0:
            in_str, esc, depth, opened = _json_line_effect(stripped, False, False)
            if opened and depth > 0:
                block = [stripped]
                size = len(stripped)
                j = i
                closed = False
                while j < scanned and len(block) < _JSON_BLOCK_MAX_LINES and size < _JSON_BLOCK_MAX_CHARS:
                    nxt = lines[j].strip()
                    j += 1
                    if not nxt:
                        continue
                    in_str, esc, delta, _ = _json_line_effect(nxt, in_str, esc)
                    depth += delta
                    block.append(nxt)
                    size += len(nxt) + 1
                    if depth <= 0:
                        closed = True
                        break
                obj = None
                if closed:
                    try:
                        obj = json.loads(" ".join(block))
                    except ValueError:
                        obj = None
                if isinstance(obj, dict):
                    joined = " ".join(block)
                    if len(joined) > max_line_chars:
                        joined = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
                    if len(joined) > max_line_chars:
                        joined = joined[:max_line_chars]
                        long_lines += 1
                    records.append(Record(line=i, text=joined, lines=j - i + 1))
                    folded += j - i
                    i = j
                    continue
                json_attempts -= 1

        if len(stripped) > max_line_chars:
            stripped = stripped[:max_line_chars]
            long_lines += 1
        first_line = i
        parts = [stripped]
        chars = len(stripped)
        count = 1
    flush()
    return records, total, scanned, folded, long_lines


# --- which part of a long log to read ----------------------------------------------

def select_window(records: list[Record], max_records: int, mode: str = "auto") -> tuple[list[Record], Window]:
    total = len(records)

    def window(strategy: str, chosen: list[Record], anchor: int | None = None) -> tuple[list[Record], Window]:
        last = chosen[-1]
        return chosen, Window(
            strategy=strategy, first_line=chosen[0].line, last_line=last.line + last.lines - 1,
            records_total=total, records_analysed=len(chosen), truncated=len(chosen) < total, anchor_line=anchor,
        )

    if total <= max_records:
        return window("all", records)
    if mode == "head":
        return window("head", records[:max_records])
    if mode == "tail":
        return window("tail", records[-max_records:])

    anchor = next((k for k, r in enumerate(records) if _STRONG_RE.search(r.text)), None)
    if anchor is None:
        anchor = next((k for k, r in enumerate(records) if _WEAK_RE.search(r.text)), None)
    if anchor is None:
        # Nothing that looks like a failure: incidents end at the end.
        return window("tail", records[-max_records:])
    # Keep some lead-up for context, then as much of the aftermath as fits.
    start = max(0, anchor - max_records // 5)
    start = min(start, total - max_records)
    return window("around_first_error", records[start:start + max_records], records[anchor].line)


# --- entry points -----------------------------------------------------------------------

def prepare(
    data: bytes,
    *,
    max_decompressed: int,
    max_line_chars: int,
    max_scan_lines: int,
    max_records: int,
    window_mode: str = "auto",
    redact_secrets: bool = True,
) -> Ingested:
    text, encoding, compressed = decode_bytes(data, max_decompressed=max_decompressed)
    records, total, scanned, folded, long_lines = split_records(
        text, max_line_chars=max_line_chars, max_scan_lines=max_scan_lines
    )
    if not records:
        raise IngestError("empty", "The file contains no log lines")
    chosen, window = select_window(records, max_records, window_mode)

    redactions = 0
    if redact_secrets:
        cleaned: list[Record] = []
        inside_key = False      # a PEM block spans many records; mask all of it
        for record in chosen:
            if inside_key:
                inside_key = "PRIVATE KEY-----" not in record.text or "-----END" not in record.text
                cleaned.append(Record(line=record.line, text="[REDACTED:private_key]", lines=record.lines))
                continue
            body, n = redact(record.text)
            if "-----BEGIN" in record.text and "PRIVATE KEY-----" in record.text and "-----END" not in record.text:
                inside_key = True
            redactions += n
            cleaned.append(record if n == 0 else Record(line=record.line, text=body, lines=record.lines))
        chosen = cleaned

    notes: list[dict[str, str]] = []
    if scanned < total:
        notes.append({"code": "scan_limit", "message": f"Only the first {scanned:,} of {total:,} lines were examined"})
    if window.truncated:
        notes.append({
            "code": "windowed",
            "message": f"Analysed lines {window.first_line:,}-{window.last_line:,} "
                       f"({window.records_analysed:,} of {window.records_total:,} records)",
        })
    if redactions:
        notes.append({"code": "redacted", "message": f"{redactions} credential-like value(s) were masked before analysis"})
    if long_lines:
        notes.append({"code": "long_lines",
                      "message": f"{long_lines} record(s) longer than {max_line_chars} characters were cut"})
    return Ingested(
        records=chosen, window=window, total_lines=total, scanned_lines=scanned, encoding=encoding,
        compressed=compressed, folded_lines=folded, long_lines=long_lines, redactions=redactions, notes=notes,
    )


def prepare_benchmark(data: bytes, *, max_records: int) -> Ingested:
    """Exactly what the benchmark pipeline was fed: lossy UTF-8, blank lines
    dropped, the first ``max_records`` lines, nothing joined or masked."""
    text = data.decode("utf-8", errors="ignore")
    physical = text.splitlines()
    kept = [(n, line) for n, line in enumerate(physical, 1) if line.strip()]
    if not kept:
        raise IngestError("empty", "The file contains no log lines")
    records = [Record(line=n, text=line) for n, line in kept]
    chosen, window = select_window(records, max_records, "head")
    notes = []
    if window.truncated:
        notes.append({"code": "windowed", "message": f"Analysed the first {len(chosen):,} of {len(records):,} lines"})
    return Ingested(records=chosen, window=window, total_lines=len(physical), scanned_lines=len(physical),
                    encoding="utf-8 (lossy)", compressed=False, notes=notes)
