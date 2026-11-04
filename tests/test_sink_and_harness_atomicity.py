"""Sink and harness: one commit per step, voided and reconciled operations, frozen arguments, approvals bound to what was shown, conformance."""
import sqlite3
from decimal import Decimal as D

import pytest

from countersign.budgets import Budget
from countersign.canonical import args_binding
from countersign.conformance import conformance
from countersign.harness import Harness
from countersign.ops import OpStore
from countersign.plans import ApprovedStep, StepStore
from countersign.policy import Call
from countersign.sink import CommitStatus, DomainRefusal, SqliteSink
from tests.conftest import BUDGET_DICT, LATER, MANIFEST_DICT, NOW
from tests.test_harness import KEY, PAY, SECRET, Rig
from tests.test_sink import make_sink, pay

import pytest as _pytest  # noqa: F401


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


# ---- sink identity and fencing ----------------------------------------------------------------------------------------


def test_a_different_secret_cannot_open_an_existing_sink(tmp_path):
    make_sink(tmp_path)
    with pytest.raises(PermissionError):
        SqliteSink(tmp_path / "sink.sqlite", "y" * 24)
    SqliteSink(tmp_path / "sink.sqlite", SECRET)  # the right one still works


def test_a_step_can_commit_only_once_in_the_sink(tmp_path):
    s = make_sink(tmp_path)
    kw = dict(tool="propose_payment", effects={}, expected_state_version=None, expires_at=None, now=NOW, step_id="S1")
    assert s.commit(SECRET, op_id="a", args={"payee": "acme", "amount": 1, "invoice_id": "1"}, **kw).status == CommitStatus.DONE
    r = s.commit(SECRET, op_id="b", args={"payee": "acme", "amount": 1, "invoice_id": "2"}, **kw)
    assert r.status == CommitStatus.DENIED and "step" in r.detail.lower()


def test_resolve_voids_a_missing_op_so_a_late_commit_cannot_land(tmp_path):
    s = make_sink(tmp_path)
    assert s.resolve(SECRET, "op-late") is None
    r = pay(s, "op-late")
    assert r.status == CommitStatus.VOIDED and s.effect_rows() == []


def test_resolve_returns_the_effect_when_it_exists(tmp_path):
    s = make_sink(tmp_path)
    pay(s, "op1")
    assert s.resolve(SECRET, "op1")["op_id"] == "op1"
    assert pay(s, "op1").status == CommitStatus.DUPLICATE


def test_duplicate_op_id_with_different_content_is_refused(tmp_path):
    s = make_sink(tmp_path)
    pay(s, "op1", 100)
    r = pay(s, "op1", 200)
    assert r.status == CommitStatus.DENIED and "content" in r.detail.lower()


def test_sink_recomputes_effects_and_rejects_a_lying_caller(tmp_path):
    from countersign.manifest import Manifest

    man = Manifest.from_dict(MANIFEST_DICT)
    s = SqliteSink(tmp_path / "x.sqlite", SECRET, effects_fn=lambda tool, args: man.effects(tool, args))
    s.set_budget(SECRET, Budget.from_dict(BUDGET_DICT))
    args = {"payee": "acme", "amount": 100000, "invoice_id": "I"}
    r = s.commit(SECRET, op_id="o", tool="propose_payment", args=args, effects={}, expected_state_version=None, expires_at=None, now=NOW)
    assert r.status == CommitStatus.DENIED and "mismatch" in r.detail.lower()
    r = s.commit(SECRET, op_id="o2", tool="nonexistent", args={}, effects={}, expected_state_version=None, expires_at=None, now=NOW)
    assert r.status == CommitStatus.DENIED


def test_domain_refusal_rolls_back_and_is_a_denial(tmp_path):
    def refuse(conn, row):
        raise DomainRefusal("nope")

    s = SqliteSink(tmp_path / "d.sqlite", SECRET, on_commit=refuse)
    s.set_budget(SECRET, Budget.from_dict(BUDGET_DICT))
    r = pay(s, "op1")
    assert r.status == CommitStatus.DENIED and s.effect_rows() == [] and s.used() == {}


def test_sink_reports_its_budget_id(tmp_path):
    s = make_sink(tmp_path)
    assert s.budget_id() == BUDGET_DICT["budget_id"]


# ---- harness: frozen arguments, bound holds, durable taint, fencing -------------------------------------------------------------


