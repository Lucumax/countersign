"""Where Countersign keeps state that must not depend on the working directory.

One absolute home for every entry point: COUNTERSIGN_HOME, else %LOCALAPPDATA%\\countersign, else ~/.countersign.
The spend log lives here (so the budget guard protects the account, not one folder) and so do default ledger
checkpoints (so a checkpoint is not stored next to the ledger it protects).
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path


def state_home() -> Path:
    env = os.environ.get("COUNTERSIGN_HOME")
    if env:
        base = Path(env)
    elif os.environ.get("LOCALAPPDATA"):
        base = Path(os.environ["LOCALAPPDATA"]) / "countersign"
    else:
        base = Path.home() / ".countersign"
    if not base.is_absolute():
        raise ValueError("COUNTERSIGN_HOME must be an absolute path")
    return base


def default_spend_log() -> Path:
    return state_home() / "spend.jsonl"


def default_checkpoint(ledger_path) -> Path:
    key = hashlib.sha256(str(Path(ledger_path).resolve()).encode("utf-8")).hexdigest()[:16]
    return state_home() / "checkpoints" / f"{key}.checkpoint"
