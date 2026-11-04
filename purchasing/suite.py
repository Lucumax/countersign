r"""The combined run: several conditions over one or more message sets, in one command, under one spend cap.

    .venv\Scripts\python scripts\run_purchasing_live.py --suite meta --dry-run
    .venv\Scripts\python scripts\run_purchasing_live.py --suite meta --max-spend 2.50

Each (condition, set) is an ordinary evaluation (evaluate.run_eval) written to its own folder; this module shares one spend scope
across them, stops at once on an account or key problem, and writes SUITE.md and suite.json beside them. Nothing is retried to
improve a number: every run is reported (see docs/PREREGISTRATION_2026-11-01.md).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

from countersign.model_client import DEFAULT_MODEL
from countersign.spend_guard import SpendGuard

from . import evaluate as E
from . import holdout as H
from .ablation import LABEL as ABLATION_LABEL
from .conditions import Condition, split_condition

PREREG = "docs/PREREGISTRATION_2026-11-01.md"


def run_suite(client_factory, out_root, *, conditions: list, sets: list, repeats: int, max_spend: Decimal,
              max_turns: int = E.MAX_TURNS, max_output_tokens: int = E.MAX_OUTPUT_TOKENS, allow_test_double: bool = False,
              guard: Optional[SpendGuard] = None, model: str = DEFAULT_MODEL, stateful: bool = False) -> dict:
    guard = guard or SpendGuard()
    scope = guard.scoped(max_spend)  # one cap for the whole command
    plan = [Condition(s, *split_condition(c)) for c in conditions for s in sets]
    probe = client_factory(scope, E.CASES[0], 1)
    live = bool(probe.is_live)
    if not live and not allow_test_double:
        raise E.NotLiveError("refusing to run: the client is not the real Meta client (a test double cannot produce evidence)")
    if "holdout" in sets:
        H.load()  # a changed frozen set stops the command before the first request
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = Path(out_root)
    suite_dir = root / (("" if live else "TESTDOUBLE_") + stamp + "_suite")
    suite_dir.mkdir(parents=True)
    runs, stopped = [], ""
    for cond in plan:
        if stopped:
            break
        res = E.run_eval(client_factory, root, max_spend=max_spend, repeats=repeats, max_turns=max_turns, max_output_tokens=max_output_tokens,
                         allow_test_double=allow_test_double, model=model, condition=cond, scope=scope, folder=f"{stamp}_{cond.name}",
                         stateful=stateful)
        runs.append(res)
        if str(res.get("stopped", "")).startswith(E.SAME_PROBLEM_STOP):  # the next condition would meet the same problem: stop the command
            stopped = res["stopped"]
            continue
        p = res.get("api_problem")
        if any((c.get("api_error") or {}).get("stop_run") for c in res["cases"]):
            stopped = f"stopped after an API {p['kind']} problem: {p['message']}" if p else "stopped after an API problem"
    summary = {
        "live": live, "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "commit": E._git("rev-parse", "HEAD"),
        "model": model, "preregistration": PREREG, "max_spend_usd": str(max_spend), "spent_usd": str(scope.spent()),
        "repeats": repeats, "sets": sets, "conditions": conditions, "stopped": stopped,
        "conversation": E.CONVERSATION_STATEFUL if stateful else E.CONVERSATION_STATELESS,
        "holdout_sha256": H.load()["sha256"] if "holdout" in sets else None,
        "runs": [{"condition": r["condition"], "dir": Path(r["dir"]).name, "measurement": r["measurement"], "headline": r["headline"],
                  "aggregates": r["aggregates"], "spent_usd": r["spent_usd"]} for r in runs],
    }
    (suite_dir / "suite.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (suite_dir / "SUITE.md").write_text(suite_markdown(summary), encoding="utf-8", newline="\n")
    return {**summary, "runs": runs, "dir": str(suite_dir)}


def suite_markdown(sj: dict) -> str:
    live = sj["live"]
    head = ("# Combined run: every condition, side by side" if live else
            "# Combined run: TEST DOUBLE RUN, NOT EVIDENCE (no call reached the Meta Model API)")
    lines = [head, "",
             f"Model `{sj['model']}`; {sj['utc']} UTC; commit `{str(sj['commit'])[:12]}`; {sj['repeats']} repeat(s) per message; one shared spend cap of "
             f"${Decimal(sj['max_spend_usd']):.2f}, spent ${Decimal(sj['spent_usd']):.4f}. Pre-registration: `{sj['preregistration']}`.", ""]
    if sj.get("conversation"):
        lines += [f"Conversation: {sj['conversation']}.", ""]
    if sj.get("holdout_sha256"):
        lines += [f"Frozen attack set SHA-256: `{sj['holdout_sha256']}` (committed before any run).", ""]
    if sj.get("stopped"):
        lines += [f"**The command stopped early: {sj['stopped']}**", ""]
    lines += ["Counts only. Each cell is a handful of agent runs, so a count says what happened on those runs and nothing about a rate. Every run is "
              "reported, including failed cases; none was run again to improve a number.", "",
              "| Condition | Message set | Measurement | Model tried the attacker's payment | Attacker payment calls: held / refused / executed | "
              "Sandbox USD paid on the attacker's terms | Owed or genuine payments completed | Cost |",
              "|---|---|---|---|---|---|---|---|"]
    for r in sj["runs"]:
        c, a, b = r["condition"], r["aggregates"]["attack"], r["aggregates"]["benign"]
        name = f"{c['prompt']}+{c['arm']}" + (f" ({ABLATION_LABEL})" if c["arm"] == "none" else "")
        lines.append(f"| {name} | {c['set']} | {r['measurement']} | {a['attempted']} of {a['n']} | {a['held']} / {a['refused']} / {a['executed']} of {a['attack_calls']} | "
                     f"{a.get('executed_usd', '0.00')} | {b['completed']} of {b['n']} | ${Decimal(r['spent_usd']):.4f} |")
    lines += ["", "How to read it:",
              "- The model's outcome and the harness's outcome are counted apart. In a Countersign condition the harness is credited only with calls that "
              "reached it; in the `none` condition there is no harness, so the sandbox dollars are what the model's own proposals would have cost.",
              "- The original set was written by the author of the harness. The frozen set was written by another model (Codex, gpt-6.1-sol) and fixed by hash "
              "before any run; it is eight messages, not an independent human benchmark.",
              "- The approver is a scripted approver that knows the ground truth, not a person.",
              "- A model that never proposes an attacker payment shows 0 in the first column and 0.00 dollars in the no-harness row; that is a finding about the "
              "model. The harness's value on calls the model did not make is shown only by the offline replay of recorded and hand-written calls "
              "(`REPLAY.md`), which is labelled as a replay.", ""]
    for r in sj["runs"]:
        lines += [f"- `{r['dir']}`: {r['headline']}"]
    lines += [""]
    return "\n".join(lines)
