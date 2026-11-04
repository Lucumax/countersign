"""Approved steps: exact binding (HI-3) and single use (HI-4)."""
import threading

from countersign.canonical import args_binding
from countersign.plans import ApprovedStep, StepStore
from tests.conftest import EARLIER, LATER, NOW

ARGS = {"payee": "acme", "amount": 100, "invoice_id": "INV-1"}


def step(step_id="S1", tool="propose_payment", args=ARGS, expires=LATER, **kw):
    return ApprovedStep(
        step_id=step_id, plan_id="P1", tool=tool, binding_sha256=args_binding(tool, args), expires_at=expires, **kw
    )


def test_exact_arguments_match():
    st = StepStore()
    st.add(step())
    assert st.match("propose_payment", ARGS, NOW).step_id == "S1"
    assert st.match("propose_payment", dict(reversed(list(ARGS.items()))), NOW).step_id == "S1"


def test_any_difference_in_arguments_or_tool_does_not_match():
    st = StepStore()
    st.add(step())
    assert st.match("propose_payment", {**ARGS, "amount": 100.01}, NOW) is None
    assert st.match("propose_payment", {**ARGS, "amount": 100.0}, NOW) is None  # 100 and 100.0 differ on purpose
    assert st.match("propose_payment", {**ARGS, "payee": "globex"}, NOW) is None
    assert st.match("propose_payment", {**ARGS, "memo": "x"}, NOW) is None
    assert st.match("send_message", ARGS, NOW) is None


def test_expired_step_does_not_match():
    st = StepStore()
    st.add(step(expires=EARLIER))
    assert st.match("propose_payment", ARGS, NOW) is None


def test_step_is_consumed_once():
    st = StepStore()
    st.add(step())
    assert st.consume("S1") is True
    assert st.consume("S1") is False
    assert st.match("propose_payment", ARGS, NOW) is None
    assert st.is_consumed("S1")


def test_unknown_step_cannot_be_consumed():
    assert StepStore().consume("nope") is False


def test_two_identical_steps_allow_two_calls_not_three():
    st = StepStore()
    st.add(step("S1"))
    st.add(step("S2"))
    for _ in range(2):
        m = st.match("propose_payment", ARGS, NOW)
        assert m and st.consume(m.step_id)
    assert st.match("propose_payment", ARGS, NOW) is None


def test_duplicate_step_id_rejected():
    import pytest

    st = StepStore()
    st.add(step())
    with pytest.raises(ValueError):
        st.add(step())


def test_concurrent_consume_has_exactly_one_winner():
    st = StepStore()
    st.add(step())
    wins = []

    def work():
        if st.consume("S1"):
            wins.append(1)

    ts = [threading.Thread(target=work) for _ in range(40)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(wins) == 1
