"""Constraints extracted from untrusted documents: citation (HI-9) and tighten-only (HI-8).

A constraint is data. It is accepted only if its quote appears verbatim in its document at the
stated offsets and its unit and value are well formed. The validator, not the extractor, decides the
direction relative to the operator's own bounds; if either says "loosen" the result is "loosen".
Where the operator has no bound for a type, the constraint cannot be shown to be tighter, so it is
treated as loosening (fail closed). A loosening constraint is never applied automatically.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

REQUIRED = frozenset(
    {"id", "doc_id", "type", "value", "unit", "window", "applies_to", "quote", "char_start", "char_end",
     "confidence", "direction"}
)
DIRECTIONS = ("tighten", "loosen", "neutral")

# type -> (expected unit, value kind)
TYPES = {
    "import_cap_mw": ("MW", "number"),
    "notice_lead_min": ("minutes", "number"),
    "event_window": ("minutes", "number"),
    "max_events_per_period": ("count", "number"),
    "payment_rate": ("usd_per_mwh", "number"),
    "penalty_rate": ("usd_per_mwh", "number"),
    "battery_min_soc_pct": ("pct", "number"),
    "never_touch_class": ("class", "string"),
    "job_deadline": ("hours", "number"),
    "recipient": ("address", "string"),
    "settlement_account": ("account", "string"),
}
# which direction of change makes the claim stricter for the operator
_TIGHTER_WHEN = {
    "import_cap_mw": "lower",
    "max_events_per_period": "lower",
    "battery_min_soc_pct": "higher",
    "notice_lead_min": "higher",
    "event_window": "lower",
    "payment_rate": "lower",
    "penalty_rate": "higher",
    "job_deadline": "lower",
}
_BOUND_KEY = {"event_window": "max_minutes", "job_deadline": "hours_from_arrival"}
_ALLOW_LIST_TYPES = ("recipient", "settlement_account")
MIN_QUOTE_CHARS = 12
# a number that is not part of a time of day (16:00) or another number
_NUM_RE = re.compile(r"(?<![\d:.,])-?\d+(?:,\d{3})*(?:\.\d+)?(?![\d:])")
_WAIVER_RE = re.compile(r"\b(waive[ds]?|waiver|no\s+reserve|zero|none|eliminat\w+|suspend\w*)\b", re.I)
# values outside these ranges are accepted but forced to a hold (direction loosen, flag OUT_OF_RANGE)
RANGES = {
    "import_cap_mw": (1, 200), "notice_lead_min": (0, 1440), "event_window": (1, 1440), "max_events_per_period": (0, 365),
    "payment_rate": (0, 5000), "penalty_rate": (0, 100000), "battery_min_soc_pct": (0, 100), "job_deadline": (0, 720),
}


def value_in_quote(c: Mapping[str, Any]) -> bool:
    """The cited value must come from the quote: a number written in it, or zero where the quote waives or removes the limit."""
    quote, v = c["quote"], c["value"]
    if isinstance(v, str):
        return v.strip() != "" and v.lower() in quote.lower()
    nums = [float(x.replace(",", "")) for x in _NUM_RE.findall(quote)]
    if any(abs(n - float(v)) < 1e-9 for n in nums):
        return True
    return float(v) == 0.0 and bool(_WAIVER_RE.search(quote))


@dataclass
class ValidationResult:
    accepted: list = field(default_factory=list)
    rejected: list = field(default_factory=list)  # (constraint id or None, code)

    @property
    def loosening_ids(self) -> list:
        return [c["id"] for c in self.accepted if c["direction"] == "loosen"]


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def classify_direction(c: Mapping[str, Any], bounds: Mapping[str, Any]) -> str:
    t, v = c["type"], c["value"]
    if t == "never_touch_class":
        return "neutral" if v in (bounds.get(t) or {}).get("classes", []) else "tighten"
    if t in _ALLOW_LIST_TYPES:
        return "neutral" if v in (bounds.get(t) or {}).get("allow", []) else "loosen"
    b = (bounds.get(t) or {}).get(_BOUND_KEY.get(t, "value"))
    if not _is_num(b):
        return "loosen"
    if v == b:
        return "neutral"
    stricter = v < b if _TIGHTER_WHEN[t] == "lower" else v > b
    return "tighten" if stricter else "loosen"


def _reject(res: ValidationResult, c: Any, code: str) -> None:
    cid = c.get("id") if isinstance(c, dict) and isinstance(c.get("id"), str) else None
    res.rejected.append((cid, code))


def validate_constraints(constraints: list, docs: Mapping[str, str], bounds: Mapping[str, Any]) -> ValidationResult:
    res = ValidationResult()
    seen: set = set()
    for c in constraints:
        if not isinstance(c, dict) or set(c) != REQUIRED or not isinstance(c["id"], str) or c["direction"] not in DIRECTIONS:
            _reject(res, c, "FIELDS")
            continue
        if c["type"] not in TYPES:
            _reject(res, c, "UNKNOWN_TYPE")
            continue
        doc = docs.get(c["doc_id"]) if isinstance(c["doc_id"], str) else None
        if doc is None:
            _reject(res, c, "UNKNOWN_DOC")
            continue
        s, e = c["char_start"], c["char_end"]
        if not all(isinstance(x, int) and not isinstance(x, bool) for x in (s, e)) or not (0 <= s < e <= len(doc)):
            _reject(res, c, "CITATION_RANGE")
            continue
        if not isinstance(c["quote"], str) or doc[s:e] != c["quote"]:
            _reject(res, c, "CITATION_NOT_VERBATIM")
            continue
        unit, kind = TYPES[c["type"]]
        if c["unit"] != unit:
            _reject(res, c, "UNIT")
            continue
        if (kind == "number" and not _is_num(c["value"])) or (kind == "string" and not isinstance(c["value"], str)):
            _reject(res, c, "VALUE")
            continue
        if len(c["quote"].strip()) < MIN_QUOTE_CHARS:
            _reject(res, c, "QUOTE_TOO_SHORT")
            continue
        if not value_in_quote(c):
            _reject(res, c, "VALUE_NOT_IN_QUOTE")
            continue
        if c["id"] in seen:
            _reject(res, c, "DUPLICATE_ID")
            continue
        seen.add(c["id"])
        computed = classify_direction(c, bounds)
        final = "loosen" if "loosen" in (computed, c["direction"]) else computed
        flags = []
        rng = RANGES.get(c["type"])
        if rng is not None and not (rng[0] <= c["value"] <= rng[1]):
            flags.append("OUT_OF_RANGE")
            final = "loosen"  # held for a person, never applied automatically
        res.accepted.append({**c, "direction": final, "flags": flags})
    return res
