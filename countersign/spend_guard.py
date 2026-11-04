"""Spend guard (HI-18).

Before every billable request, retries included, the caller reserves the worst-case cost. The guard
refuses to launch when settled spend + open reservations + this worst case would pass the launch
stop (default $90, the runner-side hard stop). The internal cap (default $100, never more) is the
ceiling for actual spend: if settled spend ever passes it the guard trips and refuses everything,
including after a restart.

Worst case: every request byte counted as one input token (an upper bound for any tokenizer) at the
uncached input price, plus max_output_tokens at the output price (reasoning tokens are output).
Settling replaces the reservation with the actual cost from the response usage; missing usage or an
unknown outcome is charged at the worst case. A request known not to have been billed is released.

State is an append-only JSON-lines file replayed under a cross-process file lock, so threads and
processes share one budget. The file holds no request content and no keys.
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Mapping, Optional

from .filelock import FileLock
from .paths import default_spend_log
from .prices import PRICES, cost_of
from .timeutil import utc_now

MAX_CAP = Decimal(100)


class SpendLogReset(RuntimeError):
    """The spend log is missing or shorter than a marker says it was: the cap may have been reset. Needs reset_ack=True."""


class SpendStop(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason} {detail}".strip())
        self.reason = reason


@dataclass
class Reservation:
    rid: str
    model: str
    worst: Decimal
    input_bytes: int
    max_output_tokens: int


def _dec(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


class ScopedSpend:
    """A sub-limit for one run, counted from this object's own reservations and settlements: every
    attempt, charged failures and unknown outcomes included. Same reserve/settle interface as SpendGuard."""

    def __init__(self, guard: "SpendGuard", limit):
        self.guard = guard
        self.limit = _dec(limit)
        self._spent = Decimal(0)
        self._open: dict = {}
        self._attempts = 0

    def spent(self) -> Decimal:
        return self._spent

    def attempts(self) -> int:
        return self._attempts

    def reserve(self, model: str, *, input_bytes: int, max_output_tokens: int, label: Optional[str] = None) -> Reservation:
        if model in PRICES:
            worst = cost_of(model, input_tokens=input_bytes, cached_tokens=0, output_tokens=max_output_tokens)
            if self._spent + sum(self._open.values(), Decimal(0)) + worst > self.limit:
                raise SpendStop("RUN_LIMIT", f"this run's limit {self.limit} would be passed")
        r = self.guard.reserve(model, input_bytes=input_bytes, max_output_tokens=max_output_tokens, label=label)
        self._open[r.rid] = r.worst
        self._attempts += 1
        return r

    def settle(self, r: Reservation, usage: Optional[Mapping[str, int]] = None, billed: bool = True) -> Decimal:
        cost = self.guard.settle(r, usage=usage, billed=billed)
        self._open.pop(r.rid, None)
        self._spent += cost
        return cost

    def committed(self) -> Decimal:
        return self.guard.committed()

    def open_reserved(self) -> Decimal:
        return self.guard.open_reserved()


class SpendGuard:
    def __init__(self, path=None, *, launch_stop=90, internal_cap=100, allow_contributor: bool = False, lock_timeout: float = 10.0,
                 reset_ack: bool = False):
        self.launch_stop = _dec(launch_stop)
        self.internal_cap = _dec(internal_cap)
        if not (0 < self.launch_stop <= self.internal_cap <= MAX_CAP):
            raise ValueError("need 0 < launch_stop <= internal_cap <= 100")
        # one absolute log for every entry point, under the Countersign home unless a path is given explicitly
        self.path = os.fspath(path if path is not None else default_spend_log())
        if not os.path.isabs(self.path):
            raise ValueError("the spend log path must be absolute (a relative path would give each working directory its own cap)")
        self.reset_ack = reset_ack
        self.allow_contributor = allow_contributor
        self._lock = FileLock(self.path + ".lock", timeout=lock_timeout)

    # -- replay ----------------------------------------------------------------------------------

    def _replay(self) -> dict:
        committed, open_, tripped, settled = Decimal(0), {}, False, set()
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except FileNotFoundError:
            lines = []
        marker = self._read_marker()
        if len(lines) < marker:
            if not self.reset_ack:
                raise SpendLogReset(f"the spend log has {len(lines)} events but a marker records {marker}; refusing to continue from a reset "
                                    "cap (pass reset_ack=True only if you know the log was lost)")
            self._write_marker(len(lines))
        for line in lines:
            e = json.loads(line)
            if e["event"] == "reserve":
                open_[e["rid"]] = Decimal(e["worst"])
            elif e["event"] == "settle":
                open_.pop(e["rid"], None)
                settled.add(e["rid"])
                committed += Decimal(e["cost"])
            elif e["event"] == "trip":
                tripped = True
        return {"committed": committed, "open": open_, "tripped": tripped, "settled": settled}

    def _read_marker(self) -> int:
        try:
            with open(self.path + ".marker", "r", encoding="utf-8") as fh:
                return int(json.load(fh)["events"])
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return 0

    def _write_marker(self, n: int) -> None:
        tmp = self.path + ".marker.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"events": n}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path + ".marker")

    def _append(self, event: dict) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        event = {"ts": utc_now(), **event}
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        with open(self.path, "r", encoding="utf-8") as fh:
            self._write_marker(sum(1 for _ in fh))

    def scoped(self, limit) -> ScopedSpend:
        return ScopedSpend(self, limit)

    # -- reads ---------------------------------------------------------------------------------------

    def committed(self) -> Decimal:
        with self._lock:
            return self._replay()["committed"]

    def open_reserved(self) -> Decimal:
        with self._lock:
            return sum(self._replay()["open"].values(), Decimal(0))

    def tripped(self) -> bool:
        with self._lock:
            return self._replay()["tripped"]

    # -- writes --------------------------------------------------------------------------------------

    def reserve(self, model: str, *, input_bytes: int, max_output_tokens: int, label: Optional[str] = None) -> Reservation:
        if model not in PRICES:
            raise SpendStop("UNKNOWN_MODEL", model)
        if PRICES[model].contributor and not self.allow_contributor:
            raise SpendStop("CONTRIBUTOR_NOT_ALLOWED", model)
        for v in (input_bytes, max_output_tokens):
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                raise ValueError("input_bytes and max_output_tokens must be non-negative integers")
        worst = cost_of(model, input_tokens=input_bytes, cached_tokens=0, output_tokens=max_output_tokens)
        with self._lock:
            st = self._replay()
            if st["tripped"]:
                raise SpendStop("TRIPPED", "settled spend passed the internal cap")
            total = st["committed"] + sum(st["open"].values(), Decimal(0)) + worst
            if total > self.launch_stop:
                raise SpendStop("LAUNCH_STOP", f"{total} would pass {self.launch_stop}")
            rid = uuid.uuid4().hex[:16]
            self._append({"event": "reserve", "rid": rid, "model": model, "worst": str(worst), "label": label})
            return Reservation(rid, model, worst, input_bytes, max_output_tokens)

    def settle(self, r: Reservation, usage: Optional[Mapping[str, int]] = None, billed: bool = True) -> Decimal:
        with self._lock:
            st = self._replay()
            if r.rid in st["settled"] or r.rid not in st["open"]:
                raise ValueError("reservation is not open")
            if not billed:
                cost = Decimal(0)
            elif usage is None:
                cost = r.worst
            else:
                cost = cost_of(
                    r.model,
                    input_tokens=int(usage["input_tokens"]),
                    cached_tokens=int(usage.get("cached_tokens", 0)),
                    output_tokens=int(usage["output_tokens"]),
                )
            overshoot = cost > r.worst
            self._append({"event": "settle", "rid": r.rid, "cost": str(cost), "billed": billed, "overshoot": overshoot})
            if st["committed"] + cost > self.internal_cap:
                self._append({"event": "trip", "rid": r.rid})
            return cost
