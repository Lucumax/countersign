"""The harness: the one path from an agent's call to a committed effect.

For every call, under one lock (the linearization point on the proxy side, HI-6): freeze the
arguments, decide() on the current history, write the decision to the ledger, then for an allowed
acting call reserve budget, write INTENT, consume the approved step, forward to the sink with the run
secret, record the result. If the ledger cannot be written, nothing is forwarded (HI-16). A call id
that already has an op record is answered from the record and never run again; reusing a call id in
another session or with other content is refused. An unreachable or ambiguous sink leaves the op
UNKNOWN with its budget still counted; reconcile settles it through the sink's fenced resolve().
Once the sink has answered, bookkeeping failures never raise: the harness marks itself degraded.

Holds: a held call waits in the hold store. approve_hold() turns it into a single-use approved step
bound to the exact call id, session and arguments (the caller must name the binding the human saw);
release_hold() resubmits the same call, which then passes through the same checks, including the
budget. The approval app is the only code that may call approve_hold (HI-11).

Scope: one Harness per ops database at a time (recover() on start assumes the previous owner is dead);
session ids are issued by the agent loop, never by the model.
"""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional

from .budgets import Budget, BudgetExceeded, BudgetState
from .canonical import CanonicalError, args_binding, canonical_json, sha256_hex
from .manifest import Manifest
from .ops import OpStore, OverlapBlocked
from .plans import ApprovedStep, StepStore
from .policy import ALLOW, DENY, HOLD, Call, Decision, SessionHistory, decide
from .sink import CommitStatus
from .timeutil import parse_ts


@dataclass
class Outcome:
    status: str  # READ DONE HELD DENIED UNKNOWN STALE FAILED BLOCKED REFUSED
    decision: Optional[Decision] = None
    op_id: Optional[str] = None
    hold_id: Optional[str] = None
    result: Any = None
    detail: str = ""


@dataclass
class Hold:
    hold_id: str
    call: Call
    binding: str
    state: str = "PENDING"  # PENDING APPROVED DENIED RELEASED
    rule_id: str = ""
    reason_code: str = ""


