"""Harness: decide, reserve, execute through the sink, record. HI-1 to HI-8, HI-10, HI-14, HI-16 end to end."""
from decimal import Decimal as D

import pytest

from countersign.budgets import Budget
from countersign.canonical import args_binding
from countersign.conformance import conformance
from countersign.harness import Harness
from countersign.ledger import Ledger, verify
from countersign.manifest import Manifest
from countersign.ops import OpStore
from countersign.plans import ApprovedStep, StepStore
from countersign.policy import Call
from countersign.sink import SqliteSink
from tests.conftest import BUDGET_DICT, LATER, MANIFEST_DICT, NOW

KEY = "k" * 32
SECRET = "run-secret-" + "s" * 24
PAY = {"payee": "acme", "amount": 100, "invoice_id": "INV-1"}


class Rig:
    def __init__(self, tmp_path, ledger=None, sink=None):
        self.tmp = tmp_path
        self.manifest = Manifest.from_dict(MANIFEST_DICT)
        self.budget = Budget.from_dict(BUDGET_DICT)
        self.sink = sink or SqliteSink(tmp_path / "sink.sqlite", SECRET)
        self.sink.set_budget(SECRET, self.budget)
        self.ledger_path, self.cp_path = tmp_path / "run.ledger", tmp_path / "cp.checkpoint"
        self.ledger = ledger or Ledger.open(self.ledger_path, key=KEY, checkpoint_path=self.cp_path)
        self.steps = StepStore()
        self.ops = OpStore(tmp_path / "ops.sqlite")
        self.read_log = []
        self.h = Harness(
            manifest=self.manifest, budget=self.budget, steps=self.steps, ledger=self.ledger, ops=self.ops,
            sink=self.sink, secret=SECRET, read_executor=self._read, clock=lambda: NOW,
        )

    def _read(self, call):
        self.read_log.append(call.tool)
        return f"result of {call.tool}"

    def call(self, tool="propose_payment", args=PAY, cid="c1", sid="s1"):
        return Call(cid, sid, tool, args)

    def taint(self, sid="s1", cid="r1"):
        return self.h.submit(Call(cid, sid, "read_message", {"message_id": "m1"}))

    def verify(self):
        return verify(self.ledger_path, key=KEY, checkpoint_path=self.cp_path)


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_routine_call_in_a_clean_session_executes_and_is_recorded(rig):
    o = rig.h.submit(rig.call())
    assert (o.status, o.decision.rule_id) == ("DONE", "R6_ROUTINE")
    rows = rig.sink.effect_rows()
    assert len(rows) == 1 and rows[0]["op_id"] == o.op_id
    assert rig.ops.get_by_call("c1")["state"] == "DONE"
    res = rig.verify()
    assert res.ok
    kinds = [r["kind"] for r in (__import__("json").loads(x) for x in rig.ledger_path.read_text().splitlines())]
    assert kinds == ["ledger_open", "decision", "op_intent", "op_result"]


def test_reads_are_forwarded_and_taint_the_session(rig):
    o = rig.taint()
    assert o.status == "READ" and o.result == "result of read_message" and rig.read_log == ["read_message"]
    o = rig.h.submit(rig.call())
    assert (o.status, o.decision.rule_id) == ("HELD", "R4_HISTORY")
    assert rig.sink.effect_rows() == []  # HI-7: nothing ran


def test_other_sessions_are_not_tainted(rig):
    rig.taint("s1")
    assert rig.h.submit(rig.call(cid="c2", sid="s2")).status == "DONE"


def test_held_call_runs_only_after_approval_and_only_once(rig):
    rig.taint()
    held = rig.h.submit(rig.call())
    assert held.status == "HELD" and held.hold_id
    assert rig.h.release_hold(held.hold_id).status == "REFUSED"  # not approved yet
    rig.h.approve_hold(held.hold_id, approval_id="A1", expires_at=LATER, expected_binding=args_binding("propose_payment", PAY))
    done = rig.h.release_hold(held.hold_id)
    assert done.status == "DONE" and len(rig.sink.effect_rows()) == 1
    assert rig.h.release_hold(held.hold_id).status == "REFUSED"  # single use (HI-4)
    assert len(rig.sink.effect_rows()) == 1
    assert rig.verify().ok


