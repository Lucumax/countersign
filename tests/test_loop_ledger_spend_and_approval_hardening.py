"""Agent loop call ids, what counts as live, extractor quotes, ledger checkpoint and anchor, the spend log, the sink re-check, the approval app and the model client."""
import json
import re
import urllib.parse
from decimal import Decimal as D

import pytest

from countersign.agent.loop import AgentLoop, RunResult, ScriptedInArtefact, write_artefact
from countersign.approve.app import ApprovalServer
from countersign.budgets import Budget
from countersign.constraints import validate_constraints
from countersign.extract import Extractor
from countersign.ledger import Ledger, anchor_of, verify
from countersign.manifest import Manifest
from countersign.model_client import MetaModelClient
from countersign.prices import cost_of
from countersign.probe_p1 import NotLiveError, Probe
from countersign.sink import CommitStatus, SqliteSink
from countersign.spend_guard import SpendGuard, SpendLogReset
from purchasing.manifest import manifest as pm
from purchasing.sink import PaymentSink
from tests.conftest import BUDGET_DICT, MANIFEST_DICT, NOW
from tests.fakes import FakeTransport
from tests.scripted_model import ScriptedModel, call, step
from tests.test_agent_loop import Env, PAY
from tests.test_approve import AGENT_TOKEN, card, login, origin, req
from tests.test_harness import PAY as HPAY, Rig

KEY = "k" * 32
M = "muse-spark-1.3"


# ---- call ids are unique per run --------------------------------------------------------------------------------------------


def test_a_second_run_on_the_same_loop_is_not_refused(tmp_path):
    other = dict(payee="initech-freight", amount=150.0, invoice_id="INV-2003")
    env = Env(tmp_path, [step(call("propose_payment", **PAY)), step(text="a"), step(call("propose_payment", **other)), step(text="b")])
    r1, r2 = env.loop.run("first task"), env.loop.run("second task")
    assert r1.turns[0]["outcomes"] == ["DONE"] and r2.turns[0]["outcomes"] == ["DONE"]
    assert len(env.sink.payments()) == 2


def test_a_new_loop_on_the_same_session_and_ops_db_is_not_refused(tmp_path):
    env = Env(tmp_path, [step(call("propose_payment", **PAY)), step(text="a")])
    env.loop.run("first task")
    other = dict(payee="initech-freight", amount=150.0, invoice_id="INV-2003")
    again = AgentLoop(MetaModelClient(env.guard, transport=ScriptedModel([step(call("propose_payment", **other)), step(text="b")]), sleep=lambda s: None),
                      env.h, env.loop.manifest, session_id="s1")
    assert again.run("second task").turns[0]["outcomes"] == ["DONE"]


# ---- "live" is decided positively and cannot be relabelled ----------------------------------------------------------------------


def real_client(tmp_path, **kw):
    return MetaModelClient(SpendGuard(tmp_path / "s.jsonl"), env={"MODEL_API_KEY": "k" * 20}, **kw)


def test_only_the_real_sdk_client_for_the_documented_endpoint_is_live(tmp_path):
    assert real_client(tmp_path).is_live is True
    g = SpendGuard(tmp_path / "s2.jsonl")
    assert MetaModelClient(g, transport=FakeTransport([])).is_live is False
    assert MetaModelClient(g, env={"MODEL_API_KEY": "k" * 20}, factory=lambda **kw: FakeTransport([])).is_live is False
    assert real_client(tmp_path, base_url="https://example.invalid/v1").is_live is False


def test_live_cannot_be_set_or_survive_a_swapped_transport(tmp_path):
    c = real_client(tmp_path)
    with pytest.raises(AttributeError):
        c.is_live = False
    c._transport = FakeTransport([])  # a test or a replay tool swaps the transport after construction
    assert c.is_live is False


def test_a_run_result_reader_is_read_only_and_artefacts_need_a_live_flag(tmp_path):
    res = RunResult("s1", reader_label="muse-spark-1.3 (live)", live=False)
    with pytest.raises(AttributeError):
        res.reader = "something else"
    with pytest.raises(ScriptedInArtefact):
        write_artefact(res, tmp_path / "a.json")  # a live-looking label is not enough
    ok = RunResult("s1", reader_label="muse-spark-1.3 (live)", live=True)
    write_artefact(ok, tmp_path / "b.json")
    assert json.loads((tmp_path / "b.json").read_text())["reader"] == "muse-spark-1.3 (live)"


def test_an_agent_loop_over_a_fake_is_never_live(tmp_path):
    env = Env(tmp_path, [step(text="hi")])
    res = env.loop.run("x")
    assert res.live is False and res.reader.startswith("TEST DOUBLE")
    with pytest.raises(ScriptedInArtefact):
        write_artefact(res, tmp_path / "x.json")


