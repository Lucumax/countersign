"""Canonical JSON and argument binding.

Canonical form: UTF-8 bytes of compact JSON with sorted keys, ASCII escapes, finite numbers only.
Only dict (string keys), list, str, int, float, bool and None are accepted. An int and a float of the
same value are different bytes on purpose: an approval binds the exact bytes that will execute.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

MAX_DEPTH = 32


class CanonicalError(ValueError):
    """The value cannot be put into canonical form."""


def _check(value: Any, depth: int) -> None:
    if depth > MAX_DEPTH:
        raise CanonicalError("nesting too deep")
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CanonicalError("non-finite number")
        return
    if isinstance(value, list):
        for v in value:
            _check(v, depth + 1)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise CanonicalError("object keys must be strings")
            _check(v, depth + 1)
        return
    raise CanonicalError(f"unsupported type {type(value).__name__}")


def canonical_json(value: Any) -> bytes:
    _check(value, 0)
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def args_binding(tool: str, args: dict) -> str:
    """SHA-256 of the canonical form of {tool, args}. The call that executes must hash to the same value."""
    return sha256_hex(canonical_json({"tool": tool, "args": args}))
