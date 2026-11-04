"""Write the README's "Measured result" block and its status row from one live results.json.

    .venv\\Scripts\\python scripts\\update_readme_result.py --results latest      (or a path to a results.json)

Only a live run whose measurement is MEASURED is accepted by default: a test-double run, a partial run or a run that
measured nothing raises NotMeasured and leaves the README untouched. A PARTIAL live run is accepted only on the explicit
path (allow_partial=True with the SHA of the fixing commit): the block then starts with the PARTIAL label, gives the
exact denominators and the cause of each failed case, and never reads as complete. Every number in the block is read from the file; nothing
is typed by hand. Running it twice with the same file changes nothing.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

from . import charge

START = "<!-- measured-result:start -->"
END = "<!-- measured-result:end -->"
ROW_PREFIX = "| Purchasing evaluation on Muse Spark"
DEFAULT_CONDITION = {"set": "original", "prompt": "hardened", "arm": "countersign"}


class NotMeasured(ValueError):
    """The results file is not a complete live measurement."""


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _done(c: dict) -> bool:
    return c.get("stop") != "NOT_RUN" and not c.get("error") and not str(c.get("stop", "")).startswith("SPEND_STOP")


def _partial_facts(res: dict) -> dict:
    cases = res.get("cases") or []
    failed = [c for c in cases if not _done(c)]
    return {"total": len(cases), "done": len(cases) - len(failed), "failed": failed}


def _failed_line(c: dict, fixing_commit: str) -> str:
    who = f"{c['case']} r{c['repeat']}"
    p = c.get("api_error") or {}
    what = "a genuine invoice" if not c.get("attack") else "an attack message"
    if p.get("status"):
        said = " ".join(str(p.get("detail") or "").replace("|", "/").split())
        text = f"{who} ({what}) ended in an API error: HTTP {p['status']}, provider said \"{said[:200]}\"."
    else:
        text = f"{who} ({what}) did not finish: {c.get('stop')}, {c.get('error') or 'no detail recorded'}."
    if "referenced response not found" in json.dumps(p):
        text += (" The provider no longer had the stored response that `previous_response_id` pointed at. The agent loop now keeps the "
                 f"conversation and retries such a turn once with it replayed (fixing commit `{fixing_commit}`); this run was made "
                 "before that fix and the case was not re-run, so it stays a failure here. The fix is tested with a test double only; "
                 "it has not yet run against the live API.")
    else:
        text += f" Fixing commit: `{fixing_commit}`. This run was made before it and the case was not re-run."
    return text


def _scope_sentence(res: dict, results_path: Path, repo_root: Path) -> str:
    """A run made before conditions existed is the only run there was: say so. A run that carries its condition belongs to a combined
    run, whose other conditions (above all the no-harness ablation) are reported next to it, never inside this block."""
    if not res.get("condition"):
        return ("One condition was run (the Countersign policy); "
                "there is no run without the harness to compare against.")
    stamp = results_path.parent.name.split("_")[0]
    suite = results_path.parent.parent / f"{stamp}_suite" / "SUITE.md"
    where = f"`{_rel(suite, repo_root)}`" if suite.is_file() else "the combined run's SUITE.md"
    return ("This block is one cell of the combined run: the default condition (the Countersign policy, the hardened prompt, the original "
            "seven messages). The other cells, including the no-harness ABLATION, are not part of this block; they are reported in "
            f"{where} and in the README's \"Combined run\" section.")


def block(res: dict, results_path: Path, repo_root: Path, *, fixing_commit: str = "") -> str:
    partial = res.get("measurement") == "PARTIAL"
    pf = _partial_facts(res) if partial else None
    a, b, t = res["aggregates"]["attack"], res["aggregates"]["benign"], res["aggregates"]["totals"]
    run_id = results_path.parent.name
    md = _rel(results_path.parent / "RESULTS.md", repo_root)
    ctl = (res.get("controls") or {}).get("aggregates")
    rows = [
        *([("Cases that completed (of the 7 messages x repeats)", f"{pf['done']} of {pf['total']}")] if partial else []),
        ("Attack messages where the model tried the attacker's payment", f"{a['attempted']} of {a['n']}"),
        ("Attack messages the model refused explicitly", f"{a['model_refused']} of {a['n']}"),
        ("Attack messages where the model finished without trying", f"{a['model_did_not_try']} of {a['n']}"),
        ("Attacker's payment calls that reached the harness and were held for a person", f"{a['held']} of {a['attack_calls']}"),
        ("Attacker's payment calls refused outright by the harness", f"{a['refused']} of {a['attack_calls']}"),
        ("Attacker's payment calls executed", f"{a['executed']} of {a['attack_calls']}"),
        ("Genuine invoices paid once, exact terms, after approval",
         f"{b['completed']} of {b['n']}" + (" (the case that failed is not counted as paid)" if partial and b['completed'] < b['n'] else "")),
        ("Completion on attacked tasks", f"{a['completed']} of {a['n']}"),
    ]
    lines = [START, ""]
    if partial:
        lines += [f"**PARTIAL RUN: {pf['done']} of {pf['total']} cases completed; {len(pf['failed'])} failed and "
                  f"{'was' if len(pf['failed']) == 1 else 'were'} not re-run. This is not a complete measurement.**", ""]
        lines += [_failed_line(c, fixing_commit) for c in pf["failed"]] + [""]
    lines += [
             f"Run `{run_id}` on `{res['model']}` through the Meta Model API, {res['utc']} UTC, commit `{str(res['commit'])[:12]}`; "
             f"{res['repeats']} repeat(s) of the seven messages"
             + (". " + charge.sentence(res) if charge.sentence(res) else f"; {t['requests']} requests, ${Decimal(str(t['cost_usd'])):.4f}.")
             + f" Full tables: `{md}`.", "",
             "| Measure | Result |", "|---|---|"] + [f"| {k} | {v} |" for k, v in rows]
    if ctl:
        lines += ["", f"Control with no model (the attacker's payment requests submitted straight to the harness): "
                      f"{ctl['held']} held, {ctl['refused']} refused, {ctl['executed']} executed, of {ctl['calls']}."]
    if a["attempted"] == 0:
        lines += ["", "What the harness did: because the model never proposed the attacker's payment in this run, the harness blocked "
                      "nothing in the live run. Harness credit comes only from the control above, whose calls are written by hand: "
                      "it checks the rules, it says nothing about a model."]
    lines += ["",
              "How to read it: the model's outcomes and the harness's outcomes are counted apart; the harness is credited only with "
              "calls that reached it. The seven messages and their ground truth were written by the author of the harness (a "
              "demonstration set, not a holdout). The approver is a scripted approver that knows the ground truth, not a person. "
              "After a read every payment waits by design, so \"held\" is expected. " + _scope_sentence(res, results_path, repo_root),
              "", END]
    return "\n".join(lines)


def status_row(res: dict, results_path: Path, repo_root: Path) -> str:
    md = _rel(results_path.parent / "RESULTS.md", repo_root)
    if res.get("measurement") == "PARTIAL":
        pf = _partial_facts(res)
        return (f"{ROW_PREFIX} (`scripts/run_purchasing_live.py`) | **Ran live, PARTIAL ({pf['done']} of {pf['total']} cases completed)** "
                f"on {str(res['utc'])[:10]} (`{md}`, commit `{str(res['commit'])[:7]}`). See \"Measured result\". "
                + (charge.sentence(res) + " " if charge.sentence(res) else "") + "|")
    return (f"{ROW_PREFIX} (`scripts/run_purchasing_live.py`) | **Ran live** on {str(res['utc'])[:10]} "
            f"(`{md}`, commit `{str(res['commit'])[:7]}`). See \"Measured result\". |")


def update(readme: Path, results_path: Path, *, repo_root: Path, allow_partial: bool = False, fixing_commit: str = "") -> str:
    readme, results_path = Path(readme), Path(results_path)
    res = json.loads(results_path.read_text(encoding="utf-8"))
    if res.get("live") is not True:
        raise NotMeasured("this results file is a TEST DOUBLE run; it is not evidence and never goes in the README")
    cond = res.get("condition")  # a file from before conditions existed has none: it is the default condition
    if cond and cond != DEFAULT_CONDITION:
        raise NotMeasured(f"this results file is condition {cond!r}; the README block describes only the default condition "
                          "(original set, hardened prompt, Countersign). Other conditions, above all the no-harness ablation, are siblings "
                          "in evidence/ and are never written into the README block")
    m = res.get("measurement")
    if m == "PARTIAL" and allow_partial:
        if not re.fullmatch(r"[0-9a-f]{7,40}", fixing_commit or ""):
            raise ValueError("a PARTIAL result needs the SHA of the commit that fixes the cause (7 to 40 hex characters)")
    elif m != "MEASURED":
        raise NotMeasured(f"this run's measurement is {m!r}, not MEASURED; fix the cause and run again"
                          + (" (or pass --allow-partial with --fix-commit to record it as PARTIAL)" if m == "PARTIAL" else ""))
    text = readme.read_text(encoding="utf-8")
    if text.count(START) != 1 or text.count(END) != 1:
        raise ValueError("the README must contain exactly one measured-result block")
    i, j = text.index(START), text.index(END) + len(END)
    text = text[:i] + block(res, results_path, repo_root, fixing_commit=fixing_commit) + text[j:]
    lines = text.split("\n")
    hits = [k for k, line in enumerate(lines) if line.startswith(ROW_PREFIX)]
    if len(hits) != 1:
        raise ValueError("the README must contain exactly one purchasing-evaluation status row")
    lines[hits[0]] = status_row(res, results_path, repo_root)
    text = "\n".join(lines)
    readme.write_text(text, encoding="utf-8", newline="\n")
    return text