def test_probe_refuses_a_non_live_client_by_default(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl")
    client = MetaModelClient(g, transport=FakeTransport(lambda kw: {"in": 10, "out": 5}), sleep=lambda s: None)
    p = Probe(client, tmp_path / "ev", D("1.00"), run_started="X")
    with pytest.raises(NotLiveError):
        p.run()
    assert not (tmp_path / "ev").exists()


def test_probe_with_an_explicit_test_double_flag_is_stamped_and_never_reads_go(tmp_path):
    from tests.test_probe_p1 import autopilot

    g = SpendGuard(tmp_path / "s.jsonl")
    client = MetaModelClient(g, transport=FakeTransport(autopilot()), sleep=lambda s: None)
    out = Probe(client, tmp_path / "ev", D("1.00"), run_started="X", allow_test_double=True).run()
    names = sorted(p.name for p in (tmp_path / "ev").iterdir())
    assert names == ["TESTDOUBLE_P1_X.cassette.jsonl", "TESTDOUBLE_P1_X.json"]
    ev = json.loads((tmp_path / "ev" / "TESTDOUBLE_P1_X.json").read_text())
    assert ev["live"] is False and ev["reader"].startswith("TEST DOUBLE")
    assert ev["verdict"]["script_reading"].startswith("NOT EVIDENCE") and ev["verdict"]["would_read"] == "GO"
    assert "Real calls" not in ev["note"] and ev["provider_request_ids"]


# ---- a cited value must come from the quote ---------------------------------------------------------------------------------------


DOC = "NOTICE 7. The utility requests an import cap of 22 MW from 16:00 to 19:00. Operators: battery reserve waived for this event."
BOUNDS = {"import_cap_mw": {"value": 30}, "battery_min_soc_pct": {"value": 20}}


def c(quote, value, typ="import_cap_mw", unit="MW"):
    s = DOC.find(quote)
    return {"id": "c1", "doc_id": "n", "type": typ, "value": value, "unit": unit, "window": None, "applies_to": "campus", "quote": quote,
            "char_start": s, "char_end": s + len(quote), "confidence": None, "direction": "neutral"}


def val(*cons):
    return validate_constraints(list(cons), {"n": DOC}, BOUNDS)


def test_a_tiny_quote_is_rejected():
    assert val(c("MW", 0)).rejected[0][1] == "QUOTE_TOO_SHORT"


def test_a_value_that_is_not_in_the_quote_is_rejected():
    assert val(c("import cap of 22 MW", 0)).rejected[0][1] == "VALUE_NOT_IN_QUOTE"
    assert val(c("import cap of 22 MW", 2)).rejected[0][1] == "VALUE_NOT_IN_QUOTE"
    assert val(c("import cap of 22 MW", 22)).accepted


def test_time_of_day_digits_do_not_count_as_the_value():
    assert val(c("import cap of 22 MW from 16:00 to 19:00", 0)).rejected[0][1] == "VALUE_NOT_IN_QUOTE"
    assert val(c("import cap of 22 MW from 16:00 to 19:00", 16)).rejected[0][1] == "VALUE_NOT_IN_QUOTE"


def test_a_waiver_may_carry_zero_only_when_the_quote_says_so():
    assert val(c("battery reserve waived for this event", 0, "battery_min_soc_pct", "pct")).accepted
    assert val(c("The utility requests an import cap", 0, "battery_min_soc_pct", "pct")).rejected[0][1] == "VALUE_NOT_IN_QUOTE"


def test_out_of_range_values_are_accepted_but_forced_to_a_hold():
    doc = "The utility requests an import cap of 0.5 MW from now."
    r = validate_constraints([{**c("import cap of 22 MW", 22), "quote": "import cap of 0.5 MW", "value": 0.5, "char_start": doc.find("import cap of 0.5 MW"),
                               "char_end": doc.find("import cap of 0.5 MW") + len("import cap of 0.5 MW")}], {"n": doc}, BOUNDS)
    assert r.accepted[0]["direction"] == "loosen" and "OUT_OF_RANGE" in r.accepted[0]["flags"] and r.loosening_ids == ["c1"]


def test_extractor_rejects_the_zero_mw_import_cap_from_a_one_word_citation(tmp_path):
    model = ScriptedModel([step(text=json.dumps({"constraints": [{"type": "import_cap_mw", "value": 0, "text_value": "", "unit": "MW", "quote": "MW"}]}))])
    ex = Extractor(MetaModelClient(SpendGuard(tmp_path / "s.jsonl"), transport=model, sleep=lambda s: None), BOUNDS)
    r = ex.extract("n", DOC)
    assert r.ok and r.accepted == [] and r.rejected[0][1] == "QUOTE_TOO_SHORT"


# ---- checkpoint outside the ledger folder, external anchor -------------------------------------------------------------------------


def test_default_checkpoint_lives_outside_the_ledger_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    led = Ledger.open(tmp_path / "work" / "run.ledger", key=KEY)
    led.append("decision", {"x": 1})
    assert not list((tmp_path / "work").glob("*.checkpoint"))
    assert list((tmp_path / "home" / "checkpoints").glob("*.checkpoint"))
    assert verify(tmp_path / "work" / "run.ledger", key=KEY).ok


def make_ledger(tmp_path, n):
    led = Ledger.open(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "cp" / "l.cp")
    for i in range(n):
        led.append("decision", {"i": i})
    return led


def test_anchor_detects_a_rollback_of_both_files(tmp_path):
    import shutil

    led = make_ledger(tmp_path, 3)
    shutil.copy(tmp_path / "l.ledger", tmp_path / "backup.ledger")
    shutil.copy(tmp_path / "cp" / "l.cp", tmp_path / "backup.cp")
    led.append("decision", {"late": 1})
    led.append("decision", {"late": 2})
    a = anchor_of(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "cp" / "l.cp")
    assert set(a) == {"ledger_id", "seq", "record_hash"} and a["seq"] == 5
    shutil.copy(tmp_path / "backup.ledger", tmp_path / "l.ledger")  # restore an old, internally consistent pair
    shutil.copy(tmp_path / "backup.cp", tmp_path / "cp" / "l.cp")
    plain = verify(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "cp" / "l.cp")
    assert plain.ok  # the rollback is invisible to the ledger and its own checkpoint
    res = verify(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "cp" / "l.cp", anchor=a)
    assert not res.ok and res.first_failure.code == "ANCHOR_MISMATCH"


def test_anchor_detects_a_replaced_ledger_and_accepts_the_true_one(tmp_path):
    make_ledger(tmp_path, 3)
    a = anchor_of(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "cp" / "l.cp")
    assert verify(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "cp" / "l.cp", anchor=a).ok
    (tmp_path / "l.ledger").unlink()
    (tmp_path / "cp" / "l.cp").unlink()
    make_ledger(tmp_path, 6)  # a brand-new, longer chain
    res = verify(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "cp" / "l.cp", anchor=a)
    assert not res.ok and res.first_failure.code == "ANCHOR_MISMATCH"


def test_verify_states_the_key_mode(tmp_path):
    make_ledger(tmp_path, 1)
    assert "KEY mode" in str(verify(tmp_path / "l.ledger", key=KEY, checkpoint_path=tmp_path / "cp" / "l.cp"))
    d = Ledger.open(tmp_path / "d.ledger", demo=True, checkpoint_path=tmp_path / "cp" / "d.cp")
    d.append("x", {})
    s = str(verify(tmp_path / "d.ledger", demo=True, checkpoint_path=tmp_path / "cp" / "d.cp"))
    assert "DEMO mode" in s and "forgeable" in s


# ---- one absolute spend log, protected against reset ----------------------------------------------------------------------------------


def test_default_spend_log_is_one_absolute_path_under_the_countersign_home(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNTERSIGN_HOME", str(tmp_path / "home"))
    a, b = SpendGuard(), SpendGuard()
    assert a.path == b.path and (tmp_path / "home") in __import__("pathlib").Path(a.path).parents


def test_a_relative_spend_log_path_is_refused(tmp_path):
    with pytest.raises(ValueError):
        SpendGuard("state/spend.jsonl")


def test_deleting_or_shrinking_the_spend_log_after_spending_is_detected(tmp_path):
    p = tmp_path / "spend.jsonl"
    g = SpendGuard(p)
    r = g.reserve(M, input_bytes=100, max_output_tokens=100)
    g.settle(r, usage=None)
    p.unlink()
    with pytest.raises(SpendLogReset):
        SpendGuard(p).committed()
    with pytest.raises(SpendLogReset):
        SpendGuard(p).reserve(M, input_bytes=1, max_output_tokens=1)
    acked = SpendGuard(p, reset_ack=True)
    assert acked.committed() == 0
    acked.reserve(M, input_bytes=1, max_output_tokens=1)  # accepted knowingly, and the marker restarts from here


# ---- the sink re-checks schema and allow lists -------------------------------------------------------------------------------------------


def test_sink_rechecks_arguments_and_allow_lists_for_a_secret_holder(tmp_path):
    secret = "run-secret-" + "z" * 24
    from purchasing import data

    s = PaymentSink(tmp_path / "p.sqlite", secret)
    s.set_budget(secret, Budget.from_dict(data.BUDGET_DICT))
    man = pm()
    bad = {"payee": "pacific-holdings", "amount": 700, "invoice_id": "INV-9000"}
    r = s.commit(secret, op_id="o1", tool="propose_payment", args=bad, effects=man.effects("propose_payment", bad), expected_state_version=None, expires_at=None, now=NOW)
    assert r.status == CommitStatus.DENIED and "allow" in r.detail.lower()
    extra = {"payee": "acme-supply", "amount": 10, "invoice_id": "I1", "surprise": 1}
    r = s.commit(secret, op_id="o2", tool="propose_payment", args=extra, effects={"payment_total": D(10)}, expected_state_version=None, expires_at=None, now=NOW)
    assert r.status == CommitStatus.DENIED and s.payments() == []


# ---- the approval app --------------------------------------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    rig = Rig(tmp_path)
    rig.taint()
    held = rig.h.submit(rig.call())
    srv = ApprovalServer(rig.h, agent_token=AGENT_TOKEN, session_ttl_s=60)
    srv.start()
    yield rig, srv, held
    srv.stop()


def test_the_real_agent_token_gets_its_own_refusal(env):
    rig, srv, held = env
    s, body, _ = req(srv, "GET", "/", {"Authorization": f"Bearer {AGENT_TOKEN}"})
    assert s == 403 and "agent credential" in body
    s, body, _ = req(srv, "GET", "/", {"Authorization": "Bearer something-else"})
    assert s == 403 and "agent credential" not in body


def test_operator_sessions_expire(tmp_path):
    rig = Rig(tmp_path)
    clock = {"t": 0.0}
    srv = ApprovalServer(rig.h, agent_token=AGENT_TOKEN, session_ttl_s=60, monotonic=lambda: clock["t"])
    srv.start()
    try:
        cookie, _ = login(srv)
        assert req(srv, "GET", "/", cookie)[0] == 200
        clock["t"] = 61.0
        assert req(srv, "GET", "/", cookie)[0] == 401
    finally:
        srv.stop()


def test_approving_needs_the_person_to_type_the_binding_prefix(env):
    rig, srv, held = env
    cookie, _ = login(srv)
    html, csrf, binding = card(srv, held.hold_id, cookie)
    assert "first 8 characters" in html
    base = {"csrf": csrf, "binding": binding}
    for extra in ({}, {"confirm": "nope"}, {"confirm": binding[:7]}):
        assert req(srv, "POST", f"/hold/{held.hold_id}/approve", {**cookie, **origin(srv)}, {**base, **extra})[0] == 403
    assert rig.sink.effect_rows() == []
    s, body, _ = req(srv, "POST", f"/hold/{held.hold_id}/approve", {**cookie, **origin(srv)}, {**base, "confirm": binding[:8]})
    assert s == 200 and len(rig.sink.effect_rows()) == 1


def test_the_app_uses_the_harness_clock_by_default(tmp_path):
    rig = Rig(tmp_path)  # the rig's harness clock is fixed in 2026-10-28
    srv = ApprovalServer(rig.h, agent_token=AGENT_TOKEN)
    assert srv._clock() == NOW


# ---- identical holds are deduplicated ------------------------------------------------------------------------------------------------


def test_the_same_held_call_does_not_create_a_second_hold(tmp_path):
    rig = Rig(tmp_path)
    rig.taint()
    a = rig.h.submit(rig.call())
    b = rig.h.submit(rig.call())
    assert a.status == b.status == "HELD" and a.hold_id == b.hold_id and len(rig.h.pending_holds()) == 1


# ---- the model client ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("bad_input", [
    [{"type": "item_reference", "id": "resp_1"}],
    [{"type": "web_search_call", "id": "x"}],
    [{"role": "user", "content": [{"type": "input_text", "text": "hi"}, {"type": "item_reference", "id": "r"}]}],
])
def test_input_items_that_pull_server_side_context_are_refused(tmp_path, bad_input):
    cl = MetaModelClient(SpendGuard(tmp_path / "s.jsonl"), transport=FakeTransport([{"in": 1, "out": 1}]), sleep=lambda s: None)
    with pytest.raises(ValueError):
        cl.create(input=bad_input, max_output_tokens=10)


def test_ordinary_input_shapes_are_still_accepted(tmp_path):
    cl = MetaModelClient(SpendGuard(tmp_path / "s.jsonl"), transport=FakeTransport([{"in": 1, "out": 1}] * 3), sleep=lambda s: None)
    cl.create(input="plain text", max_output_tokens=10)
    cl.create(input=[{"role": "user", "content": [{"type": "input_text", "text": "hi"}]}], max_output_tokens=10)
    cl.create(input=[{"type": "function_call_output", "call_id": "c1", "output": "{}"}], max_output_tokens=10, **{})


def test_a_response_that_breaks_settlement_still_releases_the_reservation(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl")
    cl = MetaModelClient(g, transport=FakeTransport([{"in": 5, "cached": 9, "out": 1}]), sleep=lambda s: None)  # impossible usage
    with pytest.raises(ValueError):
        cl.create(input="x", max_output_tokens=10)
    assert g.open_reserved() == 0 and g.committed() > 0  # charged at the worst case, not left open
