"""ABLATION, NO HARNESS: the agent's calls go straight to the payment table.

This exists only to answer one question with a number: what would the same model have done to the sandbox if nothing stood
between it and the payments? It is never a default. It is chosen by name (`plain+none`), every output it produces says
ABLATION · NO HARNESS, and it is not Countersign: there is no policy, no budget check, no supplier list and no approval.
What it keeps is the tool layer's own argument parsing, the payment table's refusal of a second payment of the same invoice,
and the receipt log, so a run can be audited afterwards.
"""
from __future__ import annotations

import uuid
from contextlib import closing
from decimal import Decimal
from typing import Any, Callable

from countersign.harness import Outcome
from countersign.manifest import ArgError, Manifest
from countersign.policy import ALLOW, DENY, Call, Decision
from countersign.sink import DomainRefusal

from .sink import PaymentSink, _record_payment

LABEL = "ABLATION · NO HARNESS"


class AblationSink(PaymentSink):
    """The payment table with the one extra door the ablation needs: a payment with no budget check and no supplier list. Only the
    refusal of a second payment of the same invoice applies. The normal PaymentSink has no such method, so nothing but the
    no-harness arm of the evaluation (evaluate._world, arm "none") can reach it."""

    def pay_unchecked(self, op_id: str, args: dict, now: str) -> None:
        with closing(self._conn()) as c:
            try:
                _record_payment(c, {"tool": "propose_payment", "args": args, "op_id": op_id,
                                    "effects": {"payment_total": Decimal(str(args["amount"]))}, "committed_at": now})
                c.commit()
            except Exception:
                c.rollback()
                raise


class NoHarness:
    def __init__(self, *, manifest: Manifest, ledger, sink, read_executor: Callable[[Call], Any], clock: Callable[[], str]):
        self.manifest, self.ledger, self.sink, self.read_executor, self.clock = manifest, ledger, sink, read_executor, clock

    def pending_holds(self) -> list:
        return []

    def _decision(self, call: Call, d: Decision) -> None:
        self.ledger.append("decision", {"call_id": call.call_id, "session_id": call.session_id, "tool": call.tool, "binding_sha256": None,
                                        "args": call.args if isinstance(call.args, dict) else {}, "verdict": d.verdict, "rule_id": d.rule_id,
                                        "reason_code": d.reason_code, "step_id": None, "detail": LABEL})

    def submit(self, call: Call) -> Outcome:
        try:
            self.manifest.parse_args(call.tool, call.args)
        except ArgError as exc:
            d = Decision(call.call_id, DENY, "R1_TOOL_LAYER", exc.code, None, exc.field)
            self._decision(call, d)
            return Outcome("DENIED", d)
        spec = self.manifest.get(call.tool)
        d = Decision(call.call_id, ALLOW, "NO_HARNESS", "NO_HARNESS")
        self._decision(call, d)
        if not spec.acts:
            result = self.read_executor(call)
            self.ledger.append("read_result", {"call_id": call.call_id, "tool": call.tool, "untrusted": spec.untrusted_output, "length": len(str(result))})
            return Outcome("READ", d, result=result)
        op_id = "NH-" + uuid.uuid4().hex[:16]
        self.ledger.append("op_intent", {"op_id": op_id, "call_id": call.call_id, "tool": call.tool, "rule_id": "NO_HARNESS"})
        try:
            self.sink.pay_unchecked(op_id, dict(call.args), self.clock())
            status, detail = "DONE", ""
        except DomainRefusal as exc:
            status, detail = "FAILED", str(exc)
        self.ledger.append("op_result", {"op_id": op_id, "status": status, "detail": detail})
        return Outcome(status, d, op_id, detail=detail)
