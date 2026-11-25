"""Severity vocabulary: one canonical scale, and reading a level off a raw line.

The parsing core only recognises seven upper-case words.  Real logs say
``level=error``, ``[ERR]``, ``SEVERE``, ``"level":50`` or ``E1010 13:55:36``,
and when none of those count as an error the "root cause" silently becomes
the first line of the file.
"""

from __future__ import annotations

import re

DEBUG, INFO, WARNING, ERROR, CRITICAL = "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"
CANONICAL_LEVELS = (DEBUG, INFO, WARNING, ERROR, CRITICAL)

_WORDS = {
    **dict.fromkeys(("CRITICAL", "CRIT", "FATAL", "PANIC", "EMERG", "EMERGENCY", "ALERT"), CRITICAL),
    **dict.fromkeys(("ERROR", "ERR", "SEVERE", "FAILURE"), ERROR),
    **dict.fromkeys(("WARN", "WARNING", "WRN"), WARNING),
    **dict.fromkeys(("INFO", "INFORMATION", "INFORMATIONAL", "NOTICE"), INFO),
    **dict.fromkeys(("DEBUG", "DBG", "TRACE", "VERBOSE", "FINE", "FINER", "FINEST"), DEBUG),
}
# pino / bunyan numeric levels, and syslog priorities (the ranges do not overlap).
_NUMBERS = {
    0: CRITICAL, 1: CRITICAL, 2: CRITICAL, 3: ERROR, 4: WARNING, 5: INFO, 6: INFO, 7: DEBUG,
    10: DEBUG, 20: DEBUG, 30: INFO, 40: WARNING, 50: ERROR, 60: CRITICAL,
}
_LETTERS = {"V": DEBUG, "D": DEBUG, "I": INFO, "W": WARNING, "E": ERROR, "F": CRITICAL}

_KLOG_RE = re.compile(r"^([IWEF])\d{4} \d{2}:\d{2}:\d{2}")
_LOGCAT_RE = re.compile(r"^\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}\s{1,6}\d{1,7}\s{1,6}\d{1,7}\s([VDIWEF])\s")
_KEY_VALUE_RE = re.compile(
    r"(?i)(?:^|[\s,{(\[;|.\"'])\"?(?:level|lvl|severity|loglevel|log_level|levelname|priority)\"?"
    r"\s?[=:]\s?\"?([A-Za-z]{3,13}|\d{1,2})(?![A-Za-z0-9])"
)
_UPPER_RE = re.compile(
    r"(?<![A-Za-z0-9_])(DEBUG|TRACE|INFO|NOTICE|WARNING|WARN|ERROR|ERR|SEVERE|CRITICAL|CRIT|FATAL|PANIC|EMERG|ALERT)"
    r"(?![A-Za-z0-9_])"
)
_BRACKET_RE = re.compile(r"[\[<(|]\s?([A-Za-z]{3,13})\s?[\]>)|]")
_WORD_COLON_RE = re.compile(r"(?i)(?:^|[\s\]])(error|err|warning|warn|fatal|panic|critical|info|debug|notice)\s?:")
_HTTP_STATUS_RE = re.compile(r"\"\s([1-5]\d{2})\s(?:\d{1,12}|-)(?:\s|$)")

_PREFIX_ZONE = 160


def canonical(token: object) -> str | None:
    """Map a level word or number onto the canonical scale, or None."""
    if token is None:
        return None
    text = str(token).strip().strip("[]<>()|:\"'").upper()
    if not text:
        return None
    if text in _WORDS:
        return _WORDS[text]
    if text.isdigit() and len(text) <= 2:
        return _NUMBERS.get(int(text))
    return None


def is_error(level: str) -> bool:
    return canonical(level) in (ERROR, CRITICAL)


def detect(text: str) -> str | None:
    """The level a line states for itself, or None if it states none.

    Only explicit, positional evidence counts — a level field, a bracketed
    tag, an upper-case tag near the start.  The word "error" somewhere in a
    sentence is not a level.
    """
    head = text[:400]
    m = _KLOG_RE.match(head) or _LOGCAT_RE.match(head)
    if m:
        return _LETTERS[m.group(1)]
    for m in _KEY_VALUE_RE.finditer(head):
        level = canonical(m.group(1))
        if level:
            return level
    zone = head[:_PREFIX_ZONE]
    best: tuple[int, str] | None = None
    m = _UPPER_RE.search(zone)
    if m:
        best = (m.start(), _WORDS[m.group(1)])
    for m in _BRACKET_RE.finditer(zone):
        level = canonical(m.group(1))
        if level:
            if best is None or m.start() < best[0]:
                best = (m.start(), level)
            break
    if best is not None:
        return best[1]
    m = _WORD_COLON_RE.search(zone[:100])
    if m:
        return canonical(m.group(1))
    m = _HTTP_STATUS_RE.search(head)
    if m and m.group(1).startswith("5"):
        return ERROR
    return None


def stated_in(token: str, text: str) -> bool:
    """Does this level word literally appear in the line (any case)?"""
    word = str(token).strip().strip("[]<>()|:\"'")
    if not word:
        return False
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", text, re.IGNORECASE) is not None
