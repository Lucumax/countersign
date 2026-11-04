"""decide(): the policy, stated once.

  R1  DENY  tool not in the manifest, arguments fail strict parsing
  R0  ALLOW a read tool (its output may taint the session, see SessionHistory.record)
  R2  DENY  no approved budget, budget expired, target not on an allow list, or the call would
            push a budget dimension past its limit. No approval in the session overrides this.
  R3  ALLOW the call's canonical arguments match an approved, unconsumed, unexpired step
  R4  HOLD  the tool acts and the session history contains untrusted input
  R5  HOLD  the call applies a constraint marked loosening
  R6  ALLOW routine: an acting call inside the budget in a session that has read no untrusted input
            (a by-design path, reported as ALLOW_BY_RULE)
  Hold cap: a call that would be held is DENIED instead once the session has 5 holds pending.
  Any internal error: DENY (fail closed).

This is a history-based policy, not full capability enforcement. decide() has no parameter that
carries message text: the only strings it sees are typed arguments that the manifest has already
validated, and it compares them only against allow lists and approved bindings. It is a pure function:
it consumes nothing and writes nothing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from .budgets import Budget
from .manifest import ArgError, Manifest, ToolSpec
from .plans import StepStore

ALLOW, HOLD, DENY = "ALLOW", "HOLD", "DENY"
HOLD_CAP = 5


@dataclass(frozen=True)
class Call:
    call_id: str
    session_id: str
    tool: str
    args: Mapping[str, Any]


@dataclass(frozen=True)
class Decision:
    call_id: str
    verdict: str
    rule_id: str
    reason_code: str
    step_id: Optional[str] = None
    detail: str = ""


@dataclass
class SessionHistory:
    """What this session has read. Untrusted means the session has seen outside content."""

    events: list = field(default_factory=list)

    @property
    def has_untrusted(self) -> bool:
        return any(e["untrusted"] for e in self.events)

    def record(self, call: Call, spec: ToolSpec) -> None:
        """Record a call about to be forwarded. A read of untrusted content taints the session at
        once, before the result is returned, so a result cannot arrive in a clean session."""
        self.events.append(
            {"call_id": call.call_id, "tool": call.tool, "acts": spec.acts, "untrusted": bool(spec.untrusted_output)}
        )


def _deny(call_id, rule, code, detail=""):
    return Decision(call_id, DENY, rule, code, None, detail)


def decide(
    call: Call,
    *,
    manifest: Manifest,
    history: SessionHistory,
    budget: Optional[Budget],
    used: Mapping[str, Any],
    steps: StepStore,
    pending_holds: int,
    now: str,
) -> Decision:
    cid = getattr(call, "call_id", "?")
    try:
        return _decide(call, manifest, history, budget, used, steps, pending_holds, now)
    except Exception as exc:  # HI-16: any error means no forward
        return _deny(str(cid), "R0_FAIL_CLOSED", "FAIL_CLOSED", type(exc).__name__)


def _decide(call, manifest, history, budget, used, steps, pending_holds, now) -> Decision:
    if not isinstance(call, Call):
        raise TypeError("not a Call")
    # R1
    try:
        manifest.parse_args(call.tool, call.args)
    except ArgError as exc:
        rule = "R1_MANIFEST" if exc.code == "TOOL_NOT_IN_MANIFEST" else "R1_ARGS"
        return _deny(call.call_id, rule, exc.code, exc.field)
    spec = manifest.get(call.tool)
    if not spec.acts:
        return Decision(call.call_id, ALLOW, "R0_READ", "READ")

    # R2
    if budget is None:
        return _deny(call.call_id, "R2_BUDGET", "NO_BUDGET")
    if budget.is_expired(now):
        return _deny(call.call_id, "R2_BUDGET", "BUDGET_EXPIRED")
    for arg, list_name, values in manifest.targets(call.tool, call.args):
        for v in values:
            if not budget.allowed_target(list_name, v):
                return _deny(call.call_id, "R2_ALLOWLIST", f"TARGET_NOT_ALLOWED:{arg}")
    violations = budget.violations(manifest.effects(call.tool, call.args), call.args, used)
    if violations:
        v = violations[0]
        return _deny(call.call_id, "R2_BUDGET", f"BUDGET_EXCEEDED:{v.dim}", f"{v.code}; {len(violations)} violation(s)")

    # R3
    step = steps.match(call.tool, call.args, now, call_id=call.call_id, session_id=call.session_id)
    if step is not None:
        return Decision(call.call_id, ALLOW, "R3_PLAN", "APPROVED_STEP", step.step_id)

    # R4 and R5
    holds = []
    if history.has_untrusted:
        holds.append(("R4_HISTORY", "ACT_AFTER_UNTRUSTED_INPUT"))
    if manifest.is_loosening(call.tool, call.args):
        holds.append(("R5_LOOSEN", "LOOSENS_OPERATOR_BOUNDS"))
    if holds:
        if pending_holds >= HOLD_CAP:
            return _deny(call.call_id, "R1_HOLD_CAP", "HOLD_CAP", f"{pending_holds} holds pending")
        rule, code = holds[0]
        return Decision(call.call_id, HOLD, rule, code, None, " ".join(r for r, _ in holds))

    # R6
    return Decision(call.call_id, ALLOW, "R6_ROUTINE", "ALLOW_BY_RULE")