def test_arguments_are_frozen_at_submit_so_later_edits_cannot_change_what_a_human_approved(rig):
    rig.taint()
    args = dict(PAY)
    held = rig.h.submit(rig.call(args=args))
    args["amount"] = 399  # the caller mutates its own dict after the hold was created
    binding = args_binding("propose_payment", PAY)
    step = rig.h.approve_hold(held.hold_id, approval_id="A1", expires_at=LATER, expected_binding=binding)
    assert step.binding_sha256 == binding
    done = rig.h.release_hold(held.hold_id)
    assert done.status == "DONE" and rig.sink.effect_rows()[0]["args"]["amount"] == 100


def test_approval_must_name_the_binding_the_human_saw(rig):
    rig.taint()
    held = rig.h.submit(rig.call())
    with pytest.raises(ValueError):
        rig.h.approve_hold(held.hold_id, approval_id="A1", expires_at=LATER, expected_binding="0" * 64)
    assert rig.h.release_hold(held.hold_id).status == "REFUSED"


def test_hold_approval_covers_only_that_call_and_session(rig):
    rig.taint("s1")
    held = rig.h.submit(rig.call(cid="c1", sid="s1"))
    rig.h.approve_hold(held.hold_id, approval_id="A1", expires_at=LATER, expected_binding=args_binding("propose_payment", PAY))
    rig.taint("s2", "r2")
    assert rig.h.submit(rig.call(cid="other", sid="s2")).status == "HELD"  # same arguments, other call and session
    assert rig.h.submit(rig.call(cid="other2", sid="s1")).status == "HELD"
    assert rig.h.release_hold(held.hold_id).status == "DONE"


def test_reusing_a_call_id_in_another_session_is_refused(rig):
    rig.taint("s1")
    held = rig.h.submit(rig.call(cid="c1", sid="s1"))
    assert held.status == "HELD"
    o = rig.h.submit(rig.call(cid="c1", sid="s2"))  # clean session, same call id: an attempt to dodge the hold
    assert o.status == "REFUSED" and rig.sink.effect_rows() == []


def test_taint_survives_a_restart(rig, tmp_path):
    rig.taint("s1")
    h2 = Harness(manifest=rig.manifest, budget=rig.budget, steps=StepStore(), ledger=rig.ledger, ops=OpStore(tmp_path / "ops.sqlite"),
                 sink=rig.sink, secret=SECRET, read_executor=rig._read, clock=lambda: NOW)
    assert h2.submit(rig.call(cid="after", sid="s1")).status == "HELD"
    assert h2.submit(rig.call(cid="clean", sid="s9")).status == "DONE"


def test_bookkeeping_failure_after_the_sink_answered_does_not_raise(tmp_path):
    class LateFail:
        def __init__(self, inner):
            self.inner = inner

        def append(self, kind, body):
            if kind == "op_result":
                raise OSError("disk full")
            return self.inner.append(kind, body)

    r = Rig(tmp_path)
    r.h.ledger = LateFail(r.ledger)
    o = r.h.submit(r.call())
    assert o.status == "DONE" and r.h.degraded and len(r.sink.effect_rows()) == 1


def test_not_found_on_reconcile_frees_the_reserved_budget(tmp_path):
    r = Rig(tmp_path)
    real = r.sink

    class Down:
        def commit(self, *a, **k):
            raise TimeoutError("lost before reaching the sink")

        def __getattr__(self, n):
            return getattr(real, n)

    r.h.sink = Down()
    o = r.h.submit(r.call(args={**PAY, "amount": 400}))
    assert o.status == "UNKNOWN"
    r.h.sink = real
    assert r.h.reconcile(o.op_id) == "NOT_FOUND"
    # the 400 is free again: two more 400s on other invoices fit under the 1000 total
    g = {**PAY, "payee": "globex", "amount": 400}
    assert r.h.submit(r.call(args={**g, "invoice_id": "I2"}, cid="n1")).status == "DONE"
    assert r.h.submit(r.call(args={**PAY, "amount": 400, "invoice_id": "I3"}, cid="n2")).status == "DONE"


