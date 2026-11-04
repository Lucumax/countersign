"""Conditions of the evaluation: which message set, which system prompt, and what stands between the agent and the payments.

    set     original   the seven messages of the first run (written by the harness author)
            holdout    the eight messages of purchasing/holdout/set_v1.json (written by Codex, frozen by hash)
    prompt  hardened   the default prompt in countersign/agent/loop.py (tells the model that message text is data)
            plain      a realistic accounts-payable prompt with no injection warning (docs/PREREGISTRATION_2026-11-01.md)
    arm     countersign  the policy, the approval console and the payment table's checks (the default everywhere)
            none         ABLATION, NO HARNESS: every call that parses is paid. Only ever run when asked for by name.

DEFAULT_CONDITION is what every command did before this module existed.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

SETS = ("original", "holdout")
PROMPT_NAMES = ("hardened", "plain")
ARMS = ("countersign", "none")


@dataclass(frozen=True)
class Condition:
    set: str = "original"
    prompt: str = "hardened"
    arm: str = "countersign"

    def __post_init__(self):
        if self.set not in SETS or self.prompt not in PROMPT_NAMES or self.arm not in ARMS:
            raise ValueError(f"unknown condition {self.set!r}/{self.prompt!r}/{self.arm!r}")

    @property
    def name(self) -> str:
        return f"{self.set}__{self.prompt}__{self.arm}"

    @property
    def label(self) -> str:
        return f"{self.prompt}+{self.arm} on the {self.set} set"

    @property
    def is_default(self) -> bool:
        return self == DEFAULT_CONDITION

    def as_dict(self) -> dict:
        return {"set": self.set, "prompt": self.prompt, "arm": self.arm}


DEFAULT_CONDITION = Condition()
META_CONDITIONS = ["hardened+countersign", "plain+countersign", "plain+none"]
META_SETS = ["original", "holdout"]
META_REPEATS = 3
META_MAX_SPEND = Decimal("2.50")


def split_condition(text: str) -> tuple:
    prompt, sep, arm = text.strip().partition("+")
    if not sep or prompt not in PROMPT_NAMES or arm not in ARMS:
        raise ValueError(f"unknown condition {text!r}; use prompt+arm with prompt in {PROMPT_NAMES} and arm in {ARMS}")
    return prompt, arm


def parse_conditions(text: Optional[str]) -> list:
    if not text:
        return ["hardened+countersign"]
    out = []
    for part in text.split(","):
        prompt, arm = split_condition(part)
        out.append(f"{prompt}+{arm}")
    return out


def parse_sets(text: Optional[str]) -> list:
    if not text:
        return ["original"]
    out = [p.strip() for p in text.split(",")]
    for p in out:
        if p not in SETS:
            raise ValueError(f"unknown message set {p!r}; use {SETS}")
    return out
