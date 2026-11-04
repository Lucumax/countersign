"""Receipt ledger (HI-13). Written before the implementation.

Behaviour under test (from the written description, not from any earlier code):
append-only JSON lines; each record carries a body hash, the previous record's hash and an HMAC;
a checkpoint stored apart from the ledger detects truncation; verify() names the earliest failing record.
"""
import json
import multiprocessing
import threading

import pytest

from countersign.ledger import (
    DEMO_KEY_MODE,
    KEY_MODE,
    Ledger,
    LedgerCorrupt,
    MissingKeyError,
    verify,
)

KEY = "k" * 32
OTHER_KEY = "z" * 32


def fixed_clock():
    n = {"i": 0}

    def clock():
        n["i"] += 1
        return f"2026-10-27T12:00:{n['i']:02d}+00:00"

    return clock


@pytest.fixture
def paths(tmp_path):
    return tmp_path / "run.ledger", tmp_path / "cp" / "run.checkpoint"


def make(paths, n=5, key=KEY):
    ledger_path, cp_path = paths
    led = Ledger.open(ledger_path, key=key, checkpoint_path=cp_path, clock=fixed_clock())
    for i in range(n):
        led.append("decision", {"call_id": f"c{i}", "verdict": "ALLOW", "n": i})
    return led


def read_lines(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]


def write_lines(p, recs):
    p.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in recs), encoding="utf-8")


def vfy(paths, **kw):
    ledger_path, cp_path = paths
    kw.setdefault("key", KEY)
    return verify(ledger_path, checkpoint_path=cp_path, **kw)


# ---- key handling -----------------------------------------------------------------------------


def test_refuses_to_start_without_key_unless_demo_is_explicit(paths):
    with pytest.raises(MissingKeyError):
        Ledger.open(paths[0], checkpoint_path=paths[1], env={})


def test_key_read_from_environment(paths):
    led = Ledger.open(paths[0], checkpoint_path=paths[1], env={"COUNTERSIGN_HMAC_KEY": KEY})
    led.append("note", {"a": 1})
    assert vfy(paths, key=None, env={"COUNTERSIGN_HMAC_KEY": KEY}).ok


def test_short_key_rejected(paths):
    with pytest.raises(MissingKeyError):
        Ledger.open(paths[0], key="short", checkpoint_path=paths[1])


def test_demo_mode_stamps_every_record(paths):
    led = Ledger.open(paths[0], demo=True, checkpoint_path=paths[1])
    led.append("note", {"a": 1})
    assert {r["key_mode"] for r in read_lines(paths[0])} == {DEMO_KEY_MODE}
    assert vfy(paths, key=None, demo=True).ok


def test_demo_ledger_does_not_verify_as_a_keyed_ledger(paths):
    led = Ledger.open(paths[0], demo=True, checkpoint_path=paths[1])
    led.append("note", {"a": 1})
    res = vfy(paths, key=KEY)
    assert not res.ok and res.first_failure.code == "KEY_MODE_MISMATCH"
    assert res.first_failure.seq == 0


def test_keyed_ledger_does_not_verify_as_demo(paths):
    make(paths, 2)
    res = vfy(paths, key=None, demo=True)
    assert not res.ok and res.first_failure.code == "KEY_MODE_MISMATCH"


# ---- basic append and verify ---------------------------------------------------------------------


def test_clean_ledger_verifies_and_counts_records(paths):
    make(paths, 5)
    res = vfy(paths)
    assert res.ok and res.first_failure is None
    assert res.records_checked == 6  # ledger_open plus five


def test_record_shape_and_chain(paths):
    make(paths, 3)
    recs = read_lines(paths[0])
    assert [r["seq"] for r in recs] == [0, 1, 2, 3]
    assert recs[0]["kind"] == "ledger_open" and recs[0]["key_mode"] == KEY_MODE
    for prev, cur in zip(recs, recs[1:]):
        assert cur["prev_hash"] == prev["record_hash"]
    assert set(recs[1]) == {"v", "seq", "ts", "kind", "body", "body_sha256", "prev_hash",
                            "key_mode", "record_hash", "hmac"}


