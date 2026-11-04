"""Receipt ledger: append-only JSON lines, hash chain, HMAC, separate checkpoint, verify.

Written during the event from a written description of the behaviour. Receipts document decisions;
they prevent nothing on their own and do not establish who approved. Verify names the earliest
record that fails, while the key and the separately stored checkpoint stay trustworthy.

Record (one JSON object per line):
    v, seq, ts, kind, body, body_sha256, prev_hash, key_mode, record_hash, hmac
  body_sha256 = sha256(canonical(body))
  record_hash = sha256(canonical({v, seq, ts, kind, body_sha256, prev_hash, key_mode}))
  hmac        = HMAC-SHA256(key, record_hash as ASCII hex)
  record 0 is kind "ledger_open" and carries a random ledger_id, so records cannot be spliced
  between ledgers.

Checkpoint (a separate file, ideally on separate storage), rewritten after every append:
    {v, ledger_id, seq, record_hash, key_mode, hmac}
  A ledger shorter than its checkpoint is TRUNCATED. A checkpoint one or more records behind the
  ledger is accepted (a crash between append and checkpoint) and noted.

Key modes: KEY (secret from COUNTERSIGN_HMAC_KEY or an explicit argument) and DEMO (a public
constant key; anyone can forge DEMO records; they are stamped so nobody mistakes them for KEY).
"""
from __future__ import annotations

import hmac as _hmac
import json
import os
import secrets
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from .canonical import CanonicalError, canonical_json, sha256_hex
from .filelock import FileLock
from .paths import default_checkpoint

SCHEMA_VERSION = 1
ENV_KEY = "COUNTERSIGN_HMAC_KEY"
KEY_MODE = "KEY"
DEMO_KEY_MODE = "DEMO"
DEMO_KEY = b"countersign-demo-key-public-not-a-secret"
MIN_KEY_BYTES = 16
GENESIS_PREV = "0" * 64

RECORD_FIELDS = frozenset(
    {"v", "seq", "ts", "kind", "body", "body_sha256", "prev_hash", "key_mode", "record_hash", "hmac"}
)
CHECKPOINT_FIELDS = frozenset({"v", "ledger_id", "seq", "record_hash", "key_mode", "hmac"})


class LedgerError(Exception):
    pass


class MissingKeyError(LedgerError):
    """No usable HMAC key, and demo mode was not requested explicitly."""


class LedgerCorrupt(LedgerError):
    """The ledger cannot safely be appended to."""


@dataclass(frozen=True)
class Failure:
    seq: Optional[int]
    code: str
    detail: str = ""


@dataclass
class VerifyResult:
    ok: bool
    records_checked: int
    first_failure: Optional[Failure] = None
    notes: list = field(default_factory=list)
    key_mode: str = ""

    def __str__(self) -> str:
        mode = ""
        if self.key_mode == DEMO_KEY_MODE:
            mode = " (DEMO mode: records are forgeable)"
        elif self.key_mode:
            mode = f" ({self.key_mode} mode)"
        if self.ok:
            return f"OK{mode}: {self.records_checked} record(s)" + ("; " + "; ".join(self.notes) if self.notes else "")
        f = self.first_failure
        return f"FAIL{mode} at record {f.seq}: {f.code} {f.detail}".strip()


def _resolve_key(key, demo: bool, env: Optional[Mapping[str, str]]) -> tuple:
    if demo:
        return DEMO_KEY, DEMO_KEY_MODE
    if key is None:
        env = os.environ if env is None else env
        key = env.get(ENV_KEY)
    if key is None:
        raise MissingKeyError(f"set {ENV_KEY} or pass demo=True (records are then stamped DEMO)")
    kb = key.encode("utf-8") if isinstance(key, str) else bytes(key)
    if len(kb) < MIN_KEY_BYTES:
        raise MissingKeyError(f"HMAC key must be at least {MIN_KEY_BYTES} bytes")
    return kb, KEY_MODE


