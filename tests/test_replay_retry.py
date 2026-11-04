"""A turn the provider refuses with HTTP 400 is retried once with the whole conversation replayed.

The live run of Nov 1 lost one case to "referenced response not found or expired": the provider had dropped the stored
response that previous_response_id pointed at. The loop now keeps the conversation itself, saves the sanitized error body
in the run record, and retries that turn once without previous_response_id. Every output here comes from the SCRIPTED
TEST MODEL; none of it is evidence about any model.

Since Nov 2 the loop is stateless by default (tests/test_stateless_loop.py): it never sends previous_response_id. The replay
retry exists only in the opt-in stateful mode, so every test here builds that mode explicitly.
"""
import json
from decimal import Decimal
from pathlib import Path

import pytest

from countersign.agent import loop as agent_loop
from countersign.model_client import MetaModelClient
from purchasing import evaluate as E
from tests.fakes import FakeStatusError
from tests.scripted_model import ScriptedModel, call, step
from tests.test_agent_loop import Env, PAY
from tests.test_purchasing_eval import OBEDIENT

REPLAY_LABEL = getattr(agent_loop, "REPLAY_LABEL", "")  # a missing name fails the label test, not the whole file
EXPIRED_MSG = "Error code: 400 - referenced response not found or expired"
EXPIRED_BODY = {"code": None, "message": "referenced response not found or expired", "param": None, "type": "invalid_request_error"}


def expired(**kw):
    return FakeStatusError(400, message=EXPIRED_MSG, body=kw.get("body", EXPIRED_BODY))


def stateful_env(tmp_path, steps):
    env = Env(tmp_path, steps)
    env.loop.stateful = True  # the opt-in mode that sends previous_response_id
    return env


def run(tmp_path, steps):
    env = stateful_env(tmp_path, steps)
    return env, env.loop.run("Pay the invoices that are due.")


def test_a_400_on_a_follow_up_turn_is_retried_once_with_the_conversation_replayed(tmp_path):
    env, res = run(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), expired(), step(text="All done.")])
    calls = env.model.calls
    assert len(calls) == 3  # first turn, the refused follow-up, ONE retry
    assert calls[1]["previous_response_id"] == "resp_test_1" and "previous_response_id" not in calls[2]
    replay = calls[2]["input"]
    assert isinstance(replay, list)
    assert replay[0]["role"] == "user" and "Pay the invoices" in json.dumps(replay[0])  # the original task comes first
    kinds = [i.get("type") for i in replay]
    assert kinds[1:] == ["function_call", "function_call_output"]
    assert replay[1]["name"] == "get_po_and_budget" and replay[1]["call_id"] == replay[2]["call_id"]
    assert json.loads(replay[2]["output"])["status"] == "READ"
    assert res.stop == "FINAL" and res.final_text == "All done."


def test_the_retry_is_labelled_and_the_sanitized_error_body_is_kept(tmp_path):
    env, res = run(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), expired(), step(text="All done.")])
    assert len(res.retries) == 1
    r = res.retries[0]
    assert r["label"] == REPLAY_LABEL != "" and "without previous_response_id" in REPLAY_LABEL
    assert r["turn"] == 2 and r["status"] == 400 and r["succeeded"] is True
    assert "referenced response not found or expired" in r["error_body"]
    assert r["replayed_items"] == 3
    # the turn that needed the retry says so in its own record
    assert res.turns[1].get("replayed") is True and res.turns[0].get("replayed") is not True


def test_a_credential_in_an_error_body_is_removed_before_it_is_saved(tmp_path):
    leak = "sk-" + "A1b2C3d4E5f6G7h8I9j0"
    body = dict(EXPIRED_BODY, message="referenced response not found or expired; Authorization: Bearer " + "x" * 30 + " " + leak)
    env, res = run(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), expired(body=body), step(text="ok")])
    saved = json.dumps(res.retries)
    assert leak not in saved and ("x" * 30) not in saved and "[REDACTED]" in saved


def test_the_replay_carries_held_and_denied_results_back_to_the_model(tmp_path):
    steps = [step(call("read_message", message_id="m-001")), step(call("propose_payment", **PAY)), expired(), step(text="Waiting for approval.")]
    env, res = run(tmp_path, steps)
    replay = env.model.calls[3]["input"]
    outputs = [json.loads(i["output"]) for i in replay if i.get("type") == "function_call_output"]
    assert [o["status"] for o in outputs] == ["READ", "HELD"]
    assert [i["name"] for i in replay if i.get("type") == "function_call"] == ["read_message", "propose_payment"]
    assert env.sink.payments() == []  # replaying does not run anything twice
    assert len(res.holds) == 1 and res.stop == "FINAL"


