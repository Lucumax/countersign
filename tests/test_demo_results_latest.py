"""`python -m demo --results latest` shows the committed live results page without a key, labelled PARTIAL while no
complete run exists. Test double mode: no network, no key; the Results page is read-only."""
import json
from decimal import Decimal
from pathlib import Path

import pytest

import demo.__main__ as demo_main
from demo.operator_sim import OperatorSession
from demo.runner import FIXTURE, DemoRun
from demo.server import DemoServer

ROOT = Path(__file__).resolve().parents[1]
RUN_DIR = ROOT / "evidence" / "purchasing" / "20261101T153136Z"


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODEL_API_KEY", raising=False)


def test_latest_in_the_console_command_falls_back_to_the_partial_run(tmp_path, monkeypatch, capsys):
    only_partial = tmp_path / "purchasing"
    (only_partial / RUN_DIR.name).mkdir(parents=True)
    (only_partial / RUN_DIR.name / "results.json").write_bytes((RUN_DIR / "results.json").read_bytes())
    monkeypatch.setattr(demo_main, "DEFAULT_RESULTS_ROOT", only_partial)
    assert demo_main.main(["--auto", "--results", "latest", "--workdir", str(tmp_path / "w")]) == 0
    assert "Traceback" not in capsys.readouterr().err


def test_the_results_page_of_the_committed_run_says_partial_and_names_the_failure(tmp_path):
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0, results_path=RUN_DIR / "results.json")
    srv.start()
    try:
        html = OperatorSession(srv).get("/results")[1]
    finally:
        srv.stop()
    assert "PARTIAL" in html and "NOT EVIDENCE" not in html
    assert "0 of 15" in html and "5 of 6" in html and "referenced response not found or expired" in html
    assert "7 held for a person, 5 refused outright, 0 executed" in html
    assert "<script" not in html.lower()


def test_the_results_page_shows_replay_retries_when_a_case_needed_one(tmp_path):
    j = json.loads((RUN_DIR / "results.json").read_text(encoding="utf-8"))
    j["cases"][0]["retries"] = [{"turn": 2, "label": "RETRY after HTTP 400 on a follow-up turn", "status": 400,
                                 "error_body": "referenced response not found or expired", "replayed_items": 3, "succeeded": True}]
    p = tmp_path / "r.json"
    p.write_text(json.dumps(j), encoding="utf-8")
    run = DemoRun(tmp_path / "run", FIXTURE)
    srv = DemoServer(run, port=0, results_path=p)
    srv.start()
    try:
        html = OperatorSession(srv).get("/results")[1]
    finally:
        srv.stop()
    assert "Replay retries" in html and "m-001" in html