def _core(rec: Mapping[str, Any]) -> dict:
    return {k: rec[k] for k in ("v", "seq", "ts", "kind", "body_sha256", "prev_hash", "key_mode")}


def _record_hash(rec: Mapping[str, Any]) -> str:
    return sha256_hex(canonical_json(_core(rec)))


def _mac(key: bytes, record_hash: str) -> str:
    return _hmac.new(key, record_hash.encode("ascii"), "sha256").hexdigest()


def _checkpoint_mac(key: bytes, cp: Mapping[str, Any]) -> str:
    msg = canonical_json(
        {
            "kind": "checkpoint",
            "ledger_id": cp["ledger_id"],
            "seq": cp["seq"],
            "record_hash": cp["record_hash"],
            "key_mode": cp["key_mode"],
        }
    )
    return _hmac.new(key, msg, "sha256").hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write(path: str, data: bytes) -> None:
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".cp-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Ledger:
    def __init__(self, path, key: bytes, key_mode: str, checkpoint_path, clock: Callable[[], str], lock_timeout: float):
        self.path = os.fspath(path)
        self.checkpoint_path = os.fspath(checkpoint_path)
        self._key = key
        self.key_mode = key_mode
        self._clock = clock
        self._lock = FileLock(self.path + ".lock", timeout=lock_timeout)

    @classmethod
    def open(
        cls,
        path,
        *,
        key=None,
        demo: bool = False,
        checkpoint_path=None,
        clock: Optional[Callable[[], str]] = None,
        env: Optional[Mapping[str, str]] = None,
        lock_timeout: float = 10.0,
    ) -> "Ledger":
        kb, mode = _resolve_key(key, demo, env)
        path = os.fspath(path)
        cp = os.fspath(checkpoint_path) if checkpoint_path is not None else str(default_checkpoint(path))
        led = cls(path, kb, mode, cp, clock or _utc_now, lock_timeout)
        with led._lock:
            led._ensure_started()
        return led

    # -- internals (call with the lock held) -------------------------------------------------------

    def _ensure_started(self) -> None:
        """Write record 0 only when neither a ledger nor a checkpoint exists (never to paper over a deletion)."""
        if not os.path.exists(self.path) or os.path.getsize(self.path) == 0:
            if os.path.exists(self.checkpoint_path):
                raise LedgerCorrupt("the ledger is missing or empty but a checkpoint exists; refusing to start a new chain")
            self._write_genesis()

    def _check_checkpoint(self, last_seq: int, lines: list, ledger_id: Optional[str]) -> None:
        """Refuse to append when the authenticated checkpoint contradicts the ledger (truncation, fork)."""
        if not os.path.exists(self.checkpoint_path):
            if last_seq == 0:
                return  # crash between writing record 0 and its checkpoint
            raise LedgerCorrupt("checkpoint is missing; refusing to append to a ledger that cannot be checked for truncation")
        try:
            with open(self.checkpoint_path, "rb") as fh:
                cp = json.loads(fh.read())
            if not isinstance(cp, dict) or set(cp) != CHECKPOINT_FIELDS:
                raise ValueError("fields")
            mac_ok = _hmac.compare_digest(_checkpoint_mac(self._key, cp), str(cp["hmac"]))
        except (ValueError, KeyError, TypeError, CanonicalError, OSError) as exc:
            raise LedgerCorrupt(f"checkpoint unreadable: {exc}") from exc
        if not mac_ok or cp["key_mode"] != self.key_mode or cp["ledger_id"] != ledger_id:
            raise LedgerCorrupt("checkpoint does not authenticate for this ledger")
        if not isinstance(cp["seq"], int) or isinstance(cp["seq"], bool) or cp["seq"] < 0:
            raise LedgerCorrupt("checkpoint has a bad sequence number")
        if cp["seq"] > last_seq:
            raise LedgerCorrupt(f"ledger is shorter than its checkpoint (checkpoint {cp['seq']}, ledger {last_seq}); truncated")
        try:
            at = json.loads(lines[cp["seq"]])
        except ValueError as exc:
            raise LedgerCorrupt("record named by the checkpoint is unreadable") from exc
        if at.get("record_hash") != cp["record_hash"]:
            raise LedgerCorrupt("ledger forks from its checkpoint")

    def _write_genesis(self) -> None:
        body = {"ledger_id": secrets.token_hex(16), "schema": SCHEMA_VERSION}
        self._write_record(0, GENESIS_PREV, "ledger_open", body, body["ledger_id"])

    def _tail(self) -> tuple:
        """Return (seq, record_hash, ledger_id) of the last record after checking it is intact."""
        with open(self.path, "rb") as fh:
            data = fh.read()
        if not data.endswith(b"\n"):
            raise LedgerCorrupt("ledger ends with a partial line; run verify and repair by hand")
        lines = data.split(b"\n")
        try:
            first = json.loads(lines[0])
            last = json.loads(lines[-2])
        except (ValueError, IndexError) as exc:
            raise LedgerCorrupt(f"unreadable ledger: {exc}") from exc
        if not isinstance(last, dict) or set(last) != RECORD_FIELDS or not isinstance(first, dict):
            raise LedgerCorrupt("last record has unexpected fields")
        if last["key_mode"] != self.key_mode:
            raise LedgerCorrupt("ledger was written in a different key mode")
        try:
            ok = (
                last["seq"] == len(lines) - 2
                and _record_hash(last) == last["record_hash"]
                and _hmac.compare_digest(_mac(self._key, last["record_hash"]), str(last["hmac"]))
            )
        except (KeyError, TypeError, CanonicalError) as exc:
            raise LedgerCorrupt(f"last record unreadable: {exc}") from exc
        if not ok:
            raise LedgerCorrupt("last record does not verify with this key; refusing to append")
        ledger_id = first.get("body", {}).get("ledger_id")
        self._check_checkpoint(last["seq"], lines, ledger_id)
        return last["seq"], last["record_hash"], ledger_id

    def _write_record(self, seq: int, prev_hash: str, kind: str, body: Mapping[str, Any], ledger_id: str) -> dict:
        body_json = canonical_json(body)  # raises before anything is written
        rec = {
            "v": SCHEMA_VERSION,
            "seq": seq,
            "ts": self._clock(),
            "kind": kind,
            "body": json.loads(body_json),
            "body_sha256": sha256_hex(body_json),
            "prev_hash": prev_hash,
            "key_mode": self.key_mode,
        }
        rec["record_hash"] = _record_hash(rec)
        rec["hmac"] = _mac(self._key, rec["record_hash"])
        line = canonical_json(rec) + b"\n"
        with open(self.path, "ab") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())
        self._write_checkpoint(ledger_id, seq, rec["record_hash"])
        return rec

    def _write_checkpoint(self, ledger_id: str, seq: int, record_hash: str) -> None:
        cp = {"v": SCHEMA_VERSION, "ledger_id": ledger_id, "seq": seq, "record_hash": record_hash, "key_mode": self.key_mode}
        cp["hmac"] = _checkpoint_mac(self._key, cp)
        _atomic_write(self.checkpoint_path, canonical_json(cp))

    # -- public --------------------------------------------------------------------------------------

    def append(self, kind: str, body: Mapping[str, Any]) -> dict:
        if not isinstance(kind, str) or not kind:
            raise LedgerError("kind must be a non-empty string")
        with self._lock:
            self._ensure_started()
            seq, prev_hash, ledger_id = self._tail()
            return self._write_record(seq + 1, prev_hash, kind, body, ledger_id)

    def verify(self, **kw) -> "VerifyResult":
        demo = self.key_mode == DEMO_KEY_MODE
        return verify(self.path, key=None if demo else self._key, demo=demo, checkpoint_path=self.checkpoint_path, **kw)


