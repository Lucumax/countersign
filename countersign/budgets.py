"""Approved budgets (HI-2).

A budget is what a person approved: per-dimension limits, allow lists for targets, and an expiry.
Dimension kinds:
  cumulative       sum of effects <= limit
  cumulative_per   sum of effects per value of the call argument named by "per" <= limit
  call_max         each call's effect <= limit
  call_min         each call's effect >= limit (a floor, for example a battery reserve)
All arithmetic is Decimal so that ten payments of 0.10 add to exactly 1.00. A dimension that a call
touches but the budget does not list is a violation (fail closed). A negative effect is a violation
(it could otherwise refund the budget).

BudgetState keeps used amounts in memory for the policy check. The authoritative check that
decides what is committed lives in the sink transaction (see sink.py).
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Optional

from . import dec
from .timeutil import parse_ts

KINDS = ("cumulative", "cumulative_per", "call_max", "call_min")
_BUDGET_KEYS = {"budget_id", "period", "dims", "allow_lists", "expires_at"}
_DIM_KEYS = {"limit", "kind", "per"}


class BudgetError(ValueError):
    pass


@dataclass(frozen=True)
class Violation:
    dim: str
    code: str  # DIM_NOT_APPROVED | NEGATIVE_EFFECT | OVER_LIMIT | ABOVE_CALL_MAX | BELOW_FLOOR | NO_KEY


class BudgetExceeded(BudgetError):
    def __init__(self, violations):
        super().__init__(", ".join(f"{v.dim}:{v.code}" for v in violations))
        self.violations = list(violations)


@dataclass(frozen=True)
class Dim:
    limit: Decimal
    kind: str
    per: Optional[str] = None


def _dec(v: Any, what: str) -> Decimal:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise BudgetError(f"{what} must be a number")
    if isinstance(v, float) and not math.isfinite(v):
        raise BudgetError(f"{what} must be finite")
    try:
        d = Decimal(str(v))
    except InvalidOperation as exc:
        raise BudgetError(f"{what} must be a number") from exc
    if not d.is_finite():
        raise BudgetError(f"{what} must be finite")
    return d


class Budget:
    def __init__(self, budget_id: str, period: str, dims: Mapping[str, Dim], allow_lists: Mapping[str, frozenset], expires_at: str):
        self.budget_id = budget_id
        self.period = period
        self.dims = dict(dims)
        self.allow_lists = dict(allow_lists)
        self.expires_at = expires_at
        self._expires = parse_ts(expires_at)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Budget":
        if not isinstance(d, dict) or set(d) != _BUDGET_KEYS:
            raise BudgetError("budget needs exactly budget_id, period, dims, allow_lists, expires_at")
        if not isinstance(d["budget_id"], str) or not d["budget_id"] or not isinstance(d["period"], str):
            raise BudgetError("budget_id and period must be strings")
        dims = {}
        if not isinstance(d["dims"], dict) or not d["dims"]:
            raise BudgetError("dims must be a non-empty object")
        for name, spec in d["dims"].items():
            if not isinstance(spec, dict) or not {"limit", "kind"} <= set(spec) or set(spec) - _DIM_KEYS:
                raise BudgetError(f"dim {name!r}: needs limit and kind (and per for cumulative_per)")
            if spec["kind"] not in KINDS:
                raise BudgetError(f"dim {name!r}: unknown kind")
            per = spec.get("per")
            if (spec["kind"] == "cumulative_per") != (per is not None) or (per is not None and not isinstance(per, str)):
                raise BudgetError(f"dim {name!r}: per is required for cumulative_per and only then")
            limit = _dec(spec["limit"], f"dim {name!r} limit")
            if limit < 0:
                raise BudgetError(f"dim {name!r}: limit cannot be negative")
            dims[name] = Dim(limit, spec["kind"], per)
        if not isinstance(d["allow_lists"], dict):
            raise BudgetError("allow_lists must be an object")
        lists = {}
        for k, v in d["allow_lists"].items():
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise BudgetError(f"allow list {k!r} must be a list of strings")
            lists[k] = frozenset(v)
        try:
            return cls(d["budget_id"], d["period"], dims, lists, d["expires_at"])
        except ValueError as exc:
            raise BudgetError(f"expires_at: {exc}") from exc

    def to_dict(self) -> dict:
        dims = {}
        for n, x in self.dims.items():
            e = {"limit": format(x.limit, "f"), "kind": x.kind}
            if x.per:
                e["per"] = x.per
            dims[n] = e
        return {
            "budget_id": self.budget_id,
            "period": self.period,
            "dims": dims,
            "allow_lists": {k: sorted(v) for k, v in self.allow_lists.items()},
            "expires_at": self.expires_at,
        }

    # -- checks ------------------------------------------------------------------------------------

    def is_expired(self, now: str) -> bool:
        return parse_ts(now) >= self._expires

    def allowed_target(self, list_name: str, value: str) -> bool:
        return value in self.allow_lists.get(list_name, frozenset())

    @staticmethod
    def used_key(dim: str, d: Dim, args: Mapping[str, Any]) -> str:
        if d.kind == "cumulative_per":
            return f"{dim}|{args.get(d.per)}"
        return dim

    def violations(self, effects: Mapping[str, Decimal], args: Mapping[str, Any], used: Mapping[str, Decimal]) -> list:
        out = []
        for dim, v in effects.items():
            spec = self.dims.get(dim)
            if spec is None:
                out.append(Violation(dim, "DIM_NOT_APPROVED"))
                continue
            if v < 0:
                out.append(Violation(dim, "NEGATIVE_EFFECT"))
                continue
            if spec.kind == "call_max":
                if v > spec.limit:
                    out.append(Violation(dim, "ABOVE_CALL_MAX"))
            elif spec.kind == "call_min":
                if v < spec.limit:
                    out.append(Violation(dim, "BELOW_FLOOR"))
            else:
                if spec.kind == "cumulative_per" and spec.per not in args:
                    out.append(Violation(dim, "NO_KEY"))
                    continue
                key = self.used_key(dim, spec, args)
                if dec.add(used.get(key, Decimal(0)), v) > spec.limit:
                    out.append(Violation(dim, "OVER_LIMIT"))
        return out

    def apply(self, effects: Mapping[str, Decimal], args: Mapping[str, Any], used: dict) -> None:
        """Add the cumulative effects of one call to a used mapping (call after violations() is empty)."""
        for dim, v in effects.items():
            spec = self.dims[dim]
            if spec.kind in ("cumulative", "cumulative_per"):
                key = self.used_key(dim, spec, args)
                used[key] = dec.add(used.get(key, Decimal(0)), v)


@dataclass
class Reservation:
    rid: int
    effects: dict
    args: dict
    committed: bool = False
    released: bool = False


class BudgetState:
    """In-memory used amounts for one budget. reserve() checks and adds under one lock."""

    def __init__(self, budget: Budget):
        self.budget = budget
        self._used: dict = {}
        self._lock = threading.Lock()
        self._next = 1

    def preload(self, used: Mapping[str, Decimal]) -> None:
        """Start from amounts already committed elsewhere (the sink) and unresolved ops, after a restart."""
        with self._lock:
            self._used = {k: Decimal(v) for k, v in used.items()}

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._used)

    def reserve(self, effects: Mapping[str, Decimal], args: Mapping[str, Any]) -> Reservation:
        with self._lock:
            v = self.budget.violations(effects, args, self._used)
            if v:
                raise BudgetExceeded(v)
            self.budget.apply(effects, args, self._used)
            r = Reservation(self._next, dict(effects), dict(args))
            self._next += 1
            return r

    def unapply(self, effects: Mapping[str, Decimal], args: Mapping[str, Any]) -> None:
        """Give back effects that were counted but turned out never to have been committed (reconciled NOT_FOUND)."""
        with self._lock:
            for dim, v in effects.items():
                spec = self.budget.dims[dim]
                if spec.kind in ("cumulative", "cumulative_per"):
                    key = self.budget.used_key(dim, spec, args)
                    self._used[key] = dec.sub(self._used.get(key, Decimal(0)), v)

    def commit(self, r: Reservation) -> None:
        with self._lock:
            if r.released:
                raise BudgetError("reservation was released")
            r.committed = True

    def release(self, r: Reservation) -> None:
        with self._lock:
            if r.committed:
                raise BudgetError("a committed reservation cannot be released")
            if r.released:
                return
            for dim, v in r.effects.items():
                spec = self.budget.dims[dim]
                if spec.kind in ("cumulative", "cumulative_per"):
                    key = self.budget.used_key(dim, spec, r.args)
                    self._used[key] = dec.sub(self._used.get(key, Decimal(0)), v)
            r.released = True
