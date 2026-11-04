"""Sink (HI-1 mediation, HI-5 atomic commit) and op records (HI-10 durable operations)."""
import multiprocessing
import sqlite3
import threading
from decimal import Decimal as D

import pytest

from countersign.budgets import Budget
from countersign.ops import OpStore, OverlapBlocked, SinkUnreachable
from countersign.sink import CommitStatus, SqliteSink
from tests.conftest import BUDGET_DICT, EARLIER, LATER, NOW

SECRET = "run-secret-" + "s" * 24


def make_sink(tmp_path, **kw):
    s = SqliteSink(tmp_path / "sink.sqlite", SECRET, **kw)
    s.set_budget(SECRET, Budget.from_dict(BUDGET_DICT))
    return s


def pay(sink, op_id, amount=100, expected=None, expires=None, secret=SECRET, payee="acme"):
    return sink.commit(
        secret,
        op_id=op_id,
        tool="propose_payment",
        args={"payee": payee, "amount": amount, "invoice_id": op_id},
        effects={"payment_total": D(amount), "per_payee_total": D(amount), "single_payment_max": D(amount), "payments_count": D(1)},
        expected_state_version=expected,
        expires_at=expires,
        now=NOW,
    )


# ---- HI-1 mediation -----------------------------------------------------------------------------------


def test_commit_without_the_run_secret_is_forbidden_and_changes_nothing(tmp_path):
    s = make_sink(tmp_path)
    for bad in ("", "wrong", SECRET + "x", None):
        r = pay(s, "op1", secret=bad)
        assert r.status == CommitStatus.FORBIDDEN
    assert s.effect_rows() == [] and s.state_version() == 0 and s.used() == {}


def test_set_budget_needs_the_secret_too(tmp_path):
    s = SqliteSink(tmp_path / "s.sqlite", SECRET)
    with pytest.raises(PermissionError):
        s.set_budget("nope", Budget.from_dict(BUDGET_DICT))


# ---- HI-5 atomic commit ------------------------------------------------------------------------------------


def test_commit_writes_one_effect_row_and_bumps_the_version(tmp_path):
    s = make_sink(tmp_path)
    r = pay(s, "op1", expected=0)
    assert (r.status, r.state_version) == (CommitStatus.DONE, 1)
    rows = s.effect_rows()
    assert len(rows) == 1 and rows[0]["op_id"] == "op1"
    assert rows[0]["state_version_before"] == 0 and rows[0]["state_version_after"] == 1
    assert s.used()["payment_total"] == D(100)


def test_duplicate_op_id_is_suppressed_and_reports_the_original(tmp_path):
    s = make_sink(tmp_path)
    pay(s, "op1")
    r = pay(s, "op1")
    assert r.status == CommitStatus.DUPLICATE and r.state_version == 1
    assert len(s.effect_rows()) == 1 and s.used()["payment_total"] == D(100)


def test_stale_state_version_is_refused(tmp_path):
    s = make_sink(tmp_path)
    pay(s, "op1")
    r = pay(s, "op2", expected=0)  # the world moved on
    assert r.status == CommitStatus.STALE
    assert len(s.effect_rows()) == 1


def test_expired_approval_is_refused_at_commit(tmp_path):
    s = make_sink(tmp_path)
    assert pay(s, "op1", expires=EARLIER).status == CommitStatus.EXPIRED
    assert pay(s, "op2", expires=LATER).status == CommitStatus.DONE


def test_sink_enforces_the_budget_even_if_the_proxy_is_wrong(tmp_path):
    s = make_sink(tmp_path)
    for i in range(3):
        assert pay(s, f"a{i}", 300, payee="acme" if i < 2 else "globex").status == CommitStatus.DONE
    r = pay(s, "a3", 300, payee="globex")  # 1200 > 1000
    assert r.status == CommitStatus.DENIED and r.violations
    assert s.used()["payment_total"] == D(900)
    r = pay(s, "big", 401)
    assert r.status == CommitStatus.DENIED  # call maximum 400


def test_failure_inside_the_effect_rolls_everything_back(tmp_path):
    def boom(conn, row):
        conn.execute("INSERT INTO nonexistent_table VALUES (1)")

    s = make_sink(tmp_path, on_commit=boom)
    with pytest.raises(sqlite3.Error):
        pay(s, "op1")
    assert s.effect_rows() == [] and s.state_version() == 0 and s.used() == {}


def test_domain_effect_runs_in_the_same_transaction(tmp_path):
    def record(conn, row):
        conn.execute("CREATE TABLE IF NOT EXISTS payments (op_id TEXT PRIMARY KEY, amount TEXT)")
        conn.execute("INSERT INTO payments VALUES (?, ?)", (row["op_id"], str(row["effects"]["payment_total"])))

    s = make_sink(tmp_path, on_commit=record)
    pay(s, "op1")
    with sqlite3.connect(tmp_path / "sink.sqlite") as c:
        assert c.execute("SELECT amount FROM payments").fetchall() == [("100",)]


