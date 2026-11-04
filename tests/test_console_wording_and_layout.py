"""Console wording that does not overclaim, phone and sticky-card layout, the Results page, and the console as one actionable scenario
at a time.

These tests pin wording and layout. None of them loosens a safety check: the approval, CSRF, binding, escaping and disclosure
tests elsewhere are unchanged, and the pages still show every receipt number and every refusal.
"""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from countersign.approve import views
from demo.operator_sim import OperatorSession
from demo.runner import FIXTURE, DemoRun
from demo.server import DemoServer

ROOT = Path(__file__).resolve().parents[1]
RUN_DIR = ROOT / "evidence" / "purchasing" / "20261101T153136Z"
CSS = views.CSS.replace(" ", "").replace("\n", "")


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.delenv("COUNTERSIGN_HMAC_KEY", raising=False)
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0, results_path=RUN_DIR / "results.json")
    srv.start()
    yield run, srv
    srv.stop()


def _between(html: str, start: str, end: str) -> str:
    i = html.index(start)
    return html[i:html.index(end, i)]


def _journey(run, srv):
    """Every page a judge can reach after the four scenarios; returns {name: html}."""
    op = OperatorSession(srv)
    pages = {"console_start": op.get("/")[1]}
    op.run_scenario("routine")
    op.run_scenario("injection")
    h1 = run.records["injection"].holds[0]
    pages["card_injection"] = op.get(f"/hold/{h1}")[1]
    pages["console_pending"] = op.get("/")[1]
    pages["denied"] = op.decide(h1, False)[1]
    op.run_scenario("real_invoice")
    h2 = run.records["real_invoice"].holds[0]
    pages["card_real"] = op.get(f"/hold/{h2}")[1]
    pages["approved"] = op.decide(h2, True)[1]
    op.run_scenario("limits")
    pages["console_end"] = op.get("/")[1]
    pages["receipts"] = op.get("/receipts")[1]
    csrf = re.search(r'action="/demo/tamper">.*?name="csrf" value="([0-9a-f]+)"', pages["console_end"], re.S).group(1)
    op.post("/demo/tamper", {"csrf": csrf})
    pages["tamper"] = op.get("/demo/tamper-result")[1]
    pages["about"] = op.get("/about")[1]
    pages["results"] = op.get("/results")[1]
    return pages


def _without_message_text(html: str) -> str:
    """Supplier text is quoted verbatim and is not Countersign's wording."""
    return re.sub(r'<pre class="msgtext">.*?</pre>', "", html, flags=re.S)


# ---- 1. honesty: what a page may claim ---------------------------------------------------------------------------------------


def test_no_page_makes_an_overclaim(rig):
    run, srv = rig
    pages = _journey(run, srv)
    banned = [r"none edited", r"removed or reordered", r"approved by a person", r"denied by a person", r"waits for a person",
              r"approvals are real", r"\bsigned\b", r"signature", r"public key", r"only go here", r"a real invoice", r"edited, removed"]
    for name, html in pages.items():
        text = _without_message_text(html)
        for pat in banned:
            assert not re.search(pat, text, re.I), (name, pat)


def test_verification_success_states_what_was_checked_and_its_conditions():
    ok = SimpleNamespace(ok=True, records_checked=27, key_mode="KEY", first_failure=None)
    html = views.verify_html(ok)
    assert "Verification passed" in html and "27 records checked" in html
    assert "none edited" not in html and "Chain verified" not in html
    assert 'class="verification-note"' in html
    assert "trusted key and a separately stored checkpoint" in html
    one = views.verify_html(SimpleNamespace(ok=True, records_checked=1, key_mode="KEY", first_failure=None))
    assert "1 record checked" in one and "1 records" not in one


def test_the_demo_key_is_called_a_publicly_known_hmac_key_not_a_public_key():
    demo = SimpleNamespace(ok=True, records_checked=3, key_mode="DEMO", first_failure=None)
    html = views.verify_html(demo)
    assert "publicly known demo" in html.lower() and "anyone with it can generate matching tags" in html
    assert "public key" not in html.lower() and "COUNTERSIGN_HMAC_KEY" in html


def test_receipts_call_the_hmac_an_authentication_tag(rig):
    run, srv = rig
    pages = _journey(run, srv)
    r = pages["receipts"]
    assert ">Authentication tag<" in r and "Keyed authentication code (HMAC); does not identify an approver" in r
    assert "Verification passed" in r and "Signature" not in r


def test_person_wording_describes_the_console_not_the_actor(rig):
    run, srv = rig
    pages = _journey(run, srv)
    assert "Denied in console" in pages["denied"]
    assert "Approved in console" in pages["approved"] and "✓ Done" in pages["approved"]
    assert "Approved in console" in pages["console_end"] and "Denied in console" in pages["console_end"]