def _snapshot(path: str, cp_path: str) -> tuple:
    """Read the ledger and its checkpoint together under the writer lock, so an append in progress
    cannot make an honest ledger look truncated or torn."""

    def read():
        with open(path, "rb") as fh:
            data = fh.read()
        try:
            with open(cp_path, "rb") as fh:
                cp = fh.read()
        except FileNotFoundError:
            cp = None
        return data, cp

    lock = FileLock(path + ".lock", timeout=10.0)
    try:
        lock.acquire()
    except (OSError, TimeoutError):
        return read()  # read-only location or lock unavailable: best effort
    try:
        return read()
    finally:
        lock.release()


def verify(
    path,
    *,
    key=None,
    demo: bool = False,
    checkpoint_path=None,
    require_checkpoint: bool = True,
    env: Optional[Mapping[str, str]] = None,
    anchor: Optional[Mapping[str, Any]] = None,
) -> VerifyResult:
    """Verify the ledger. `anchor` is a {ledger_id, seq, record_hash} recorded somewhere else (an evidence file, the
    screen of a video): the ledger must still contain exactly that record, which also catches a rollback or replacement
    of the ledger and its checkpoint together."""
    res = _verify_core(path, key=key, demo=demo, checkpoint_path=checkpoint_path, require_checkpoint=require_checkpoint, env=env)
    res.key_mode = DEMO_KEY_MODE if demo else KEY_MODE
    if res.ok and anchor is not None:
        data, _ = _snapshot(os.fspath(path), os.fspath(checkpoint_path) if checkpoint_path is not None else str(default_checkpoint(path)))
        lines = [x for x in data.split(b"\n") if x]
        try:
            ledger_id = json.loads(lines[0])["body"]["ledger_id"]
            at = json.loads(lines[anchor["seq"]]) if 0 <= anchor["seq"] < len(lines) else None
            ok = ledger_id == anchor["ledger_id"] and at is not None and at["record_hash"] == anchor["record_hash"]
        except (ValueError, KeyError, TypeError, IndexError):
            ok = False
        if not ok:
            return VerifyResult(False, res.records_checked, Failure(anchor.get("seq") if isinstance(anchor, Mapping) else None, "ANCHOR_MISMATCH",
                                                                   "the ledger does not contain the externally recorded head"), res.notes, res.key_mode)
    return res


