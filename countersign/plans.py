"""Approved steps: an approval covers exactly the arguments whose SHA-256 binding it carries (HI-3)
and is consumed at most once (HI-4).

decide() only reads this store. The harness consumes a step when it forwards the call.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from .canonical import args_binding
from .timeutil import parse_ts


@dataclass(frozen=True)
class ApprovedStep:
    step_id: str
    plan_id: str
    tool: str
    binding_sha256: str
    expires_at: str
    source: str = "plan"  # "plan" (part of an approved plan) or "hold" (one approved held call)
    approval_id: Optional[str] = None
    expected_state_version: Optional[int] = None  # the sink refuses the step if the world moved (STALE)
    call_id: Optional[str] = None  # a step approved for one held call only matches that call id ...
    session_id: Optional[str] = None  # ... in that session


class StepStore:
    def __init__(self):
        self._steps: dict = {}
        self._consumed: set = set()
        self._order: list = []
        self._lock = threading.Lock()

    def add(self, step: ApprovedStep) -> None:
        parse_ts(step.expires_at)  # refuse a step with no usable expiry
        with self._lock:
            if step.step_id in self._steps:
                raise ValueError(f"duplicate step id {step.step_id}")
            self._steps[step.step_id] = step
            self._order.append(step.step_id)

    def match(self, tool: str, args: Mapping[str, Any], now: str, call_id: Optional[str] = None,
              session_id: Optional[str] = None) -> Optional[ApprovedStep]:
        binding = args_binding(tool, dict(args))
        t = parse_ts(now)
        with self._lock:
            for sid in self._order:
                s = self._steps[sid]
                if sid in self._consumed or s.tool != tool or s.binding_sha256 != binding:
                    continue
                if parse_ts(s.expires_at) <= t:
                    continue
                if (s.call_id is not None and s.call_id != call_id) or (s.session_id is not None and s.session_id != session_id):
                    continue
                return s
        return None

    def consume(self, step_id: str) -> bool:
        with self._lock:
            if step_id not in self._steps or step_id in self._consumed:
                return False
            self._consumed.add(step_id)
            return True

    def get(self, step_id: str) -> Optional[ApprovedStep]:
        with self._lock:
            return self._steps.get(step_id)

    def all_steps(self) -> list:
        with self._lock:
            return [self._steps[i] for i in self._order]

    def is_consumed(self, step_id: str) -> bool:
        with self._lock:
            return step_id in self._consumed
