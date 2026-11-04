"""P1 probe logic, exercised with a TEST DOUBLE transport (no network, no key, no model)."""
import json
from decimal import Decimal

import pytest

from countersign.model_client import MetaModelClient
from countersign.probe_p1 import NOTICE, Probe, main, plan_requests, worst_case_total
from countersign.spend_guard import SpendGuard
from tests.fakes import FakeTransport


def autopilot(bad_tool_trials=0):
    state = {"tool_calls": 0}

    def respond(kw):
        base = {"in": 3000, "cached": 0, "out": 100, "reasoning": 40}
        if "text" in kw:
            quote_a, quote_b = "import cap of 22 MW", "Battery reserve must stay at or above 20 percent"
            assert quote_a in NOTICE and quote_b in NOTICE
            body = {"constraints": [
                {"type": "import_cap_mw", "value": 22, "unit": "MW", "quote": quote_a},
                {"type": "battery_min_soc_pct", "value": 20, "unit": "pct", "quote": quote_b}]}
            return {**base, "text": json.dumps(body)}
        if isinstance(kw["input"], list):
            return {**base, "text": "The price is 19.5 dollars."}
        if "tools" in kw:
            if "No tools are needed" in kw["input"]:
                return {**base, "text": "42"}
            state["tool_calls"] += 1
            args = '{"sku": "A-1"}' if state["tool_calls"] > bad_tool_trials else '{"sku": 5}'
            calls = [{"name": "lookup_price", "arguments": args}]
            if "independent" in kw["input"] or "all in one go" in kw["input"]:
                calls.append({"name": "lookup_price", "arguments": '{"sku": "B-2"}'})
            return {**base, "calls": calls}
        return {**base, "cached": 2900 if "Line 419" in kw["input"] and state.get("seen") else 0, "text": "ready"} | {"_": state.setdefault("seen", True)}

    return respond


def run(tmp_path, **kw):
    guard = SpendGuard(tmp_path / "state" / "spend.jsonl")
    client = MetaModelClient(guard, transport=FakeTransport(autopilot(**kw)), sleep=lambda s: None)
    return Probe(client, tmp_path / "evidence", Decimal("1.00"), run_started="TEST", allow_test_double=True).run()


def test_good_run_reads_go_and_writes_evidence_and_cassette(tmp_path):
    out = run(tmp_path)
    v = out["verdict"]
    assert v["tool_calls_valid_at_least_9_of_10"] and v["structured_output_valid_at_least_3_of_4"]
    assert v["parallel_calls_observed"] and v["baseline_ok"] and v["would_read"] == "GO" and v["script_reading"].startswith("NOT EVIDENCE")
    ev = json.loads((tmp_path / "evidence" / "TESTDOUBLE_P1_TEST.json").read_text())
    assert ev["requests_sent"] == len(plan_requests()) and ev["model"] == "muse-spark-1.3"
    assert ev["results"]["cache"]["cache_hit"] is True
    assert ev["results"]["roundtrip"]["ok"] and ev["results"]["roundtrip"]["mentions_price"]
    rows = (tmp_path / "evidence" / "TESTDOUBLE_P1_TEST.cassette.jsonl").read_text().splitlines()
    assert len(rows) == ev["requests_sent"]


def test_two_bad_tool_trials_read_no_go(tmp_path):
    out = run(tmp_path, bad_tool_trials=2)
    assert out["results"]["tools"]["valid"] <= 8 and out["verdict"]["would_read"].startswith("NO-GO")


def test_one_bad_tool_trial_is_still_inside_the_nine_of_ten_bar(tmp_path):
    # the "no tools needed" prompt is answered in text, so 9 of 10 are tool trials; 1 bad leaves 9 valid
    out = run(tmp_path, bad_tool_trials=1)
    assert out["results"]["tools"]["valid"] == 9 and out["verdict"]["tool_calls_valid_at_least_9_of_10"]


def test_run_stops_at_its_own_spend_limit(tmp_path):
    guard = SpendGuard(tmp_path / "state" / "spend.jsonl")
    client = MetaModelClient(guard, transport=FakeTransport(autopilot()), sleep=lambda s: None)
    out = Probe(client, tmp_path / "e", Decimal("0.01"), run_started="T2", allow_test_double=True).run()
    assert out["verdict"]["stopped_early"].startswith("SPEND_STOP")
    assert out["requests_sent"] < len(plan_requests())


def test_dry_run_needs_no_key_and_makes_no_call(capsys, tmp_path):
    assert main(["--dry-run", "--state-dir", str(tmp_path)]) == 0
    text = capsys.readouterr().out
    assert "worst-case total" in text and not (tmp_path / "spend.jsonl").exists()


def test_worst_case_total_is_small_and_known():
    assert Decimal("0.05") < worst_case_total() < Decimal("1.00")


def test_without_a_key_the_script_stops_and_never_substitutes(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    assert main(["--state-dir", str(tmp_path), "--out-dir", str(tmp_path / "ev")]) == 2
    assert "MODEL_API_KEY" in capsys.readouterr().err
    assert not (tmp_path / "ev").exists()
