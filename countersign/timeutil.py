"""Timestamps: ISO 8601 strings with an explicit UTC offset, compared as instants."""
from __future__ import annotations

from datetime import datetime, timezone


def parse_ts(s: str) -> datetime:
    """Parse an ISO 8601 timestamp that carries a UTC offset. Naive times are refused."""
    if not isinstance(s, str):
        raise ValueError("timestamp must be a string")
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timestamp needs a UTC offset")
    return dt.astimezone(timezone.utc)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
