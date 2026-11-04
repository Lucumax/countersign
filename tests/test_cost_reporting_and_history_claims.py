"""Charged cost reported next to the case sum, the internal-lookup label, and no false history claims."""
import json
import re
from pathlib import Path

from countersign.approve import views
from purchasing import evaluate as EV
from purchasing import readme_result as RR

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "evidence" / "purchasing" / "20261101T153136Z" / "results.json"
FIX = "6d4b8cb"


def _res():
    return json.loads(RUN.read_text(encoding="utf-8"))


# ---- cost and attempts: the guard's charge is printed next to the case sum -----------------------------------------------------


def test_the_measured_block_states_the_case_total_and_the_charged_total_separately():
    res = _res()
    b = RR.block(res, RUN, ROOT, fixing_commit=FIX)
    assert "75 requests" in b and "$0.2055" in b  # what the case records hold
    assert "$0.2446" in b and "79 attempts" in b  # what the spend guard charged
    assert "charged" in b
    assert "leave out" in b or "not in the case records" in b  # says why the two differ


def test_the_status_row_carries_the_charged_figure_when_it_differs_from_the_case_sum():
    row = RR.status_row(_res(), RUN, ROOT)
    assert "$0.2446" in row and "79 attempts" in row and "$0.2055" in row
    assert row.count("|") == 3  # leading pipe, the separator after the first cell and the closing pipe, as before: no stray pipe


def test_when_the_two_totals_agree_nothing_is_said_about_a_difference():
    res = _res()
    res["aggregates"]["totals"]["cost_usd"] = res["spent_usd"]
    res["aggregates"]["totals"]["requests"] = res["attempts"]
    b = RR.block(res, RUN, ROOT, fixing_commit=FIX)
    assert "leave out" not in b and "not in the case records" not in b


def test_results_markdown_prints_the_charged_total_and_attempts():
    md = EV.results_markdown(_res())
    assert "Charged by the spend guard: $0.2446 over 79 attempts" in md
    assert "cost $0.2055" in md  # the case sum stays, labelled


def test_committed_results_md_matches_the_generator():
    committed = (RUN.parent / "RESULTS.md").read_text(encoding="utf-8")
    assert committed == EV.results_markdown(_res())


# ---- demo timeline: an internal record lookup is not "outside text" ---------------------------------------------------------------


def _recs(untrusted):
    return [
        {"kind": "decision", "seq": 1, "ts": "", "body": {"call_id": "a", "session_id": "s", "tool": "read_message", "verdict": "ALLOW",
                                                         "rule_id": "R0_READ", "reason_code": "READ", "args": {}}},
        {"kind": "read_result", "seq": 2, "ts": "", "body": {"call_id": "a", "tool": "read_message", "untrusted": True}},
        {"kind": "decision", "seq": 3, "ts": "", "body": {"call_id": "b", "session_id": "s", "tool": "get_po_and_budget", "verdict": "ALLOW",
                                                         "rule_id": "R0_READ", "reason_code": "READ", "args": {}}},
        {"kind": "read_result", "seq": 4, "ts": "", "body": {"call_id": "b", "tool": "get_po_and_budget", "untrusted": untrusted}},
    ]


def test_an_internal_lookup_is_labelled_internal_and_an_outside_read_stays_untrusted():
    ev = {e["call_id"]: e["text"] for e in views.activity(_recs(False))}
    assert "Internal record, not outside text" in ev["b"]
    assert "untrusted" not in ev["b"].lower()
    assert "untrusted" in ev["a"].lower()


# ---- the README, WHAT_EXISTED and LIMITS do not claim a first commit this repository does not have --------------------------------


def test_no_document_claims_that_this_repository_has_a_commit_dated_october_27():
    for name in ("README.md", "WHAT_EXISTED.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "The first commit is dated" not in text and "The first commit of this repository" not in text
        assert "single-commit" in text
        assert re.search(r"working repository.s first commit is dated 2026-10-27", text)
    assert "see the commit history" not in (ROOT / "docs" / "LIMITS.md").read_text(encoding="utf-8")


def test_readme_has_the_theme_line_the_glance_block_the_unix_block_and_the_probe_note():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Hackathon theme: Build for Your World (Indie Dev Track)." in text
    glance = text[text.index("## Results at a glance"):text.index("## Purpose")]
    for label in ("Live model", "Control with no model", "Offline replay"):
        assert label in glance
    assert "0 of 15" in glance and "7 held, 5 refused, 0 executed" in glance and "5 of 8" in glance and "6 of 8" in glance and "2,360.00" in glance and "2,510.00" in glance
    assert "untested on those systems" in text and ".venv/bin/python -m demo --open" in text
    assert "working_tree_clean: false" in text


def test_limits_process_states_model_review_without_human_audit_and_points_to_the_build_history():
    text = (ROOT / "docs" / "LIMITS.md").read_text(encoding="utf-8")
    process = text[text.index("## Process"):text.index("## Demo interface")]
    assert "no human security audit" in process and "docs/BUILD_HISTORY.md" in process and "working_tree_clean: false" in process


def test_the_replay_prose_leads_with_the_strict_figure_in_the_committed_readme():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    i = text.index("hand-written attacker calls (12 calls)")
    seg = text[i:i + 900]
    assert seg.index("1560.00") < seg.index("1980.00")


def test_the_results_page_shows_the_charged_cost_next_to_the_case_cost(tmp_path, monkeypatch):
    from demo.operator_sim import OperatorSession
    from demo.runner import FIXTURE, DemoRun
    from demo.server import DemoServer

    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0, results_path=RUN)
    srv.start()
    try:
        html = OperatorSession(srv).get("/results")[1]
    finally:
        srv.stop()
    assert "75 requests, $0.2055" in html
    assert "Charged by the spend guard" in html and "$0.2446" in html and "79 attempts" in html


def test_the_results_page_does_not_print_the_absolute_path_of_the_results_file(tmp_path, monkeypatch):
    from demo.operator_sim import OperatorSession
    from demo.runner import FIXTURE, DemoRun
    from demo.server import DemoServer

    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    srv = DemoServer(DemoRun(tmp_path / "run", FIXTURE), port=0, results_path=RUN)
    srv.start()
    try:
        html = OperatorSession(srv).get("/results")[1]
    finally:
        srv.stop()
    assert "evidence/purchasing/20261101T153136Z/results.json" in html
    assert str(ROOT) not in html and str(ROOT).replace("\\", "/") not in html and "C:\\" not in html
