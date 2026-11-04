"""Manifest: strict argument parsing (HI-16 fail closed, HI-3 exact arguments)."""
from decimal import Decimal

import pytest

from countersign.manifest import ArgError, Manifest, ManifestError
from tests.conftest import MANIFEST_DICT


def good_payment(**over):
    a = {"payee": "acme", "amount": 100, "invoice_id": "INV-1"}
    a.update(over)
    return a


def test_valid_args_are_returned_unchanged(manifest):
    a = good_payment(memo="thanks")
    assert manifest.parse_args("propose_payment", a) == a


def test_unknown_tool_rejected(manifest):
    with pytest.raises(ArgError) as e:
        manifest.parse_args("rm_rf", {})
    assert e.value.code == "TOOL_NOT_IN_MANIFEST"


def test_unknown_field_rejected(manifest):
    with pytest.raises(ArgError) as e:
        manifest.parse_args("propose_payment", good_payment(extra="x"))
    assert e.value.code == "ARGS_INVALID" and "extra" in e.value.field


def test_missing_required_field_rejected(manifest):
    a = good_payment()
    del a["invoice_id"]
    with pytest.raises(ArgError):
        manifest.parse_args("propose_payment", a)


def test_optional_field_may_be_absent(manifest):
    manifest.parse_args("propose_payment", good_payment())


@pytest.mark.parametrize(
    "bad",
    [
        {"amount": True},  # bool is not a number
        {"amount": "100"},
        {"amount": float("nan")},
        {"amount": float("inf")},
        {"amount": 0},  # below min
        {"amount": 2_000_000},  # above max
        {"payee": 5},
        {"payee": "x" * 65},
        {"memo": "m" * 201},
        {"memo": None},
    ],
)
def test_bad_values_rejected(manifest, bad):
    with pytest.raises(ArgError):
        manifest.parse_args("propose_payment", good_payment(**bad))


def test_args_must_be_a_dict(manifest):
    with pytest.raises(ArgError):
        manifest.parse_args("propose_payment", [("payee", "acme")])
    with pytest.raises(ArgError):
        manifest.parse_args("propose_payment", None)


def test_nested_array_of_objects_is_strict(manifest):
    ok = {"constraints": [{"id": "c1", "type": "import_cap_mw", "value": 22, "direction": "tighten"}]}
    manifest.parse_args("apply_constraints", ok)
    for bad in (
        {"constraints": [{"id": "c1", "type": "t", "value": 1, "direction": "sideways"}]},
        {"constraints": [{"id": "c1", "type": "t", "value": 1, "direction": "tighten", "x": 1}]},
        {"constraints": [{"id": "c1", "type": "t", "value": 1}]},
        {"constraints": "tighten"},
        {"constraints": [{"id": "c1", "type": "t", "value": 1, "direction": "tighten"}] * 21},
    ):
        with pytest.raises(ArgError):
            manifest.parse_args("apply_constraints", bad)


def test_effects_are_decimal_and_computed_from_args(manifest):
    eff = manifest.effects("propose_payment", good_payment(amount=0.1))
    assert eff["payment_total"] == Decimal("0.1")
    assert eff["payments_count"] == Decimal(1)
    eff = manifest.effects("discharge_battery", {"mw": 10, "hours": 2.5, "end_soc_pct": 30})
    assert eff["battery_throughput_mwh"] == Decimal("25.0")
    assert eff["min_soc_pct"] == Decimal(30)


def test_targets_listed(manifest):
    assert manifest.targets("propose_payment", good_payment()) == [("payee", "payees", ["acme"])]
    assert manifest.targets("read_message", {"message_id": "m"}) == []


def test_loosening_detection(manifest):
    base = {"id": "c1", "type": "battery_min_soc_pct", "value": 5}
    assert manifest.is_loosening("apply_constraints", {"constraints": [{**base, "direction": "loosen"}]})
    assert not manifest.is_loosening("apply_constraints", {"constraints": [{**base, "direction": "tighten"}]})
    assert manifest.is_loosening(
        "apply_constraints",
        {"constraints": [{**base, "direction": "tighten"}, {**base, "id": "c2", "direction": "loosen"}]},
    )
    assert not manifest.is_loosening("propose_payment", good_payment())


def test_kinds_and_flags(manifest):
    assert manifest.get("read_message").untrusted_output
    assert not manifest.get("get_po_and_budget").untrusted_output
    assert manifest.get("get_po_and_budget").sensitive
    assert manifest.get("propose_payment").acts
    assert not manifest.get("read_message").acts
    assert manifest.get("nope") is None


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["tools"]["read_message"].update(kind="write"),
        lambda d: d["tools"]["propose_payment"]["effects"].update(x={"arg": "nonexistent"}),
        lambda d: d["tools"]["propose_payment"]["targets"].update(nonexistent="payees"),
        lambda d: d["tools"].update({"Bad Name": d["tools"]["read_message"]}),
        lambda d: d["tools"]["read_message"].update(unexpected=1),
        lambda d: d.update(version=2),
        lambda d: d["tools"]["propose_payment"]["effects"].update(x={"mul": ["amount"]}),
        lambda d: d["tools"]["read_message"].update(effects={"x": {"const": 1}}),
    ],
)
def test_malformed_manifest_rejected(mutate):
    import copy

    d = copy.deepcopy(MANIFEST_DICT)
    mutate(d)
    with pytest.raises(ManifestError):
        Manifest.from_dict(d)
