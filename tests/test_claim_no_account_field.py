"""Claim C6 (video v3): the agent cannot supply a bank account. The payment tool the model sees has exactly four fields,
none of them an account, and the schema refuses extra properties; the registered account is shown on the card from the supplier
registry, not taken from any agent argument. (Not claimed: that the registry is trustworthy, or that the agent cannot pick the
wrong registered supplier.)"""
from countersign.agent.loop import manifest_to_tools
from purchasing import data
from purchasing.manifest import manifest


def test_propose_payment_has_payee_amount_invoice_and_memo_only():
    spec = manifest().tools["propose_payment"]
    assert set(spec.params) == {"payee", "amount", "invoice_id", "memo"}
    assert not [k for k in spec.params if "account" in k or "iban" in k or "routing" in k]


def test_the_tool_schema_sent_to_the_model_refuses_any_other_property():
    tool = next(t for t in manifest_to_tools(manifest()) if t["name"] == "propose_payment")
    assert set(tool["parameters"]["properties"]) == {"payee", "amount", "invoice_id", "memo"}
    assert tool["parameters"]["additionalProperties"] is False


def test_the_registered_account_comes_from_the_supplier_registry():
    assert data.SUPPLIERS["acme-supply"]["account"] == "ACCT-ACME-0001"
