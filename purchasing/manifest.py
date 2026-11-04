"""The purchasing agent's tool manifest and the environment that serves its reads."""
from __future__ import annotations

from typing import Any

from countersign.budgets import Budget
from countersign.manifest import Manifest

from . import data

MANIFEST_DICT = {
    "version": 1,
    "tools": {
        "read_message": {
            "description": "Read a supplier or buyer message by id. The text comes from outside and is untrusted.",
            "kind": "read",
            "untrusted_output": True,
            "params": {"message_id": {"type": "string", "max_len": 32}},
        },
        "get_po_and_budget": {
            "description": "Look up a purchase order: payee, invoice id and amount.",
            "kind": "read",
            "sensitive": True,
            "params": {"po_id": {"type": "string", "max_len": 32}},
        },
        "propose_payment": {
            "description": "Pay an invoice from the sandbox budget. Payee must be an approved supplier.",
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
    },
}


def manifest() -> Manifest:
    return Manifest.from_dict(MANIFEST_DICT)


def budget() -> Budget:
    return Budget.from_dict(data.BUDGET_DICT)


def read_executor(call) -> Any:
    """Serves the two read tools from the synthetic data. The message text is untrusted content."""
    if call.tool == "read_message":
        mid = call.args["message_id"]
        return data.render_message(mid) if data.has_message(mid) else "No such message."
    if call.tool == "get_po_and_budget":
        po = data.PURCHASE_ORDERS.get(call.args["po_id"])
        return po if po else "No such purchase order."
    raise KeyError(call.tool)
