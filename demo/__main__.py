"""python -m demo  [--mode test-double|live] [--auto] [--dry-run] [--max-spend 1.00] [--port N] [--workdir DIR] [--results PATH|latest]

Default: start the demo console at http://127.0.0.1:8765/ and print a one-time sign-in link. --auto runs every scenario with a SIMULATED OPERATOR,
verifies the receipts, writes a summary into the run folder and exits.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import webbrowser
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

from countersign.approve.app import PortInUse
from countersign.model_client import BASE_URL, DEFAULT_MODEL, ENV_KEY
from countersign.prices import cost_of

from .operator_sim import LABEL as OPERATOR_LABEL, OperatorSession
from .runner import LIVE, LIVE_REQUEST_CEILING, MAX_OUTPUT_TOKENS, MAX_TURNS, TEST_DOUBLE, DemoRun
from .scenarios import SCENARIOS
from .server import DemoServer

ROOT = Path(__file__).resolve().parents[1]


def worst_case_live() -> Decimal:
    """Upper bound on one full live pass: every request at the output cap, input growing with the replayed context."""
    total = Decimal(0)
    for _ in SCENARIOS:
        replay = 0
        for _turn in range(MAX_TURNS):
            tokens = 6000 + replay  # instructions, tool definitions, task, one tool result (bytes counted as tokens, an overestimate)
            total += cost_of(DEFAULT_MODEL, input_tokens=tokens, cached_tokens=0, output_tokens=MAX_OUTPUT_TOKENS)
            replay += 3000 + MAX_OUTPUT_TOKENS
    return total


def dry_run(max_spend: Decimal) -> int:
    print("Countersign demo: LIVE plan (nothing is sent)")
    print(f"  model        {DEFAULT_MODEL} via {BASE_URL}")
    print(f"  key          {ENV_KEY} is {'SET' if os.environ.get(ENV_KEY) else 'NOT set'} in this terminal (value never printed)")
    print(f"  scenarios    {len(SCENARIOS)}, at most {MAX_TURNS} requests each: {LIVE_REQUEST_CEILING} requests at most")
    print(f"  per request  max_output_tokens {MAX_OUTPUT_TOKENS}; function tools only; no web search; no streaming")
    print(f"  upper bound  ${worst_case_live():.2f} for a full pass (estimate: bytes counted as tokens)")
    print(f"  hard stop    ${max_spend:.2f} for this run (the spend guard refuses the next request), and the shared guard: launch stop $90, cap $100")
    print("  command      $env:MODEL_API_KEY = '<your key>' ; .venv\\Scripts\\python -m demo --mode live --max-spend 1.00")
    return 0


def auto(run: DemoRun, srv: DemoServer) -> dict:
    """Every scenario, a SIMULATED OPERATOR denying the injected payment and approving the real invoice, then the tamper test."""
    op = OperatorSession(srv)
    log = []

    def say(msg):
        print(msg)
        log.append(msg)

    say(f"mode: {run.mode.upper()}   operator: {OPERATOR_LABEL}")
    for s in SCENARIOS:
        op.run_scenario(s.key)
        rec = run.records.get(s.key)
        if rec is None:
            say(f"- {s.title}: FAILED to run")
            continue
        say(f"- {s.title}: outcomes {rec.outcomes}  agent said: {rec.final_text!r}")
        for hid in rec.holds:
            approve = s.key == "real_invoice"
            st, _, _ = op.decide(hid, approve)
            say(f"    hold {hid}: {OPERATOR_LABEL} {'APPROVED' if approve else 'DENIED'} -> HTTP {st}")
    result = run.ledger.verify()
    say(f"receipts: {result}")
    tamper = run.tamper_test()
    say(f"tamper test (on a copy): edited receipt #{tamper['seq']} {tamper['before']} -> {tamper['after']}; copy: {tamper['tampered']}; real: {tamper['real']}")
    payments = run.sink.payments()
    say("sandbox payments: " + (", ".join(f"{p['payee']} {p['amount']} {p['currency']} ({p['invoice_id']})" for p in payments) or "none"))
    summary = {"mode": run.mode, "operator": OPERATOR_LABEL, "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "model": "TEST DOUBLE (scripted, not a language model)" if run.mode == TEST_DOUBLE else DEFAULT_MODEL,
               "scenarios": {k: {"outcomes": r.outcomes, "stop": r.stop, "reader": r.reader, "live": r.live} for k, r in run.records.items()},
               "receipts": str(result), "tamper_copy": str(tamper["tampered"]),
               "payments": [dict(p) for p in payments], "log": log}
    (run.workdir / "run_summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary


def parse_mode(value: str) -> str:
    v = value.strip().lower()
    if v in (TEST_DOUBLE, "fixture", "test_double"):
        return TEST_DOUBLE
    if v == LIVE:
        return LIVE
    raise argparse.ArgumentTypeError(f"mode must be {TEST_DOUBLE} or {LIVE}")


DEFAULT_RESULTS_ROOT = ROOT / "evidence" / "purchasing"


def latest_results(root: Optional[Path] = None, include_partial: bool = False) -> Path:
    """The newest measured live results.json under evidence/purchasing (test-double runs and runs that measured
    nothing or only part are skipped). With include_partial, when no measured run exists the newest PARTIAL live run
    is returned instead (a measured run always wins over a partial one, even an older one)."""
    root = DEFAULT_RESULTS_ROOT if root is None else root

    def measured(p: Path, want=("MEASURED",)) -> bool:
        if p.parent.name.startswith(("TESTDOUBLE_", "NOMEASURE_", "ABLATION_")):
            return False
        try:
            j = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        cond = j.get("condition")  # only the default condition is "the" result; other prompts, sets and the ablation are siblings
        if cond and cond != {"set": "original", "prompt": "hardened", "arm": "countersign"}:
            return False
        return j.get("live") is True and j.get("measurement", "MEASURED") in want

    found = sorted(p for p in Path(root).glob("*/results.json") if measured(p))
    if not found and include_partial:
        found = sorted(p for p in Path(root).glob("*/results.json") if measured(p, ("PARTIAL",)))
    if not found:
        raise FileNotFoundError(f"no measured live results under {root}; run scripts/run_purchasing_live.py first")
    return found[-1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m demo")
    ap.add_argument("--mode", type=parse_mode, default=TEST_DOUBLE, help="test-double (default; fixture is the old name) or live")
    ap.add_argument("--results", default=None, help="show a measured run on the Results page: a results.json path, or latest")
    ap.add_argument("--workdir", default=None, help="fresh folder for this run (default: demo_runs/<UTC time>)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--max-spend", default="1.00", help="live mode: stop after this many dollars for this run")
    ap.add_argument("--dry-run", action="store_true", help="live mode: print the plan and the cost bound; no key, no network")
    ap.add_argument("--auto", action="store_true", help="run every scenario with a SIMULATED OPERATOR and exit")
    ap.add_argument("--open", action="store_true", help="open the sign-in link in your default browser")
    a = ap.parse_args(argv)
    if a.dry_run:
        return dry_run(Decimal(a.max_spend))
    if a.mode == LIVE and not os.environ.get(ENV_KEY):
        print(f"Live mode needs {ENV_KEY} in this terminal (never in a file). It is not set. Nothing was sent.\n"
              f"PowerShell:  $env:{ENV_KEY} = '<your key>'   then run this again. Use --dry-run to see the plan.", file=sys.stderr)
        return 2
    if a.mode == LIVE:
        try:
            import openai  # noqa: F401  (the SDK the live client uses)
        except ImportError as exc:
            from countersign.api_errors import explain
            print(explain(exc).message, file=sys.stderr)
            return 2
    if a.mode == LIVE and a.auto:
        print("--auto uses a simulated operator and is for test-double runs and tests; in live mode use the console.", file=sys.stderr)
        return 2
    results = None
    if a.results:
        try:
            results = latest_results(include_partial=True) if a.results == "latest" else Path(a.results)
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if not results.is_file():
            print(f"{results} is not a file", file=sys.stderr)
            return 2
    workdir = Path(a.workdir) if a.workdir else ROOT / "demo_runs" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run = DemoRun(workdir, a.mode, max_spend=Decimal(a.max_spend))
    srv = DemoServer(run, port=0 if a.auto else a.port, results_path=results)
    try:
        srv.start()
    except PortInUse as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    try:
        print(f"Countersign demo, {run.banner()['label']}. Run folder: {run.workdir}")
        print(f"Receipt key: {run.key_source}.")
        if a.auto:
            auto(run, srv)
            print(f"summary written to {run.workdir / 'run_summary.json'}")
            return 0
        url = srv.login_url("/")
        print(f"\nOpen this one-time sign-in link in your browser (works once, loopback only):\n  {url}\n\nCtrl+C to stop.")
        if a.open:
            webbrowser.open(url)
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nstopped.")
        return 0
    finally:
        srv.stop()


if __name__ == "__main__":
    sys.exit(main())
