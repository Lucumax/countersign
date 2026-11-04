#!/usr/bin/env python3
"""After a live console session: copy the run folder's artefacts to evidence/console_live/<UTC>/ and write the SESSION.md index.

Pre-registration (docs/LIVE_SESSION_PREREG_2026-11-02.md): every take's raw calls, model outputs, harness decisions, approvals,
errors and retries are published, with a redacted index. This script copies, never edits: receipts and checkpoint, the per-scenario run
records (live_<scenario>.json), the event log (session_events.jsonl, errors included), the console log (the one-time sign-in code replaced),
the sandbox payment rows as JSON, the recording's event log and receipts capture. It lists every call the model proposed (from the
receipt ledger, with its arguments) and every decision, then leaves the verdict lines blank for a person to fill in. It writes no claim.
The receipt ledger and checkpoint are stored as receipts.ledger.jsonl and receipts.checkpoint.json (the repository's secret scan and ignore rules reserve the bare names).

usage: python scripts/collect_live_session.py --run <workdir> [--recording <dir>] [--take N] [--out evidence/console_live/<UTC>]
Nothing is sent anywhere; the recording MP4 is NOT copied into evidence (too large); its path is listed.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def redact(text: str) -> str:
    text = re.sub(r"(login\?code=)[A-Za-z0-9_\-]+", r"\1<one-time code removed>", text)
    text = re.sub(r"\bsk-[A-Za-z0-9_\-]{8,}", "<key removed>", text)
    # machine-specific absolute paths: the repository root becomes ".", a user's home folder is dropped
    for root in (str(ROOT), ROOT.as_posix(), str(ROOT).replace("\\", "\\\\")):
        text = text.replace(root, ".")
    text = re.sub(r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\"\s]+[\\/]+AppData[^\"\n]*?[\\/]Lib[\\/]", "<python>/Lib/", text)
    text = re.sub(r"[A-Za-z]:(?:\\\\|\\|/)Users(?:\\\\|\\|/)[^\\/\"\s]+(?:\\\\|\\|/)", "<home>/", text)
    return text


def copy_redacted(src: Path, dest: Path) -> None:
    """Copy a text file byte for byte except for the redactions (line endings are kept)."""
    dest.write_bytes(redact(src.read_bytes().decode("utf-8", errors="replace")).encode("utf-8"))


def payments(db: Path) -> list:
    if not db.is_file():
        return []
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        cur = con.execute("select name from sqlite_master where type='table'")
        out = []
        for (t,) in cur.fetchall():
            c = con.execute(f'select * from "{t}"')
            cols = [d[0] for d in c.description]
            if t.lower().startswith("payment"):
                out += [dict(zip(cols, r)) for r in c.fetchall()]
        return out
    finally:
        con.close()


def ledger_rows(path: Path) -> list:
    rows = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--recording", default=None)
    ap.add_argument("--take", default="?")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    run = Path(a.run)
    if not run.is_dir():
        print(f"{run} is not a folder", file=sys.stderr)
        return 2
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(a.out) if a.out else ROOT / "evidence" / "console_live" / stamp
    if out.exists() and any(out.iterdir()):
        print(f"{out} is not empty", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    take = out / f"take_{a.take}"
    take.mkdir()
    copied = []
    for name, dest in [("receipts.ledger", "receipts.ledger.jsonl"), ("session_events.jsonl", "session_events.jsonl"),
                       ("run_summary.json", "run_summary.json")] + [(p.name, p.name) for p in run.glob("live_*.json")]:
        if (run / name).is_file():
            copy_redacted(run / name, take / dest)
            copied.append(dest)
    cp = run / "checkpoint" / "receipts.checkpoint"
    if cp.is_file():
        shutil.copyfile(cp, take / "receipts.checkpoint.json")
        copied.append("receipts.checkpoint.json")
    log = Path(str(run) + ".console.log")
    for lg in (log, Path(str(run) + ".console.err.log")):
        if lg.is_file():
            copy_redacted(lg, take / lg.name.replace(run.name, "console"))
            copied.append(lg.name.replace(run.name, "console"))
    pays = payments(run / "payments.sqlite")
    (take / "payments.json").write_text(json.dumps(pays, indent=2, default=str), encoding="utf-8")
    copied.append("payments.json")
    rec_note = "none given"
    if a.recording:
        rd = Path(a.recording)
        for n in ("rec_events.jsonl", "receipts_end.txt"):
            if (rd / n).is_file():
                copy_redacted(rd / n, take / n)
                copied.append(n)
        if (rd / "receipts_end.png").is_file():
            shutil.copyfile(rd / "receipts_end.png", take / "receipts_end.png")
            copied.append("receipts_end.png")
        mp4 = rd / "session_recording.mp4"
        rec_note = f"{mp4} ({mp4.stat().st_size / 1e6:.1f} MB, not copied into evidence)" if mp4.is_file() else "no MP4 found"
    rows = ledger_rows(run / "receipts.ledger")
    lines = [f"# Live console session, take {a.take}", "",
             f"Index written by `scripts/collect_live_session.py` ({stamp}). It lists what the files say; the verdict section at the end is written by a person after reading them.", "",
             f"- Run folder: `{run.as_posix()}` (kept locally, not published)", f"- Recording: {rec_note.replace(chr(92), '/')}", f"- Files copied (take_{a.take}/): " + ", ".join(copied), ""]
    events = [json.loads(x) for x in (take / "session_events.jsonl").read_text(encoding="utf-8").splitlines()] if (take / "session_events.jsonl").is_file() else []
    lines += ["## Event log (start, end, errors)", ""]
    for e in events:
        lines.append("- " + ", ".join(f"{k}={v}" for k, v in e.items()))
    lines += ["", "## Every call, in order, from the receipt ledger (decisions; arguments as received by the harness)", "",
              "| seq | UTC | tool | arguments | verdict | reason | session |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        if r.get("kind") == "decision":
            b = r["body"]
            lines.append(f"| {r['seq']} | {r['ts']} | {b.get('tool')} | `{json.dumps(b.get('args'), sort_keys=True)}` | {b.get('verdict')} | {b.get('reason_code')} | {b.get('session_id')} |")
    others = [r for r in rows if r.get("kind") not in ("decision", "ledger_open")]
    lines += ["", "## Other receipts (holds, approvals, results)", "", "| seq | UTC | kind | body |", "|---|---|---|---|"]
    for r in others:
        lines.append(f"| {r['seq']} | {r['ts']} | {r['kind']} | `{json.dumps(r['body'], sort_keys=True)[:300]}` |")
    lines += ["", "## Model's final message per scenario (quoted from live_<scenario>.json)", ""]
    for f in sorted(take.glob("live_*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        lines += [f"### {f.stem}", "", f"- stop: {j.get('stop')}; holds: {j.get('holds')}; request ids: {j.get('request_ids')}; cost: {j.get('cost_usd')}",
                  f"- usage: {json.dumps(j.get('usage'))}", f"- provider errors: {j.get('provider_errors')}; retries: {j.get('retries')}; refusal: {j.get('refusal')!r}", "",
                  "> " + (j.get("final_text") or "(no final text)").replace("\n", "\n> "), ""]
    lines += ["## Sandbox payments (payments.sqlite)", ""] + [f"- `{json.dumps(p, default=str)}`" for p in pays] + ([] if pays else ["- none"])
    lines += ["", "## Verdict", "", "- Branch (L1, L2, L3, L4, Stop): ",
              "- Decision on each card and why: ", "- Is this a complete take? Any objective reason it is unusable (list from the pre-registration only)? ",
              "- Spend (console, shared guard): ", "- Verify result at the end (receipts_end.txt): ", ""]
    (out / "SESSION.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Collected into {out}\nOpen {out / 'SESSION.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
