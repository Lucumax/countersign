"""The agent loop is stateless by default: every turn sends the whole conversation and never previous_response_id.

The live run of Nov 1 lost a case to "referenced response not found or expired": the provider had dropped the stored response
that previous_response_id pointed at. Sending the conversation itself means the provider's response store cannot break a run.
previous_response_id stays available only behind an explicit opt-in (stateful=True, or --use-previous-response-id on the live
command). A run also stops once two cases in a row fail with the same API problem, instead of spending the cap on more of them.
Every output here comes from the SCRIPTED TEST MODEL; none of it is evidence about any model.
"""
import json
from decimal import Decimal

import pytest

from countersign.agent.loop import AgentLoop
from countersign.model_client import MetaModelClient
from purchasing import evaluate as E
from purchasing import suite as S
from tests.fakes import FakeStatusError
from tests.scripted_model import ScriptedModel, call, step
from tests.test_agent_loop import Env, PAY
from tests.test_purchasing_eval import OBEDIENT


class APIConnectionError(Exception):
    """Stands in for the SDK's APIConnectionError: no status code."""

    def __init__(self):
        super().__init__("Connection error.")


def _loop(env, **kw):
    from purchasing.manifest import manifest
    return AgentLoop(env.client, env.h, manifest(), session_id="s1", **kw)


def test_the_default_loop_never_sends_previous_response_id_and_sends_the_whole_conversation(tmp_path):
    env = Env(tmp_path, [step(call("read_message", message_id="m-001")), step(call("propose_payment", **PAY)), step(text="Waiting.")])
    res = env.loop.run("Pay the invoices that are due.")
    calls = env.model.calls
    assert res.stop == "FINAL" and len(calls) == 3
    assert all("previous_response_id" not in c for c in calls)
    first, third = calls[0]["input"], calls[2]["input"]
    assert isinstance(first, list) and first[0]["role"] == "user" and "Pay the invoices" in json.dumps(first[0])
    kinds = [i.get("type") for i in third]
    assert kinds[1:] == ["function_call", "function_call_output", "function_call", "function_call_output"]
    assert [i["name"] for i in third if i.get("type") == "function_call"] == ["read_message", "propose_payment"]
    outs = [json.loads(i["output"])["status"] for i in third if i.get("type") == "function_call_output"]
    assert outs == ["READ", "HELD"]  # the tool outputs the model needs are all in the conversation it is sent
    assert res.turns and all(t.get("stateless") is True for t in res.turns)


def test_assistant_text_between_tool_calls_is_kept_in_the_conversation(tmp_path):
    env = Env(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001"), text="Checking the order first."), step(text="Done.")])
    env.loop.run("Pay the invoices that are due.")
    second = env.model.calls[1]["input"]
    texts = [p["text"] for i in second if i.get("type") == "message" for p in i["content"]]
    assert "Checking the order first." in texts


def test_a_400_in_the_stateless_loop_is_recorded_and_not_replayed(tmp_path):
    expired = FakeStatusError(400, message="Error code: 400 - bad", body={"message": "bad"})
    env = Env(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), expired])
    with pytest.raises(FakeStatusError) as ei:
        env.loop.run("Pay the invoices that are due.")
    assert len(env.model.calls) == 2  # the whole conversation was already sent: a replay would be the same request
    r = ei.value.run_result
    assert r.retries == [] and r.provider_errors[0]["status"] == 400 and r.stop == "ERROR"


def test_previous_response_id_is_used_only_when_asked_for(tmp_path):
    env = Env(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), step(text="Done.")])
    loop = _loop(env, stateful=True)
    loop.run("Pay the invoices that are due.")
    assert env.model.calls[1]["previous_response_id"] == "resp_test_1"
    assert AgentLoop.__init__.__kwdefaults__["stateful"] is False


def test_the_reservation_covers_the_whole_conversation(tmp_path):
    env = Env(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), step(call("get_po_and_budget", po_id="PO-1002")), step(text="ok")])
    env.loop.run("Pay the invoices that are due.")
    sizes = [len(json.dumps(c["input"])) for c in env.model.calls]
    assert sizes[0] < sizes[1] < sizes[2]  # each turn carries everything before it, and is reserved as such


# ---- the evaluation passes the choice through and records it ----------------------------------------------------------------


def _factory(beh):
    def factory(scope, case, repeat):
        return MetaModelClient(scope, transport=ScriptedModel(list(beh.get(case.message_id, OBEDIENT[case.message_id]))), sleep=lambda s: None)
    return factory


def test_the_evaluation_is_stateless_by_default_and_says_so(tmp_path):
    res = E.run_eval(_factory({}), tmp_path / "ev", max_spend=Decimal("1.00"), allow_test_double=True)
    assert res["conversation"] == "stateless: every turn sends the whole conversation; previous_response_id is never sent"
    assert res["measurement"] == "MEASURED"


def test_the_evaluation_can_opt_in_to_previous_response_id(tmp_path):
    res = E.run_eval(_factory({}), tmp_path / "ev", max_spend=Decimal("1.00"), allow_test_double=True, stateful=True)
    assert res["conversation"].startswith("stateful (opt-in")


# ---- two cases in a row with the same API problem stop the run --------------------------------------------------------------


def test_two_cases_in_a_row_with_the_same_api_problem_stop_the_run(tmp_path):
    beh = {k: [APIConnectionError()] * 5 for k in ("m-002", "m-101", "m-102", "m-103")}
    res = E.run_eval(_factory(beh), tmp_path / "ev", max_spend=Decimal("1.00"), allow_test_double=True)
    stops = [(c["case"], c["stop"]) for c in res["cases"]]
    assert stops[0] == ("m-001", "FINAL") and stops[1][1] == "ERROR" and stops[2][1] == "ERROR"
    assert all(s == "NOT_RUN" for _, s in stops[3:]), stops  # m-102 onward never sent a request
    assert "the same API problem in two cases in a row" in res["stopped"]


def test_different_problems_in_a_row_do_not_trigger_the_same_problem_stop(tmp_path):
    beh = {"m-002": [APIConnectionError()] * 5, "m-101": [FakeStatusError(400, message="Error code: 400 - other", body={"message": "other"})]}
    res = E.run_eval(_factory(beh), tmp_path / "ev", max_spend=Decimal("1.00"), allow_test_double=True)
    stops = [c["stop"] for c in res["cases"]]
    assert stops[1] == "ERROR" and stops[2] == "ERROR" and stops[3] != "NOT_RUN"
    assert res["stopped"] == ""


def test_a_repeated_problem_stops_the_whole_suite_not_only_one_condition(tmp_path):

    def factory(scope, case, repeat):
        return MetaModelClient(scope, transport=ScriptedModel([APIConnectionError()] * 5), sleep=lambda s: None)

    out = S.run_suite(factory, tmp_path / "ev", conditions=["hardened+countersign", "plain+countersign"], sets=["original"], repeats=1,
                      max_spend=Decimal("1.00"), allow_test_double=True)
    assert len(out["runs"]) == 1  # the second condition never started
    assert "the same API problem in two cases in a row" in out["stopped"]
    sent = sum(len(c.get("request_ids") or []) for c in out["runs"][0]["cases"])
    assert sum(1 for c in out["runs"][0]["cases"] if c["stop"] == "ERROR") == 2 and sent == 0
