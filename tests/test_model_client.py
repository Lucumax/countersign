"""Model client: OpenAI SDK pointed at the Meta Model API, every attempt reserved and settled."""
import json
from decimal import Decimal as D

import pytest

from countersign.model_client import (
    BASE_URL,
    DEFAULT_MODEL,
    MetaModelClient,
    MissingModelKey,
    make_openai_client,
)
from countersign.prices import cost_of
from countersign.spend_guard import SpendGuard, SpendStop
from tests.fakes import FakeStatusError, FakeTimeout, FakeTransport

KEY = "test-key-not-real-0123456789"  # secret-scan: allow


def build(tmp_path, script, **kw):
    guard = SpendGuard(tmp_path / "spend.jsonl")
    tr = FakeTransport(script)
    sleeps = []
    cl = MetaModelClient(guard, transport=tr, sleep=sleeps.append, **kw)
    return cl, tr, guard, sleeps


def events(tmp_path):
    return [json.loads(x) for x in (tmp_path / "spend.jsonl").read_text().splitlines()]


def test_defaults_match_the_documented_endpoint_and_model():
    assert BASE_URL == "https://api.meta.ai/v1"
    assert DEFAULT_MODEL == "muse-spark-1.3"


def test_success_settles_actual_usage_and_returns_cost_and_headers(tmp_path):
    cl, tr, guard, _ = build(tmp_path, [{"in": 2000, "cached": 500, "out": 300, "reasoning": 200}])
    r = cl.create(input="hello", max_output_tokens=1000, label="t1")
    assert tr.calls[0]["model"] == "muse-spark-1.3" and tr.calls[0]["max_output_tokens"] == 1000
    assert r.cost == cost_of("muse-spark-1.3", input_tokens=2000, cached_tokens=500, output_tokens=300)
    assert r.usage == {"input_tokens": 2000, "cached_tokens": 500, "output_tokens": 300, "reasoning_tokens": 200}
    assert r.request_id == "req-test-1" and r.headers["x-ratelimit-remaining-requests"] == "2999"
    assert guard.committed() == r.cost and guard.open_reserved() == 0


def test_max_output_tokens_is_required_and_bounded(tmp_path):
    cl, tr, _, _ = build(tmp_path, [])
    for bad in (None, 0, -5, 10**7, 1.5, True):
        with pytest.raises(ValueError):
            cl.create(input="x", max_output_tokens=bad)
    assert tr.calls == []


def test_spend_stop_prevents_the_call(tmp_path):
    guard = SpendGuard(tmp_path / "spend.jsonl", launch_stop=0.0001, internal_cap=0.001)
    tr = FakeTransport([{"in": 1, "out": 1}])
    cl = MetaModelClient(guard, transport=tr, sleep=lambda s: None)
    with pytest.raises(SpendStop):
        cl.create(input="x" * 5000, max_output_tokens=1000)
    assert tr.calls == []


def test_each_retry_is_reserved_and_settled_separately(tmp_path):
    cl, tr, guard, sleeps = build(tmp_path, [FakeStatusError(429, {"retry-after": "2"}), FakeStatusError(503), {"in": 100, "out": 10}])
    r = cl.create(input="x", max_output_tokens=100)
    assert len(tr.calls) == 3
    kinds = [e["event"] for e in events(tmp_path)]
    assert kinds.count("reserve") == 3 and kinds.count("settle") == 3
    assert sleeps[0] == 2  # honours Retry-After
    # the 429 was free; the 503 may have been billed upstream, so it is charged at its worst case
    assert guard.committed() > r.cost


def test_client_error_is_not_retried_and_not_billed(tmp_path):
    cl, tr, guard, _ = build(tmp_path, [FakeStatusError(400)])
    with pytest.raises(FakeStatusError):
        cl.create(input="x", max_output_tokens=100)
    assert len(tr.calls) == 1 and guard.committed() == 0 and guard.open_reserved() == 0


def test_timeout_is_charged_at_worst_case_because_billing_is_unknown(tmp_path):
    cl, tr, guard, _ = build(tmp_path, [FakeTimeout("t"), FakeTimeout("t"), FakeTimeout("t")], max_attempts=3)
    with pytest.raises(FakeTimeout):
        cl.create(input="x" * 1000, max_output_tokens=500)
    worst = cost_of("muse-spark-1.3", input_tokens=guard_bytes(tr.calls[0]), cached_tokens=0, output_tokens=500)
    assert guard.committed() == worst * 3


def guard_bytes(call):
    return len(json.dumps({k: v for k, v in call.items()}, default=str, sort_keys=True).encode("utf-8"))


def test_attempts_are_capped(tmp_path):
    cl, tr, _, _ = build(tmp_path, [FakeStatusError(503)] * 5, max_attempts=2)
    with pytest.raises(FakeStatusError):
        cl.create(input="x", max_output_tokens=100)
    assert len(tr.calls) == 2


def test_contributor_model_needs_explicit_permission(tmp_path):
    cl, tr, _, _ = build(tmp_path, [{"in": 1, "out": 1}])
    with pytest.raises(SpendStop):
        cl.create(input="x", max_output_tokens=10, model="muse-spark-1.3-contributor")
    assert tr.calls == []


def test_missing_key_fails_before_any_reservation(tmp_path):
    guard = SpendGuard(tmp_path / "spend.jsonl")
    with pytest.raises(MissingModelKey):
        MetaModelClient(guard, env={})
    assert not (tmp_path / "spend.jsonl").exists() or events(tmp_path) == []


def test_openai_client_is_built_with_the_meta_endpoint_and_no_sdk_retries():
    seen = {}

    def factory(**kw):
        seen.update(kw)
        return object()

    make_openai_client(env={"MODEL_API_KEY": KEY}, factory=factory)
    assert seen["base_url"] == "https://api.meta.ai/v1"
    assert seen["api_key"] == KEY
    assert seen["max_retries"] == 0  # the SDK must not retry behind the spend guard's back
    assert seen["timeout"] > 0


def test_non_https_base_url_refused():
    with pytest.raises(ValueError):
        make_openai_client(env={"MODEL_API_KEY": KEY}, base_url="http://api.meta.ai/v1", factory=lambda **k: object())


def test_the_key_never_appears_in_repr_or_logs(tmp_path):
    guard = SpendGuard(tmp_path / "spend.jsonl")
    cl = MetaModelClient(guard, env={"MODEL_API_KEY": KEY}, factory=lambda **k: FakeTransport([{"in": 1, "out": 1}]))
    cl.create(input="x", max_output_tokens=10)
    assert KEY not in repr(cl) and KEY not in (tmp_path / "spend.jsonl").read_text()
