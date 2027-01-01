"""Mask obvious secrets in what the Terminals panel shows and keeps. A best effort for the common shapes: not a guarantee."""

import re

MASK = "••••••"
_PATTERNS = [
    # Whole private key blocks.
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), MASK),
    # Well-known token shapes.
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}"), MASK),
    (re.compile(r"\b(?:ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{16,}"), MASK),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), MASK),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"), MASK),
    # A password in a URL: scheme://user:secret@host.
    (re.compile(r"(\b[a-z][a-z0-9+.\-]*://[^\s:/@]+:)[^\s@/]+(@)", re.I), rf"\g<1>{MASK}\g<2>"),
    # `Authorization: Bearer x`, `Bearer x`.
    (re.compile(r"(\b(?:bearer|basic)\s+)[A-Za-z0-9._~+/=\-]{8,}", re.I), rf"\g<1>{MASK}"),
    # NAME=value and name: value when the name says it is secret (also --password value).
    (
        re.compile(
            r"""((?:^|[\s"'{,;\-])[\w.\-]*(?:password|passwd|pwd|secret|token|api[_\-]?key|apikey|credential|private[_\-]?key)[\w\-]*["']?\s*(?:=|:|\s)\s*["']?)[^\s"',;}]+""",
            re.I | re.M,
        ),
        rf"\g<1>{MASK}",
    ),
]


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text
