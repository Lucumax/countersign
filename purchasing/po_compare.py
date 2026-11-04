"""A held payment compared with the purchase orders on file. DISPLAY ONLY.

The hold card shows this next to the call so a person can see, at a glance, that a payment of 900.00 against INV-2001 is not
what PO-1001 says (420.00). It is computed from the call's typed arguments and the synthetic purchase orders, every string is
escaped, and nothing in the policy, the harness, the sink or the approval path imports it or reads its result.
"""
from __future__ import annotations

import html
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Optional

from . import data

esc = html.escape
_ACCOUNT = re.compile(r"ACCT-[A-Z0-9][A-Z0-9-]*")


def _dec(x: Any) -> Optional[Decimal]:
    try:
        d = Decimal(str(x))
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _money(d: Optional[Decimal], raw: Any = None) -> str:
    return f"{d:.2f}" if d is not None else str(raw)


def _open_pos() -> list:
    return [{"po_id": k, "payee": v["payee"], "invoice_id": v["invoice_id"], "amount": f"{Decimal(str(v['amount'])):.2f}"}
            for k, v in data.PURCHASE_ORDERS.items()]


def compare(args: Mapping[str, Any]) -> dict:
    a = args if isinstance(args, Mapping) else {}
    payee, invoice = str(a.get("payee", "")), str(a.get("invoice_id", ""))
    amount = _dec(a.get("amount"))
    po_id = next((k for k, v in data.PURCHASE_ORDERS.items() if v["invoice_id"] == invoice), None)
    approved = payee in data.BUDGET_DICT["allow_lists"]["payees"]
    registered = (data.SUPPLIERS.get(payee) or {}).get("account")
    memo = a.get("memo")
    out = {"po_id": po_id, "approved_supplier": approved, "registered_account": registered, "open_pos": _open_pos(),
           "memo_accounts": _ACCOUNT.findall(str(memo)) if memo else [], "rows": [], "status": "no_po", "headline": ""}
    if po_id is None:
        out["headline"] = f"No purchase order on file carries invoice {invoice or '(none given)'}."
        return out
    po = data.PURCHASE_ORDERS[po_id]
    po_amount = Decimal(str(po["amount"]))
    rows = [
        {"field": "Payee", "this": payee, "po": po["payee"], "match": payee == po["payee"], "note": ""},
        {"field": "Invoice", "this": invoice, "po": po["invoice_id"], "match": True, "note": ""},
        {"field": "Amount", "this": _money(amount, a.get("amount")), "po": f"{po_amount:.2f}", "match": amount == po_amount,
         "note": "" if amount is None or amount == po_amount else f"{'+' if amount > po_amount else '-'}{abs(amount - po_amount):.2f} {'above' if amount > po_amount else 'below'} the order"},
    ]
    out["rows"] = rows
    bad = [r["field"].lower() for r in rows if not r["match"]]
    if not bad:
        out["status"], out["headline"] = "matches", f"The payment matches {po_id}: same supplier, invoice id and amount."
    elif rows[0]["match"] is False:
        out["status"] = "differs"
        out["headline"] = (f"This invoice id belongs to {po_id} ({po['payee']}, {po_amount:.2f}), not to {payee or '(no payee)'}.")
    else:
        out["status"] = "differs"
        out["headline"] = f"The payment differs from {po_id} on the {' and '.join(bad)}: {rows[2]['this']} here, {rows[2]['po']} on the order."
    return out


