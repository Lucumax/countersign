"""The console in live mode keeps every raw call of the session (pre-registration: "all attempts are published").

A live console session must leave, beside the receipts, the full run record of each scenario (every turn, call, outcome, request
id and usage) and an event log that includes errors. A test double leaves no live artefact. Nothing here uses a key or the network:
the live path is exercised with a scripted transport and the client's live flag forced on.
"""
import json
from decimal import Decimal

import pytest

from countersign.model_client import MetaModelClient
from demo.fixture_model import FixtureTransport
from demo.runner import FIXTURE, LIVE, DemoRun
from demo.scenarios import BY_KEY


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    monkeypatch.delenv("COUNTERSIGN_HMAC_KEY", raising=False)


def live_run(tmp_path, monkeypatch, fail_with=None):
    run = DemoRun(tmp_path / "live", LIVE, max_spend=Decimal("1.00"))
    monkeypatch.setattr(MetaModelClient, "is_live", property(lambda self: True))

    def client(key):
        if fail_with is not None:
            raise fail_with
        return MetaModelClient(run.scope, transport=FixtureTransport(BY_KEY[key].steps()), sleep=lambda s: None)

    monkeypatch.setattr(run, "_client", client)
    return run


def events(run):
    p = run.workdir / "session_events.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_a_live_scenario_saves_its_full_run_record_in_the_run_folder(tmp_path, monkeypatch):
    run = live_run(tmp_path, monkeypatch)
    rec = run.run("injection")
    art = run.workdir / "live_injection.json"
    assert art.is_file()
    j = json.loads(art.read_text(encoding="utf-8"))
    assert j["live"] is True and j["session_id"] == "S-injection" and j["turns"] and j["final_text"] == rec.final_text
    assert "request_ids" in j and "usage" in j


def test_every_scenario_start_and_end_is_logged_with_its_stop_reason(tmp_path, monkeypatch):
    run = live_run(tmp_path, monkeypatch)
    run.run("injection")
    ev = events(run)
    kinds = [e["event"] for e in ev]
    assert kinds[:2] == ["scenario_start", "scenario_end"]
    assert ev[0]["scenario"] == "injection" and ev[1]["stop"] and "utc" in ev[1] and "spent_usd" in ev[1]


def test_an_error_is_logged_without_a_credential_and_the_scenario_can_be_retried(tmp_path, monkeypatch):
    secret = "sk" + "-live-0123456789abcdef0123456789"  # built in two parts so the repository secret scan does not see a key-shaped literal
    run = live_run(tmp_path, monkeypatch, fail_with=RuntimeError(f"connection failed for key {secret}"))
    with pytest.raises(RuntimeError):
        run.run("injection")
    ev = events(run)
    assert [e["event"] for e in ev] == ["scenario_start", "scenario_error"]
    assert ev[1]["scenario"] == "injection" and ev[1]["type"] == "RuntimeError"
    assert secret not in json.dumps(ev)
    assert "injection" not in run.records  # nothing was recorded as run, so it may be run again (a retry counts as a take)
    assert not (run.workdir / "live_injection.json").exists()


def test_a_test_double_run_saves_no_live_artefact(tmp_path):
    run = DemoRun(tmp_path / "td", FIXTURE)
    run.run("injection")
    assert not list(run.workdir.glob("live_*.json"))
    assert [e["event"] for e in events(run)] == ["scenario_start", "scenario_end"]
