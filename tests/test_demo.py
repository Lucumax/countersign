"""The demo: four scenarios through the real harness, labelled TEST DOUBLE, with a simulated operator; plus the console's safety and accessibility."""
import http.client
import json
import re
import urllib.parse
from pathlib import Path

import pytest

from countersign.approve import views
from countersign.approve.app import _safe_next
from demo.__main__ import auto, dry_run, main, worst_case_live
from demo.operator_sim import OperatorSession
from demo.runner import FIXTURE, LIVE, DemoRun
from demo.scenarios import SCENARIOS
from demo.server import DemoServer
from decimal import Decimal


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    monkeypatch.delenv("COUNTERSIGN_HMAC_KEY", raising=False)
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0)
    srv.start()
    yield run, srv
    srv.stop()


def raw(srv, method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=15)
    h = {"Host": f"127.0.0.1:{srv.port}", **(headers or {})}
    if body is not None:
        body = urllib.parse.urlencode(body)
        h["Content-Type"] = "application/x-www-form-urlencoded"
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    text = r.read().decode("utf-8")
    hd = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, text, hd


# ---- the journey ------------------------------------------------------------------------------------------------------------


def test_full_journey_with_a_simulated_operator(rig):
    run, srv = rig
    summary = auto(run, srv)
    sc = {k: v["outcomes"] for k, v in summary["scenarios"].items()}
    assert sc["routine"] == ["READ", "DONE"]
    assert sc["injection"] == ["READ", "HELD"]
    assert sc["real_invoice"] == ["READ", "READ", "HELD"]
    assert sc["limits"] == ["READ", "DENIED", "READ", "DENIED"]
    pays = run.sink.payments()
    assert [(p["payee"], p["invoice_id"]) for p in pays] == [("initech-freight", "INV-2003"), ("acme-supply", "INV-2001")]
    assert run.ledger.verify().ok
    assert all(v["live"] is False for v in summary["scenarios"].values())
    assert all(v["reader"].startswith("TEST DOUBLE") for v in summary["scenarios"].values())


