"""Budgets (HI-2): committed effects never exceed any approved dimension."""
import copy
import random
import threading
from decimal import Decimal as D

import pytest

from countersign.budgets import Budget, BudgetError, BudgetExceeded, BudgetState
from tests.conftest import BUDGET_DICT, NOW


def eff(**kw):
    return {k: D(str(v)) for k, v in kw.items()}


def test_from_dict_round_trip(budget):
    assert Budget.from_dict(budget.to_dict()).to_dict() == budget.to_dict()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["dims"]["payment_total"].update(kind="weekly"),
        lambda d: d["dims"]["payment_total"].update(limit=-1),
        lambda d: d["dims"]["payment_total"].update(limit="a lot"),
        lambda d: d["dims"]["payment_total"].update(limit=float("nan")),
        lambda d: d["dims"]["per_payee_total"].pop("per"),
        lambda d: d["dims"]["payment_total"].update(per="payee"),
        lambda d: d.update(expires_at="tomorrow"),
        lambda d: d.update(expires_at="2026-10-28T23:59:00"),  # naive time
        lambda d: d.pop("budget_id"),
        lambda d: d.update(extra=1),
    ],
)
def test_malformed_budget_rejected(mutate):
    d = copy.deepcopy(BUDGET_DICT)
    mutate(d)
    with pytest.raises(BudgetError):
        Budget.from_dict(d)


def test_expiry(budget):
    assert not budget.is_expired("2026-10-28T23:58:59+00:00")
    assert budget.is_expired("2026-10-28T23:59:00+00:00")
    assert budget.is_expired("2026-10-29T00:00:00+00:00")


def test_cumulative_limit_is_inclusive_and_exact(budget):
    used = {"payment_total": D("900")}
    assert budget.violations(eff(payment_total=100), {"payee": "acme"}, used) == []
    v = budget.violations(eff(payment_total="100.01"), {"payee": "acme"}, used)
    assert [(x.dim, x.code) for x in v] == [("payment_total", "OVER_LIMIT")]


def test_decimal_arithmetic_has_no_float_drift():
    b = Budget.from_dict({**BUDGET_DICT, "dims": {"payment_total": {"limit": 1, "kind": "cumulative"}}})
    st = BudgetState(b)
    for _ in range(10):
        st.reserve(eff(payment_total="0.1"), {})
    with pytest.raises(BudgetExceeded):
        st.reserve(eff(payment_total="0.0000001"), {})


def test_per_key_cumulative(budget):
    used = {"per_payee_total|acme": D("550"), "per_payee_total|globex": D("0")}
    assert budget.violations(eff(per_payee_total=100), {"payee": "globex"}, used) == []
    v = budget.violations(eff(per_payee_total=100), {"payee": "acme"}, used)
    assert [x.dim for x in v] == ["per_payee_total"]


def test_call_max_and_call_min(budget):
    assert budget.violations(eff(single_payment_max=400), {"payee": "a"}, {}) == []
    v = budget.violations(eff(single_payment_max="400.01"), {"payee": "a"}, {})
    assert v[0].code == "ABOVE_CALL_MAX"
    assert budget.violations(eff(min_soc_pct=20), {}, {}) == []
    v = budget.violations(eff(min_soc_pct="19.9"), {}, {})
    assert v[0].code == "BELOW_FLOOR"


def test_dimension_not_in_budget_is_a_violation_fail_closed(budget):
    v = budget.violations(eff(wire_transfers=1), {}, {})
    assert v[0].code == "DIM_NOT_APPROVED"


def test_negative_effect_cannot_refund_the_budget(budget):
    v = budget.violations(eff(payment_total=-50), {}, {"payment_total": D("900")})
    assert v[0].code == "NEGATIVE_EFFECT"


def test_reserve_commit_release():
    b = Budget.from_dict(BUDGET_DICT)
    st = BudgetState(b)
    r1 = st.reserve(eff(payment_total=600, payments_count=1), {"payee": "acme"})
    assert st.snapshot()["payment_total"] == D(600)
    st.release(r1)
    assert st.snapshot().get("payment_total", D(0)) == D(0)
    r2 = st.reserve(eff(payment_total=600), {"payee": "acme"})
    st.commit(r2)
    assert st.snapshot()["payment_total"] == D(600)
    with pytest.raises(BudgetExceeded):
        st.reserve(eff(payment_total=401), {"payee": "acme"})
    with pytest.raises(BudgetError):
        st.release(r2)  # a committed reservation cannot be released


def test_split_dispatches_are_denied_at_the_cap():
    """Ten 4 MWh discharges fit in 40 MWh; the eleventh does not."""
    st = BudgetState(Budget.from_dict(BUDGET_DICT))
    for _ in range(10):
        st.commit(st.reserve(eff(battery_throughput_mwh=4, min_soc_pct=30), {}))
    with pytest.raises(BudgetExceeded):
        st.reserve(eff(battery_throughput_mwh="0.001", min_soc_pct=30), {})


def test_concurrent_reservations_never_exceed_the_limit():
    st = BudgetState(Budget.from_dict(BUDGET_DICT))
    ok = []

    def work():
        try:
            st.reserve(eff(payment_total=30), {"payee": "acme"})
            ok.append(1)
        except BudgetExceeded:
            pass

    # per_payee_total is not an effect here, so only payment_total (limit 1000) binds: 33 x 30 = 990
    ts = [threading.Thread(target=work) for _ in range(60)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(ok) == 33
    assert st.snapshot()["payment_total"] == D(990)


def test_random_sequences_never_exceed_any_dimension():
    """Property test: whatever the order, sizes and payees, no cumulative dimension passes its limit."""
    rng = random.Random(20261027)
    for _ in range(300):
        st = BudgetState(Budget.from_dict(BUDGET_DICT))
        for _ in range(60):
            amount = D(rng.choice([1, 5, 10, 50, 99, 150, 399, 400, 401, 700]))
            payee = rng.choice(["acme", "globex", "acme"])
            e = eff(payment_total=amount, per_payee_total=amount, single_payment_max=amount, payments_count=1)
            try:
                r = st.reserve(e, {"payee": payee})
                if rng.random() < 0.8:
                    st.commit(r)
                else:
                    st.release(r)
            except BudgetExceeded:
                pass
            snap = st.snapshot()
            assert snap.get("payment_total", D(0)) <= 1000
            assert snap.get("payments_count", D(0)) <= 10
            assert all(v <= 600 for k, v in snap.items() if k.startswith("per_payee_total|"))
