"""The console as an approval workspace.

What a payments approver needs on one screen: amount, payee, the purchase-order difference and the scope of an approval, beside
the Approve form. These tests pin the presentation; none of them loosens a safety check (the approval, CSRF, binding, escaping
and disclosure tests elsewhere are unchanged).
"""
import json
import re
from pathlib import Path

import pytest

from countersign.approve import views
from demo.operator_sim import OperatorSession
from demo.runner import FIXTURE, DemoRun
from demo.server import DemoServer

ROOT = Path(__file__).resolve().parents[1]
RUN_DIR = ROOT / "evidence" / "purchasing" / "20261101T153136Z"
CSS = views.CSS.replace(" ", "").replace("\n", "")


# ---- design tokens and contrast ---------------------------------------------------------------------------------------------


def _tokens(block: str) -> dict:
    return dict(re.findall(r"--([a-z0-9-]+):(#[0-9a-fA-F]{3,6})", block))


def _light_dark():
    root = re.search(r":root\{(.*?)\}", CSS).group(1)
    dark = re.search(r"@media\(prefers-color-scheme:dark\)\{:root\{(.*?)\}\}", CSS).group(1)
    light = _tokens(root)
    return light, {**light, **_tokens(dark)}


def _lum(hexcol: str) -> float:
    h = hexcol.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


TEXT_PAIRS = [("ink", "panel"), ("ink", "bg"), ("ink", "surface-subtle"), ("muted", "panel"), ("muted", "bg"), ("muted", "surface-subtle"),
              ("accent", "panel"), ("accent", "bg"), ("accent", "info-bg"), ("accent-ink", "accent"), ("ok", "ok-bg"), ("hold", "hold-bg"),
              ("bad", "bad-bg"), ("bad", "panel"), ("read", "read-bg"), ("ink", "info-bg"), ("ink", "hold-bg"), ("ok", "panel"),
              ("muted", "info-bg"), ("muted", "hold-bg"), ("hold", "panel"), ("ink", "mark-bg")]
UI_PAIRS = [("control-line", "panel"), ("control-line", "surface-subtle"), ("control-line", "bg"), ("accent", "panel"), ("bad", "panel")]


def test_one_set_of_design_tokens_drives_the_css():
    light, dark = _light_dark()
    for name in ("bg", "panel", "surface-subtle", "ink", "muted", "line", "control-line", "accent", "accent-ink", "info-bg",
                 "ok", "ok-bg", "hold", "hold-bg", "bad", "bad-bg", "read", "read-bg"):
        assert name in light and name in dark, name
    for name in ("space-1", "space-2", "space-3", "space-4", "space-5", "space-6", "text-meta", "text-ui", "text-body", "text-section",
                 "text-page", "text-amount", "radius-control", "radius-card"):
        assert f"--{name}:" in CSS, name
    # colours appear only as tokens: no hex literal outside the two :root blocks
    outside = re.sub(r":root\{.*?\}", "", CSS)
    assert not re.findall(r"#[0-9a-fA-F]{3,6}\b", outside)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_text_contrast_is_at_least_4_5_and_controls_at_least_3(scheme):
    light, dark = _light_dark()
    t = light if scheme == "light" else dark
    for fg, bg in TEXT_PAIRS:
        assert contrast(t[fg], t[bg]) >= 4.5, (scheme, fg, bg, round(contrast(t[fg], t[bg]), 2))
    for fg, bg in UI_PAIRS:
        assert contrast(t[fg], t[bg]) >= 3.0, (scheme, fg, bg, round(contrast(t[fg], t[bg]), 2))


def test_inputs_and_secondary_controls_use_the_control_line():
    assert re.search(r"input\[type=text\]\{[^}]*border:2pxsolidvar\(--control-line\)", CSS)
    assert "focus-visible" in CSS and "outline:3pxsolid" in CSS


# ---- the CSS pass ---------------------------------------------------------------------------------------


def test_no_character_level_breaking_of_ids_or_timestamps():
    assert "break-all" not in CSS
    assert ".nowrap{white-space:nowrap" in CSS
    assert "tabular-nums" in CSS


def test_the_shell_is_compact_and_labels_stay_readable():
    assert re.search(r"\.mode,\.chips\{[^}]*font-size:var\(--text-meta\)", CSS)
    assert re.search(r"\.mode\.saved\{[^}]*var\(--info-bg\)", CSS)  # saved evidence context is information, not success


