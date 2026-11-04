"""Decimal precision, serialization, spend scope, request validation, ambiguous outcomes, redaction, validators, secret scan."""
import importlib.util
import json
import pathlib
import random
import sys
from decimal import Decimal as D

import pytest

from countersign.budgets import Budget, BudgetExceeded, BudgetState
from countersign.model_client import MetaModelClient
from countersign.prices import cost_of
from countersign.probe_p1 import Probe, _check_structured
from countersign.redact import redact
from countersign.spend_guard import SpendGuard, SpendStop
from tests.conftest import BUDGET_DICT
from tests.fakes import FakeStatusError, FakeTimeout, FakeTransport

M = "muse-spark-1.3"


# ---- budgets: precision and serialization ------------------------------------------------------------------------------


def big_budget(limit="10000000000000000000000000000"):
    return Budget.from_dict({**BUDGET_DICT, "dims": {"payment_total": {"limit": limit, "kind": "cumulative"}}})


def test_huge_amounts_never_round_away_an_excess():
    b = big_budget()
    v = b.violations({"payment_total": D(1)}, {}, {"payment_total": D(10**28)})
    assert [x.code for x in v] == ["OVER_LIMIT"]


def test_arithmetic_that_would_round_is_refused_not_silently_accepted():
    b = big_budget()
    with pytest.raises(ArithmeticError):
        b.violations({"payment_total": D("1E-200")}, {}, {"payment_total": D(10**30)})


def test_fractional_limits_survive_serialization_exactly():
    b = big_budget("0.099999999999999999")
    again = Budget.from_dict(b.to_dict())
    assert again.dims["payment_total"].limit == D("0.099999999999999999")
    assert again.violations({"payment_total": D("0.1")}, {}, {})[0].code == "OVER_LIMIT"


def test_random_sequences_match_an_independent_oracle():
    rng = random.Random(99)
    ok = bad = 0
    for _ in range(100):
        st = BudgetState(Budget.from_dict(BUDGET_DICT))
        total, per, count = D(0), {"acme": D(0), "globex": D(0)}, 0
        for _ in range(40):
            amount = D(rng.choice([5, 50, 120, 250, 399, 400, 450]))
            payee = rng.choice(["acme", "globex"])
            expect_ok = amount <= 400 and total + amount <= 1000 and per[payee] + amount <= 600 and count + 1 <= 10
            e = {"payment_total": amount, "per_payee_total": amount, "single_payment_max": amount, "payments_count": D(1)}
            try:
                st.commit(st.reserve(e, {"payee": payee}))
                assert expect_ok
                total, per[payee], count = total + amount, per[payee] + amount, count + 1
                ok += 1
            except BudgetExceeded:
                assert not expect_ok
                bad += 1
            snap = st.snapshot()
            assert snap.get("payment_total", D(0)) == total and snap.get(f"per_payee_total|{payee}", D(0)) == per[payee]
    assert ok > 200 and bad > 200


# ---- spend guard scope ---------------------------------------------------------------------------------------------------


