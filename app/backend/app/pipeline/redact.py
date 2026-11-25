"""Strip credentials out of log text before it is sent to a model or stored.

Logs routinely contain bearer tokens, connection strings and API keys.  This
removes the high-confidence shapes only: it is a seat belt, not a guarantee,
and it deliberately leaves IP addresses, hostnames and user names alone
because those are often the evidence an investigation needs.
"""

from __future__ import annotations

import re

_MASK = "[REDACTED:{}]"

# (kind, pattern, replacement).  Bounded quantifiers throughout; none of these
# can backtrack more than linearly.
_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("private_key",
     re.compile(r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----.{0,8000}?(?:-----END [A-Z ]{0,30}PRIVATE KEY-----|$)", re.S),
     _MASK.format("private_key")),
    ("authorization", re.compile(r"(?i)\b(authorization\"?\s?[:=]\s?\"?(?:bearer|basic|token)\s)[A-Za-z0-9._~+/=-]{8,2048}"),
     r"\1" + _MASK.format("credential")),
    ("url_password", re.compile(r"\b([a-z][a-z0-9+.-]{1,20}://[^\s/:@]{1,128}):[^\s/@]{1,256}@"),
     r"\1:" + _MASK.format("password") + "@"),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,2048}\.[A-Za-z0-9_-]{8,4096}\.[A-Za-z0-9_-]{8,1024}\b"),
     _MASK.format("jwt")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), _MASK.format("aws_key")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,255}\b"), _MASK.format("github_token")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,255}\b"), _MASK.format("slack_token")),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,255}\b"), _MASK.format("api_key")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), _MASK.format("google_key")),
    ("secret_assignment", re.compile(
        r"(?i)(?<![A-Za-z0-9_])((?:password|passwd|pwd|secret|api[_-]?key|apikey|access[_-]?token|auth[_-]?token|"
        r"client[_-]?secret|private[_-]?key|secret[_-]?key)\"?\s?[=:]\s?)"
        r"(\"[^\"\s]{6,512}\"|'[^'\s]{6,512}'|[^\s,;&\"']{6,512})"),
     r"\1" + _MASK.format("secret")),
)

# A value that is plainly not a credential; redacting it would only destroy
# information ("password=false", "secret: null").
_BENIGN_RE = re.compile(r"(?i)^[\"']?(?:true|false|null|none|nil|\*+|x+|redacted|<[^>]{0,40}>|\[redacted[^\]]{0,40}\])[\"']?$")


def redact(text: str) -> tuple[str, int]:
    """Return the text with credentials masked, and how many were masked."""
    total = 0
    for kind, pattern, replacement in _RULES:
        if kind == "secret_assignment":
            def _assign(m: re.Match[str]) -> str:
                nonlocal total
                if _BENIGN_RE.match(m.group(2)):
                    return m.group(0)
                total += 1
                return m.group(1) + _MASK.format("secret")
            text = pattern.sub(_assign, text)
            continue
        text, count = pattern.subn(replacement, text)
        total += count
    return text, total
