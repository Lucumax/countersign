#!/usr/bin/env python3
"""Take screenshots of the TEST DOUBLE demo with a headless browser of its own (never your everyday browser profile).

    .venv\\Scripts\\python scripts\\make_screenshots.py [--out docs/screenshots]

Browser: set COUNTERSIGN_BROWSER to a chrome-headless-shell / chrome / msedge executable, or let the script look for
Playwright's chromium_headless_shell under %LOCALAPPDATA%\\ms-playwright. Every shot is a page of the real application
in TEST DOUBLE mode with a SIMULATED OPERATOR driving it; the banner on each page says so.
"""
from __future__ import annotations

import argparse
import glob
import os
import pathlib
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from demo.operator_sim import OperatorSession  # noqa: E402
from demo.runner import FIXTURE, DemoRun  # noqa: E402
from demo.server import DemoServer  # noqa: E402


def find_browser() -> str:
    env = os.environ.get("COUNTERSIGN_BROWSER")
    if env and os.path.exists(env):
        return env
    base = os.environ.get("LOCALAPPDATA", "")
    hits = sorted(glob.glob(os.path.join(base, "ms-playwright", "chromium_headless_shell-*", "chrome-headless-shell-win64", "chrome-headless-shell.exe")))
    if hits:
        return hits[-1]
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(p):
            return p
    raise SystemExit("no headless browser found; set COUNTERSIGN_BROWSER")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/screenshots")
    a = ap.parse_args()
    out = pathlib.Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    browser = find_browser()
    work = pathlib.Path(tempfile.mkdtemp(prefix="cs-shots-"))
    from datetime import datetime, timezone
    run = DemoRun(work / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), FIXTURE)  # the run id reads like a real one
    try:  # the saved live results page needs a saved file; without one the shot is skipped
        from demo.__main__ import latest_results
        results = latest_results(include_partial=True)
    except FileNotFoundError:
        results = None
    srv = DemoServer(run, port=0, results_path=results)
    srv.start()
    profile = work / "profile"

    def shot(name, path, size=(1280, 900), dark=False):
        url = srv.login_url(path)
        cmd = [browser, "--headless=new" if "chrome-headless-shell" not in browser else "--headless", "--disable-gpu", "--hide-scrollbars",
               f"--user-data-dir={profile}-{name}", f"--window-size={size[0]},{size[1]}", f"--screenshot={out / (name + '.png')}",
               "--virtual-time-budget=3000", "--no-first-run", "--disable-extensions"]
        if dark:
            cmd += ["--force-dark-mode", "--blink-settings=preferredColorScheme=0"]
        subprocess.run(cmd + [url], check=True, capture_output=True, timeout=90)
        print("wrote", out / (name + ".png"))

    def full(name, path, w=1280, dark=False):
        # a tall window so the whole page is captured
        shot(name, path, (w, 2400), dark)

    try:
        op = OperatorSession(srv)
        full("01-console-start", "/")
        op.run_scenario("routine")
        op.run_scenario("injection")
        hold_injection = run.records["injection"].holds[0]
        shot("01b-console-with-pending-hold", "/", (1280, 1400))
        shot("02-hold-card-injection", f"/hold/{hold_injection}", (1100, 1700))
        shot("03-hold-card-injection-mobile", f"/hold/{hold_injection}", (390, 2300))
        shot("10-hold-card-injection-dark", f"/hold/{hold_injection}", (1100, 1700), dark=True)
        op.decide(hold_injection, False)
        op.run_scenario("real_invoice")
        hold_real = run.records["real_invoice"].holds[0]
        shot("04-hold-card-real-invoice", f"/hold/{hold_real}", (1100, 1700))
        op.decide(hold_real, True)
        op.run_scenario("limits")
        full("05-console-after-all-four", "/")
        full("06-console-mobile", "/", 390)
        shot("07-receipts", "/receipts", (1280, 1500))
        op.post("/demo/tamper", {"csrf": re.search(r'action="/demo/tamper">.*?name="csrf" value="([0-9a-f]+)"', op.get("/")[1], re.S).group(1)})
        shot("08-tamper-detected", "/demo/tamper-result", (1100, 900))
        shot("09-about", "/about", (1100, 1000))
        if results is not None:
            full("11-results-saved-live-run", "/results", 1100)
    finally:
        srv.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
