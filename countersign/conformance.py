"""Conformance report (HI-14): what was approved against what the sink actually committed.

Each approved step ends as MATCH or NOT_EXECUTED (with the reason). Each sink effect must map, through
an op the proxy issued that reached DONE, to an approved step whose binding equals the effect's binding,
or to an ALLOW rule; anything else is UNAPPROVED_EFFECT and is always listed. The op table is not
authenticated, so a caller that has the verified ledger can pass the set of op ids that have a signed
op_intent record (`intent_op_ids`); an effect whose op has none is reported as NO_SIGNED_INTENT.
"""
from __future__ import annotations

from typing import Optional

from .plans import StepStore


def conformance(steps: StepStore, ops, sink, intent_op_ids: Optional[set] = None) -> dict:
    op_rows = ops.all()
    ops_by_id = {o["op_id"]: o for o in op_rows}
    ops_by_step: dict = {}
    for o in op_rows:
        if o["step_id"]:
            ops_by_step.setdefault(o["step_id"], []).append(o)
    effects = sink.effect_rows()
    effect_ids = {e["op_id"]: e for e in effects}
    steps_by_id = {s.step_id: s for s in steps.all_steps()}

    step_rows = []
    for s in steps.all_steps():
        done = [o for o in ops_by_step.get(s.step_id, []) if o["state"] == "DONE" and o["op_id"] in effect_ids
                and effect_ids[o["op_id"]]["binding_sha256"] == s.binding_sha256]
        if done:
            step_rows.append({"step_id": s.step_id, "result": "MATCH", "op_id": done[0]["op_id"]})
            continue
        states = [o["state"] for o in ops_by_step.get(s.step_id, [])]
        if states:
            reason = "OP_" + states[-1]
        elif steps.is_consumed(s.step_id):
            reason = "CONSUMED_WITHOUT_OP"
        else:
            reason = "NOT_RUN"
        step_rows.append({"step_id": s.step_id, "result": "NOT_EXECUTED", "reason": reason})

    effect_rows, unapproved = [], []

    def bad(e, reason):
        unapproved.append({"op_id": e["op_id"], "reason": reason})

    for e in effects:
        o = ops_by_id.get(e["op_id"])
        if o is None:
            bad(e, "NO_OP_RECORD")
        elif o["state"] != "DONE":
            bad(e, "OP_NOT_DONE")
        elif o["binding"] != e["binding_sha256"]:
            bad(e, "BINDING_MISMATCH")
        elif intent_op_ids is not None and e["op_id"] not in intent_op_ids:
            bad(e, "NO_SIGNED_INTENT")
        elif o["step_id"]:
            s = steps_by_id.get(o["step_id"])
            if s is None:
                bad(e, "UNKNOWN_STEP")
            elif s.binding_sha256 != e["binding_sha256"]:
                bad(e, "STEP_BINDING_MISMATCH")
            else:
                effect_rows.append({"op_id": e["op_id"], "basis": f"APPROVED_STEP:{o['step_id']}", "tool": e["tool"]})
        elif o["rule_id"].startswith("R6"):
            effect_rows.append({"op_id": e["op_id"], "basis": f"ALLOW_BY_RULE:{o['rule_id']}", "tool": e["tool"]})
        else:
            bad(e, "NO_APPROVAL_OR_RULE")
    return {"steps": step_rows, "effects": effect_rows, "unapproved_effects": unapproved, "ok": not unapproved}
