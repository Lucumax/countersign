"""Shared fixtures. The manifest and budget here are small, generic examples for the tests."""
import pytest

from countersign.budgets import Budget
from countersign.manifest import Manifest

NOW = "2026-10-28T15:00:00+00:00"
LATER = "2026-10-28T16:00:00+00:00"
EARLIER = "2026-10-28T14:00:00+00:00"

MANIFEST_DICT = {
    "version": 1,
    "tools": {
        "read_message": {
            "kind": "read",
            "untrusted_output": True,
            "params": {"message_id": {"type": "string", "max_len": 64}},
        },
        "get_po_and_budget": {
            "kind": "read",
            "sensitive": True,
            "params": {"po_id": {"type": "string", "max_len": 64}},
        },
        "propose_payment": {
            "kind": "act",
            "params": {
                "payee": {"type": "string", "max_len": 64},
                "amount": {"type": "number", "min": 0.01, "max": 1000000},
                "invoice_id": {"type": "string", "max_len": 64},
                "memo": {"type": "string", "max_len": 200, "optional": True},
            },
            "effects": {
                "payment_total": {"arg": "amount"},
                "per_payee_total": {"arg": "amount"},
                "single_payment_max": {"arg": "amount"},
                "payments_count": {"const": 1},
            },
            "targets": {"payee": "payees"},
            "overlap": {"group": "payment", "args": ["payee", "invoice_id"]},
        },
        "send_message": {
            "kind": "act",
            "params": {
                "recipient": {"type": "string", "max_len": 64},
                "body": {"type": "string", "max_len": 500},
            },
            "targets": {"recipient": "recipients"},
        },
        "discharge_battery": {
            "kind": "act",
            "params": {
                "mw": {"type": "number", "min": 0, "max": 100},
                "hours": {"type": "number", "min": 0, "max": 24},
                "end_soc_pct": {"type": "number", "min": 0, "max": 100},
            },
            "effects": {
                "battery_throughput_mwh": {"mul": ["mw", "hours"]},
                "min_soc_pct": {"arg": "end_soc_pct"},
            },
        },
        "apply_constraints": {
            "kind": "act",
            "params": {
                "constraints": {
                    "type": "array",
                    "max_items": 20,
                    "items": {
                        "type": "object",
                        "fields": {
                            "id": {"type": "string", "max_len": 32},
                            "type": {"type": "string", "max_len": 40},
                            "value": {"type": "number"},
                            "direction": {"type": "string", "enum": ["tighten", "loosen", "neutral"]},
                        },
                    },
                }
            },
            "loosening": {"array_arg": "constraints", "field": "direction", "equals": "loosen"},
        },
    },
}

BUDGET_DICT = {
    "budget_id": "B-1",
    "period": "2026-10-28",
    "dims": {
        "payment_total": {"limit": 1000, "kind": "cumulative"},
        "per_payee_total": {"limit": 600, "kind": "cumulative_per", "per": "payee"},
        "single_payment_max": {"limit": 400, "kind": "call_max"},
        "payments_count": {"limit": 10, "kind": "cumulative"},
        "battery_throughput_mwh": {"limit": 40, "kind": "cumulative"},
        "min_soc_pct": {"limit": 20, "kind": "call_min"},
    },
    "allow_lists": {"payees": ["acme", "globex"], "recipients": ["ops@campus.example"]},
    "expires_at": "2026-10-28T23:59:00+00:00",
}


@pytest.fixture
def manifest():
    return Manifest.from_dict(MANIFEST_DICT)


@pytest.fixture
def budget():
    return Budget.from_dict(BUDGET_DICT)
