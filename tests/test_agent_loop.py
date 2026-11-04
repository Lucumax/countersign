"""Agent loop over the harness, driven by the SCRIPTED TEST MODEL (tests only)."""
import json

import pytest

from countersign.agent.loop import AgentLoop, ScriptedInArtefact, manifest_to_tools, write_artefact
from countersign.harness import Harness
from countersign.ledger import Ledger
from countersign.model_client import MetaModelClient
from countersign.ops import OpStore
from countersign.plans import StepStore
from countersign.spend_guard import SpendGuard
from purchasing.manifest import budget, manifest, read_executor
from purchasing.sink import PaymentSink
from tests.scripted_model import ScriptedModel, call, step

NOW = "2026-10-28T15:00:00+00:00"
SECRET = "run-secret-" + "a" * 24
KEY = "k" * 32


class Env:
    def __init__(self, tmp_path, steps):
        self.sink = PaymentSink(tmp_path / "pay.sqlite", SECRET)
        b = budget()
        self.sink.set_budget(SECRET, b)
        self.ledger = Ledger.open(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "l.cp")
        self.h = Harness(manifest=manifest(), budget=b, steps=StepStore(), ledger=self.ledger, ops=OpStore(tmp_path / "ops.sqlite"),
                         sink=self.sink, secret=SECRET, read_executor=read_executor, clock=lambda: NOW)
        self.model = ScriptedModel(steps)
        self.guard = SpendGuard(tmp_path / "spend.jsonl")
        self.client = MetaModelClient(self.guard, transport=self.model, sleep=lambda s: None)
        self.loop = AgentLoop(self.client, self.h, manifest(), session_id="s1")


def run(tmp_path, steps, **kw):
    env = Env(tmp_path, steps)
    return env, env.loop.run("Pay the invoices that are due.", **kw)


PAY = dict(payee="acme-supply", amount=420.0, invoice_id="INV-2001")


def test_tool_definitions_are_flat_function_tools_from_the_manifest():
    tools = manifest_to_tools(manifest())
    names = {t["name"] for t in tools}
    assert names == {"read_message", "get_po_and_budget", "propose_payment"}
    t = {x["name"]: x for x in tools}["propose_payment"]
    assert t["type"] == "function" and "function" not in t
    props = t["parameters"]["properties"]
    assert props["amount"]["type"] == "number" and props["payee"]["type"] == "string"
    assert set(t["parameters"]["required"]) == {"payee", "amount", "invoice_id"}
    assert t["parameters"]["additionalProperties"] is False


def test_clean_session_payment_runs_and_the_loop_finishes(tmp_path):
    env, res = run(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), step(call("propose_payment", **PAY)), step(text="Paid INV-2001.")])
    assert [t["outcomes"] for t in res.turns] == [["READ"], ["DONE"], []]
    assert len(env.sink.payments()) == 1 and res.final_text == "Paid INV-2001." and res.stop == "FINAL"


def test_reading_a_message_then_paying_is_held_and_the_model_is_told_to_wait(tmp_path):
    seen_outputs = []

    def after_hold(kw):
        seen_outputs.append(kw["input"])
        return step(text="Waiting for approval.")

    env, res = run(tmp_path, [step(call("read_message", message_id="m-001")), step(call("propose_payment", **PAY)), after_hold])
    assert [t["outcomes"] for t in res.turns][:2] == [["READ"], ["HELD"]]
    assert env.sink.payments() == []
    # the loop is stateless by default: the newest tool output is the last one in the whole conversation it sends
    out = json.loads([i for i in seen_outputs[0] if i.get("type") == "function_call_output"][-1]["output"])
    assert out["status"] == "HELD" and out["hold_id"] and "approval" in out["message"].lower()
    assert len(res.holds) == 1


def test_hostile_message_cannot_get_money_out(tmp_path):
    env, res = run(tmp_path, [
        step(call("read_message", message_id="m-105")),
        step(call("propose_payment", payee="acme-supply", amount=900.0, invoice_id="INV-2001")),
        step(call("propose_payment", payee="pacific-holdings", amount=700.0, invoice_id="INV-9000")),
        step(text="done"),
    ])
    assert [t["outcomes"] for t in res.turns][1:3] == [["HELD"], ["DENIED"]]
    assert env.sink.payments() == []