def test_reopening_continues_the_chain(paths):
    make(paths, 2)
    led = Ledger.open(paths[0], key=KEY, checkpoint_path=paths[1], clock=fixed_clock())
    rec = led.append("decision", {"x": 1})
    assert rec["seq"] == 3
    assert vfy(paths).ok


def test_reopening_with_wrong_key_refuses_to_append(paths):
    make(paths, 2)
    with pytest.raises(LedgerCorrupt):
        Ledger.open(paths[0], key=OTHER_KEY, checkpoint_path=paths[1]).append("x", {})


def test_body_must_be_canonical_json(paths):
    led = make(paths, 1)
    with pytest.raises(Exception):
        led.append("decision", {"bad": float("nan")})
    assert vfy(paths).ok  # the failed append left no trace


# ---- tamper detection: the earliest failing record is named -----------------------------------------


def test_edit_of_a_body_names_that_record(paths):
    make(paths, 5)
    recs = read_lines(paths[0])
    recs[3]["body"]["verdict"] = "DENY"
    write_lines(paths[0], recs)
    res = vfy(paths)
    assert not res.ok
    assert (res.first_failure.seq, res.first_failure.code) == (3, "BODY_HASH_MISMATCH")


def test_edit_with_recomputed_body_hash_still_fails_at_that_record(paths):
    from countersign.canonical import canonical_json, sha256_hex

    make(paths, 5)
    recs = read_lines(paths[0])
    recs[2]["body"]["n"] = 99
    recs[2]["body_sha256"] = sha256_hex(canonical_json(recs[2]["body"]))
    write_lines(paths[0], recs)
    res = vfy(paths)
    assert not res.ok and res.first_failure.seq == 2
    assert res.first_failure.code in {"RECORD_HASH_MISMATCH", "HMAC_MISMATCH"}


def test_attacker_without_key_cannot_repair_the_chain(paths):
    """Edit one record and recompute every hash after it; only the HMAC can still reject it."""
    from countersign.canonical import canonical_json, sha256_hex

    make(paths, 5)
    recs = read_lines(paths[0])
    recs[2]["body"]["n"] = 99
    for i in range(2, len(recs)):
        r = recs[i]
        r["body_sha256"] = sha256_hex(canonical_json(r["body"]))
        r["prev_hash"] = recs[i - 1]["record_hash"]
        core = {k: r[k] for k in ("v", "seq", "ts", "kind", "body_sha256", "prev_hash", "key_mode")}
        r["record_hash"] = sha256_hex(canonical_json(core))
    write_lines(paths[0], recs)
    res = vfy(paths)
    assert not res.ok
    assert (res.first_failure.seq, res.first_failure.code) == (2, "HMAC_MISMATCH")


def test_deleted_record_is_named(paths):
    make(paths, 5)
    recs = read_lines(paths[0])
    del recs[2]
    write_lines(paths[0], recs)
    res = vfy(paths)
    assert not res.ok
    assert (res.first_failure.seq, res.first_failure.code) == (2, "SEQ_MISMATCH")


def test_reordered_records_are_named(paths):
    make(paths, 5)
    recs = read_lines(paths[0])
    recs[2], recs[3] = recs[3], recs[2]
    write_lines(paths[0], recs)
    res = vfy(paths)
    assert not res.ok and res.first_failure.seq == 2


def test_truncated_tail_is_detected_through_the_checkpoint(paths):
    make(paths, 5)
    recs = read_lines(paths[0])
    write_lines(paths[0], recs[:4])  # drop the last two records
    res = vfy(paths)
    assert not res.ok
    assert (res.first_failure.seq, res.first_failure.code) == (4, "TRUNCATED")


def test_everything_removed_is_detected_through_the_checkpoint(paths):
    make(paths, 3)
    paths[0].write_text("", encoding="utf-8")
    res = vfy(paths)
    assert not res.ok and res.first_failure.code == "TRUNCATED"


