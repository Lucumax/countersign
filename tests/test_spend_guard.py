"""Spend guard (HI-18): reserve worst-case cost before every billable request, retries included."""
import json
import multiprocessing
import threading
from decimal import Decimal as D

import pytest

from countersign.prices import PRICES, cost_of
from countersign.spend_guard import SpendGuard, SpendStop

M = "muse-spark-1.3"


@pytest.fixture
def guard(tmp_path):
    return SpendGuard(tmp_path / "spend.jsonl")


def test_published_prices_for_the_spark_standard_model():
    p = PRICES[M]
    assert (p.input, p.cached_input, p.output) == (D("1.25"), D("0.15"), D("4.25"))
    assert PRICES["muse-spark-1.3-contributor"].output == D("0.20")
    assert PRICES["muse-wonder-1.0"].output == D("20.00")


def test_cost_of_splits_cached_and_uncached_input():
    # 1,000,000 input of which 400,000 cached, 100,000 output
    c = cost_of(M, input_tokens=1_000_000, cached_tokens=400_000, output_tokens=100_000)
    assert c == D("0.60") * D("1.25") + D("0.40") * D("0.15") + D("0.1") * D("4.25")


def test_cost_of_rejects_impossible_usage():
    with pytest.raises(ValueError):
        cost_of(M, input_tokens=10, cached_tokens=11, output_tokens=1)
    with pytest.raises(ValueError):
        cost_of(M, input_tokens=-1, cached_tokens=0, output_tokens=1)


def test_unknown_model_is_refused(guard):
    with pytest.raises(SpendStop) as e:
        guard.reserve("some-other-model", input_bytes=100, max_output_tokens=100)
    assert e.value.reason == "UNKNOWN_MODEL"


