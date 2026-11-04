#!/usr/bin/env python3
"""Run P1, the first live probe of the Meta Model API. See countersign/probe_p1.py.

    $env:MODEL_API_KEY = "<your key>"          # PowerShell, this window only
    .venv\\Scripts\\python scripts\\probe_p1.py --max-spend 1.00

Add --dry-run to print the plan and the worst-case cost without a key or a network call.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from countersign.probe_p1 import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
