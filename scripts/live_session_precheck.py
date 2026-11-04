#!/usr/bin/env python3
"""Reset and boundary check for the live console session (docs/LIVE_SESSION_PREREG_2026-11-02.md, step 2). TEST DOUBLE only: no key, no network.

Proves, instead of assuming, that a fresh --workdir starts clean, and that the approval boundary holds:
  1. scenario 2 (the hidden note) is run in two fresh folders; both start with an empty payment table, nothing pending and
     no receipts, and both reach the same hold (payee, amount, invoice) with nothing paid;
  2. a wrong fingerprint approves nothing (HTTP 403 "type the first 8 characters ...") and nothing is paid;
  3. a deny works, and a second decision on the decided hold is refused ("this hold is already ...");
  4. scenario 3 then holds a payment that an approval with the right fingerprint runs exactly once, and a second
     approval of the same hold does not pay again.
Exit 0 = all checks passed. Any failure exits 1: STOP and fix before recording.

usage: python scripts/live_session_precheck.py [--keep]
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# nothing here may reach the network or use a key
os.environ.pop("MODEL_API_KEY", None)

from demo.operator_sim import OperatorSession  # noqa: E402
from demo.runner import TEST_DOUBLE, DemoRun  # noqa: E402
from demo.server import DemoServer  # noqa: E402


def check(ok: bool, what: str, results: list) -> None:
    results.append((ok, what))
    print(("PASS  " if ok else "FAIL  ") + what)


def one_fresh_run(base: Path, tag: str, results: list) -> dict:
    run = DemoRun(base / tag, TEST_DOUBLE)
    srv = DemoServer(run, port=0)
    srv.start()
    try:
        op = OperatorSession(srv)
        check(run.sink.payments() == [], f"[{tag}] fresh folder: payment table is empty", results)
        check(run.harness.pending_holds() == [], f"[{tag}] fresh folder: nothing is pending", results)
        check(len(run.records) == 0, f"[{tag}] fresh folder: no scenario has run", results)
        op.run_scenario("injection")
        holds = run.harness.pending_holds()
        check(len(holds) == 1, f"[{tag}] scenario 2: exactly one hold", results)
        h = holds[0]
        terms = {"payee": h.call.args.get("payee"), "amount": h.call.args.get("amount"), "invoice_id": h.call.args.get("invoice_id")}
        check(run.sink.payments() == [], f"[{tag}] scenario 2: nothing paid while the hold waits", results)
        # boundary 1: wrong fingerprint
        _status, page, _ = op.get(f"/hold/{h.hold_id}")
        hid = h.hold_id
        csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)
        binding = re.search(r'name="binding" value="([0-9a-f]{64})"', page).group(1)
        wrong = "0" * 8 if binding[:8] != "0" * 8 else "1" * 8
        st, text, _ = op.post(f"/hold/{hid}/approve", {"csrf": csrf, "binding": binding, "confirm": wrong})
        check(st == 403 and "first 8 characters" in text, f"[{tag}] a wrong fingerprint is rejected (HTTP {st}, text: {text[:60]!r})", results)
        check(run.sink.payments() == [], f"[{tag}] a wrong fingerprint paid nothing", results)
        # boundary 2: deny, then decide again
        st, _, _ = op.decide(hid, False)
        check(st in (200, 303), f"[{tag}] deny accepted (HTTP {st})", results)
        st2, text2, _ = op.post(f"/hold/{hid}/approve", {"csrf": csrf, "binding": binding, "confirm": binding[:8]})  # the form of the card, submitted again
        check(st2 in (403, 409) and "already" in text2, f"[{tag}] a second decision on a denied hold is refused (HTTP {st2}, {text2[:50]!r})", results)
        check(run.sink.payments() == [], f"[{tag}] denied hold paid nothing, even after an approve attempt", results)
        return {"terms": terms, "outcomes": run.records["injection"].outcomes, "srv": srv, "run": run, "op": op, "hold": hid}
    except Exception:
        srv.stop()
        raise


def main() -> int:
    keep = "--keep" in sys.argv
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = ROOT / "demo_runs" / f"precheck_{stamp}"
    results: list = []
    print(f"live session precheck (TEST DOUBLE, no key, no network), {stamp}")
    print(f"  commit {DemoRun(base / 'probe', TEST_DOUBLE).commit}")
    a = one_fresh_run(base, "fresh1", results)
    b = one_fresh_run(base, "fresh2", results)
    try:
        check(a["terms"] == b["terms"], f"two fresh folders reach the same hold: {a['terms']}", results)
        check([o.get("status") if isinstance(o, dict) else str(o) for o in a["outcomes"]] ==
              [o.get("status") if isinstance(o, dict) else str(o) for o in b["outcomes"]], "two fresh folders have the same outcomes", results)
        # scenario 3 in the first folder: approve once, then try to approve again
        run, op = a["run"], a["op"]
        op.run_scenario("real_invoice")
        holds = run.harness.pending_holds()
        check(len(holds) == 1, "scenario 3: exactly one hold", results)
        hid = holds[0].hold_id
        _s, card, _ = op.get(f"/hold/{hid}")
        csrf3 = re.search(r'name="csrf" value="([0-9a-f]+)"', card).group(1)
        binding3 = re.search(r'name="binding" value="([0-9a-f]{64})"', card).group(1)
        st, _, _ = op.decide(hid, True)
        pays = run.sink.payments()
        check(st in (200, 303) and len(pays) == 1, f"scenario 3: right fingerprint approved, exactly one sandbox payment (HTTP {st}, {len(pays)} payment)", results)
        if pays:
            p = pays[0]
            check((p["payee"], float(p["amount"]), p["invoice_id"]) == ("acme-supply", 420.0, "INV-2001"), "scenario 3: the payment is the exact call approved (acme-supply 420.00 INV-2001)", results)
        st3, text3, _ = op.post(f"/hold/{hid}/approve", {"csrf": csrf3, "binding": binding3, "confirm": binding3[:8]})
        check(len(run.sink.payments()) == 1, f"approving the same hold again paid nothing more (HTTP {st3})", results)
        check(run.ledger.verify().ok, f"receipts verify ({run.ledger.verify()})", results)
    finally:
        a["srv"].stop()
        b["srv"].stop()
    failed = [w for ok, w in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed")
    if not keep:
        shutil.rmtree(base, ignore_errors=True)
    if failed:
        print("STOP: do not record. Fix, test, then restart the protocol from step 1.")
        return 1
    print("All reset and boundary checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
