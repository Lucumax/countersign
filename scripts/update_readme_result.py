#!/usr/bin/env python3
"""Put a live purchasing evaluation into the README's "Measured result" block and status row.

    .venv\\Scripts\\python scripts\\update_readme_result.py --results latest
    .venv\\Scripts\\python scripts\\update_readme_result.py --results evidence\\purchasing\\<UTC>\\results.json

Refuses a test-double run, a partial run and a run that measured nothing. Every number comes from the file.

A PARTIAL live run (some cases failed with an API error) is recorded only on the explicit path:

    .venv\\Scripts\\python scripts\\update_readme_result.py --results evidence\\purchasing\\<UTC>\\results.json --allow-partial --fix-commit <SHA>

The block then carries the PARTIAL label, the exact denominators, the cause of each failed case and that commit.
"""
import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from demo.__main__ import latest_results  # noqa: E402
from purchasing.readme_result import NotMeasured, update  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="update_readme_result.py")
    ap.add_argument("--results", required=True, help="a results.json path, or latest (the newest measured live run)")
    ap.add_argument("--allow-partial", action="store_true", help="record a PARTIAL live run, labelled PARTIAL (needs --fix-commit)")
    ap.add_argument("--fix-commit", default="", help="SHA of the commit that fixes the cause of the failed case(s)")
    ap.add_argument("--readme", default=str(ROOT / "README.md"))
    a = ap.parse_args(argv)
    try:
        path = latest_results(include_partial=a.allow_partial) if a.results == "latest" else pathlib.Path(a.results)
        update(pathlib.Path(a.readme), path, repo_root=ROOT, allow_partial=a.allow_partial, fixing_commit=a.fix_commit)
    except (FileNotFoundError, NotMeasured, ValueError) as exc:
        print(f"README not changed: {exc}", file=sys.stderr)
        return 2
    print(f"README updated from {path}. Check the block, then commit README.md with the evidence folder.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
