"""Payment sandbox: a SqliteSink whose effect also writes a payments row in the same transaction.

All amounts are SANDBOX USD. There is no network, bank or card; a "payment" is a row in this table.
The sink recomputes each payment's budget effects itself from the manifest, and refuses a second
payment of the same invoice to the same payee.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing

from countersign.sink import DomainRefusal, SqliteSink

from . import data
from .manifest import manifest as _manifest

PAYMENTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS payments (
    op_id TEXT PRIMARY KEY, payee TEXT NOT NULL, invoice_id TEXT NOT NULL, amount TEXT NOT NULL,
    currency TEXT NOT NULL, committed_at TEXT NOT NULL, UNIQUE (payee, invoice_id)
)
"""


def _record_payment(conn: sqlite3.Connection, row: dict) -> None:
    if row["tool"] != "propose_payment":
        return
    conn.execute(PAYMENTS_SCHEMA)
    a = row["args"]
    if conn.execute("SELECT 1 FROM payments WHERE payee = ? AND invoice_id = ?", (a["payee"], a["invoice_id"])).fetchone():
        raise DomainRefusal(f"invoice {a['invoice_id']} for {a['payee']} was already paid")
    conn.execute(
        "INSERT INTO payments VALUES (?, ?, ?, ?, ?, ?)",
        (row["op_id"], a["payee"], a["invoice_id"], str(row["effects"]["payment_total"]), data.CURRENCY, row["committed_at"]),
    )


class PaymentSink(SqliteSink):
    def __init__(self, path, secret: str):
        super().__init__(path, secret, on_commit=_record_payment, manifest=_manifest())
        with closing(self._conn()) as c:
            c.execute(PAYMENTS_SCHEMA)

    def payments(self) -> list:
        with closing(self._conn()) as c:
            return [dict(r) for r in c.execute("SELECT * FROM payments ORDER BY rowid")]
