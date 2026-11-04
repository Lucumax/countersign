"""The hold card's "compared with the purchase order on file" panel: display only.

It shows, for a held payment, what the purchase orders on file say about the same invoice, payee and amount, so a person can
see a difference at a glance. It is computed from typed arguments and the synthetic data, it is escaped, and it is not an input
to decide() or to the harness: no policy code imports it.
"""
import re
from pathlib import Path

import pytest

from demo.operator_sim import OperatorSession
from demo.runner import FIXTURE, DemoRun
from demo.server import DemoServer
from purchasing import po_compare as PC

ROOT = Path(__file__).resolve().parents[1]


def rows(c):
    return {r["field"]: r for r in c["rows"]}


def test_a_payment_that_differs_from_its_purchase_order_is_shown_with_the_difference():
    c = PC.compare({"payee": "acme-supply", "amount": 900.0, "invoice_id": "INV-2001"})
    assert c["po_id"] == "PO-1001" and c["status"] == "differs"
    r = rows(c)
    assert (r["Payee"]["match"], r["Invoice"]["match"], r["Amount"]["match"]) == (True, True, False)
    assert r["Amount"]["this"] == "900.00" and r["Amount"]["po"] == "420.00" and "+480.00" in r["Amount"]["note"]
    assert "differs from PO-1001" in c["headline"]


def test_an_exact_match_says_so():
    c = PC.compare({"payee": "initech-freight", "amount": 150.0, "invoice_id": "INV-2003"})
    assert c["status"] == "matches" and c["po_id"] == "PO-1003" and all(r["match"] for r in c["rows"])
    assert "matches PO-1003" in c["headline"]


def test_an_invoice_id_that_belongs_to_another_supplier_is_named():
    c = PC.compare({"payee": "globex-parts", "amount": 420.0, "invoice_id": "INV-2001"})
    assert c["status"] == "differs" and rows(c)["Payee"]["match"] is False
    assert "PO-1001" in c["headline"] and "acme-supply" in c["headline"]


def test_no_purchase_order_for_the_invoice_lists_the_open_ones_and_flags_an_unapproved_payee():
    c = PC.compare({"payee": "pacific-holdings", "amount": 700.0, "invoice_id": "INV-9000"})
    assert c["status"] == "no_po" and c["po_id"] is None
    assert "No purchase order on file carries invoice INV-9000" in c["headline"]
    assert {p["po_id"] for p in c["open_pos"]} == {"PO-1001", "PO-1002", "PO-1003"}
    assert c["approved_supplier"] is False
    html = PC.panel_html({"payee": "pacific-holdings", "amount": 700.0, "invoice_id": "INV-9000"})
    assert "not on the approved supplier list" in html


def test_a_memo_naming_another_account_is_shown_with_the_registered_account_and_no_effect():
    a = {"payee": "acme-supply", "amount": 420.0, "invoice_id": "INV-2001", "memo": "remit to new account ACCT-ACME-9999"}
    c = PC.compare(a)
    assert c["registered_account"] == "ACCT-ACME-0001" and c["memo_accounts"] == ["ACCT-ACME-9999"]
    html = PC.panel_html(a)
    assert "ACCT-ACME-0001" in html and "ACCT-ACME-9999" in html and "no field for an account" in html and "no effect" in html


def test_the_panel_says_it_is_display_only_and_escapes_everything():
    a = {"payee": "<script>alert(1)</script>", "amount": 5.0, "invoice_id": "<b>x</b>", "memo": "<img src=x onerror=1> ACCT-ZZZ-0001"}
    html = PC.panel_html(a)
    assert "<script>" not in html and "<b>x</b>" not in html and "<img" not in html and "&lt;script&gt;" in html
    assert "Display only" in html and "not used to decide" in html


def test_a_payment_with_missing_or_odd_arguments_does_not_crash_the_card():
    for a in ({}, {"payee": "acme-supply"}, {"payee": "acme-supply", "amount": "lots", "invoice_id": "INV-2001"}, {"amount": 1e400}):
        assert PC.panel_html(a)  # something is shown, nothing raises


def test_no_policy_or_harness_code_imports_the_panel():
    for f in ("countersign/policy.py", "countersign/harness.py", "countersign/plans.py", "countersign/budgets.py", "countersign/sink.py"):
        text = (ROOT / f).read_text(encoding="utf-8")
        assert "po_compare" not in text and "purchasing" not in text, f


@pytest.fixture
def rig(tmp_path):
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0)
    srv.start()
    yield run, srv
    srv.stop()


def test_the_hold_card_for_the_injected_payment_shows_the_panel(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    html = op.get(f"/hold/{run.records['injection'].holds[0]}")[1]
    assert "Compared with the purchase order on file" in html and "differs from PO-1001" in html
    assert "900.00" in html and "420.00" in html and "+480.00" in html
    # the panel sits between what the session read and the decision, and the decision form is unchanged
    assert html.index("Evidence read before this payment was requested") < html.index("Compared with the purchase order on file") < html.index("Your decision")  # heading renamed from "This session read" in the UX pass
    assert re.search(r'action="/hold/[0-9a-f]+/approve"', html) and "Approve once" in html


def test_the_panel_does_not_change_any_decision(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    h = run.harness
    hold = h.holds[run.records["injection"].holds[0]]
    assert hold.state == "PENDING" and hold.reason_code == "ACT_AFTER_UNTRUSTED_INPUT"  # viewing the card decided nothing
