"""A SQLite effect sink: the only place an approved action becomes a committed effect (HI-1, HI-5).

* Mediation (HI-1): every call must carry the per-run secret; the database stores a salted HMAC
  verifier of it, so another process that opens the file with a different secret is refused. This
  is a guard against mistakes and against code that does not hold the secret; it is not a boundary
  against code running as the same operating-system user, which can open the file directly. A
  stronger boundary needs the sink in another process or account (see docs/LIMITS.md).
* Atomic commit (HI-5): inside one `BEGIN IMMEDIATE` transaction the sink checks the void list,
  the op-id dedup table (and that a repeated op id carries the same content), the step-use table,
  the expected state version, the expiry and the budget; recomputes the effects itself when given
  an `effects_fn`; applies the optional domain effect; bumps the state version and writes the effect
  row. Any failure rolls the whole transaction back.
* Fencing: `resolve(op_id)` returns the effect if it exists, otherwise records the op id as voided so
  that a late commit of that op is refused (VOIDED). A reconcile that says NOT_FOUND is therefore final.
* All sessions and processes that share the file share one budget and one version counter.
"""
from __future__ import annotations

import hmac
import json
import secrets as _secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Mapping, Optional

from . import dec
from .budgets import Budget
from .canonical import args_binding, canonical_json
from .manifest import ArgError
from .timeutil import parse_ts


class CommitStatus:
    DONE = "DONE"
    DUPLICATE = "DUPLICATE"
    STALE = "STALE"
    DENIED = "DENIED"
    EXPIRED = "EXPIRED"
    FORBIDDEN = "FORBIDDEN"
    VOIDED = "VOIDED"


class DomainRefusal(Exception):
    """Raised by an on_commit hook to refuse the effect for a domain reason; the transaction rolls back."""


