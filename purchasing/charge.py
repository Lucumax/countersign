"""What a run cost: the sum over the case records and what the spend guard charged, side by side.

The case records hold the requests that came back with a provider request id and their usage. The spend guard also charges
turns of a case that ended in an error before its record could keep them, and failed attempts (a 5xx or a network error is charged at
the worst case). `results.json` keeps both: `aggregates.totals` (case sum) and `spent_usd` / `attempts` (the guard). Neither is rewritten.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional


def facts(res: dict) -> Optional[dict]:
    """Both figures from one results.json, or None for a file that has no guard figures (an older format)."""
    t = (res.get("aggregates") or {}).get("totals") or {}
    if "spent_usd" not in res or "attempts" not in res or "cost_usd" not in t:
        return None
    case_usd, spent = Decimal(str(t["cost_usd"])), Decimal(str(res["spent_usd"]))
    requests, attempts = int(t.get("requests", 0)), int(res["attempts"])
    return {"case_usd": case_usd, "charged_usd": spent, "requests": requests, "attempts": attempts,
            "differs": spent != case_usd or attempts != requests}


def sentence(res: dict) -> str:
    """One sentence for the README and the status row: empty when the two agree or the file has no guard figures."""
    f = facts(res)
    if not f or not f["differs"]:
        return ""
    what = ("leave out some charges (the turns of a case that ended in an API error, and failed attempts that the guard charged at the "
            "worst case)" if f["charged_usd"] != f["case_usd"] else "do not count requests that failed before an answer came back")
    return (f"The case totals ({f['requests']} requests, ${f['case_usd']:.4f}) {what}; the spend guard charged ${f['charged_usd']:.4f} "
            f"over {f['attempts']} attempts (`results.json`: `spent_usd`, `attempts`).")


def results_line(res: dict) -> str:
    """The line RESULTS.md carries under the case totals."""
    f = facts(res)
    if not f:
        return ""
    line = f"- Charged by the spend guard: ${f['charged_usd']:.4f} over {f['attempts']} attempts"
    if f["differs"]:
        line += (f" (the case totals above, {f['requests']} requests and ${f['case_usd']:.4f}, leave out turns of a case that ended in an "
                 "error and failed attempts charged at the worst case)")
    return line + "; this is the figure to quote as spent"