def test_scoped_spend_counts_every_attempt_and_stops_before_the_next(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl")
    sc = g.scoped(D("0.002"))
    w = cost_of(M, input_tokens=1000, cached_tokens=0, output_tokens=100)
    r1 = sc.reserve(M, input_bytes=1000, max_output_tokens=100)
    sc.settle(r1, usage=None)  # unknown outcome: worst case
    with pytest.raises(SpendStop) as e:
        sc.reserve(M, input_bytes=1000, max_output_tokens=100)
    assert e.value.reason == "RUN_LIMIT" and sc.spent() == w and sc.attempts() == 1 and g.committed() == w


def test_scoped_spend_ignores_other_runs(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl")
    other = g.reserve(M, input_bytes=1000, max_output_tokens=100)
    g.settle(other, usage=None)
    sc = g.scoped(D("0.01"))
    assert sc.spent() == 0
    sc.reserve(M, input_bytes=1000, max_output_tokens=100)


# ---- model client: request validation and outcome accounting ---------------------------------------------------------------


def client(tmp_path, script, **kw):
    g = SpendGuard(tmp_path / "s.jsonl")
    tr = FakeTransport(script)
    return MetaModelClient(g, transport=tr, sleep=lambda s: None, **kw), tr, g


@pytest.mark.parametrize(
    "extra",
    [
        {"extra_body": {"model": "muse-wonder-1.0", "max_output_tokens": 100000}},
        {"extra_headers": {"x": "y"}},
        {"extra_query": {"a": 1}},
        {"tools": [{"type": "web_search"}]},
        {"tools": [{"type": "function", "name": "f", "parameters": {}}, {"type": "file_search"}]},
        {"conversation": "conv_1"},
        {"background": True},
        {"stream": True},
        {"surprise": 1},
    ],
)
def test_requests_that_could_bill_more_than_reserved_are_refused(tmp_path, extra):
    cl, tr, g = client(tmp_path, [{"in": 1, "out": 1}])
    with pytest.raises(ValueError):
        cl.create(input="x", max_output_tokens=100, **extra)
    assert tr.calls == [] and g.open_reserved() == 0


def test_media_inputs_are_refused(tmp_path):
    cl, tr, _ = client(tmp_path, [{"in": 1, "out": 1}])
    for bad in ([{"role": "user", "content": [{"type": "input_image", "image_url": "http://x"}]}],
                [{"role": "user", "content": [{"type": "input_file", "file_id": "f1"}]}]):
        with pytest.raises(ValueError):
            cl.create(input=bad, max_output_tokens=100)
    assert tr.calls == []


def test_previous_response_id_must_be_known_and_its_context_is_reserved(tmp_path):
    cl, tr, g = client(tmp_path, [{"in": 500, "out": 50}, {"in": 700, "out": 50}])
    with pytest.raises(ValueError):
        cl.create(input="x", max_output_tokens=100, previous_response_id="resp_unknown")
    r1 = cl.create(input="a" * 4000, max_output_tokens=300)
    cl.create(input="short", max_output_tokens=100, previous_response_id=r1.response.id)
    reserves = [json.loads(x) for x in (tmp_path / "s.jsonl").read_text().splitlines() if '"reserve"' in x]
    first_worst, second_worst = D(reserves[0]["worst"]), D(reserves[1]["worst"])
    # the second request is tiny, but it replays the first one's context (4,000+ input tokens, 300 output)
    assert second_worst > cost_of(M, input_tokens=4000, cached_tokens=0, output_tokens=100)
    assert first_worst > 0


def test_gateway_errors_are_charged_because_billing_is_unknown(tmp_path):
    cl, tr, g = client(tmp_path, [FakeStatusError(502), {"in": 100, "out": 10}])
    r = cl.create(input="x", max_output_tokens=100)
    assert g.committed() > r.cost  # the 502 attempt was charged at its worst case


def test_documented_client_errors_are_free(tmp_path):
    cl, tr, g = client(tmp_path, [FakeStatusError(429), {"in": 100, "out": 10}])
    r = cl.create(input="x", max_output_tokens=100)
    assert g.committed() == r.cost


# ---- probe: scope, redaction, validators -------------------------------------------------------------------------------------


def test_probe_run_cost_includes_charged_failures_and_every_attempt(tmp_path):
    g = SpendGuard(tmp_path / "s.jsonl")
    cl = MetaModelClient(g, transport=FakeTransport([FakeTimeout("t")] * 3 + [{"in": 100, "out": 10}] * 50),
                         sleep=lambda s: None, max_attempts=3)
    p = Probe(cl, tmp_path / "ev", D("1.00"), run_started="X", allow_test_double=True)
    out = p.run()
    assert D(out["cost_usd"]) == g.committed() and D(out["cost_usd"]) > D("0.0001")
    assert out["requests_sent"] >= 4


def test_errors_never_carry_a_credential_into_the_evidence(tmp_path, monkeypatch):
    key = "super-secret-key-0123456789abcdef"  # secret-scan: allow
    monkeypatch.setenv("MODEL_API_KEY", key)
    g = SpendGuard(tmp_path / "s.jsonl")
    cl = MetaModelClient(g, transport=FakeTransport(lambda kw: RuntimeError("Rejected credential: " + key)),
                         sleep=lambda s: None, max_attempts=1)
    Probe(cl, tmp_path / "ev", D("1.00"), run_started="R", allow_test_double=True).run()
    for f in (tmp_path / "ev").iterdir():
        assert key not in f.read_text()


def test_redact_removes_known_and_token_shaped_secrets(monkeypatch):
    monkeypatch.setenv("MODEL_API_KEY", "abcdef0123456789")
    t = redact("bad abcdef0123456789 and Bearer abcdefghijklmnopqrstuvwxyz0123 and sk-abcdefghijklmnopqrstuv")  # secret-scan: allow
    assert "abcdef0123456789" not in t and "sk-abcdef" not in t and "Bearer abcdef" not in t and "[REDACTED]" in t


@pytest.mark.parametrize(
    "text",
    [
        '{"constraints":[{"type":"import_cap_mw","value":NaN,"unit":"MW","quote":"import cap of 22 MW"}]}',
        '{"constraints":[{"type":"import_cap_mw","value":Infinity,"unit":"MW","quote":"import cap of 22 MW"}]}',
        '{"constraints":[{"type":"import_cap_mw","value":22,"unit":{},"quote":"import cap of 22 MW"}]}',
        '{"constraints":[{"type":"import_cap_mw","value":22,"unit":"","quote":"import cap of 22 MW"}]}',
        '{"constraints":[{"type":"import_cap_mw","value":22,"unit":"MW","quote":"made up words"}]}',
        '{"constraints":[]}',
        "not json",
    ],
)
def test_structured_validator_rejects_bad_output(text):
    assert _check_structured(text)[0] is False


def test_structured_validator_accepts_good_output():
    good = '{"constraints":[{"type":"import_cap_mw","value":22,"unit":"MW","quote":"import cap of 22 MW"}]}'
    assert _check_structured(good) == (True, "ok")


# ---- secret scan ----------------------------------------------------------------------------------------------------------------


_spec = importlib.util.spec_from_file_location("secret_scan2", pathlib.Path(__file__).resolve().parents[1] / "scripts" / "secret_scan.py")
secret_scan = importlib.util.module_from_spec(_spec)
sys.modules["secret_scan2"] = secret_scan
_spec.loader.exec_module(secret_scan)


def test_json_style_quoted_key_is_caught():
    line = '{"MODEL_API_KEY": "abcdefghijklmnopqrstuvwxyz0123456789"}'  # secret-scan: allow
    assert secret_scan.scan_text(line)


def test_utf16_file_is_decoded_and_scanned():
    data = ("MODEL_API_KEY=abcdefghijklmnopqrstuvwxyz0123456789\n").encode("utf-16")  # secret-scan: allow
    assert secret_scan.scan_blob("config.txt", data)


def test_real_binary_is_still_skipped():
    assert secret_scan.scan_blob("x.bin", b"\x00\x01\x02" * 100) == []
