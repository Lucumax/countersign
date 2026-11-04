"""Remove credentials from text before it is written to evidence files."""
from __future__ import annotations

import os
import re

_SECRET_ENV = ("MODEL_API_KEY", "META_API_KEY", "COUNTERSIGN_HMAC_KEY")
_PATTERNS = [
    re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.=]{16,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b[0-9a-fA-F]{64}\b"),
]
MARK = "[REDACTED]"


def redact(text: str) -> str:
    for name in _SECRET_ENV:
        v = os.environ.get(name)
        if v and len(v) >= 8:
            text = text.replace(v, MARK)
    for rx in _PATTERNS:
        text = rx.sub(MARK, text)
    return text
