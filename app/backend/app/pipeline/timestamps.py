"""Reading a timestamp off a raw line, and turning partial ones into a
usable ordering.

Three things go wrong when timestamps are taken at face value:

* syslog-style stamps carry no year, so stamping them with "this year" puts
  ``Dec 31 23:59`` after ``Jan 1 00:00`` and can land in the future;
* time-only stamps (``18:41:46``) wrap at midnight;
* lines with no stamp at all (stack traces, continuation text) were given
  1970 placeholders, which sort before every real event — so a stray
  ``ERROR`` with no timestamp became the "earliest" error.

``extract`` reports what a line actually says, and ``resolve_sequence``
fills in the missing parts from the lines around it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_MON = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
_PLACEHOLDER_YEAR = 2000        # a leap year, so "Feb 29" survives until the year is inferred
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

_ISO_RE = re.compile(
    r"(?<!\d)(\d{4})[-/.](\d{2})[-/.](\d{2})[T _-](\d{2})[:.](\d{2})[:.](\d{2})(?:[.,](\d{1,9}))?"
    r"(?:\s?(Z(?![A-Za-z])|[+-]\d{2}:?\d{2}(?![\d:])))?"
)
_CLF_RE = re.compile(rf"\[(\d{{2}})/({_MON})/(\d{{4}}):(\d{{2}}):(\d{{2}}):(\d{{2}}) ([+-]\d{{4}})\]")
_ASCTIME_RE = re.compile(
    rf"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s{{1,3}}({_MON})\s{{1,3}}(\d{{1,2}})\s{{1,3}}(\d{{2}}):(\d{{2}}):(\d{{2}})\s{{1,3}}(\d{{4}})"
)
_JUL_RE = re.compile(rf"({_MON})\s(\d{{1,2}}),\s(\d{{4}})\s(\d{{1,2}}):(\d{{2}}):(\d{{2}})\s(AM|PM)")
_DMY_RE = re.compile(rf"(?<!\d)(\d{{1,2}})[ -]({_MON})[ -](\d{{4}})[ :T](\d{{2}}):(\d{{2}}):(\d{{2}})(?:\.(\d{{1,6}}))?")
_HDFS_RE = re.compile(r"^(\d{2})(\d{2})(\d{2}) (\d{2})(\d{2})(\d{2})(?!\d)")
_EPOCH_S_RE = re.compile(r"^\[?(1\d{9})(?:\.(\d{1,6}))?\]?(?=\s|$)")
_EPOCH_MS_RE = re.compile(r"^\[?(1\d{12})\]?(?=\s|$)")
_SYSLOG_RE = re.compile(rf"(?<![A-Za-z0-9])({_MON})\s{{1,2}}(\d{{1,2}})\s(\d{{2}}):(\d{{2}}):(\d{{2}})(?:\.(\d{{1,6}}))?")
_KLOG_RE = re.compile(r"^[IWEFD](\d{2})(\d{2}) (\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?")
_LOGCAT_RE = re.compile(r"^(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})\.(\d{3})")
_TIME_RE = re.compile(r"(?<![\d:.\-/])(\d{2}):(\d{2}):(\d{2})(?:[.,](\d{1,9}))?(?![\d:])")

_JSON_TIME_KEYS = ("time", "timestamp", "ts", "@timestamp", "datetime", "eventtime", "t", "__realtime_timestamp")
_HEAD_CHARS = 300
_TIME_ONLY_ZONE = 48


@dataclass(frozen=True)
class TimeEvidence:
    kind: str                     # "full" | "yearless" | "time_only" | "none"
    when: datetime | None = None  # full: tz-aware.  yearless/time_only: naive, placeholder date parts
    zoned: bool = False           # the line stated its own UTC offset


NONE = TimeEvidence("none")


def _micro(fraction: str | None) -> int:
    if not fraction:
        return 0
    return int((fraction + "000000")[:6])


def _offset(text: str | None) -> timezone | None:
    if not text:
        return None
    if text.startswith("Z"):
        return timezone.utc
    sign = -1 if text[0] == "-" else 1
    digits = text[1:].replace(":", "")
    hours, minutes = int(digits[:2]), int(digits[2:4])
    if hours > 14 or minutes not in (0, 15, 30, 45):
        return None
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def _full(y: int, mo: int, d: int, h: int, mi: int, s: int, us: int, tz: timezone | None) -> TimeEvidence | None:
    try:
        when = datetime(y, mo, d, h, mi, s, us, tzinfo=tz or timezone.utc)
    except ValueError:
        return None
    return TimeEvidence("full", when, zoned=tz is not None)


def _partial(kind: str, mo: int, d: int, h: int, mi: int, s: int, us: int) -> TimeEvidence | None:
    try:
        return TimeEvidence(kind, datetime(_PLACEHOLDER_YEAR, mo, d, h, mi, s, us))
    except ValueError:
        return None


def from_epoch(value: float) -> TimeEvidence | None:
    """Seconds, milliseconds, microseconds or nanoseconds since 1970."""
    seconds = float(value)
    for _ in range(3):
        if seconds > 1e11:
            seconds /= 1000.0
    if not 0 < seconds < 4_102_444_800:      # 1970 .. 2100
        return None
    try:
        return TimeEvidence("full", datetime.fromtimestamp(seconds, tz=timezone.utc), zoned=True)
    except (OverflowError, OSError, ValueError):
        return None


def _from_json(text: str) -> TimeEvidence | None:
    try:
        obj = json.loads(text)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    lowered = {str(k).lower(): v for k, v in obj.items()}
    for key in _JSON_TIME_KEYS:
        value = lowered.get(key)
        if isinstance(value, bool) or value in (None, ""):
            continue
        if isinstance(value, (int, float)):
            found = from_epoch(value)
        elif isinstance(value, str) and value.strip().isdigit():
            found = from_epoch(float(value))
        elif isinstance(value, str):
            found = _scan(value[:_HEAD_CHARS])
            found = found if found.kind != "none" else None
        else:
            found = None
        if found is not None:
            return found
    return None


def _scan(head: str) -> TimeEvidence:
    """The earliest timestamp-shaped thing in ``head``, completed from a
    later full timestamp on the same line when they describe the same moment.

    Syslog-relayed application logs look like
    ``Dec  3 10:58:52 host app[1]: 2018-12-03 10:58:52 GMT ... FATAL``: the
    relay's prefix has no year, but the application's own stamp does.
    """
    found: list[tuple[int, TimeEvidence]] = []

    def offer(start: int, evidence: TimeEvidence | None) -> None:
        if evidence is not None:
            found.append((start, evidence))

    m = _HDFS_RE.match(head)
    if m:
        yy, mo, d, h, mi, s = (int(x) for x in m.groups())
        offer(0, _full(2000 + yy, mo, d, h, mi, s, 0, None))
    m = _EPOCH_MS_RE.match(head)
    if m:
        offer(0, from_epoch(int(m.group(1))))
    m = _EPOCH_S_RE.match(head)
    if m:
        offer(0, from_epoch(float(f"{m.group(1)}.{m.group(2) or 0}")))
    m = _KLOG_RE.match(head)
    if m:
        mo, d, h, mi, s = (int(x) for x in m.groups()[:5])
        offer(0, _partial("yearless", mo, d, h, mi, s, _micro(m.group(6))))
    m = _LOGCAT_RE.match(head)
    if m:
        mo, d, h, mi, s = (int(x) for x in m.groups()[:5])
        offer(0, _partial("yearless", mo, d, h, mi, s, _micro(m.group(6))))
    m = _ISO_RE.search(head)
    if m:
        y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
        offer(m.start(), _full(y, mo, d, h, mi, s, _micro(m.group(7)), _offset(m.group(8))))
    m = _CLF_RE.search(head)
    if m:
        offer(m.start(), _full(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)),
                               int(m.group(4)), int(m.group(5)), int(m.group(6)), 0, _offset(m.group(7))))
    m = _ASCTIME_RE.search(head)
    if m:
        offer(m.start(), _full(int(m.group(6)), _MONTHS[m.group(1).lower()], int(m.group(2)),
                               int(m.group(3)), int(m.group(4)), int(m.group(5)), 0, None))
    m = _JUL_RE.search(head)
    if m:
        hour = int(m.group(4)) % 12 + (12 if m.group(7) == "PM" else 0)
        offer(m.start(), _full(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)),
                               hour, int(m.group(5)), int(m.group(6)), 0, None))
    m = _DMY_RE.search(head)
    if m:
        offer(m.start(), _full(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)),
                               int(m.group(4)), int(m.group(5)), int(m.group(6)), _micro(m.group(7)), None))
    m = _SYSLOG_RE.search(head)
    if m:
        offer(m.start(), _partial("yearless", _MONTHS[m.group(1).lower()], int(m.group(2)),
                                  int(m.group(3)), int(m.group(4)), int(m.group(5)), _micro(m.group(6))))
    m = _TIME_RE.search(head[:_TIME_ONLY_ZONE])
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if h < 24 and mi < 60 and s < 60:
            offer(m.start(), TimeEvidence("time_only", datetime(_PLACEHOLDER_YEAR, 1, 1, h, mi, s, _micro(m.group(4)))))
    if not found:
        return NONE
    found.sort(key=lambda item: item[0])
    first = found[0][1]
    if first.kind in ("yearless", "time_only") and first.when is not None:
        for _, other in found[1:]:
            if other.kind != "full" or other.when is None:
                continue
            if first.kind == "yearless" and (other.when.month, other.when.day) == (first.when.month, first.when.day):
                completed = _with_year(first.when, other.when.year)
                if completed is not None:
                    return TimeEvidence("full", completed, zoned=False)
            if first.kind == "time_only" and other.when.time().replace(microsecond=0) == first.when.time().replace(microsecond=0):
                return TimeEvidence("full", datetime.combine(other.when.date(), first.when.time(), tzinfo=other.when.tzinfo),
                                    zoned=other.zoned)
    return first


def extract(text: str) -> TimeEvidence:
    """What this line says about when it happened."""
    stripped = text.lstrip()
    if stripped.startswith("{") and stripped.rstrip().endswith("}"):
        found = _from_json(stripped)
        if found is not None:
            return found
    return _scan(stripped[:_HEAD_CHARS])


def clock_digits_in(text: str, when: datetime) -> bool:
    """Is this time of day literally written in the line?  Used to accept a
    model-supplied timestamp for a format none of the patterns above know."""
    hh, mm, ss = f"{when.hour:02d}", f"{when.minute:02d}", f"{when.second:02d}"
    return re.search(rf"(?<!\d){hh}[:.\-]?{mm}[:.\-]?{ss}(?!\d)", text) is not None


def _with_year(partial: datetime, year: int) -> datetime | None:
    try:
        return partial.replace(year=year, tzinfo=timezone.utc)
    except ValueError:          # Feb 29 in a non-leap year
        return None


def resolve_sequence(
    evidence: list[TimeEvidence],
    trusted: list[datetime | None],
    now: datetime,
) -> list[tuple[datetime, str]]:
    """Give every record a timestamp and say how it was obtained.

    ``trusted[i]`` is a complete timestamp from another source (a format the
    parsing core understood but ``extract`` did not), used when the line's own
    evidence is ``none``.

    Quality labels: ``explicit`` (written in full on the line),
    ``inferred_year`` (line gave month/day/time), ``inferred_date`` (line gave
    only a time of day), ``inherited`` (line gave nothing; it takes its
    neighbour's time and keeps its place in the file), ``none`` (the whole
    input has no timestamps; file order is all there is).
    """
    n = len(evidence)
    resolved: list[datetime | None] = [None] * n
    quality = ["none"] * n

    for i, ev in enumerate(evidence):
        if ev.kind == "full":
            resolved[i], quality[i] = ev.when, "explicit"
        elif ev.kind == "none" and trusted[i] is not None:
            resolved[i], quality[i] = trusted[i], "explicit"

    # --- month/day/time without a year -------------------------------------
    yearless = [i for i, ev in enumerate(evidence) if ev.kind == "yearless"]
    if yearless:
        anchors = [i for i in range(n) if resolved[i] is not None]
        if anchors:
            for i in yearless:
                earlier = [a for a in anchors if a < i]
                ref = resolved[earlier[-1]] if earlier else resolved[min(a for a in anchors if a > i)]
                assert ref is not None
                options = [c for c in (_with_year(evidence[i].when, ref.year + d) for d in (-1, 0, 1)) if c]
                if options:
                    resolved[i] = min(options, key=lambda c: abs((c - ref).total_seconds()))
                    quality[i] = "inferred_year"
                    anchors.append(i)
                    anchors.sort()
        else:
            # Nothing in the file carries a year.  Logs are written in the
            # past: take the latest year that keeps the last line from being
            # in the future, then walk backwards, stepping the year down each
            # time the calendar would otherwise run backwards.
            year = now.year
            last = _with_year(evidence[yearless[-1]].when, year)
            if last is None or last > now + timedelta(days=1):
                year -= 1
            following: datetime | None = None
            for i in reversed(yearless):
                candidate = _with_year(evidence[i].when, year)
                if candidate is not None and following is not None and candidate > following + timedelta(days=1):
                    year -= 1
                    candidate = _with_year(evidence[i].when, year)
                if candidate is None:
                    continue
                resolved[i], quality[i] = candidate, "inferred_year"
                following = candidate

    # --- time of day only, and lines with nothing, in file order ------------
    previous: datetime | None = None
    for i, ev in enumerate(evidence):
        if resolved[i] is not None:
            previous = resolved[i]
            continue
        if ev.kind == "time_only" and previous is not None:
            candidate = datetime.combine(previous.date(), ev.when.time(), tzinfo=previous.tzinfo)
            if candidate < previous - timedelta(hours=1):
                candidate += timedelta(days=1)          # the clock wrapped past midnight
            resolved[i], quality[i] = candidate, "inferred_date"
            previous = candidate
        elif ev.kind != "time_only" and previous is not None:
            resolved[i], quality[i] = previous, "inherited"

    # --- whatever precedes the first dated line ------------------------------
    first_known = next((i for i in range(n) if resolved[i] is not None), None)
    if first_known is not None:
        anchor = resolved[first_known]
        assert anchor is not None
        later = anchor
        for i in range(first_known - 1, -1, -1):
            ev = evidence[i]
            if ev.kind == "time_only":
                candidate = datetime.combine(later.date(), ev.when.time(), tzinfo=later.tzinfo)
                if candidate > later + timedelta(hours=1):
                    candidate -= timedelta(days=1)
                resolved[i], quality[i] = candidate, "inferred_date"
                later = candidate
            else:
                resolved[i], quality[i] = later, "inherited"
    else:
        # No date anywhere.  Keep time-of-day ordering where there is one
        # (wrapping at midnight) and file order otherwise.
        day = 0
        last_clock: datetime | None = None
        for i, ev in enumerate(evidence):
            if ev.kind == "time_only":
                candidate = EPOCH + timedelta(days=day, hours=ev.when.hour, minutes=ev.when.minute,
                                              seconds=ev.when.second, microseconds=ev.when.microsecond)
                if last_clock is not None and candidate < last_clock - timedelta(hours=1):
                    day += 1
                    candidate += timedelta(days=1)
                resolved[i], quality[i] = candidate, "time_only"
                last_clock = candidate
            elif last_clock is not None:
                resolved[i], quality[i] = last_clock, "inherited"
            else:
                resolved[i], quality[i] = EPOCH + timedelta(seconds=i), "none"

    return [(resolved[i] or EPOCH + timedelta(seconds=i), quality[i]) for i in range(n)]