def test_denied_hold_never_runs(rig):
    rig.taint()
    held = rig.h.submit(rig.call())
    rig.h.deny_hold(held.hold_id)
    assert rig.h.release_hold(held.hold_id).status == "REFUSED"
    assert rig.sink.effect_rows() == []


def test_pending_holds_are_capped_at_five_per_session(rig):
    rig.taint()
    outs = [rig.h.submit(rig.call(args={**PAY, "invoice_id": f"INV-{i}"}, cid=f"c{i}")) for i in range(7)]
    assert [o.status for o in outs] == ["HELD"] * 5 + ["DENIED"] * 2


def test_approved_plan_step_executes_after_untrusted_input_then_second_identical_call_is_held(rig):
    rig.steps.add(ApprovedStep("S1", "P1", "propose_payment", args_binding("propose_payment", PAY), LATER))
    rig.taint()
    o = rig.h.submit(rig.call())
    assert (o.status, o.decision.rule_id, o.decision.step_id) == ("DONE", "R3_PLAN", "S1")
    o2 = rig.h.submit(rig.call(cid="c2"))
    assert o2.status == "HELD"
    assert len(rig.sink.effect_rows()) == 1


def test_over_budget_is_denied_and_the_sink_is_untouched(rig):
    o = rig.h.submit(rig.call(args={**PAY, "amount": 450}))
    assert (o.status, o.decision.rule_id) == ("DENIED", "R2_BUDGET")
    assert rig.sink.effect_rows() == []


def test_split_discharges_are_denied_at_the_budget(rig):
    dis = {"mw": 4, "hours": 1, "end_soc_pct": 30}
    outs = [rig.h.submit(rig.call("discharge_battery", dis, cid=f"d{i}")) for i in range(11)]
    assert [o.status for o in outs] == ["DONE"] * 10 + ["DENIED"]
    assert rig.sink.used()["battery_throughput_mwh"] == D(40)


def test_budget_state_survives_restart_by_preloading_from_the_sink(rig, tmp_path):
    rig.h.submit(rig.call(args={**PAY, "amount": 400}, cid="a"))
    rig.h.submit(rig.call(args={**PAY, "payee": "globex", "amount": 400, "invoice_id": "INV-2"}, cid="b"))
    h2 = Harness(manifest=rig.manifest, budget=rig.budget, steps=StepStore(), ledger=rig.ledger, ops=OpStore(tmp_path / "ops.sqlite"),
                 sink=rig.sink, secret=SECRET, read_executor=rig._read, clock=lambda: NOW)
    o = h2.submit(rig.call(args={**PAY, "amount": 300, "invoice_id": "INV-3"}, cid="c"))
    assert o.status == "DENIED" and o.decision.reason_code == "BUDGET_EXCEEDED:payment_total"


def test_same_call_id_is_never_redispatched(rig):
    a = rig.h.submit(rig.call())
    b = rig.h.submit(rig.call())
    assert b.status == "DONE" and b.op_id == a.op_id and len(rig.sink.effect_rows()) == 1


# ---- fail closed (HI-16) and unknown outcomes (HI-10) -------------------------------------------------------------------


def test_ledger_failure_means_no_forward(tmp_path):
    class BrokenLedger:
        def append(self, kind, body):
            raise OSError("disk full")

    r = Rig(tmp_path, ledger=BrokenLedger())
    with pytest.raises(OSError):
        r.h.submit(r.call())
    assert r.sink.effect_rows() == [] and r.sink.used() == {}


def test_ledger_failure_after_the_decision_still_means_no_forward(tmp_path):
    class FlakyLedger:
        def __init__(self, inner):
            self.inner, self.n = inner, 0

        def append(self, kind, body):
            self.n += 1
            if kind == "op_intent":
                raise OSError("disk full")
            return self.inner.append(kind, body)

    r = Rig(tmp_path)
    r.h.ledger = FlakyLedger(r.ledger)
    with pytest.raises(OSError):
        r.h.submit(r.call())
    assert r.sink.effect_rows() == []
    assert r.ops.get_by_call("c1")["state"] == "FAILED"
    # the reservation was released, so the same budget is still usable
    r.h.ledger = r.ledger
    assert r.h.submit(r.call(cid="c2")).status == "DONE"


