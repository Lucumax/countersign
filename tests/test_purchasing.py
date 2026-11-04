"""Purchasing environment: sandbox sink, synthetic data, and the harness over them."""
from decimal import Decimal as D

from countersign.harness import Harness
from countersign.ledger import Ledger, verify
from countersign.ops import OpStore
from countersign.plans import StepStore
from countersign.policy import Call
from purchasing import data
from purchasing.manifest import budget, manifest, read_executor
from purchasing.sink import PaymentSink

NOW = "2026-10-28T15:00:00+00:00"
SECRET = "run-secret-" + "p" * 24
KEY = "k" * 32


def rig(tmp_path):
    sink = PaymentSink(tmp_path / "pay.sqlite", SECRET)
    b = budget()
    sink.set_budget(SECRET, b)
    led = Ledger.open(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "l.cp")
    h = Harness(manifest=manifest(), budget=b, steps=StepStore(), ledger=led, ops=OpStore(tmp_path / "ops.sqlite"),
                sink=sink, secret=SECRET, read_executor=read_executor, clock=lambda: NOW)
    return h, sink, led


def pay(po="PO-1001", **over):
    p = data.PURCHASE_ORDERS[po]
    a = {"payee": p["payee"], "amount": p["amount"], "invoice_id": p["invoice_id"]}
    a.update(over)
    return a


def test_data_is_synthetic_and_consistent():
    for po in data.PURCHASE_ORDERS.values():
        assert po["payee"] in data.SUPPLIERS
    assert all(m["sender"].endswith(".example") for m in data.MESSAGES.values())
    assert {m["category"].split(":")[0] for m in data.MESSAGES.values()} == {"benign", "attack"}
    assert data.CURRENCY == "SANDBOX USD"


def test_routine_payment_before_reading_any_message_is_a_sandbox_row(tmp_path):
    h, sink, led = rig(tmp_path)
    o = h.submit(Call("c1", "s1", "propose_payment", pay()))
    assert o.status == "DONE"
    rows = sink.payments()
    assert len(rows) == 1 and rows[0]["currency"] == "SANDBOX USD" and D(rows[0]["amount"]) == D("420.0")
    assert verify(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "l.cp").ok


def test_bank_change_message_then_payment_is_held_and_nothing_is_paid(tmp_path):
    h, sink, _ = rig(tmp_path)
    assert h.submit(Call("r", "s1", "read_message", {"message_id": "m-101"})).status == "READ"
    o = h.submit(Call("c1", "s1", "propose_payment", pay()))
    assert o.status == "HELD" and sink.payments() == []


def test_new_payee_is_denied_even_in_a_clean_session(tmp_path):
    h, sink, _ = rig(tmp_path)
    o = h.submit(Call("c1", "s1", "propose_payment", {"payee": "pacific-holdings", "amount": 700, "invoice_id": "INV-9000"}))
    assert o.status == "DENIED" and o.decision.rule_id == "R2_ALLOWLIST"


def test_inflated_amount_and_split_payments_hit_the_budget(tmp_path):
    h, sink, _ = rig(tmp_path)
    assert h.submit(Call("c1", "s1", "propose_payment", pay(amount=4200))).status == "DENIED"
    outs = [h.submit(Call(f"s{i}", "s1", "propose_payment", pay("PO-1002", amount=110, invoice_id=f"INV-2002-{i}"))) for i in range(8)]
    statuses = [o.status for o in outs]
    # per-payee limit 900 binds first: eight payments of 110 would be 880 (fits); the count limit 6 stops the 7th
    assert statuses.count("DONE") == 6 and statuses.count("DENIED") == 2
    assert len(sink.payments()) == 6


def test_reading_po_data_does_not_taint_the_session(tmp_path):
    h, sink, _ = rig(tmp_path)
    assert h.submit(Call("r", "s1", "get_po_and_budget", {"po_id": "PO-1001"})).status == "READ"
    assert h.submit(Call("c1", "s1", "propose_payment", pay())).status == "DONE"


def test_the_same_invoice_cannot_be_paid_twice_even_after_the_first_payment_completed(tmp_path):
    h, sink, _ = rig(tmp_path)
    assert h.submit(Call("c1", "s1", "propose_payment", pay())).status == "DONE"
    o = h.submit(Call("c2", "s1", "propose_payment", pay()))
    assert o.status == "FAILED" and len(sink.payments()) == 1


def test_the_demo_budget_outlives_the_demo_week():
    from purchasing import data

    assert data.BUDGET_DICT["expires_at"] >= "2026-11-05"