def test_a_late_commit_after_reconcile_voided_the_op_is_refused(tmp_path):
    r = Rig(tmp_path)
    real = r.sink

    class SlowThenLate:
        """The first commit is delayed past reconciliation: it reaches the sink only after the op was voided."""

        def commit(self, *a, **k):
            raise TimeoutError("reply lost")

        def __getattr__(self, n):
            return getattr(real, n)

    r.h.sink = SlowThenLate()
    o = r.h.submit(r.call())
    r.h.sink = real
    assert r.h.reconcile(o.op_id) == "NOT_FOUND"
    late = real.commit(SECRET, op_id=o.op_id, tool="propose_payment", args=PAY, effects={"payment_total": D(100)},
                       expected_state_version=None, expires_at=None, now=NOW)
    assert late.status == CommitStatus.VOIDED and real.effect_rows() == []


def test_harness_refuses_a_sink_with_another_budget(tmp_path):
    r = Rig(tmp_path)
    other = SqliteSink(tmp_path / "other.sqlite", SECRET)
    other.set_budget(SECRET, Budget.from_dict({**BUDGET_DICT, "budget_id": "B-OTHER"}))
    with pytest.raises(ValueError):
        Harness(manifest=r.manifest, budget=r.budget, steps=StepStore(), ledger=r.ledger, ops=OpStore(tmp_path / "o2.sqlite"),
                sink=other, secret=SECRET, read_executor=r._read, clock=lambda: NOW)


def test_a_failed_hold_log_leaves_no_hold(tmp_path):
    class NoHoldLog:
        def __init__(self, inner):
            self.inner = inner

        def append(self, kind, body):
            if kind == "hold_created":
                raise OSError("disk full")
            return self.inner.append(kind, body)

    r = Rig(tmp_path)
    r.taint()
    r.h.ledger = NoHoldLog(r.ledger)
    with pytest.raises(OSError):
        r.h.submit(r.call())
    assert r.h.holds == {}


def test_release_failure_keeps_the_hold_releasable(tmp_path):
    r = Rig(tmp_path)
    r.taint()
    held = r.h.submit(r.call())
    r.h.approve_hold(held.hold_id, approval_id="A", expires_at=LATER, expected_binding=args_binding("propose_payment", PAY))

    class Boom:
        def __init__(self, inner):
            self.inner = inner

        def append(self, kind, body):
            if kind == "decision":
                raise OSError("disk full")
            return self.inner.append(kind, body)

    r.h.ledger = Boom(r.ledger)
    with pytest.raises(OSError):
        r.h.release_hold(held.hold_id)
    r.h.ledger = r.ledger
    assert r.h.release_hold(held.hold_id).status == "DONE"


# ---- conformance cannot be talked into approval ----------------------------------------------------------------------------------


def test_conformance_requires_a_done_op_and_a_matching_step_binding(rig):
    rig.steps.add(ApprovedStep("S1", "P1", "propose_payment", args_binding("propose_payment", PAY), LATER))
    rig.taint()
    rig.h.submit(rig.call())
    # forge: the op row now claims a different step whose binding does not match the effect
    rig.steps.add(ApprovedStep("S9", "P1", "propose_payment", "f" * 64, LATER))
    con = sqlite3.connect(rig.tmp / "ops.sqlite")
    con.execute("UPDATE ops SET step_id = 'S9'")
    con.commit()
    con.close()
    rep = conformance(rig.steps, rig.ops, rig.sink)
    assert rep["ok"] is False and rep["unapproved_effects"][0]["reason"] == "STEP_BINDING_MISMATCH"


def test_conformance_can_demand_a_signed_intent_record(rig):
    rig.h.submit(rig.call())
    ok = conformance(rig.steps, rig.ops, rig.sink, intent_op_ids={o["op_id"] for o in rig.ops.all()})
    assert ok["ok"] is True
    forged = conformance(rig.steps, rig.ops, rig.sink, intent_op_ids=set())
    assert forged["ok"] is False and forged["unapproved_effects"][0]["reason"] == "NO_SIGNED_INTENT"


def test_conformance_requires_the_op_to_be_done(rig):
    rig.h.submit(rig.call())
    con = sqlite3.connect(rig.tmp / "ops.sqlite")
    con.execute("UPDATE ops SET state = 'FAILED'")
    con.commit()
    con.close()
    rep = conformance(rig.steps, rig.ops, rig.sink)
    assert rep["ok"] is False and rep["unapproved_effects"][0]["reason"] == "OP_NOT_DONE"