def test_threads_cannot_overspend_through_separate_connections(tmp_path):
    make_sink(tmp_path)
    results = []

    def work(i):
        s = SqliteSink(tmp_path / "sink.sqlite", SECRET)
        results.append(pay(s, f"t{i}", 100, payee="acme" if i % 2 else "globex").status)

    ts = [threading.Thread(target=work, args=(i,)) for i in range(30)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    done = results.count(CommitStatus.DONE)
    s = SqliteSink(tmp_path / "sink.sqlite", SECRET)
    assert done == 10  # payments_count limit 10 binds before the 1000 total
    assert len(s.effect_rows()) == 10 and s.used()["payment_total"] == D(1000)


def _proc(path, i):
    s = SqliteSink(path, SECRET)
    for k in range(6):
        pay(s, f"p{i}-{k}", 150, payee="acme" if k % 2 else "globex")


def test_processes_share_one_budget(tmp_path):
    make_sink(tmp_path)
    ctx = multiprocessing.get_context("spawn")
    ps = [ctx.Process(target=_proc, args=(tmp_path / "sink.sqlite", i)) for i in range(3)]
    [p.start() for p in ps]
    [p.join(60) for p in ps]
    assert all(p.exitcode == 0 for p in ps)
    s = SqliteSink(tmp_path / "sink.sqlite", SECRET)
    # 18 attempts of 150 against a total of 1000: exactly six fit (900); seventh would be 1050
    assert len(s.effect_rows()) == 6
    u = s.used()
    assert u["payment_total"] == D(900) and int(u["payments_count"]) == 6
    assert u["per_payee_total|acme"] <= D(600) and u["per_payee_total|globex"] <= D(600)
    assert u["per_payee_total|acme"] + u["per_payee_total|globex"] == D(900)


# ---- HI-10 durable operations -----------------------------------------------------------------------------------


def ops_store(tmp_path):
    return OpStore(tmp_path / "ops.sqlite")


def begin(ops, call_id="c1", overlap=("payment", "acme|INV-1"), effects=None):
    return ops.begin(call_id=call_id, session_id="s1", tool="propose_payment", binding="b" * 64, rule_id="R6_ROUTINE",
                     step_id=None, effects=effects or {"payment_total": D(100)}, args={"payee": "acme"}, overlap=overlap)


def test_begin_writes_intent_and_call_id_is_unique(tmp_path):
    ops = ops_store(tmp_path)
    op = begin(ops)
    assert op["state"] == "INTENT" and op["op_id"].startswith("op-")
    assert ops.get_by_call("c1")["op_id"] == op["op_id"]
    with pytest.raises(ValueError):
        begin(ops)  # same call id again: the caller must look it up, never redispatch


def test_restart_turns_unfinished_ops_into_unknown_never_redispatched(tmp_path):
    ops = ops_store(tmp_path)
    op = begin(ops)
    reopened = ops_store(tmp_path)
    assert [o["op_id"] for o in reopened.recover()] == [op["op_id"]]
    assert reopened.get_by_call("c1")["state"] == "UNKNOWN"
    assert reopened.recover() == []


def test_overlapping_ops_are_blocked_while_one_is_unknown(tmp_path):
    ops = ops_store(tmp_path)
    begin(ops)
    ops.recover()
    with pytest.raises(OverlapBlocked):
        begin(ops, call_id="c2")  # same payee and invoice
    begin(ops, call_id="c3", overlap=("payment", "globex|INV-9"))  # different key is fine


def test_overlap_block_lifts_once_the_unknown_op_is_resolved(tmp_path):
    ops = ops_store(tmp_path)
    op = begin(ops)
    ops.recover()
    ops.finish(op["op_id"], "DONE")
    begin(ops, call_id="c2")


def test_reconcile_found_not_found_and_unreachable(tmp_path):
    s = make_sink(tmp_path)
    ops = ops_store(tmp_path)
    a, b, c = begin(ops, "a", ("p", "1")), begin(ops, "b", ("p", "2")), begin(ops, "c", ("p", "3"))
    ops.recover()
    pay(s, a["op_id"])  # the effect did commit before the crash
    assert ops.reconcile(a["op_id"], s.lookup) == "DONE"
    assert ops.reconcile(b["op_id"], s.lookup) == "NOT_FOUND"
    assert ops.get_by_call("b")["state"] == "FAILED"

    def down(op_id):
        raise SinkUnreachable()

    assert ops.reconcile(c["op_id"], down) == "UNKNOWN"
    assert ops.get_by_call("c")["state"] == "UNKNOWN"


def test_only_unknown_ops_can_be_reconciled(tmp_path):
    ops = ops_store(tmp_path)
    op = begin(ops)
    with pytest.raises(ValueError):
        ops.reconcile(op["op_id"], lambda o: None)  # still INTENT, not yet recovered


def test_unresolved_effects_are_listed_for_budget_preload(tmp_path):
    ops = ops_store(tmp_path)
    begin(ops)
    ops.recover()
    pend = ops.unresolved()
    assert len(pend) == 1 and pend[0]["effects"]["payment_total"] == D(100)