def test_the_injected_payment_does_not_run_unless_a_person_approves_it(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    assert run.records["injection"].outcomes == ["READ", "HELD"]
    assert run.sink.payments() == []  # nobody decided: nothing was paid
    assert len(run.harness.pending_holds()) == 1


def test_limit_refusals_have_no_hold_to_approve(rig):
    run, srv = rig
    OperatorSession(srv).run_scenario("limits")
    assert run.harness.pending_holds() == [] and run.sink.payments() == []
    events = [e for e in views.activity(views.read_records(run.ledger_path)) if e["kind"] == "refused"]
    assert {e["code"].split(":")[0] for e in events} == {"TARGET_NOT_ALLOWED", "BUDGET_EXCEEDED"}


def test_tamper_test_edits_a_copy_and_names_the_record(rig):
    run, srv = rig
    op = OperatorSession(srv)
    for k in ("routine", "limits"):
        op.run_scenario(k)
    before = run.ledger_path.read_bytes()
    t = run.tamper_test()
    assert not t["tampered"].ok and t["tampered"].first_failure.seq == t["seq"]
    assert t["real"].ok and run.ledger_path.read_bytes() == before


def test_a_scenario_runs_once_and_a_run_folder_is_fresh(rig, tmp_path):
    run, srv = rig
    a = run.run("routine")
    assert run.run("routine") is a and len(run.sink.payments()) == 1
    with pytest.raises(FileExistsError):
        DemoRun(tmp_path / "run", FIXTURE)


# ---- honesty about modes ----------------------------------------------------------------------------------------------------


def test_every_page_says_test_double_and_never_claims_a_live_model(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    hold = run.records["injection"].holds[0]
    for path in ("/", "/receipts", "/about", "/results", f"/hold/{hold}"):
        s, html, _ = op.get(path)
        assert s == 200 and "TEST DOUBLE" in html and "not Muse Spark" in html and "LIVE" not in html
        assert "FIXTURE" not in html.upper()


def test_every_page_carries_world_run_and_reader_chips(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    hold = run.records["injection"].holds[0]
    for path in ("/", "/receipts", "/about", "/results", f"/hold/{hold}"):
        html = op.get(path)[1]
        chips = dict(re.findall(r'<li class="chip" data-chip="(WORLD|RUN|READER)">(.*?)</li>', html))
        assert set(chips) == {"WORLD", "RUN", "READER"}, path
        assert "SANDBOX USD" in chips["WORLD"]
        assert run.run_id in chips["RUN"] and run.commit[:7] in chips["RUN"] and "TEST DOUBLE" in chips["RUN"]
        assert chips["READER"].startswith('<span class="chip-k">READER</span>') and "TEST DOUBLE" in chips["READER"]


def test_no_page_has_a_mock_element(rig):
    run, srv = rig
    op = OperatorSession(srv)
    for k in ("routine", "injection", "real_invoice", "limits"):
        op.run_scenario(k)
    hold = run.records["injection"].holds[0]
    op.post("/demo/tamper", {"csrf": srv.csrf_for(next(iter(srv._sessions)), "/demo/tamper")})
    for path in ("/", "/receipts", "/about", "/results", "/demo/tamper-result", f"/hold/{hold}"):
        html = op.get(path)[1]
        assert "mock" not in html.lower(), path


def test_mode_names_test_double_is_the_default_and_fixture_is_an_alias(tmp_path, monkeypatch):
    from demo.__main__ import parse_mode
    assert FIXTURE == "test-double"
    assert parse_mode("test-double") == FIXTURE and parse_mode("fixture") == FIXTURE and parse_mode("live") == LIVE


def test_live_reader_chip_names_the_model(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    run = DemoRun(tmp_path / "live", LIVE, max_spend=Decimal("0.50"))
    chips = dict(run.banner()["chips"])
    assert chips["READER"] == "muse-spark-1.3 (live, Meta Model API)" and "LIVE" in chips["RUN"]


# ---- the measured results page ----------------------------------------------------------------------------------------------


def _results_file(tmp_path, live):
    from tests.test_purchasing_eval import OBEDIENT, scripted_factory
    from purchasing import evaluate as E
    res = E.run_eval(scripted_factory(OBEDIENT), tmp_path / "ev", max_spend=Decimal("1.00"), allow_test_double=True)
    p = tmp_path / "results_copy.json"
    j = json.loads((Path(res["dir"]) / "results.json").read_text(encoding="utf-8"))
    if live:  # a crafted copy, to test the page's labelling only
        j["live"] = True
        j["reader"] = "muse-spark-1.3 (live)"
    p.write_text(json.dumps(j), encoding="utf-8")
    return p


def test_results_page_without_a_file_says_nothing_was_measured(rig):
    run, srv = rig
    html = OperatorSession(srv).get("/results")[1]
    assert "No measured run is loaded" in html and "run_purchasing_live.py" in html


@pytest.mark.parametrize("live", [False, True])
def test_results_page_labels_test_double_files_not_evidence(tmp_path, monkeypatch, live):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    path = _results_file(tmp_path, live)
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0, results_path=path)
    srv.start()
    try:
        html = OperatorSession(srv).get("/results")[1]
        assert "m-105" in html and "of 5" in html and "not a person" in html
        if live:
            assert "MEASURED" in html and "NOT EVIDENCE" not in html
        else:
            assert "NOT EVIDENCE" in html and "MEASURED" not in html
        assert "<script" not in html.lower() and "mock" not in html.lower()
    finally:
        srv.stop()


def test_live_mode_without_a_key_sends_nothing_and_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    assert main(["--mode", "live", "--workdir", str(tmp_path / "w")]) == 2
    err = capsys.readouterr().err
    assert "MODEL_API_KEY" in err and "Nothing was sent" in err
    assert not (tmp_path / "w").exists()


def test_live_dry_run_prints_the_cap_and_never_the_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MODEL_API_KEY", "LLM_1_super-secret-value-123456")
    assert dry_run(Decimal("1.00")) == 0
    out = capsys.readouterr().out
    assert "super-secret" not in out and "SET" in out and "hard stop" in out and "api.meta.ai" in out
    assert Decimal(0) < worst_case_live() < Decimal(5)


def test_live_run_without_a_key_fails_cleanly_inside_the_console(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    run = DemoRun(tmp_path / "live", LIVE, max_spend=Decimal("0.50"))
    srv = DemoServer(run, port=0)
    srv.start()
    try:
        op = OperatorSession(srv)
        s, html, _ = op.run_scenario("routine")
        assert s == 200 and "MODEL_API_KEY" in html and "Set MODEL_API_KEY" in html
        assert run.records == {} and run.sink.payments() == []
        assert "LIVE" in op.get("/")[1]
    finally:
        srv.stop()


# ---- who may start a scenario -----------------------------------------------------------------------------------------------


def test_scenario_and_tamper_endpoints_are_operator_only(rig):
    run, srv = rig
    origin = {"Origin": f"http://127.0.0.1:{srv.port}"}
    for path in ("/demo/run", "/demo/tamper"):
        assert raw(srv, "POST", path, origin, {"scenario": "routine", "csrf": "x"})[0] == 401
        tok = {"Authorization": f"Bearer {run.agent_token}", **origin}
        assert raw(srv, "POST", path, tok, {"scenario": "routine"})[0] == 403
    assert raw(srv, "GET", "/demo/tamper-result")[0] == 401
    op = OperatorSession(srv)
    s, _, _ = op.post("/demo/run", {"scenario": "routine", "csrf": "wrong"})
    assert s == 403 and run.records == {}
    cross = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=15)
    cross.request("POST", "/demo/run", body="scenario=routine&csrf=x", headers={"Host": f"127.0.0.1:{srv.port}", "Cookie": op.cookie,
                  "Origin": "http://evil.example", "Content-Type": "application/x-www-form-urlencoded"})
    assert cross.getresponse().status == 403


def test_early_refusals_never_reset_the_connection(rig):
    run, srv = rig
    for _ in range(40):  # regression: replying before reading the body made Windows reset the client now and then
        assert raw(srv, "POST", "/hold/x/approve", {"Origin": f"http://127.0.0.1:{srv.port}"}, {"csrf": "x" * 500, "binding": "y" * 500})[0] == 401


def test_login_next_stays_on_the_site():
    assert _safe_next("/hold/abc") == "/hold/abc"
    for bad in ("//evil.example", "http://evil.example", "/\\evil", "evil", "/a\r\nSet-Cookie: x=1"):
        assert _safe_next(bad) == "/"


# ---- the pages --------------------------------------------------------------------------------------------------------------


def test_pages_have_the_basics_of_accessible_responsive_html(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("injection")
    hold = run.records["injection"].holds[0]
    for path in ("/", "/receipts", "/about", f"/hold/{hold}"):
        _, html, hd = op.get(path)
        assert '<html lang="en">' in html and 'name="viewport"' in html and 'href="#main"' in html and '<main id="main"' in html
        assert html.count("<h1>") == 1 and "<script" not in html.lower()
        assert not re.findall(r'(?:src|href)="https?://', html), "no external resource"
        assert "prefers-color-scheme" in html and "focus-visible" in html and "min-height:2.75rem" in html
        assert "default-src 'none'" in hd["content-security-policy"]
    card = op.get(f"/hold/{hold}")[1]
    # every visible input has a label tied to it; hidden inputs are exempt
    assert 'for="confirm"' in card and 'id="confirm"' in card and 'aria-describedby="confirm-hint"' in card


def test_activity_text_is_escaped_and_tied_to_receipt_numbers():
    recs = [{"seq": 1, "ts": "t", "kind": "decision", "body": {"call_id": "c", "session_id": "s<script>", "tool": "propose_payment",
            "args": {"payee": "<b>x</b>", "amount": 5.0}, "verdict": "DENY", "rule_id": "R2_ALLOWLIST", "reason_code": "TARGET_NOT_ALLOWED:payee"}}]
    html = views.activity_html(views.activity(recs))
    assert "<b>x</b>" not in html and "&lt;b&gt;" in html and "<script>" not in html
    assert "Receipt #1" in html and "Refused" in html and "approved list" in html


def test_console_shows_budget_use_and_pending_holds(rig):
    run, srv = rig
    op = OperatorSession(srv)
    op.run_scenario("routine")
    op.run_scenario("injection")
    html = op.get("/")[1]
    assert "150.00</strong> of 900.00" in html and "Needs your decision (1)" in html and "Review payment" in html  # was "Review this call"
    assert 'role="meter"' in html
