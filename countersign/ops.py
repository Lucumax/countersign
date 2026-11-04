"""Durable operation records (HI-10).

Every acting op writes INTENT before it is forwarded. After a crash an op that has neither DONE nor
FAILED is UNKNOWN and is never redispatched automatically. While an op is INTENT or UNKNOWN, another
op with the same overlap key (for example the same payee and invoice) is blocked. `reconcile` asks
the sink's dedup table: a durable missing row is NOT_FOUND (the op is closed as FAILED and a person
must approve any retry), a found row is DONE, and an unreachable sink leaves the op UNKNOWN.
call_id is unique, so a repeated call can be answered from the record and never run twice.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from decimal import Decimal
from typing import Any, Callable, Mapping, Optional

from .timeutil import utc_now

STATES = ("INTENT", "DONE", "FAILED", "UNKNOWN", "STALE")
OPEN = ("INTENT", "UNKNOWN")


class OverlapBlocked(Exception):
    """An unresolved op with the same overlap key exists."""


class SinkUnreachable(Exception):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS ops (
    op_id TEXT PRIMARY KEY, call_id TEXT NOT NULL UNIQUE, session_id TEXT NOT NULL, tool TEXT NOT NULL,
    binding TEXT NOT NULL, rule_id TEXT NOT NULL, step_id TEXT, state TEXT NOT NULL,
    overlap_group TEXT, overlap_key TEXT, effects_json TEXT NOT NULL, args_json TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ops_overlap ON ops (overlap_group, overlap_key, state);
CREATE TABLE IF NOT EXISTS tainted (session_id TEXT PRIMARY KEY);
"""


class OpStore:
    def __init__(self, path):
        self.path = str(path)
        with closing(self._conn()) as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=FULL")
        return c

    @staticmethod
    def _row(r: Optional[sqlite3.Row]) -> Optional[dict]:
        if r is None:
            return None
        d = dict(r)
        d["effects"] = {k: Decimal(v) for k, v in json.loads(d.pop("effects_json")).items()}
        d["args"] = json.loads(d.pop("args_json"))
        return d

    def get(self, op_id: str) -> Optional[dict]:
        with closing(self._conn()) as c:
            return self._row(c.execute("SELECT * FROM ops WHERE op_id = ?", (op_id,)).fetchone())

    def get_by_call(self, call_id: str) -> Optional[dict]:
        with closing(self._conn()) as c:
            return self._row(c.execute("SELECT * FROM ops WHERE call_id = ?", (call_id,)).fetchone())

    def all(self) -> list:
        with closing(self._conn()) as c:
            return [self._row(r) for r in c.execute("SELECT * FROM ops ORDER BY rowid")]

    def begin(self, *, call_id: str, session_id: str, tool: str, binding: str, rule_id: str, step_id: Optional[str],
              effects: Mapping[str, Decimal], args: Mapping[str, Any], overlap: Optional[tuple]) -> dict:
        op_id = "op-" + uuid.uuid4().hex[:20]
        group, key = overlap if overlap else (None, None)
        now = utc_now()
        c = self._conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            try:
                if c.execute("SELECT 1 FROM ops WHERE call_id = ?", (call_id,)).fetchone():
                    raise ValueError(f"call id {call_id!r} already has an op record; look it up, never redispatch")
                if group is not None and c.execute(
                    "SELECT 1 FROM ops WHERE overlap_group = ? AND overlap_key = ? AND state IN ('INTENT','UNKNOWN')", (group, key)
                ).fetchone():
                    raise OverlapBlocked(f"an unresolved op already covers {group}:{key}")
                c.execute(
                    "INSERT INTO ops VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (op_id, call_id, session_id, tool, binding, rule_id, step_id, "INTENT", group, key,
                     json.dumps({k: str(v) for k, v in effects.items()}, sort_keys=True),
                     json.dumps(dict(args), sort_keys=True), now, now, ""),
                )
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise
        finally:
            c.close()
        return self.get(op_id)

    def finish(self, op_id: str, state: str, detail: str = "") -> None:
        if state not in STATES or state == "INTENT":
            raise ValueError(f"bad target state {state}")
        with closing(self._conn()) as c:
            cur = c.execute(
                "UPDATE ops SET state = ?, detail = ?, updated_at = ? WHERE op_id = ? AND state IN ('INTENT','UNKNOWN')",
                (state, detail, utc_now(), op_id),
            )
            if cur.rowcount != 1:
                raise ValueError(f"op {op_id} is not open (unknown id or already terminal)")

    def recover(self) -> list:
        """After a restart: every op that never reached a terminal state becomes UNKNOWN."""
        with closing(self._conn()) as c:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute("SELECT op_id FROM ops WHERE state = 'INTENT'").fetchall()
            c.execute("UPDATE ops SET state = 'UNKNOWN', detail = 'recovered after restart', updated_at = ? WHERE state = 'INTENT'", (utc_now(),))
            c.execute("COMMIT")
        return [self.get(r["op_id"]) for r in rows]

    def unresolved(self) -> list:
        with closing(self._conn()) as c:
            return [self._row(r) for r in c.execute("SELECT * FROM ops WHERE state IN ('INTENT','UNKNOWN')")]

    def mark_tainted(self, session_id: str) -> None:
        with closing(self._conn()) as c:
            c.execute("INSERT OR IGNORE INTO tainted VALUES (?)", (session_id,))

    def is_tainted(self, session_id: str) -> bool:
        with closing(self._conn()) as c:
            return c.execute("SELECT 1 FROM tainted WHERE session_id = ?", (session_id,)).fetchone() is not None

    def reconcile(self, op_id: str, lookup: Callable[[str], Optional[dict]]) -> str:
        op = self.get(op_id)
        if op is None or op["state"] != "UNKNOWN":
            raise ValueError("only an UNKNOWN op can be reconciled")
        try:
            row = lookup(op_id)
        except (SinkUnreachable, ConnectionError, TimeoutError, OSError):
            return "UNKNOWN"
        if row is not None:
            self.finish(op_id, "DONE", "reconciled: effect found in the sink")
            return "DONE"
        self.finish(op_id, "FAILED", "NOT_FOUND in the sink; a retry needs a new approval")
        return "NOT_FOUND"