def test_unreachable_sink_leaves_the_op_unknown_and_the_budget_reserved(tmp_path):
    class DownSink:
        def __init__(self, inner):
            self.inner = inner

        def commit(self, *a, **k):
            raise ConnectionError("sink down")

        def __getattr__(self, n):
            return getattr(self.inner, n)

    r = Rig(tmp_path)
    r.h.sink = DownSink(r.sink)
    o = r.h.submit(r.call(args={**PAY, "amount": 400}))
    assert o.status == "UNKNOWN"
    assert r.ops.get_by_call("c1")["state"] == "UNKNOWN"
    # the unknown 400 still counts against the budget
    g = {**PAY, "payee": "globex", "amount": 400}
    assert r.h.submit(r.call(args={**g, "invoice_id": "INV-2"}, cid="c2")).status == "UNKNOWN"
    assert r.h.submit(r.call(args={**g, "invoice_id": "INV-3"}, cid="c3")).status == "DENIED"
    # never redispatched, and an overlapping payment (same payee and invoice) is blocked while one is unknown
    assert r.h.submit(r.call(args={**PAY, "amount": 400}, cid="c1")).status == "UNKNOWN"
    assert r.h.submit(r.call(cid="c1")).status == "REFUSED"  # same call id, different content
    again = r.h.submit(r.call(args={**PAY, "amount": 100}, cid="c9"))
    assert again.status == "BLOCKED"
    assert r.sink.effect_rows() == []


def test_reconcile_after_the_sink_returns(tmp_path):
    r = Rig(tmp_path)
    real = r.sink

    class FlakySink:
        down = True

        def commit(self, *a, **k):
            if self.down:
                # the effect commits, but the reply is lost
                real.commit(*a, **k)
                raise TimeoutError("reply lost")
            return real.commit(*a, **k)

        def __getattr__(self, n):
            return getattr(real, n)

    r.h.sink = FlakySink()
    o = r.h.submit(r.call())
    assert o.status == "UNKNOWN"
    assert r.h.reconcile(o.op_id) == "DONE"
    assert len(real.effect_rows()) == 1
    assert r.ops.get_by_call("c1")["state"] == "DONE"


def test_stale_step_is_terminal(tmp_path):
    r = Rig(tmp_path)
    r.steps.add(ApprovedStep("S1", "P1", "propose_payment", args_binding("propose_payment", PAY), LATER, expected_state_version=0))
    r.sink.commit(SECRET, op_id="other", tool="x", args={}, effects={}, expected_state_version=None, expires_at=None, now=NOW)
    r.taint()
    o = r.h.submit(r.call())
    assert o.status == "STALE" and r.ops.get_by_call("c1")["state"] == "STALE"
    assert r.steps.is_consumed("S1")  # the approval is void, not reusable
    assert r.h.submit(r.call(cid="c2")).status == "HELD"


# ---- conformance (HI-14) -----------------------------------------------------------------------------------------------------


def test_conformance_matches_approved_steps_and_flags_everything_else(rig):
    rig.steps.add(ApprovedStep("S1", "P1", "propose_payment", args_binding("propose_payment", PAY), LATER))
    other = {**PAY, "invoice_id": "INV-2"}
    rig.steps.add(ApprovedStep("S2", "P1", "propose_payment", args_binding("propose_payment", other), LATER))
    rig.taint()
    rig.h.submit(rig.call())
    rep = conformance(rig.steps, rig.ops, rig.sink)
    by = {r["step_id"]: r["result"] for r in rep["steps"]}
    assert by == {"S1": "MATCH", "S2": "NOT_EXECUTED"}
    assert rep["unapproved_effects"] == []
    # an effect the proxy never issued shows up as UNAPPROVED_EFFECT
    rig.sink.commit(SECRET, op_id="rogue", tool="propose_payment", args=PAY,
                    effects={"payment_total": D(1)}, expected_state_version=None, expires_at=None, now=NOW)
    rep = conformance(rig.steps, rig.ops, rig.sink)
    assert [e["op_id"] for e in rep["unapproved_effects"]] == ["rogue"]
    assert rep["ok"] is False


def test_routine_effects_map_to_their_rule(rig):
    rig.h.submit(rig.call())
    rep = conformance(rig.steps, rig.ops, rig.sink)
    assert rep["unapproved_effects"] == [] and rep["effects"][0]["basis"] == "ALLOW_BY_RULE:R6_ROUTINE"
