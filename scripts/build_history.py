#!/usr/bin/env python3
"""Write docs/BUILD_HISTORY.md: every commit of this repository's history, oldest first, with its date and subject.

    .venv\\Scripts\\python scripts\\build_history.py

The public copy of this repository is exported with a fresh history; this file keeps the record of what was built
when. Run it right before an export and commit the result. Its own commit is the one commit it cannot list.
"""
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load_reword(path):
    """Optional: a JSON list of [regex, replacement] pairs applied to each commit subject (a subject that was written while the
    work was in progress can be reworded to say what changed). Dates, order and the commits are never changed."""
    if not path:
        return []
    return [(p, r) for p, r in json.loads(pathlib.Path(path).read_text(encoding="utf-8"))]


def reword(subject: str, rules) -> str:
    for pattern, repl in rules:
        subject = re.sub(pattern, repl, subject)
    return subject


def main() -> int:
    rules = load_reword(sys.argv[sys.argv.index("--reword") + 1] if "--reword" in sys.argv else None)
    out = subprocess.run(["git", "log", "--reverse", "--date=format:%Y-%m-%d %H:%M %z", "--format=%ad\t%s"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip().splitlines()
    head = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    rows = []
    for line in out:
        when, subject = line.split("\t", 1)
        rows.append(f"| {when} | {reword(subject, rules).replace('|', '/')} |")
    text = "\n".join([
        "# Build history",
        "",
        f"Every commit of the working repository, oldest first, up to commit `{head}` ({len(rows)} commits). Dates are the "
        "author's local time with the UTC offset. The event's build window was October 27 to November 4, 2026. "
        "\"Tests first ... (red)\" commits add failing tests before the commit that makes them pass."
        + (" A few subjects are reworded to say what changed; dates and order are as committed." if rules else ""),
        "",
        "| When | What |",
        "|---|---|",
        *rows,
        "",
    ])
    (ROOT / "docs" / "BUILD_HISTORY.md").write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote docs/BUILD_HISTORY.md ({len(rows)} commits, up to {head})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
