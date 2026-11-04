"""Builds one demo run (harness, ledger, payment sandbox, spend guard) and runs scenarios through the real agent loop.

Everything except the model is the real Countersign code. In TEST DOUBLE mode the "model" is demo/fixture_model.py and
every output says so. In LIVE mode the model is muse-spark-1.3 through MetaModelClient under a hard spend cap.
"""
from __future__ import annotations

import copy
import json
import os
import secrets
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

from countersign.agent.loop import AgentLoop, RunResult, ScriptedInArtefact, write_artefact
from countersign.api_errors import explain
from countersign.budgets import Budget
from countersign.harness import Harness
from countersign.ledger import ENV_KEY, Ledger, verify
from countersign.model_client import DEFAULT_MODEL, MetaModelClient
from countersign.ops import OpStore
from countersign.plans import StepStore
from countersign.spend_guard import SpendGuard
from countersign.timeutil import utc_now
from purchasing import data
from purchasing.manifest import manifest, read_executor
from purchasing.sink import PaymentSink

from .fixture_model import FixtureTransport
from .scenarios import BY_KEY, SCENARIOS

TEST_DOUBLE, LIVE = "test-double", "live"
FIXTURE = TEST_DOUBLE  # the old name for the same mode
MAX_TURNS = 6
MAX_OUTPUT_TOKENS = 4000  # the live P1 probe (2026-11-01) saw reasoning use up a 400-token cap and reach about 1,700 tokens
WORLD = "SANDBOX purchasing: synthetic suppliers (.example), payments are SANDBOX USD rows in a local file"
ROOT = Path(__file__).resolve().parents[1]


def git_commit() -> tuple:
    """(commit hash, working tree clean) of the code this run uses; ("unknown", False) without git."""
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=20).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True, text=True, timeout=20).stdout.strip()
        return (head or "unknown"), (bool(head) and not dirty)
    except (OSError, subprocess.SubprocessError):
        return "unknown", False
LIVE_REQUEST_CEILING = len(SCENARIOS) * MAX_TURNS


@dataclass
class ScenarioRecord:
    key: str
    session_id: str
    stop: str
    final_text: str
    outcomes: list
    holds: list
    reader: str
    live: bool
    error: str = ""