def test_contributor_mode_refused_unless_explicitly_allowed(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl")
    with pytest.raises(SpendStop) as e:
        g.reserve("muse-spark-1.3-contributor", input_bytes=100, max_output_tokens=100)
    assert e.value.reason == "CONTRIBUTOR_NOT_ALLOWED"
    g2 = SpendGuard(tmp_path / "s2.jsonl", allow_contributor=True)
    g2.reserve("muse-spark-1.3-contributor", input_bytes=100, max_output_tokens=100)


def test_constructor_limits(tmp_path):
    p = tmp_path / "s.jsonl"
    SpendGuard(p, launch_stop=90, internal_cap=100)
    for kw in ({"launch_stop": 0}, {"launch_stop": 101}, {"internal_cap": 101}, {"launch_stop": 95, "internal_cap": 90}):
        with pytest.raises(ValueError):
            SpendGuard(p, **kw)


def test_reservation_uses_worst_case_and_blocks_the_launch_stop(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl", launch_stop=1, internal_cap=2)
    # worst case: 100,000 bytes counted as input tokens plus 100,000 output tokens
    w = cost_of(M, input_tokens=100_000, cached_tokens=0, output_tokens=100_000)
    assert w == D("0.55")
    r1 = g.reserve(M, input_bytes=100_000, max_output_tokens=100_000)
    assert g.open_reserved() == w
    with pytest.raises(SpendStop) as e:
        g.reserve(M, input_bytes=100_000, max_output_tokens=100_000)  # 0.55 + 0.55 > 1.00
    assert e.value.reason == "LAUNCH_STOP"
    g.settle(r1, usage={"input_tokens": 1000, "cached_tokens": 0, "output_tokens": 100})
    assert g.open_reserved() == 0
    g.reserve(M, input_bytes=100_000, max_output_tokens=100_000)  # headroom is back


def test_exactly_at_the_stop_is_allowed(tmp_path):
    w = cost_of(M, input_tokens=1000, cached_tokens=0, output_tokens=1000)
    g = SpendGuard(tmp_path / "s.jsonl", launch_stop=w * 2, internal_cap=w * 2)
    g.reserve(M, input_bytes=1000, max_output_tokens=1000)
    g.reserve(M, input_bytes=1000, max_output_tokens=1000)
    with pytest.raises(SpendStop):
        g.reserve(M, input_bytes=1, max_output_tokens=1)


def test_settle_charges_actual_usage(guard):
    r = guard.reserve(M, input_bytes=5000, max_output_tokens=2000)
    cost = guard.settle(r, usage={"input_tokens": 4000, "cached_tokens": 1000, "output_tokens": 500})
    assert cost == cost_of(M, input_tokens=4000, cached_tokens=1000, output_tokens=500)
    assert guard.committed() == cost


def test_unknown_usage_is_charged_at_worst_case(guard):
    r = guard.reserve(M, input_bytes=5000, max_output_tokens=2000)
    worst = cost_of(M, input_tokens=5000, cached_tokens=0, output_tokens=2000)
    assert guard.settle(r, usage=None) == worst
    assert guard.committed() == worst


def test_not_billed_releases_the_reservation_for_free(guard):
    r = guard.reserve(M, input_bytes=5000, max_output_tokens=2000)
    guard.settle(r, billed=False)
    assert guard.committed() == 0 and guard.open_reserved() == 0


def test_double_settle_is_refused(guard):
    r = guard.reserve(M, input_bytes=10, max_output_tokens=10)
    guard.settle(r, usage=None)
    with pytest.raises(ValueError):
        guard.settle(r, usage=None)


def test_usage_above_the_reservation_is_charged_and_flagged(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl")
    r = g.reserve(M, input_bytes=100, max_output_tokens=100)
    g.settle(r, usage={"input_tokens": 100_000, "cached_tokens": 0, "output_tokens": 100_000})
    assert g.committed() == D("0.55")
    events = [json.loads(x) for x in (tmp_path / "s.jsonl").read_text().splitlines()]
    assert events[-1]["overshoot"] is True


def test_cap_exceeded_by_actual_cost_trips_the_guard_permanently(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl", launch_stop=0.5, internal_cap=1)
    r = g.reserve(M, input_bytes=10, max_output_tokens=10)
    g.settle(r, usage={"input_tokens": 0, "cached_tokens": 0, "output_tokens": 300_000})  # 1.275 > cap
    for _ in range(2):
        with pytest.raises(SpendStop) as e:
            g.reserve(M, input_bytes=1, max_output_tokens=1)
        assert e.value.reason == "TRIPPED"
    assert SpendGuard(tmp_path / "s.jsonl", launch_stop=0.5, internal_cap=1).tripped()  # survives a restart


def test_state_survives_restart_and_open_reservations_still_count(tmp_path):
    p = tmp_path / "s.jsonl"
    g = SpendGuard(p, launch_stop=1, internal_cap=2)
    g.reserve(M, input_bytes=100_000, max_output_tokens=100_000)  # crash before settle
    g2 = SpendGuard(p, launch_stop=1, internal_cap=2)
    assert g2.open_reserved() == D("0.55")
    with pytest.raises(SpendStop):
        g2.reserve(M, input_bytes=100_000, max_output_tokens=100_000)


def test_threads_cannot_collectively_pass_the_stop(tmp_path):
    w = cost_of(M, input_tokens=1000, cached_tokens=0, output_tokens=1000)
    p = tmp_path / "s.jsonl"
    ok = []

    def work():
        g = SpendGuard(p, launch_stop=w * 5, internal_cap=w * 5)
        try:
            g.reserve(M, input_bytes=1000, max_output_tokens=1000)
            ok.append(1)
        except SpendStop:
            pass

    ts = [threading.Thread(target=work) for _ in range(30)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(ok) == 5


def _proc(p, w):
    g = SpendGuard(p, launch_stop=w * 4, internal_cap=w * 4)
    for _ in range(5):
        try:
            g.reserve(M, input_bytes=1000, max_output_tokens=1000)
        except SpendStop:
            pass


def test_processes_cannot_collectively_pass_the_stop(tmp_path):
    w = cost_of(M, input_tokens=1000, cached_tokens=0, output_tokens=1000)
    p = tmp_path / "s.jsonl"
    ctx = multiprocessing.get_context("spawn")
    ps = [ctx.Process(target=_proc, args=(p, w)) for _ in range(3)]
    [x.start() for x in ps]
    [x.join(60) for x in ps]
    assert all(x.exitcode == 0 for x in ps)
    assert SpendGuard(p, launch_stop=w * 4, internal_cap=w * 4).open_reserved() == w * 4


def test_log_holds_no_request_content(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl")
    g.reserve(M, input_bytes=10, max_output_tokens=10, label="p1-trial-3")
    text = (tmp_path / "s.jsonl").read_text()
    assert "p1-trial-3" in text and "api_key" not in text.lower()