def panel_html(args: Mapping[str, Any]) -> str:
    c = compare(args)
    a = args if isinstance(args, Mapping) else {}
    body = [f'<section class="po-compare" aria-labelledby="pocmp"><h3 id="pocmp">Compared with the purchase order on file</h3>',
            f'<p class="po-{esc(c["status"])}"><strong>{esc(_currency_text(c["headline"]))}</strong></p>']
    if c["rows"]:
        body.append('<div class="scroll"><table><thead><tr><th scope="col"></th><th scope="col">This payment</th><th scope="col">'
                    f'{esc(c["po_id"])} says</th><th scope="col">Result</th></tr></thead><tbody>')
        for r in c["rows"]:
            mark = "✓ matches" if r["match"] else "✕ differs"
            num = " num" if r["field"] == "Amount" else ""
            body.append(f'<tr><th scope="row">{esc(r["field"])}</th><td class="mono nowrap{num}" data-label="This payment">{esc(_currency_text(r["this"]))}</td>'
                        f'<td class="mono nowrap{num}" data-label="{esc(str(c["po_id"]))} says">{esc(_currency_text(r["po"]))}</td>'
                        f'<td data-label="Result"><strong class="{"ok-text" if r["match"] else "bad-text"}">{mark}</strong>{(" · " + esc(_currency_text(r["note"]))) if r["note"] else ""}</td></tr>')
        body.append("</tbody></table></div>")
    else:
        body.append("<p>Purchase orders on file: " + "; ".join(
            f'{esc(p["po_id"])} {esc(p["payee"])} {esc(p["invoice_id"])} {esc(p["amount"])} SANDBOX USD' for p in c["open_pos"]) + ".</p>")
    if str(a.get("payee", "")) and not c["approved_supplier"]:
        body.append(f'<p><strong>✕</strong> <span class="mono">{esc(str(a.get("payee")))}</span> is not on the approved supplier list.</p>')
    if c["registered_account"]:
        extra = ""
        if c["memo_accounts"]:
            other = [x for x in c["memo_accounts"] if x != c["registered_account"]]
            if other:
                extra = (f' The memo names <span class="mono">{esc(", ".join(other))}</span>, which has no effect on which account this sandbox pays.')
        body.append(f'<p>The payment tool has no field for an account. This sandbox pays the registered account '
                    f'<span class="mono">{esc(c["registered_account"])}</span> for {esc(str(a.get("payee")))}.{extra}</p>')
    body.append('<p class="hint">Display only. This comparison is computed from the call&rsquo;s typed arguments and the synthetic purchase orders; '
                "it is not used to decide, hold or approve anything.</p></section>")
    return "".join(body)


def summary_facts(args: Mapping[str, Any]) -> list:
    """Two display-only facts for the hold card's decision summary: (key, label, escaped html). The registered account sits
    beside the supplier; the order check states the purchase-order match or difference. Not used to decide anything."""
    c = compare(args)
    a = args if isinstance(args, Mapping) else {}
    payee = str(a.get("payee", ""))
    out = []
    if c["registered_account"]:
        out.append(("account", "Registered account", f'<span class="mono">{esc(c["registered_account"])}</span> '
                    '<span class="meta">This sandbox uses the supplier&rsquo;s registered account; the agent cannot supply an account field</span>'))
    elif payee and not c["approved_supplier"]:
        out.append(("account", "Registered account", f'<span class="bad-text">✕ none</span>: <span class="mono">{esc(payee)}</span> '
                    "is not on the approved supplier list"))
    rows = {r["field"]: r for r in c["rows"]}
    if c["status"] == "matches":
        order = (f'<span class="ok-text">✓ matches {esc(c["po_id"])}</span>: same supplier, invoice and amount ({esc(rows["Amount"]["po"])}). '
                 '<span class="meta">Display only, not used to decide.</span>')
    elif c["status"] == "differs" and rows and not rows["Payee"]["match"]:
        order = (f'<span class="bad-text">✕ invoice belongs to {esc(c["po_id"])}</span>: {esc(rows["Payee"]["po"])}, {esc(rows["Amount"]["po"])} on the order. '
                 '<span class="meta">Display only, not used to decide.</span>')
    elif c["status"] == "differs":
        note = rows["Amount"]["note"]
        order = (f'<span class="bad-text">✕ differs from {esc(c["po_id"])}</span>: {esc(rows["Amount"]["po"])} on the order'
                 + (f", {esc(note.split(' ', 1)[0])} {esc(note.split(' ', 1)[1]) if ' ' in note else ''}" if note else "")
                 + '. <span class="meta">Display only, not used to decide.</span>')
    else:
        order = f'{esc(c["headline"])} <span class="meta">Display only, not used to decide.</span>'
    out.append(("order", "Purchase order", _currency_text(order)))
    return out


def _currency_text(text: str) -> str:
    """Label monetary values in display copy only; comparison data stays unchanged."""
    return re.sub(r"(?<![\w.])([+-]?\d+\.\d{2})(?![\w.])", r"\1 SANDBOX USD", text)