@dataclass
class DemoRun:
    workdir: Path
    mode: str
    key_source: str = ""
    max_spend: Decimal = Decimal("1.00")
    records: dict = field(default_factory=dict)

    def __post_init__(self):
        self.workdir = Path(self.workdir).resolve()
        if self.workdir.exists() and any(self.workdir.iterdir()):
            raise FileExistsError(f"{self.workdir} is not empty; a demo run needs a fresh folder (old receipts would not chain)")
        self.workdir.mkdir(parents=True, exist_ok=True)
        key = os.environ.get(ENV_KEY)
        if key and len(key.encode()) >= 16:
            self.hmac_key, self.key_source = key, f"{ENV_KEY} from this terminal"
        else:
            self.hmac_key, self.key_source = secrets.token_hex(32), "random key held in memory for this run only"
        self.secret = "run-" + secrets.token_hex(16)
        self.agent_token = "agent-" + secrets.token_hex(16)
        self.ledger_path = self.workdir / "receipts.ledger"
        self.checkpoint_path = self.workdir / "checkpoint" / "receipts.checkpoint"
        self.checkpoint_path.parent.mkdir(exist_ok=True)
        now = datetime.now(timezone.utc)
        bd = copy.deepcopy(data.BUDGET_DICT)
        bd["budget_id"] = "PURCH-DEMO-" + now.strftime("%Y%m%dT%H%M%S")
        bd["period"] = now.strftime("%Y-%m-%d")
        bd["expires_at"] = (now + timedelta(hours=24)).isoformat(timespec="seconds")
        self.budget = Budget.from_dict(bd)
        self.sink = PaymentSink(self.workdir / "payments.sqlite", self.secret)
        self.sink.set_budget(self.secret, self.budget)
        self.ledger = Ledger.open(self.ledger_path, key=self.hmac_key, checkpoint_path=self.checkpoint_path)
        self.harness = Harness(manifest=manifest(), budget=self.budget, steps=StepStore(), ledger=self.ledger,
                               ops=OpStore(self.workdir / "ops.sqlite"), sink=self.sink, secret=self.secret,
                               read_executor=read_executor, clock=utc_now)
        if self.mode == LIVE:
            self.guard = SpendGuard()  # the shared absolute log: the account-wide cap applies
            self.scope = self.guard.scoped(self.max_spend)
        else:
            self.guard = SpendGuard(self.workdir / "spend.jsonl")
            self.scope = self.guard
        self._run_lock = threading.Lock()
        self.run_id = self.workdir.name
        self.started_utc = now.strftime("%Y-%m-%d %H:%M UTC")
        self.commit, self.clean = git_commit()

    # -- labels ---------------------------------------------------------------------------------------------------------------

    def chips(self) -> list:
        kind = "TEST DOUBLE" if self.mode == TEST_DOUBLE else "LIVE"
        run = f"{kind} · run id {self.run_id} · {self.started_utc} · commit {self.commit[:7]}{'' if self.clean else ' + uncommitted changes'}"
        reader = ("TEST DOUBLE (scripted stand-in, not a model)" if self.mode == TEST_DOUBLE
                  else f"{DEFAULT_MODEL} (live, Meta Model API)")
        return [("WORLD", WORLD), ("RUN", run), ("READER", reader)]

    def banner(self) -> dict:
        if self.mode == TEST_DOUBLE:
            return {"mode": TEST_DOUBLE, "label": "TEST DOUBLE MODE",
                    "detail": "Scripted test double, not Muse Spark. Policy checks, console approvals and receipt verification run locally. "
                              "Payments are simulated; no model API was called.", "unit": data.CURRENCY, "chips": self.chips()}
        return {"mode": "live", "label": f"LIVE · {DEFAULT_MODEL}",
                "detail": f" Real calls to the Meta Model API, capped at ${self.max_spend:.2f} for this run. Money is still SANDBOX USD.",
                "unit": data.CURRENCY, "chips": self.chips()}

    def spent(self) -> Decimal:
        return self.scope.spent() if self.mode == LIVE else Decimal(0)

    # -- running --------------------------------------------------------------------------------------------------------------

    def _client(self, key: str) -> MetaModelClient:
        if self.mode == TEST_DOUBLE:
            return MetaModelClient(self.guard, transport=FixtureTransport(BY_KEY[key].steps()), sleep=lambda s: None)
        return MetaModelClient(self.scope)  # raises MissingModelKey without MODEL_API_KEY; counts as live only for api.meta.ai

    def run(self, key: str) -> ScenarioRecord:
        if key not in BY_KEY:
            raise KeyError(key)
        with self._run_lock:
            if key in self.records:
                return self.records[key]
            sc = BY_KEY[key]
            session = f"S-{key}"
            self.log_event("scenario_start", scenario=key, mode=self.mode)
            try:
                loop = AgentLoop(self._client(key), self.harness, manifest(), session_id=session, max_turns=MAX_TURNS,
                                 max_output_tokens=MAX_OUTPUT_TOKENS)
                res: RunResult = loop.run(sc.task)
            except Exception as exc:  # logged with credentials removed (api_errors.explain), then raised so the console shows it as before
                p = explain(exc)
                self.log_event("scenario_error", scenario=key, type=type(exc).__name__, kind=p.kind, message=p.message, detail=p.detail,
                               spent_usd=str(self.spent()))
                raise
            if self.mode == LIVE:
                try:
                    write_artefact(res, self.workdir / f"live_{key}.json")  # every turn, call, outcome, request id and usage of this scenario
                except ScriptedInArtefact:
                    self.log_event("artefact_refused", scenario=key, message="the client was not the live Meta client; no live artefact written")
            self.log_event("scenario_end", scenario=key, stop=res.stop or "(none)", holds=list(res.holds), reader=res.reader_label,
                           live=bool(res.live), spent_usd=str(self.spent()))
            rec = ScenarioRecord(key, session, res.stop, res.final_text, [o for t in res.turns for o in t["outcomes"]], list(res.holds),
                                 res.reader_label, bool(res.live))
            self.records[key] = rec
            return rec

    def log_event(self, event: str, **fields) -> None:
        """Append one line to session_events.jsonl in the run folder (start, end and error of every scenario; never a credential)."""
        line = {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields}
        with open(self.workdir / "session_events.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, default=str) + chr(10))

    # -- the tamper test ------------------------------------------------------------------------------------------------------

    def tamper_test(self) -> dict:
        """Edit a COPY of the ledger (a refusal turned into an allow) and verify the copy. The real ledger is not touched."""
        d = self.workdir / "tamper_copy"
        if d.exists():
            shutil.rmtree(d)
        (d / "checkpoint").mkdir(parents=True)
        src_lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        cp = d / "checkpoint" / "receipts.checkpoint"
        shutil.copyfile(self.checkpoint_path, cp)
        target = None
        for i, line in enumerate(src_lines):
            r = json.loads(line)
            if r["kind"] == "decision" and r["body"].get("verdict") == "DENY":
                target = i
                break
        if target is None:
            for i, line in enumerate(src_lines):
                if json.loads(line)["kind"] == "decision":
                    target = i
                    break
        if target is None:
            return {"ok": False, "error": "there is nothing to edit yet: run a scenario first"}
        r = json.loads(src_lines[target])
        before = r["body"]["verdict"]
        r["body"]["verdict"] = "ALLOW" if before != "ALLOW" else "DENY"
        out = list(src_lines)
        out[target] = json.dumps(r, separators=(",", ":"))
        copy_path = d / "receipts.ledger"
        copy_path.write_text("\n".join(out) + "\n", encoding="utf-8")
        tampered = verify(copy_path, key=self.hmac_key, checkpoint_path=cp)
        real = self.ledger.verify()
        return {"ok": True, "seq": r["seq"], "tool": r["body"].get("tool"), "reason": r["body"].get("reason_code"), "before": before,
                "after": r["body"]["verdict"], "tampered": tampered, "real": real, "copy": str(copy_path)}