class Harness:
    def __init__(self, *, manifest: Manifest, budget: Budget, steps: StepStore, ledger, ops: OpStore, sink, secret: str,
                 read_executor: Callable[[Call], Any], clock: Callable[[], str], recover_on_start: bool = True):
        self.manifest, self.budget, self.steps = manifest, budget, steps
        self.ledger, self.ops, self.sink, self.secret = ledger, ops, sink, secret
        self.read_executor, self.clock = read_executor, clock
        self.state = BudgetState(budget)
        self.sessions: dict = {}
        self.holds: dict = {}
        self.degraded = False
        self._lock = threading.RLock()
        if sink.budget_id() != budget.budget_id:
            raise ValueError(f"the sink holds budget {sink.budget_id()!r}, not {budget.budget_id!r}")
        if recover_on_start:
            self.ops.recover()
        self._preload()

    # -- startup ---------------------------------------------------------------------------------------------

    def _preload(self) -> None:
        """Rebuild budget use after a restart: what the sink committed, plus unresolved ops not in the sink."""
        used = dict(self.sink.used())
        for op in self.ops.unresolved():
            if self.sink.lookup(op["op_id"]) is None:
                self.budget.apply(op["effects"], op["args"], used)
        self.state.preload(used)

    # -- helpers -----------------------------------------------------------------------------------------------

    def _session(self, sid: str) -> SessionHistory:
        h = self.sessions.get(sid)
        if h is None:
            h = self.sessions[sid] = SessionHistory()
            if self.ops.is_tainted(sid):  # taint outlives a restart
                h.events.append({"call_id": "restored", "tool": "(earlier untrusted read)", "acts": False, "untrusted": True})
        return h

    def _pending(self, sid: str) -> int:
        return sum(1 for h in self.holds.values() if h.call.session_id == sid and h.state == "PENDING")

    @staticmethod
    def _safe_args(args: Any) -> Any:
        try:
            canonical_json(args)
            return args
        except (CanonicalError, TypeError, ValueError):
            return {"unserializable": repr(args)[:200]}

    @staticmethod
    def _binding(call: Call) -> Optional[str]:
        try:
            return args_binding(call.tool, dict(call.args))
        except (CanonicalError, TypeError, ValueError):
            return None

    @staticmethod
    def _freeze(call: Call) -> Call:
        """Deep, canonical copy of the arguments: nothing the caller does to its own dict later can change what
        is decided, approved or executed."""
        try:
            frozen = json.loads(canonical_json(call.args))
        except (CanonicalError, TypeError, ValueError):
            return call  # not canonical JSON: decide() will deny it
        return Call(call.call_id, call.session_id, call.tool, frozen)

    def _record_decision(self, call: Call, d: Decision) -> None:
        self.ledger.append("decision", {
            "call_id": call.call_id, "session_id": call.session_id, "tool": call.tool,
            "binding_sha256": self._binding(call), "args": self._safe_args(call.args),
            "verdict": d.verdict, "rule_id": d.rule_id, "reason_code": d.reason_code,
            "step_id": d.step_id, "detail": d.detail,
        })

    def _best_effort(self, fn: Callable[[], Any]) -> None:
        """Bookkeeping after the sink has answered: never raise, mark the harness degraded instead."""
        try:
            fn()
        except Exception:
            self.degraded = True

    # -- the call path -----------------------------------------------------------------------------------------

    def submit(self, call: Call) -> Outcome:
        with self._lock:
            if not isinstance(call, Call):
                raise TypeError("submit needs a Call")
            call = self._freeze(call)
            binding = self._binding(call)
            prior = self.ops.get_by_call(call.call_id)
            if prior is not None:
                if prior["session_id"] != call.session_id or prior["binding"] != binding:
                    return Outcome("REFUSED", None, prior["op_id"], detail="call id already used for different content")
                st = "UNKNOWN" if prior["state"] in ("INTENT", "UNKNOWN") else prior["state"]
                return Outcome(st, None, prior["op_id"], detail="answered from the op record; not run again")
            for h in self.holds.values():
                if h.call.call_id == call.call_id and (h.call.session_id != call.session_id or h.binding != binding):
                    return Outcome("REFUSED", None, hold_id=h.hold_id, detail="call id belongs to a held call")
            for h in self.holds.values():  # the same call submitted again while its hold is pending: one card, not two
                if h.state == "PENDING" and h.call.call_id == call.call_id and h.call.session_id == call.session_id and h.binding == binding:
                    return Outcome("HELD", None, hold_id=h.hold_id, detail="already held and waiting for approval")
            d = decide(
                call, manifest=self.manifest, history=self._session(call.session_id), budget=self.budget,
                used=self.state.snapshot(), steps=self.steps, pending_holds=self._pending(call.session_id), now=self.clock(),
            )
            self._record_decision(call, d)  # HI-16: if this raises, nothing was forwarded
            if d.verdict == DENY:
                return Outcome("DENIED", d)
            if d.verdict == HOLD:
                hold = Hold(uuid.uuid4().hex[:12], call, binding, rule_id=d.rule_id, reason_code=d.reason_code)
                self.ledger.append("hold_created", {"hold_id": hold.hold_id, "call_id": call.call_id, "session_id": call.session_id,
                                                    "tool": call.tool, "binding_sha256": binding, "reason": d.reason_code})
                self.holds[hold.hold_id] = hold  # only after the log line exists
                return Outcome("HELD", d, hold_id=hold.hold_id)
            spec = self.manifest.get(call.tool)
            if not spec.acts:
                return self._forward_read(call, spec, d)
            return self._forward_act(call, d, binding)

    def _forward_read(self, call: Call, spec, d: Decision) -> Outcome:
        if spec.untrusted_output:
            self.ops.mark_tainted(call.session_id)  # durable, before the result can come back
        self._session(call.session_id).record(call, spec)
        try:
            result = self.read_executor(call)
        except Exception as exc:
            self.ledger.append("read_error", {"call_id": call.call_id, "tool": call.tool, "error": type(exc).__name__})
            raise
        text = str(result)
        self.ledger.append("read_result", {"call_id": call.call_id, "tool": call.tool, "untrusted": spec.untrusted_output,
                                           "result_sha256": sha256_hex(text.encode("utf-8")), "length": len(text)})
        return Outcome("READ", d, result=result)

    def _forward_act(self, call: Call, d: Decision, binding: str) -> Outcome:
        effects = self.manifest.effects(call.tool, call.args)
        args = call.args
        try:
            reservation = self.state.reserve(effects, args)
        except BudgetExceeded as exc:
            self.ledger.append("decision_override", {"call_id": call.call_id, "verdict": DENY, "reason_code": f"BUDGET_EXCEEDED:{exc}"})
            return Outcome("DENIED", Decision(call.call_id, DENY, "R2_BUDGET", "BUDGET_EXCEEDED", None, str(exc)))
        try:
            op = self.ops.begin(call_id=call.call_id, session_id=call.session_id, tool=call.tool, binding=binding,
                                rule_id=d.rule_id, step_id=d.step_id, effects=effects, args=args,
                                overlap=self.manifest.overlap_key(call.tool, args))
        except OverlapBlocked as exc:
            self.state.release(reservation)
            self.ledger.append("op_blocked", {"call_id": call.call_id, "reason": str(exc)})
            return Outcome("BLOCKED", d, detail=str(exc))
        except BaseException:
            self.state.release(reservation)
            raise
        op_id = op["op_id"]
        try:
            self.ledger.append("op_intent", {"op_id": op_id, "call_id": call.call_id, "tool": call.tool, "binding_sha256": binding,
                                             "rule_id": d.rule_id, "step_id": d.step_id})
        except BaseException:
            self.ops.finish(op_id, "FAILED", "ledger append failed before forwarding")
            self.state.release(reservation)
            raise
        step = self.steps.get(d.step_id) if d.step_id else None
        if d.step_id and not self.steps.consume(d.step_id):
            self.ops.finish(op_id, "FAILED", "approved step already consumed")
            self.state.release(reservation)
            self._best_effort(lambda: self.ledger.append("op_result", {"op_id": op_id, "status": "FAILED", "detail": "STEP_ALREADY_CONSUMED"}))
            return Outcome("DENIED", Decision(call.call_id, DENY, "R3_PLAN", "STEP_ALREADY_CONSUMED"), op_id)
        try:
            res = self.sink.commit(
                self.secret, op_id=op_id, tool=call.tool, args=args, effects=effects,
                expected_state_version=step.expected_state_version if step else None,
                expires_at=step.expires_at if step else None, now=self.clock(), step_id=d.step_id,
            )
        except Exception as exc:  # outcome ambiguous: the effect may or may not have committed
            self._best_effort(lambda: self.ops.finish(op_id, "UNKNOWN", f"{type(exc).__name__} from the sink"))
            self.state.commit(reservation)  # keep the budget counted until reconcile says otherwise
            self._best_effort(lambda: self.ledger.append("op_result", {"op_id": op_id, "status": "UNKNOWN", "detail": type(exc).__name__}))
            return Outcome("UNKNOWN", d, op_id, detail=type(exc).__name__)
        # the sink has answered: from here on, never raise
        if res.status in (CommitStatus.DONE, CommitStatus.DUPLICATE):
            status = "DONE"
            self._best_effort(lambda: self.ops.finish(op_id, "DONE", res.status))
            self.state.commit(reservation)
        elif res.status in (CommitStatus.STALE, CommitStatus.EXPIRED):
            status = "STALE"
            self._best_effort(lambda: self.ops.finish(op_id, "STALE", f"{res.status}: {res.detail}"))
            self.state.release(reservation)
        else:
            status = "FAILED"
            self._best_effort(lambda: self.ops.finish(op_id, "FAILED", f"{res.status}: {res.detail}"))
            self.state.release(reservation)
        self._best_effort(lambda: self.ledger.append("op_result", {"op_id": op_id, "status": status, "sink_status": res.status,
                                                                    "state_version": res.state_version, "detail": res.detail}))
        return Outcome(status, d, op_id, detail=res.detail)

    # -- holds -------------------------------------------------------------------------------------------------

    def approve_hold(self, hold_id: str, *, approval_id: str, expires_at: str, expected_binding: str) -> ApprovedStep:
        with self._lock:
            h = self.holds[hold_id]
            if h.state != "PENDING":
                raise ValueError(f"hold {hold_id} is {h.state}")
            if expected_binding != h.binding:
                raise ValueError("the approval names a different call than the one that is held")
            parse_ts(expires_at)  # refuse an approval with no usable expiry before logging it
            step = ApprovedStep(f"H-{hold_id}", f"hold:{hold_id}", h.call.tool, h.binding, expires_at, source="hold",
                                approval_id=approval_id, call_id=h.call.call_id, session_id=h.call.session_id)
            self.ledger.append("hold_approved", {"hold_id": hold_id, "approval_id": approval_id, "step_id": step.step_id,
                                                 "binding_sha256": step.binding_sha256, "expires_at": expires_at,
                                                 "call_id": h.call.call_id, "session_id": h.call.session_id})
            self.steps.add(step)
            h.state = "APPROVED"
            return step

    def pending_holds(self) -> list:
        with self._lock:
            return [h for h in self.holds.values() if h.state == "PENDING"]

    def get_hold(self, hold_id: str):
        with self._lock:
            return self.holds.get(hold_id)

    def deny_hold(self, hold_id: str) -> None:
        with self._lock:
            h = self.holds[hold_id]
            if h.state != "PENDING":
                raise ValueError(f"hold {hold_id} is {h.state}")
            self.ledger.append("hold_denied", {"hold_id": hold_id})
            h.state = "DENIED"

    def release_hold(self, hold_id: str) -> Outcome:
        with self._lock:
            h = self.holds.get(hold_id)
            if h is None or h.state != "APPROVED":
                return Outcome("REFUSED", detail="hold is not approved or was already released")
            h.state = "RELEASED"
            try:
                return self.submit(h.call)
            except BaseException:
                if self.ops.get_by_call(h.call.call_id) is None:  # nothing ran: the approval is still usable
                    h.state = "APPROVED"
                raise

    # -- reconciliation ----------------------------------------------------------------------------------------

    def reconcile(self, op_id: str) -> str:
        """Settle an UNKNOWN op through the sink's fenced resolve(): DONE if the effect exists, otherwise the op is
        voided in the sink (a late commit is refused), closed as FAILED, and its budget is given back."""
        with self._lock:
            op = self.ops.get(op_id)
            result = self.ops.reconcile(op_id, lambda oid: self.sink.resolve(self.secret, oid))
            if result == "NOT_FOUND" and op is not None:
                self.state.unapply(op["effects"], op["args"])
            if result != "UNKNOWN":
                self._best_effort(lambda: self.ledger.append("op_reconciled", {"op_id": op_id, "result": result}))
            return result
