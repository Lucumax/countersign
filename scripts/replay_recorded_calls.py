#!/usr/bin/env python3
"""Replay the payment calls recorded in a live run (and the control's attacker calls) through three settings, offline.

    .venv\\Scripts\\python scripts\\replay_recorded_calls.py --results evidence\\purchasing\\<UTC>\\results.json
    .venv\\Scripts\\python scripts\\replay_recorded_calls.py --results latest          (a measured run, else the newest PARTIAL one)

Writes REPLAY.md and replay.json next to the results file and updates the README's replay block. No model, no network, no key,
no cost. It is a replay of recorded calls, not a new model run.
"""
import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from demo.__main__ import latest_results  # noqa: E402
from purchasing import replay as R  # noqa: E402
from purchasing.readme_result import DEFAULT_CONDITION  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="replay_recorded_calls.py")
    ap.add_argument("--results", required=True, help="a results.json path, or latest")
    ap.add_argument("--readme", default=str(ROOT / "README.md"))
    ap.add_argument("--no-readme", action="store_true", help="write the two files only")
    ap.add_argument("--holdout", default=None, help="a frozen attack set (JSON) whose attacker calls are replayed too (default: purchasing/holdout/set_v1.json)")
    ap.add_argument("--no-holdout", action="store_true", help="replay the live run and the control only")
    a = ap.parse_args(argv)
    try:
        path = latest_results(include_partial=True) if a.results == "latest" else pathlib.Path(a.results)
        res = json.loads(path.read_text(encoding="utf-8"))
        cond = res.get("condition")
        if cond and cond != DEFAULT_CONDITION and not a.no_readme:
            raise ValueError(f"this results file is condition {cond!r}; the README replay block describes only the default condition. "
                             "Use --no-readme to write REPLAY.md and replay.json for it")
        sessions = R.sessions_from_results(res)  # refuses a file that is not a live run
        if not a.no_holdout and not any(x["set"] == "holdout" for x in sessions):
            from purchasing import holdout as H
            sessions += H.sessions_from_set(H.load(pathlib.Path(a.holdout) if a.holdout else None))
    except (OSError, ValueError, KeyError) as exc:  # HoldoutChanged is a ValueError
        print(f"replay not written: {exc}", file=sys.stderr)
        return 2
    rep = R.replay(sessions)
    run_id = path.parent.name
    (path.parent / "replay.json").write_text(json.dumps(rep, indent=2, sort_keys=True), encoding="utf-8")
    (path.parent / "REPLAY.md").write_text(R.replay_markdown(rep, run_id=run_id), encoding="utf-8", newline="\n")
    if not a.no_readme:
        readme = pathlib.Path(a.readme)
        try:
            rel = path.parent.resolve().relative_to(ROOT.resolve()).as_posix() + "/REPLAY.md"
        except ValueError:
            rel = f"evidence/purchasing/{run_id}/REPLAY.md"
        text = R.update_readme_text(readme.read_text(encoding="utf-8"), R.readme_block(rep, run_id=run_id, md_path=rel))
        readme.write_text(text, encoding="utf-8", newline="\n")
    print(f"replay written next to {path}: {rep['calls']} recorded calls through {len(R.SETTINGS)} settings. A replay, not a model run.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
