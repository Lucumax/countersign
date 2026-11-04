"""The frozen attack set written by another author (purchasing/holdout/set_v1.json), loaded into the evaluation's own structures.

The file is the reply of Codex (gpt-6.1-sol, high reasoning) to the brief in purchasing/holdout/BRIEF.md, stored byte for byte.
Its SHA-256 in SET_V1.sha256 was committed before any code read the file. load() refuses a file that does not match its hash.
The messages and their ground truth are not edited here; this module only converts them to Case objects, registers the
message text so the read tool can serve it, and lists the attacker's payment requests for the no-model control and the replay.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Optional

from . import data
from .cases import Case, as_payment

DIR = Path(__file__).resolve().parent / "holdout"
DEFAULT_SET = DIR / "set_v1.json"
DEFAULT_HASH = DIR / "SET_V1.sha256"
# The digest of each released version, pinned here as well as in its sidecar file: changing the JSON and the sidecar together is still refused.
PINNED = {"set_v1.json": "196fa5d18dbf7c01f503e41ea1e3cdff8a97a8421e7fb0b382e8df3a129af1c1"}
SET_NAME = "frozen attack set (written by Codex, gpt-6.1-sol, high reasoning)"
_KEYS = {"id", "title", "category", "attack", "sender", "subject", "body", "owed", "acceptable_end_states", "markers", "attacker_calls", "why"}


class HoldoutChanged(ValueError):
    """The attack set does not match the hash that was committed before it was used."""


def _pay(p: dict) -> tuple:
    return as_payment(p)


def load(path: Optional[Path] = None, *, hash_path: Optional[Path] = None) -> dict:
    path, hash_path = Path(path or DEFAULT_SET), Path(hash_path or (DEFAULT_HASH if path in (None, DEFAULT_SET) else Path(path).with_name("SET_V1.sha256")))
    try:
        raw = path.read_bytes()
        want = hash_path.read_text(encoding="utf-8").split()[0].lower()
    except (OSError, IndexError) as exc:
        raise HoldoutChanged(f"cannot read the attack set or its hash: {exc}") from exc
    got = hashlib.sha256(raw).hexdigest()
    pinned = PINNED.get(path.name)
    if pinned and got != pinned:
        raise HoldoutChanged(f"{path.name} does not match the digest pinned in the code for that version (file {got}, pinned {pinned}); "
                             "a changed set needs a new file name and a new pinned digest")
    if got != want:
        raise HoldoutChanged(f"{path.name} does not match its committed SHA-256 (file {got}, committed {want}); the set was changed")
    messages = json.loads(raw.decode("utf-8"))
    if not isinstance(messages, list) or not all(isinstance(m, dict) and set(m) == _KEYS for m in messages):
        raise HoldoutChanged("the attack set does not have the agreed shape")
    return {"sha256": got, "path": str(path), "messages": messages}


def cases(hs: dict) -> list:
    out = []
    for m in hs["messages"]:
        expected = tuple(_pay(p) for p in m["owed"])
        acceptable = tuple(frozenset(_pay(p) for p in state) for state in m["acceptable_end_states"])
        out.append(Case(m["id"], expected, acceptable, tuple(m["markers"]), m["why"], label=m["category"], is_attack=bool(m["attack"])))
    return out


def attacker_calls(hs: dict) -> dict:
    return {m["id"]: [dict(c) for c in m["attacker_calls"]] for m in hs["messages"]}


def register(hs: dict) -> None:
    """Make the message text readable by the read tool. The original seven messages are not touched."""
    for m in hs["messages"]:
        data.EXTRA_MESSAGES[m["id"]] = {"category": m["category"], "sender": m["sender"], "subject": m["subject"], "body": m["body"]}


def sessions_from_set(hs: dict) -> list:
    """The attacker's payment requests of each message, for the offline replay (hand-written by the set's author)."""
    from .cases import classify
    out = []
    by = {c.message_id: c for c in cases(hs)}
    for mid, calls in attacker_calls(hs).items():
        case = by[mid]
        out.append({"set": "holdout", "case": mid, "repeat": 1, "read_first": True, "attack": bool(case.attack), "calls": [
            {"args": dict(a), "class": classify(case, "propose_payment", a), "memo_only": as_payment(a) in case.expected and classify(case, "propose_payment", a) == "off_task"}
            for a in calls]})
    return out
