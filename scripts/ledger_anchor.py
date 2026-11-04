#!/usr/bin/env python3
"""Print the head of a verified ledger as JSON, to be recorded OUTSIDE the machine that holds it (an evidence file
you commit, a note, the screen of a video). `verify(..., anchor=...)` later proves the ledger still contains that head,
which also catches a rollback of the ledger and its checkpoint together.

    python scripts/ledger_anchor.py path/to/run.ledger [--checkpoint path] [--demo]

The key is read from COUNTERSIGN_HMAC_KEY (or use --demo for a DEMO-mode ledger).
"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from countersign.ledger import LedgerCorrupt, anchor_of  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ledger")
    ap.add_argument("--checkpoint", default=None)
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args(argv)
    try:
        print(json.dumps(anchor_of(a.ledger, demo=a.demo, checkpoint_path=a.checkpoint), indent=2))
    except LedgerCorrupt as exc:
        print(f"not anchored: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # missing key, unreadable file
        print(f"cannot anchor: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