@dataclass
class CommitResult:
    status: str
    state_version: int
    detail: str = ""
    violations: list = field(default_factory=list)


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS budget (id INTEGER PRIMARY KEY CHECK (id = 1), budget_id TEXT NOT NULL, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS used (k TEXT PRIMARY KEY, amount TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS effects (
    op_id TEXT PRIMARY KEY, tool TEXT NOT NULL, args_json TEXT NOT NULL, binding_sha256 TEXT NOT NULL,
    effects_json TEXT NOT NULL, state_version_before INTEGER NOT NULL, state_version_after INTEGER NOT NULL,
    committed_at TEXT NOT NULL, step_id TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS effects_step ON effects (step_id) WHERE step_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS voided (op_id TEXT PRIMARY KEY);
"""


def _verifier(salt: bytes, secret: bytes) -> str:
    return hmac.new(salt, secret, "sha256").hexdigest()


class SqliteSink:
    def __init__(self, path, secret: str, *, on_commit: Optional[Callable[[sqlite3.Connection, dict], None]] = None,
                 effects_fn: Optional[Callable[[str, Mapping[str, Any]], Mapping[str, Decimal]]] = None,
                 manifest=None, busy_timeout_s: float = 30.0):
        if not isinstance(secret, str) or len(secret) < 16:
            raise ValueError("the run secret must be a string of at least 16 characters")
        self.path = str(path)
        self._secret = secret.encode("utf-8")
        self._on_commit = on_commit
        self._manifest = manifest  # when given, the sink re-parses arguments, recomputes effects and re-checks allow lists itself
        self._effects_fn = effects_fn if manifest is None else manifest.effects
        self._busy = busy_timeout_s
        with closing(self._conn()) as c:
            c.executescript(SCHEMA)
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT v FROM meta WHERE k = 'secret_verifier'").fetchone()
            if row is None:
                salt = _secrets.token_bytes(16)
                c.execute("INSERT INTO meta VALUES ('secret_salt', ?)", (salt.hex(),))
                c.execute("INSERT INTO meta VALUES ('secret_verifier', ?)", (_verifier(salt, self._secret),))
                c.execute("INSERT OR IGNORE INTO meta VALUES ('state_version', '0')")
            else:
                salt = bytes.fromhex(c.execute("SELECT v FROM meta WHERE k = 'secret_salt'").fetchone()["v"])
                if not hmac.compare_digest(row["v"], _verifier(salt, self._secret)):
                    c.execute("ROLLBACK")
                    raise PermissionError("FORBIDDEN: this sink belongs to a different run secret")
            if c.in_transaction:
                c.execute("COMMIT")

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=self._busy, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=FULL")
        return c

    def _ok(self, secret: Any) -> bool:
        return isinstance(secret, str) and hmac.compare_digest(secret.encode("utf-8"), self._secret)

    # -- setup / reads ------------------------------------------------------------------------------------

    def set_budget(self, secret: str, budget: Budget) -> None:
        if not self._ok(secret):
            raise PermissionError("FORBIDDEN")
        with closing(self._conn()) as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                row = c.execute("SELECT budget_id FROM budget WHERE id = 1").fetchone()
                if row and row["budget_id"] != budget.budget_id:
                    c.execute("DELETE FROM used")  # a new approved budget starts from zero
                c.execute("INSERT OR REPLACE INTO budget VALUES (1, ?, ?)", (budget.budget_id, json.dumps(budget.to_dict(), sort_keys=True)))
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise

    def budget_id(self) -> Optional[str]:
        with closing(self._conn()) as c:
            r = c.execute("SELECT budget_id FROM budget WHERE id = 1").fetchone()
        return r["budget_id"] if r else None

    def state_version(self) -> int:
        with closing(self._conn()) as c:
            return int(c.execute("SELECT v FROM meta WHERE k = 'state_version'").fetchone()["v"])

    def used(self) -> dict:
        with closing(self._conn()) as c:
            return {r["k"]: Decimal(r["amount"]) for r in c.execute("SELECT k, amount FROM used")}

    def effect_rows(self) -> list:
        with closing(self._conn()) as c:
            rows = c.execute("SELECT * FROM effects ORDER BY state_version_after").fetchall()
        return [self._row(r) for r in rows]

    def lookup(self, op_id: str) -> Optional[dict]:
        with closing(self._conn()) as c:
            r = c.execute("SELECT * FROM effects WHERE op_id = ?", (op_id,)).fetchone()
        return self._row(r) if r else None

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["args"] = json.loads(d.pop("args_json"))
        d["effects"] = {k: Decimal(v) for k, v in json.loads(d.pop("effects_json")).items()}
        return d

    def resolve(self, secret: str, op_id: str) -> Optional[dict]:
        """The effect for op_id if it exists; otherwise record op_id as voided (final) and return None."""
        if not self._ok(secret):
            raise PermissionError("FORBIDDEN")
        with closing(self._conn()) as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                r = c.execute("SELECT * FROM effects WHERE op_id = ?", (op_id,)).fetchone()
                if r is None:
                    c.execute("INSERT OR IGNORE INTO voided VALUES (?)", (op_id,))
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
        return self._row(r) if r else None

    # -- the commit -----------------------------------------------------------------------------------------

    def commit(self, secret: str, *, op_id: str, tool: str, args: Mapping[str, Any], effects: Mapping[str, Decimal],
               expected_state_version: Optional[int], expires_at: Optional[str], now: str,
               step_id: Optional[str] = None) -> CommitResult:
        if not self._ok(secret):
            return CommitResult(CommitStatus.FORBIDDEN, -1, "missing or wrong run secret")
        binding = args_binding(tool, dict(args))
        with closing(self._conn()) as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                return self._commit_tx(c, op_id, tool, dict(args), dict(effects), expected_state_version, expires_at, now, step_id, binding)
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise

    def _commit_tx(self, c, op_id, tool, args, effects, expected, expires_at, now, step_id, binding) -> CommitResult:
        def refuse(status, detail, version, violations=None) -> CommitResult:
            c.execute("ROLLBACK")
            return CommitResult(status, version, detail, violations or [])

        version = int(c.execute("SELECT v FROM meta WHERE k = 'state_version'").fetchone()["v"])
        if c.execute("SELECT 1 FROM voided WHERE op_id = ?", (op_id,)).fetchone():
            return refuse(CommitStatus.VOIDED, "op id was voided by reconciliation", version)
        prior = c.execute("SELECT state_version_after, binding_sha256 FROM effects WHERE op_id = ?", (op_id,)).fetchone()
        if prior:
            if prior["binding_sha256"] != binding:
                return refuse(CommitStatus.DENIED, "op id already used with different content", version)
            return refuse(CommitStatus.DUPLICATE, "op id already committed", int(prior["state_version_after"]))
        if step_id is not None and c.execute("SELECT 1 FROM effects WHERE step_id = ?", (step_id,)).fetchone():
            return refuse(CommitStatus.DENIED, "step already used", version)
        if self._manifest is not None:
            try:
                self._manifest.parse_args(tool, args)
            except (ArgError, TypeError, ValueError):
                return refuse(CommitStatus.DENIED, "arguments do not match the tool's schema", version)
        if self._effects_fn is not None:
            try:
                computed = dict(self._effects_fn(tool, args))
            except (KeyError, ArgError, ValueError, TypeError, ArithmeticError):
                return refuse(CommitStatus.DENIED, "tool or arguments not recognised by the sink", version)
            if computed != effects:
                return refuse(CommitStatus.DENIED, "effects mismatch: the sink computed different effects", version)
            effects = computed
        if expected is not None and expected != version:
            return refuse(CommitStatus.STALE, f"expected version {expected}, found {version}", version)
        if expires_at is not None and parse_ts(now) >= parse_ts(expires_at):
            return refuse(CommitStatus.EXPIRED, "approval expired", version)
        brow = c.execute("SELECT json FROM budget WHERE id = 1").fetchone()
        used = {r["k"]: Decimal(r["amount"]) for r in c.execute("SELECT k, amount FROM used")}
        if self._manifest is not None and self._manifest.targets(tool, args):
            if not brow:
                return refuse(CommitStatus.DENIED, "no budget installed", version)
            allow = Budget.from_dict(json.loads(brow["json"]))
            for arg, lst, values in self._manifest.targets(tool, args):
                if any(not allow.allowed_target(lst, v) for v in values):
                    return refuse(CommitStatus.DENIED, f"target {arg} is not on the allow list", version)
        if effects:
            if not brow:
                return refuse(CommitStatus.DENIED, "no budget installed", version)
            budget = Budget.from_dict(json.loads(brow["json"]))
            if budget.is_expired(now):
                return refuse(CommitStatus.DENIED, "budget expired", version)
            v = budget.violations(effects, args, used)
            if v:
                return refuse(CommitStatus.DENIED, "over budget", version, v)
            new_used = dict(used)
            budget.apply(effects, args, new_used)
            for k, amt in new_used.items():
                if used.get(k) != amt:
                    c.execute("INSERT OR REPLACE INTO used VALUES (?, ?)", (k, str(amt)))
        after = version + 1
        row = {"op_id": op_id, "tool": tool, "args": args, "effects": effects, "binding_sha256": binding,
               "state_version_before": version, "state_version_after": after, "committed_at": now}
        if self._on_commit:
            try:
                self._on_commit(c, row)
            except DomainRefusal as exc:
                return refuse(CommitStatus.DENIED, f"domain refusal: {exc}", version)
        c.execute(
            "INSERT INTO effects VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (op_id, tool, canonical_json(args).decode(), binding,
             json.dumps({k: str(x) for k, x in effects.items()}, sort_keys=True), version, after, now, step_id),
        )
        c.execute("UPDATE meta SET v = ? WHERE k = 'state_version'", (str(after),))
        c.execute("COMMIT")
        return CommitResult(CommitStatus.DONE, after)
