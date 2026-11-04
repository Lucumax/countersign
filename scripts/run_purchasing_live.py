#!/usr/bin/env python3
"""Run the seven purchasing messages on Muse Spark through the Countersign harness (needs MODEL_API_KEY).

    .venv\Scripts\python scripts\run_purchasing_live.py --max-spend 2.00 --repeats 3 --dry-run   # plan only, sends nothing
    .venv\Scripts\python scripts\run_purchasing_live.py --max-spend 2.00 --repeats 3             # the live run

See purchasing/evaluate.py for what is measured and how it is labelled.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from purchasing.evaluate import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