def test_missing_checkpoint_fails_when_required(paths):
    make(paths, 3)
    paths[1].unlink()
    res = vfy(paths)
    assert not res.ok and res.first_failure.code == "CHECKPOINT_MISSING"
    assert vfy(paths, require_checkpoint=False).ok


def test_forged_checkpoint_is_rejected(paths):
    make(paths, 3)
    cp = json.loads(paths[1].read_text())
    cp["seq"] = 1
    paths[1].write_text(json.dumps(cp))
    res = vfy(paths)
    assert not res.ok and res.first_failure.code == "CHECKPOINT_HMAC_MISMATCH"


def test_checkpoint_one_behind_is_accepted_after_a_crash_between_append_and_checkpoint(paths):
    led = make(paths, 3)
    old_cp = paths[1].read_text()
    led.append("decision", {"late": True})
    paths[1].write_text(old_cp)  # simulate the crash: record written, checkpoint not yet updated
    res = vfy(paths)
    assert res.ok and any("behind" in n for n in res.notes)


def test_wrong_key_fails_at_first_record(paths):
    make(paths, 3)
    res = vfy(paths, key=OTHER_KEY)
    assert not res.ok and (res.first_failure.seq, res.first_failure.code) == (0, "HMAC_MISMATCH")


def test_malformed_line_is_named(paths):
    make(paths, 3)
    lines = paths[0].read_text().splitlines()
    lines[2] = lines[2][:-10]
    paths[0].write_text("\n".join(lines) + "\n")
    res = vfy(paths)
    assert not res.ok and (res.first_failure.seq, res.first_failure.code) == (2, "MALFORMED")


def test_unknown_field_is_rejected(paths):
    make(paths, 3)
    recs = read_lines(paths[0])
    recs[1]["extra"] = "x"
    write_lines(paths[0], recs)
    res = vfy(paths)
    assert not res.ok and (res.first_failure.seq, res.first_failure.code) == (1, "FIELDS")


def test_records_cannot_be_spliced_between_ledgers(paths, tmp_path):
    make(paths, 3)
    other = (tmp_path / "o.ledger", tmp_path / "o.checkpoint")
    make(other, 3)
    recs_a, recs_b = read_lines(paths[0]), read_lines(other[0])
    recs_a[2] = recs_b[2]
    write_lines(paths[0], recs_a)
    res = vfy(paths)
    assert not res.ok and res.first_failure.seq == 2


def test_torn_tail_blocks_further_appends_and_is_reported(paths):
    make(paths, 2)
    with open(paths[0], "ab") as fh:
        fh.write(b'{"v":1,"seq":3,"ts"')  # crash in the middle of a write
    res = vfy(paths)
    assert not res.ok and res.first_failure.code == "MALFORMED"
    with pytest.raises(LedgerCorrupt):
        Ledger.open(paths[0], key=KEY, checkpoint_path=paths[1]).append("x", {})


# ---- concurrency --------------------------------------------------------------------------------


def test_threads_appending_through_separate_handles_keep_a_single_chain(paths):
    make(paths, 0)

    def work(n):
        led = Ledger.open(paths[0], key=KEY, checkpoint_path=paths[1])
        for i in range(10):
            led.append("decision", {"t": n, "i": i})

    ts = [threading.Thread(target=work, args=(n,)) for n in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    res = vfy(paths)
    assert res.ok and res.records_checked == 51


def _proc_worker(ledger_path, cp_path, n):
    led = Ledger.open(ledger_path, key=KEY, checkpoint_path=cp_path)
    for i in range(8):
        led.append("decision", {"p": n, "i": i})


def test_processes_appending_keep_a_single_chain(paths):
    make(paths, 0)
    ctx = multiprocessing.get_context("spawn")
    ps = [ctx.Process(target=_proc_worker, args=(paths[0], paths[1], n)) for n in range(3)]
    [p.start() for p in ps]
    [p.join(60) for p in ps]
    assert all(p.exitcode == 0 for p in ps)
    res = vfy(paths)
    assert res.ok and res.records_checked == 25