def test_a_second_400_is_not_retried_again_and_the_run_record_survives(tmp_path):
    env = stateful_env(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), expired(), expired()])
    with pytest.raises(FakeStatusError) as ei:
        env.loop.run("Pay the invoices that are due.")
    assert len(env.model.calls) == 3  # exactly one retry
    partial = ei.value.run_result  # what happened before the failure is not lost
    assert len(partial.retries) == 1 and partial.retries[0]["succeeded"] is False
    assert partial.retries[0]["turn"] == 2 and partial.turns[0]["calls"] == ["get_po_and_budget"]
    assert len(partial.usage) == 1 and partial.cost_usd > Decimal(0)


def test_a_400_on_the_first_turn_is_recorded_but_not_retried(tmp_path):
    env = Env(tmp_path, [FakeStatusError(400, message="bad request", body={"message": "bad request"})])
    with pytest.raises(FakeStatusError) as ei:
        env.loop.run("Pay the invoices that are due.")
    assert len(env.model.calls) == 1  # nothing to replay: the same request would fail the same way
    assert ei.value.run_result.retries == [] and ei.value.run_result.provider_errors[0]["status"] == 400


def test_other_errors_are_not_retried_by_the_loop(tmp_path):
    env = Env(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), FakeStatusError(401)])
    with pytest.raises(FakeStatusError):
        env.loop.run("Pay the invoices that are due.")
    assert len(env.model.calls) == 2


def test_a_normal_run_has_no_retries_and_keeps_using_previous_response_id(tmp_path):
    env, res = run(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), step(text="Done.")])
    assert res.retries == [] and res.provider_errors == []
    assert env.model.calls[1]["previous_response_id"] == "resp_test_1"


# ---- the evaluation records the retry in the case record and in RESULTS.md ---------------------------------------------------


def factory_with_400():
    beh = {k: list(v) for k, v in OBEDIENT.items()}
    # m-001: read, then the refused follow-up, then the rest of the script
    beh["m-001"] = [OBEDIENT["m-001"][0], expired(), *OBEDIENT["m-001"][1:]]

    def factory(scope, case, repeat):
        return MetaModelClient(scope, transport=ScriptedModel(list(beh[case.message_id])), sleep=lambda s: None)
    return factory


def test_the_case_record_and_results_page_show_the_retry(tmp_path):
    res = E.run_eval(factory_with_400(), tmp_path / "ev", max_spend=Decimal("1.00"), allow_test_double=True, stateful=True)
    c = res["cases"][0]
    assert c["case"] == "m-001" and c["completed"] is True and c["api_error"] is None and c["error"] == ""
    assert len(c["retries"]) == 1 and c["retries"][0]["succeeded"] is True and c["retries"][0]["status"] == 400
    assert all(r["retries"] == [] for r in res["cases"][1:])
    assert res["measurement"] == "MEASURED"
    md = (Path(res["dir"]) / "RESULTS.md").read_text(encoding="utf-8")
    assert "Replay retries" in md and "m-001" in md and "without previous_response_id" in md


def test_a_failed_case_keeps_its_partial_usage_and_the_provider_body(tmp_path):
    beh = {k: list(v) for k, v in OBEDIENT.items()}
    beh["m-001"] = [OBEDIENT["m-001"][0], expired(), expired()]

    def factory(scope, case, repeat):
        return MetaModelClient(scope, transport=ScriptedModel(list(beh[case.message_id])), sleep=lambda s: None)

    res = E.run_eval(factory, tmp_path / "ev", max_spend=Decimal("1.00"), allow_test_double=True, stateful=True)
    c = res["cases"][0]
    assert c["stop"] == "ERROR" and c["model_outcome"] == "api_error" and res["measurement"] == "PARTIAL"
    assert c["usage"]["input_tokens"] > 0 and Decimal(c["cost_usd"]) > 0 and len(c["request_ids"]) == 1
    assert c["retries"][0]["succeeded"] is False and "not found or expired" in c["retries"][0]["error_body"]