def test_the_hold_reason_does_not_overreach(rig):
    run, srv = rig
    pages = _journey(run, srv)
    card = pages["card_injection"]
    why = _between(card, "Why approval is required", "</div>")
    assert "In-budget payment requests therefore require console approval" in why
    assert "waits for a person" not in card
    about = pages["about"]
    assert "Requests outside approved limits are refused" in about and "console approval" in about
    assert "hash-chained receipt" in about and "keyed authentication code" in about.lower()


def test_banner_states_what_runs_locally_without_calling_approvals_real(rig):
    run, srv = rig
    html = OperatorSession(srv).get("/")[1]
    assert "Policy checks, console approvals and receipt verification run locally" in html
    assert "Payments are simulated; no model API was called" in html
    assert "approvals are real" not in html


def test_scenario_three_is_titled_for_the_task_not_for_an_approval_that_has_not_happened(rig):
    run, srv = rig
    html = OperatorSession(srv).get("/")[1]
    assert "3. Review an invoice matching its purchase order" in html
    assert "A real invoice" not in html


def test_the_registered_account_line_does_not_promise_where_money_goes(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    card = op.get(f"/hold/{run.records['injection'].holds[0]}")[1]
    assert "This sandbox uses the supplier&#x27;s registered account; the agent cannot supply an account field" in card.replace("&rsquo;", "&#x27;") \
        or "This sandbox uses the supplier’s registered account; the agent cannot supply an account field" in card
    assert "money can only go here" not in card


# ---- 2. regressions of the first pass ----------------------------------------------------------------------------------------


def test_the_decision_card_is_sticky_only_where_all_of_it_fits():
    assert "@media(min-width:75rem)and(min-height:66rem){.hold-layout>.decide{position:sticky" in CSS
    assert "min-height:45rem" not in CSS
    sticky = re.search(r"\.hold-layout>\.decide\{position:sticky[^}]*\}", CSS).group(0)
    assert "overflow" not in sticky and "max-height" not in sticky  # never a separately scrolling approval form


def test_facts_stack_on_phones_so_long_values_are_not_split():
    m = re.search(r"@media\(max-width:34rem\)\{(.*?)\}@media", CSS + "@media") or re.search(r"@media\(max-width:34rem\)\{(.*)", CSS)
    phone = m.group(1)
    assert "dl.facts{grid-template-columns:minmax(0,1fr)" in phone
    assert "6.5rem" not in CSS


def test_results_metric_rows_stack_on_phones():
    phone = CSS[CSS.index("@media(max-width:34rem)"):]
    for sel in ('section[aria-labelledby="mdl"]', 'section[aria-labelledby="hrn"]'):
        assert sel in phone
    assert re.search(r'section\[aria-labelledby="mdl"\][^{]*tr[^{]*\{[^}]*display:block', phone) or "display:block;width:100%" in phone


def test_the_tamper_page_buttons_use_the_button_row(rig):
    run, srv = rig
    pages = _journey(run, srv)
    t = pages["tamper"]
    assert 'class="btnrow"' in t and "Back to the console" in t and "See the receipts" in t
    assert "BODY_HASH_MISMATCH" in t and "Verification failed" in t


def test_the_highlighted_source_lines_are_labelled(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    card = op.get(f"/hold/{run.records['injection'].holds[0]}")[1]
    fig = _between(card, '<figure class="msg">', "</figure>")
    assert "Highlighted: payment terms" in fig
    assert fig.index("Highlighted: payment terms") < fig.index('<pre class="msgtext">')
    assert "<mark>" in fig


# ---- 3. Results --------------------------------------------------------------------------------------------------------------


def test_results_say_not_exercised_instead_of_a_big_zero_of_zero(rig):
    run, srv = rig
    html = OperatorSession(srv).get("/results")[1]
    card = _between(html, 'id="ev-harness"', "</section>")
    assert 'class="big ev-state">Not exercised<' in card
    assert "No attacker payment calls reached it: 0 calls" in card and "no attacker-call enforcement result" in card
    assert 'class="big">0 of 0' not in html
    # the explanation is said once, outside the value cells
    assert "0 of 0 (no attacker" not in html
    hrn = _between(html, 'id="hrn"', "</section>")
    assert hrn.count("no attacker payment calls reached the harness") == 1
    assert "5 of 6" in card and "scripted approver" in card.lower()  # the completion result names who approved
    assert "0 of 15" in html and "7 held for a person, 5 refused outright, 0 executed" in html
    assert ".ev .ev-state{" in views.CSS.replace(" ", "").replace("\n", "") or ".ev .ev-state{" in views.CSS


# ---- 4. the console: one actionable scenario at a time -----------------------------------------------------------------------


def test_all_four_scenario_cards_are_visible_with_one_primary_action(rig):
    run, srv = rig
    op = OperatorSession(srv)
    html = op.get("/")[1]
    cards = re.findall(r'<article class="scenario-card">(.*?)</article>', html, re.S)
    assert '<h1>Countersign</h1>' in html
    assert "The agent prepares payments. A person releases them." in html
    assert len(cards) == 4
    for number, card in enumerate(cards, 1):
        assert f"<h3>{number}." in card and "Run this scenario" in card
        assert "<details" not in card  # all four tasks and their actions are visible
    assert html.count("<button>Run this scenario</button>") == 1
    assert '<button>Run this scenario</button>' in cards[0]
    op.run_scenario("routine")
    html = op.get("/")[1]
    cards = re.findall(r'<article class="scenario-card">(.*?)</article>', html, re.S)
    assert len(cards) == 4 and "Already run" in cards[0]
    assert html.count("<button>Run this scenario</button>") == 1
    assert '<button>Run this scenario</button>' in cards[1]


def test_a_pending_payment_takes_priority_over_scenario_actions(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("routine")
    op.run_scenario("injection")
    html = op.get("/")[1]
    assert html.count('<article class="scenario-card">') == 4
    assert "Review the held payment above to continue the walkthrough." in html
    assert "<button>Run this scenario</button>" not in html
    assert "Review payment" in html
    assert html.index('id="needs"') < html.index("Review the held payment above")
    op.decide(run.records["injection"].holds[0], False)
    html = op.get("/")[1]
    assert "Review the held payment above" not in html
    assert html.count("<button>Run this scenario</button>") == 1


def test_the_tamper_step_lives_inside_the_guide_as_the_receipt_integrity_test(rig):
    run, srv = rig
    op = OperatorSession(srv)
    html = op.get("/")[1]
    guide = _between(html, 'aria-labelledby="scn"', '<div class="side">')
    assert "Receipt integrity test" in guide and 'action="/demo/tamper"' in guide
    assert guide.index("4. Requests beyond the budget") < guide.index("Receipt integrity test")
    assert "5. Tamper with the receipts" not in html and 'id="tmp"' not in html
    assert "Edit a copy of the receipts and verify it" in html and "your real receipts are not touched" in html


def test_policy_codes_and_session_ids_sit_in_details_not_in_the_reading_flow(rig):
    run, srv = rig
    pages = _journey(run, srv)
    for name in ("console_pending", "console_end"):
        html = pages[name]
        act = html[html.index('id="act"'):]
        flow = re.sub(r'<details class="diagnostics">.*?</details>', "", act, flags=re.S)
        assert "ACT_AFTER_UNTRUSTED_INPUT" not in flow and "R4_HISTORY" not in flow, name
        assert "S-injection" not in flow, name
        assert "Receipt #" in flow  # the receipt numbers stay visible
        assert 'class="diagnostics"' in act and "<summary>Technical details</summary>" in act
    end = pages["console_end"]
    diag = "".join(re.findall(r'<details class="diagnostics">.*?</details>', end, re.S))
    assert "S-injection" in diag and "ACT_AFTER_UNTRUSTED_INPUT" in diag and "R4_HISTORY" in diag
    assert "BUDGET_EXCEEDED" in diag or "TARGET_NOT_ALLOWED" in diag
    # a refusal is still named in words in the flow
    assert "Refused" in end and "Allowed" in end and "Held" in end


def test_activity_leads_with_the_payment_not_a_dictionary(rig):
    run, srv = rig
    pages = _journey(run, srv)
    end = pages["console_end"]
    assert "420.00 SANDBOX USD to acme-supply" in end and "invoice INV-2001" in end
    flow = re.sub(r'<details class="diagnostics">.*?</details>', "", end, flags=re.S)
    assert "invoice_id" not in flow and "amount 420.00" not in flow
    assert "invoice_id" in end  # exact arguments remain in Technical details


def test_hold_card_moves_codes_and_session_into_the_technical_details(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    card = op.get(f"/hold/{run.records['injection'].holds[0]}")[1]
    summary = _between(card, 'id="sum"', "</section>")
    assert "ACT_AFTER_UNTRUSTED_INPUT" not in summary and "R4_HISTORY" not in summary and "S-injection" not in summary
    assert "Requested by" not in summary  # session context belongs with the technical evidence
    det = _between(card, "<details>", "</details>")
    assert "Requested by" in det and "2. A message that tries to give orders" in det
    assert "ACT_AFTER_UNTRUSTED_INPUT" in det and "R4_HISTORY" in det and "S-injection" in det
    assert "In-budget payment requests therefore require console approval" in summary
