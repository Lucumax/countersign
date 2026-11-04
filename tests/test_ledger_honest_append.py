"""Ledger: an honest append must never erase evidence."""
import json
import threading

import pytest

from countersign.ledger import KEY_MODE, Ledger, LedgerCorrupt, verify
from tests.test_ledger import KEY, fixed_clock, make, paths, read_lines, vfy, write_lines  # noqa: F401


def test_append_after_truncation_is_refused_so_evidence_survives(paths):
    make(paths, 5)
    recs = read_lines(paths[0])
    write_lines(paths[0], recs[:4])
    with pytest.raises(LedgerCorrupt):
        Ledger.open(paths[0], key=KEY, checkpoint_path=paths[1]).append("decision", {"x": 1})
    res = vfy(paths)
    assert not res.ok and res.first_failure.code == "TRUNCATED"


def test_emptied_ledger_does_not_restart_silently(paths):
    make(paths, 3)
    paths[0].write_text("", encoding="utf-8")
    with pytest.raises(LedgerCorrupt):
        Ledger.open(paths[0], key=KEY, checkpoint_path=paths[1])
    with pytest.raises(LedgerCorrupt):
        Ledger(paths[0], KEY.encode(), KEY_MODE, paths[1], fixed_clock(), 5).append("x", {})


def test_missing_checkpoint_blocks_appends_beyond_record_zero(paths):
    make(paths, 3)
    paths[1].unlink()
    with pytest.raises(LedgerCorrupt):
        Ledger.open(paths[0], key=KEY, checkpoint_path=paths[1]).append("x", {})


def test_crash_after_record_zero_before_its_checkpoint_is_recoverable(paths):
    make(paths, 0)
    paths[1].unlink()
    led = Ledger.open(paths[0], key=KEY, checkpoint_path=paths[1])
    led.append("decision", {"x": 1})
    assert vfy(paths).ok


def test_forged_checkpoint_blocks_appends(paths):
    make(paths, 3)
    cp = json.loads(paths[1].read_text())
    cp["seq"] = 1
    paths[1].write_text(json.dumps(cp))
    with pytest.raises(LedgerCorrupt):
        Ledger.open(paths[0], key=KEY, checkpoint_path=paths[1]).append("x", {})


def test_many_threads_sharing_one_ledger_object_keep_one_chain(paths):
    led = make(paths, 0)

    def work():
        for i in range(15):
            led.append("decision", {"i": i})

    ts = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    res = vfy(paths)
    assert res.ok and res.records_checked == 91


def test_verify_during_appends_never_reports_a_false_failure(paths):
    led = make(paths, 1)
    stop = threading.Event()
    bad = []

    def writer():
        i = 0
        while not stop.is_set():
            led.append("decision", {"i": i})
            i += 1

    t = threading.Thread(target=writer)
    t.start()
    try:
        for _ in range(40):
            r = vfy(paths)
            if not r.ok:
                bad.append(str(r))
    finally:
        stop.set()
        t.join()
    assert bad == []