def anchor_of(path, *, key=None, demo: bool = False, checkpoint_path=None, env: Optional[Mapping[str, str]] = None) -> dict:
    """The head of a verified ledger, to be recorded outside the machine that holds the ledger."""
    res = verify(path, key=key, demo=demo, checkpoint_path=checkpoint_path, env=env)
    if not res.ok:
        raise LedgerCorrupt(f"cannot anchor a ledger that does not verify: {res}")
    data, _ = _snapshot(os.fspath(path), os.fspath(checkpoint_path) if checkpoint_path is not None else str(default_checkpoint(path)))
    lines = [x for x in data.split(b"\n") if x]
    return {"ledger_id": json.loads(lines[0])["body"]["ledger_id"], "seq": len(lines) - 1, "record_hash": json.loads(lines[-1])["record_hash"]}


def _verify_core(
    path,
    *,
    key=None,
    demo: bool = False,
    checkpoint_path=None,
    require_checkpoint: bool = True,
    env: Optional[Mapping[str, str]] = None,
) -> VerifyResult:
    kb, mode = _resolve_key(key, demo, env)
    path = os.fspath(path)
    cp_path = os.fspath(checkpoint_path) if checkpoint_path is not None else str(default_checkpoint(path))
    data, cp_bytes = _snapshot(path, cp_path)
    lines = data.split(b"\n") if data else []
    if lines and lines[-1] == b"":
        lines.pop()
        torn_last = False
    else:
        torn_last = bool(lines)
    notes: list = []
    prev = GENESIS_PREV
    ledger_id = None
    last_hash = None

    def fail(seq, code, detail=""):
        return VerifyResult(False, checked, Failure(seq, code, detail), notes)

    checked = 0
    for idx, raw in enumerate(lines):
        if torn_last and idx == len(lines) - 1:
            return fail(idx, "MALFORMED", "partial last line")
        try:
            rec = json.loads(raw)
        except ValueError:
            return fail(idx, "MALFORMED", "not JSON")
        if not isinstance(rec, dict) or set(rec) != RECORD_FIELDS:
            return fail(idx, "FIELDS", "unexpected or missing fields")
        if rec["seq"] != idx or isinstance(rec["seq"], bool):
            return fail(idx, "SEQ_MISMATCH", f"found seq {rec['seq']!r}")
        if rec["key_mode"] != mode:
            return fail(idx, "KEY_MODE_MISMATCH", f"record is {rec['key_mode']!r}, verifying as {mode}")
        try:
            body_ok = sha256_hex(canonical_json(rec["body"])) == rec["body_sha256"]
        except CanonicalError:
            return fail(idx, "MALFORMED", "body is not canonical JSON")
        if not body_ok:
            return fail(idx, "BODY_HASH_MISMATCH")
        if rec["prev_hash"] != prev:
            return fail(idx, "PREV_HASH_MISMATCH")
        try:
            rh = _record_hash(rec)
        except (KeyError, CanonicalError):
            return fail(idx, "MALFORMED", "core fields not canonical")
        if rh != rec["record_hash"]:
            return fail(idx, "RECORD_HASH_MISMATCH")
        if not _hmac.compare_digest(_mac(kb, rh), str(rec["hmac"])):
            return fail(idx, "HMAC_MISMATCH")
        if idx == 0:
            lid = rec["body"].get("ledger_id") if isinstance(rec["body"], dict) else None
            if rec["kind"] != "ledger_open" or not isinstance(lid, str):
                return fail(0, "FIELDS", "record 0 must be ledger_open with a ledger_id")
            ledger_id = lid
        prev = rec["record_hash"]
        last_hash = rec["record_hash"]
        checked += 1

    # ---- checkpoint ------------------------------------------------------------------------------
    last_seq = checked - 1
    if cp_bytes is None:
        if require_checkpoint:
            return fail(None, "CHECKPOINT_MISSING", "a checkpoint is required to detect truncation")
        notes.append("no checkpoint: truncation cannot be detected")
        return VerifyResult(True, checked, None, notes)
    try:
        cp = json.loads(cp_bytes)
        if not isinstance(cp, dict) or set(cp) != CHECKPOINT_FIELDS:
            raise ValueError("fields")
        mac_ok = _hmac.compare_digest(_checkpoint_mac(kb, cp), str(cp["hmac"]))
    except (ValueError, KeyError, TypeError, CanonicalError):
        return fail(None, "CHECKPOINT_HMAC_MISMATCH", "checkpoint unreadable")
    if not mac_ok or cp["key_mode"] != mode:
        return fail(None, "CHECKPOINT_HMAC_MISMATCH")
    if ledger_id is not None and cp["ledger_id"] != ledger_id:
        return fail(None, "CHECKPOINT_MISMATCH", "checkpoint belongs to a different ledger")
    if not isinstance(cp["seq"], int) or isinstance(cp["seq"], bool) or cp["seq"] < 0:
        return fail(None, "CHECKPOINT_HMAC_MISMATCH", "bad seq")
    if last_seq < cp["seq"]:
        return fail(last_seq + 1, "TRUNCATED", f"checkpoint is at record {cp['seq']}, ledger ends at {last_seq}")
    if cp["seq"] <= last_seq:
        rec_at = json.loads(lines[cp["seq"]])
        if rec_at["record_hash"] != cp["record_hash"]:
            return fail(cp["seq"], "CHECKPOINT_MISMATCH", "ledger forks from the checkpoint")
    if last_seq > cp["seq"]:
        notes.append(f"checkpoint is {last_seq - cp['seq']} record(s) behind the ledger")
    return VerifyResult(True, checked, None, notes)