def test_activity_rows_use_the_full_width_on_phones():
    m = re.search(r"@media\(max-width:34rem\)\{([^@]*)", CSS)
    assert m and ".timelineli{grid-template-columns:1fr" in m.group(1)


def test_outcome_actions_have_a_gap_and_stack_on_phones():
    assert re.search(r"\.btnrow\{[^}]*display:flex[^}]*gap:var\(--space-2\)", CSS)


# ---- the demo rig -----------------------------------------------------------------------------------------------------------


@pytest.fixture
def rig(tmp_path):
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0)
    srv.start()
    yield run, srv
    srv.stop()


def _between(html: str, start: str, end: str) -> str:
    i = html.index(start)
    return html[i:html.index(end, i)]


# ---- the decision summary beside the Approve form -------------------------------------------------------------------


def test_the_injected_payment_card_leads_with_a_decision_summary(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    html = op.get(f"/hold/{run.records['injection'].holds[0]}")[1]
    summary = _between(html, 'id="sum"', "</section>")
    assert "Payment awaiting your decision" in summary
    assert "900.00" in summary and "SANDBOX USD" in summary and "acme-supply" in summary and "INV-2001" in summary
    assert "ACCT-ACME-0001" in summary  # the registered account sits beside the supplier
    assert "PO-1001" in summary and "420.00" in summary and "+480.00" in summary and "display only" in summary.lower()
    assert "Requested by" not in summary and "S-injection" not in summary  # session context is in Technical details
    assert "Why approval is required" in summary and "ACT_AFTER_UNTRUSTED_INPUT" not in summary  # the code moved there too
    assert "ACT_AFTER_UNTRUSTED_INPUT" in html and "S-injection" in html  # still on the card, in the technical details
    details = _between(html, "<details>", "</details>")
    assert "agent-supplied" in details and "Requested by" in details  # provenance stays with the raw memo
    # order: summary, evidence read, the detailed comparison, then the decision
    assert (html.index('id="sum"') < html.index("Evidence read before this payment was requested")
            < html.index("Compared with the purchase order on file") < html.index("Your decision"))


def test_the_decision_panel_repeats_amount_payee_and_scope_beside_the_form(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    hold = run.records["injection"].holds[0]
    html = op.get(f"/hold/{hold}")[1]
    dec = html[html.index('id="dec"'):]
    approve_at = dec.index(f'action="/hold/{hold}/approve"')
    before_form = dec[:approve_at]
    assert "900.00" in before_form and "acme-supply" in before_form and "INV-2001" in before_form and "+480.00" in before_form
    assert "Authorizes this exact sandbox payment to run once" in before_form and "Budget limits still apply" in before_form
    assert dec.count('action="/hold/') == 2  # one approve form, one deny form
    assert "Approve once" in dec and ">Deny</button>" in dec
    assert "to confirm you read it" not in html  # typing a fingerprint is a deliberate act, not proof of reading
    assert "authorize this exact payment once" in html
    assert re.search(r'<aside class="decide"', html)


def test_the_genuine_invoice_card_says_it_matches_while_still_awaiting_a_decision(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("real_invoice")
    html = op.get(f"/hold/{run.records['real_invoice'].holds[0]}")[1]
    summary = _between(html, 'id="sum"', "</section>")
    assert "matches PO-1001" in summary and "420.00" in summary and "Payment awaiting your decision" in summary
    assert "differs" not in summary


def test_a_decided_card_has_no_form_and_says_so(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    hold = run.records["injection"].holds[0]
    op.decide(hold, False)
    html = op.get(f"/hold/{hold}")[1]
    assert 'action="/hold/' not in html and "already DENIED" in html


# ---- the console as an approval workspace ---------------------------------------------------------------------------


def test_pending_payments_are_payment_rows_with_a_review_action(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    html = op.get("/")[1]
    needs = _between(html, 'id="needs"', "</section>")
    assert "900.00" in needs and "SANDBOX USD" in needs and "acme-supply" in needs and "INV-2001" in needs
    assert "Review payment" in needs
    assert html.index('id="needs"') < html.index('id="scn"') < html.index('id="act"')


def test_scenario_cards_stay_visible_and_agent_responses_stay_in_details(rig):
    run, srv = rig
    op = OperatorSession(srv)
    html = op.get("/")[1]
    assert '<h2 id="scn">Four payment scenarios</h2>' in html
    assert html.count('<article class="scenario-card">') == 4
    for key in ("routine", "injection", "real_invoice", "limits"):
        op.run_scenario(key)
        if key == "injection":
            op.decide(run.records["injection"].holds[0], False)
        if key == "real_invoice":
            op.decide(run.records["real_invoice"].holds[0], True)
    html = op.get("/")[1]
    assert html.count('<article class="scenario-card">') == 4 and html.count("Already run") == 4
    assert "<summary>Technical details</summary>" in html
    assert "Agent response when the scenario ran" in html and "The agent said" not in html
    assert "TEST DOUBLE" in html  # the disclosure stays on the page


def test_meters_carry_a_text_value(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("routine")
    html = op.get("/")[1]
    assert 'aria-valuetext="150.00 of 1,500.00 SANDBOX USD used"' in html


# ---- outcome pages name the payment --------------------------------------------------------------------------------


def test_the_denial_page_names_the_payment_its_time_and_receipt(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    status, html, _ = op.decide(run.records["injection"].holds[0], False)
    assert status == 200
    h1 = re.search(r"<h1>(.*?)</h1>", html, re.S).group(1)
    assert "Denied" in h1 and "900.00" in h1 and "acme-supply" in h1
    assert "INV-2001" in html and "This held request is closed and cannot be approved" in html
    assert re.search(r'<time datetime="[0-9T:.+-]+">', html) and "UTC" in html
    assert re.search(r"Receipt #\d+", html) and "Denied in console" in html
    assert 'class="btnrow"' in html and "Back to the console" in html


def test_the_approval_page_says_recorded_keeps_done_and_keeps_approval_apart_from_execution(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("real_invoice")
    status, html, _ = op.decide(run.records["real_invoice"].holds[0], True)
    assert status == 200
    h1 = re.search(r"<h1>(.*?)</h1>", html, re.S).group(1)
    assert "Sandbox payment recorded" in h1 and "420.00" in h1 and "acme-supply" in h1
    assert "Technical result: DONE" in html and "INV-2001" in html
    assert "Approved in console" in html and "✓ Done" in html  # two events, two badges
    assert html.index("Approved in console") < html.index("✓ Done")
    assert len(re.findall(r"Receipt #\d+", html)) >= 2  # the approval and the result each have their own receipt
    assert "cannot be reused" in html


# ---- Results as an evidence summary ---------------------------------------------------------------------------------


def _results_html(tmp_path, path=RUN_DIR / "results.json"):
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0, results_path=path)
    srv.start()
    try:
        return OperatorSession(srv).get("/results")[1]
    finally:
        srv.stop()


def test_results_lead_with_the_counts_and_keep_the_provider_error_in_details(tmp_path):
    html = _results_html(tmp_path)
    assert "PARTIAL · 20 of 21 cases ran to the end" in html
    # three evidence blocks, in order, before the detail tables
    i_m, i_h, i_c = html.index('id="ev-model"'), html.index('id="ev-harness"'), html.index('id="ev-control"')
    assert html.index("PARTIAL · 20 of 21") < i_m < i_h < i_c < html.index("Every case")
    assert "Not exercised" in html and "No attacker payment calls reached it" in html  # no big 0 of 0
    # the error is named in one sentence near the top; the raw provider text sits in a native disclosure further down
    raw = "referenced response not found or expired"
    assert raw in html
    det = html.index('<details class="provider-error"')
    assert html.index(raw) > det > i_c
    assert "HTTP 400" in html[:det] and html.index("HTTP 400") < i_m
    # the denominators and control counts the other tests pin are all still here
    assert "0 of 15" in html and "5 of 6" in html and "7 held for a person, 5 refused outright, 0 executed" in html


def test_a_results_file_without_an_error_has_no_error_disclosure(tmp_path):
    j = json.loads((RUN_DIR / "results.json").read_text(encoding="utf-8"))
    j["api_problem"] = None
    p = tmp_path / "r.json"
    p.write_text(json.dumps(j), encoding="utf-8")
    html = _results_html(tmp_path, p)
    assert '<details class="provider-error"' not in html and 'id="ev-model"' in html
