"""Canonical JSON and argument binding (supports HI-3 exact binding)."""
import math

import pytest

from countersign.canonical import (
    CanonicalError,
    args_binding,
    canonical_json,
    sha256_hex,
)


def test_key_order_does_not_change_bytes():
    a = canonical_json({"b": 1, "a": [1, 2, {"y": 1, "x": 2}]})
    b = canonical_json({"a": [1, 2, {"x": 2, "y": 1}], "b": 1})
    assert a == b


def test_compact_and_sorted_output():
    assert canonical_json({"b": 1, "a": "x"}) == b'{"a":"x","b":1}'


def test_non_ascii_is_escaped_so_bytes_are_stable():
    assert canonical_json({"a": "café"}) == b'{"a":"caf\\u00e9"}'


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_numbers_rejected(bad):
    with pytest.raises(CanonicalError):
        canonical_json({"x": bad})


@pytest.mark.parametrize(
    "bad",
    [{1: "a"}, {"a": (1, 2)}, {"a": {1, 2}}, {"a": b"bytes"}, {"a": object()}],
)
def test_only_plain_json_types_allowed(bad):
    with pytest.raises(CanonicalError):
        canonical_json(bad)


def test_bool_and_int_are_distinct():
    assert canonical_json({"a": True}) != canonical_json({"a": 1})


def test_int_and_float_are_distinct_because_binding_is_byte_for_byte():
    assert canonical_json({"mw": 10}) != canonical_json({"mw": 10.0})


def test_depth_limit():
    deep = cur = {}
    for _ in range(64):
        cur["k"] = {}
        cur = cur["k"]
    with pytest.raises(CanonicalError):
        canonical_json(deep)


def test_binding_changes_with_tool_and_every_argument():
    base = args_binding("discharge", {"mw": 10, "start": "17:00"})
    assert base == args_binding("discharge", {"start": "17:00", "mw": 10})
    assert base != args_binding("charge", {"mw": 10, "start": "17:00"})
    assert base != args_binding("discharge", {"mw": 11, "start": "17:00"})
    assert base != args_binding("discharge", {"mw": 10, "start": "17:00", "extra": 1})
    assert len(base) == 64 and set(base) <= set("0123456789abcdef")


def test_binding_cannot_be_confused_by_moving_text_between_tool_and_args():
    assert args_binding("a", {"b": "c"}) != args_binding("a\",\"args\":{\"b\":\"c", {})


def test_sha256_hex_known_value():
    assert sha256_hex(b"abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