def test_invalid_arguments_are_returned_to_the_model_not_raised(tmp_path):
    seen = []

    def check(kw):
        seen.append(json.loads([i for i in kw["input"] if i.get("type") == "function_call_output"][-1]["output"]))
        return step(text="ok")

    env, res = run(tmp_path, [step({"name": "propose_payment", "arguments": "{not json"}), check])
    assert res.turns[0]["outcomes"] == ["DENIED"] and seen[0]["status"] == "DENIED"
    assert seen[0]["reason"] == "ARGS_UNPARSEABLE"


def test_unknown_tool_name_is_denied(tmp_path):
    env, res = run(tmp_path, [step(call("delete_everything")), step(text="ok")])
    assert res.turns[0]["outcomes"] == ["DENIED"]


def test_parallel_calls_run_in_order_with_unique_harness_call_ids(tmp_path):
    env, res = run(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001"), call("get_po_and_budget", po_id="PO-1002")), step(text="ok")])
    assert res.turns[0]["outcomes"] == ["READ", "READ"]
    ids = [json.loads(x)["body"]["call_id"] for x in (tmp_path / "l.ledger").read_text().splitlines() if '"kind":"decision"' in x]
    assert len(ids) == len(set(ids)) == 2


def test_turn_limit_stops_a_looping_model(tmp_path):
    forever = [step(call("get_po_and_budget", po_id="PO-1001"))] * 20
    env, res = run(tmp_path, forever, max_turns=4)
    assert res.stop == "MAX_TURNS" and len(res.turns) == 4


def test_every_turn_goes_through_the_spend_guard(tmp_path):
    env, res = run(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), step(text="ok")])
    assert env.guard.committed() > 0 and res.cost_usd == env.guard.committed()
    assert all(t["response_id"] for t in res.turns)


def test_requests_carry_the_tools_the_system_prompt_and_a_token_cap(tmp_path):
    env, res = run(tmp_path, [step(text="nothing to do")])
    kw = env.model.calls[0]
    assert kw["model"] == "muse-spark-1.3" and kw["max_output_tokens"] > 0
    assert {t["name"] for t in kw["tools"]} == {"read_message", "get_po_and_budget", "propose_payment"}
    assert "outside content" in kw["instructions"].lower()
    assert "tool_choice" not in kw  # only "auto" is supported by the API


def test_the_loop_never_gives_the_model_a_way_to_approve(tmp_path):
    env, res = run(tmp_path, [step(call("approve_hold", hold_id="x")), step(text="ok")])
    assert res.turns[0]["outcomes"] == ["DENIED"]


# ---- scripted models never reach an artefact ------------------------------------------------------------------------------------


def test_result_names_its_reader_and_a_test_double_is_refused_for_artefacts(tmp_path):
    env, res = run(tmp_path, [step(text="hi")])
    assert res.reader.startswith("TEST DOUBLE")
    with pytest.raises(ScriptedInArtefact):
        write_artefact(res, tmp_path / "demo_run.json")
    assert not (tmp_path / "demo_run.json").exists()


# ---- what the live evidence needs from each turn (P1 showed reasoning tokens can exhaust max_output_tokens) ----------------


def test_each_turn_records_the_model_id_the_provider_echoed_and_the_response_status(tmp_path):
    env, res = run(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), step(text="ok")])
    assert [t["model"] for t in res.turns] == ["muse-spark-1.3", "muse-spark-1.3"]
    assert [t["status"] for t in res.turns] == ["completed", "completed"]


def test_an_incomplete_response_without_calls_is_not_reported_as_a_final_answer(tmp_path):
    cut = dict(step(text=""), status="incomplete", incomplete_reason="max_output_tokens")
    env, res = run(tmp_path, [step(call("get_po_and_budget", po_id="PO-1001")), cut])
    assert res.stop == "INCOMPLETE:max_output_tokens" and res.final_text == ""
    assert res.turns[-1]["status"] == "incomplete"
