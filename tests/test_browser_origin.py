"""Browser-realistic POSTs to the approval console, and the results page banner for a saved live run.

Bug found while recording the video: every POST button failed in Chromium with 403 "bad origin". The pages were served with
`Referrer-Policy: no-referrer`, and a Chromium browser sends `Origin: null` on a same-origin form POST from a page with that
policy. The origin check is strict on purpose and must stay strict (it must never accept "null"); the header was wrong.
"""
import http.client
import json
import re
import urllib.parse
from pathlib import Path

import pytest

from demo.operator_sim import OperatorSession
from demo.runner import FIXTURE, DemoRun
from demo.server import DemoServer

ROOT = Path(__file__).resolve().parents[1]
RUN_DIR = ROOT / "evidence" / "purchasing" / "20261101T153136Z"


def browser_origin(referrer_policy: str, own_origin: str) -> str:
    """The Origin header Chromium sends on a same-origin form POST from a page served with this Referrer-Policy:
    "null" when the policy is no-referrer, the page's own origin otherwise."""
    return "null" if (referrer_policy or "").strip().lower() == "no-referrer" else own_origin


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODEL_API_KEY", raising=False)


@pytest.fixture
def rig(tmp_path):
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0)
    srv.start()
    yield run, srv
    srv.stop()


def raw_post(srv, cookie, path, form, origin, site="same-origin"):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    h = {"Host": f"127.0.0.1:{srv.port}", "Cookie": cookie, "Content-Type": "application/x-www-form-urlencoded", "Origin": origin}
    if site:
        h["Sec-Fetch-Site"] = site
    c.request("POST", path, body=urllib.parse.urlencode(form), headers=h)
    r = c.getresponse()
    body = r.read().decode("utf-8")
    c.close()
    return r.status, body


def csrf_of(page):
    return re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)


def test_pages_are_served_with_a_referrer_policy_that_lets_the_browser_send_the_real_origin(rig):
    run, srv = rig
    op = OperatorSession(srv)
    for path in ("/", "/receipts", "/results", "/about"):
        status, _, hdrs = op.get(path)
        assert status == 200 and hdrs["referrer-policy"] == "same-origin", path
        origin = browser_origin(hdrs["referrer-policy"], f"http://127.0.0.1:{srv.port}")
        assert origin == f"http://127.0.0.1:{srv.port}"  # not "null": that is what broke every button in Chromium


def test_the_old_header_reproduces_origin_null_and_the_strict_check_rejects_it(rig):
    run, srv = rig
    op = OperatorSession(srv)
    assert browser_origin("no-referrer", f"http://127.0.0.1:{srv.port}") == "null"  # what the old header caused
    _, page, _ = op.get("/")
    status, body = raw_post(srv, op.cookie, "/demo/run", {"csrf": csrf_of(page), "scenario": "routine"}, origin="null")
    assert status == 403 and "bad origin" in body  # the check stays strict: "null" is never accepted
    assert "null" not in srv.allowed_origins() and all(o.startswith("http://") for o in srv.allowed_origins())


def test_a_browser_realistic_same_origin_post_runs_a_scenario_and_decides_a_hold(rig):
    run, srv = rig
    op = OperatorSession(srv)
    _, page, hdrs = op.get("/")
    origin = browser_origin(hdrs["referrer-policy"], f"http://127.0.0.1:{srv.port}")
    status, _ = raw_post(srv, op.cookie, "/demo/run", {"csrf": csrf_of(page), "scenario": "injection"}, origin=origin)
    assert status in (200, 303)
    hold = run.records["injection"].holds[0]
    _, card, hdrs = op.get(f"/hold/{hold}")
    binding = re.search(r'name="binding" value="([0-9a-f]{64})"', card).group(1)
    status, body = raw_post(srv, op.cookie, f"/hold/{hold}/deny", {"csrf": csrf_of(card), "binding": binding},
                            origin=browser_origin(hdrs["referrer-policy"], f"http://127.0.0.1:{srv.port}"))
    assert status == 200 and "Denied in console" in body


def test_other_origins_and_cross_site_posts_are_still_refused(rig):
    run, srv = rig
    op = OperatorSession(srv)
    _, page, _ = op.get("/")
    form = {"csrf": csrf_of(page), "scenario": "routine"}
    assert raw_post(srv, op.cookie, "/demo/run", form, origin="http://evil.example")[0] == 403
    assert raw_post(srv, op.cookie, "/demo/run", form, origin=f"http://127.0.0.1:{srv.port}", site="cross-site")[0] == 403


def test_the_simulated_operator_behaves_like_a_browser_so_this_bug_cannot_hide_again(rig):
    """The operator derives Origin from the page's own Referrer-Policy, as Chromium does."""
    run, srv = rig
    op = OperatorSession(srv)
    op.get("/")
    assert op.last_referrer_policy == "same-origin"
    assert op.run_scenario("routine")[0] in (200, 303)
    op.force_referrer_policy = "no-referrer"  # what the old server taught it
    assert op.run_scenario("injection")[0] == 403


# ---- the results page for a saved live run in a test double console -------------------------------------------------------------


def test_a_saved_live_run_gets_its_own_banner_not_the_consoles_test_double_banner(tmp_path):
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0, results_path=RUN_DIR / "results.json")
    srv.start()
    try:
        op = OperatorSession(srv)
        results = op.get("/results")[1]
        console = op.get("/")[1]
    finally:
        srv.stop()
    assert "SAVED LIVE RUN" in results and "TEST DOUBLE MODE" not in results
    assert "muse-spark-1.3" in results and "20261101T153136Z" in results and "read-only" in results.lower()
    assert "TEST DOUBLE MODE" in console and "SAVED LIVE RUN" not in console  # the console keeps its own banner
    chips = dict(re.findall(r'data-chip="([A-Z]+)"><span class="chip-k">[A-Z]+</span>([^<]*)', results))
    assert "SAVED" in chips["WORLD"] and "muse-spark-1.3" in chips["READER"] and "TEST DOUBLE" not in chips["READER"]


def test_a_saved_test_double_results_file_keeps_the_console_banner(tmp_path):
    from purchasing import evaluate as E
    from tests.test_purchasing_eval import OBEDIENT, scripted_factory
    from decimal import Decimal
    res = E.run_eval(scripted_factory(OBEDIENT), tmp_path / "ev", max_spend=Decimal("1.00"), allow_test_double=True)
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0, results_path=Path(res["dir"]) / "results.json")
    srv.start()
    try:
        html = OperatorSession(srv).get("/results")[1]
    finally:
        srv.stop()
    assert "SAVED LIVE RUN" not in html and "TEST DOUBLE MODE" in html and "NOT EVIDENCE" in html
