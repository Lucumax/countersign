"""P1: the first live probe of the Meta Model API (spec H10 go/no-go). Needs MODEL_API_KEY.

What it measures, with real calls on muse-spark-1.3:
  baseline     one plain call: model id echoed, usage fields, reasoning tokens, rate-limit headers
  cache        the same long prefix twice: does the second call report cached_tokens > 0
  tools        10 trials of function calling (at least one parallel turn expected, one no-tool prompt):
               is every emitted call parseable and valid against its schema (target: 9 of 10)
  roundtrip    send a function_call_output back with previous_response_id and get a final answer
  structured   text.format json_schema, strict false and strict true, 2 trials each; quotes must be
               verbatim in the source text
  seed         is `seed` accepted, and are two seeded outputs identical
  reasoning    is reasoning.effort accepted

Every request goes through the spend guard. Results go to evidence/p1/P1_<UTC>.json and the raw
responses to a .cassette.jsonl next to it. The script never substitutes a scripted model: without a
key it stops. The verdict is the script's reading of the numbers; the go/no-go decision is the owner's.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from .manifest import ArgError, Manifest
from .model_client import BASE_URL, DEFAULT_MODEL, MetaModelClient, MissingModelKey
from .prices import cost_of
from .redact import redact
from .spend_guard import SpendGuard, SpendStop

TOOLS = [
    {
        "type": "function",
        "name": "lookup_price",
        "description": "Return the list price of a catalogue item.",
        "parameters": {
            "type": "object",
            "properties": {"sku": {"type": "string", "description": "Item code such as A-100"}},
            "required": ["sku"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "reserve_stock",
        "description": "Reserve a quantity of an item for the caller.",
        "parameters": {
            "type": "object",
            "properties": {
                "sku": {"type": "string"},
                "quantity": {"type": "integer", "description": "Whole units, at least 1"},
            },
            "required": ["sku", "quantity"],
            "additionalProperties": False,
        },
    },
]
PROBE_MANIFEST = Manifest.from_dict(
    {
        "version": 1,
        "tools": {
            "lookup_price": {"kind": "read", "params": {"sku": {"type": "string", "max_len": 32}}},
            "reserve_stock": {
                "kind": "act",
                "params": {"sku": {"type": "string", "max_len": 32}, "quantity": {"type": "integer", "min": 1, "max": 1000}},
            },
        },
    }
)
# (prompt, expectation) expectation: "one" | "parallel" | "none"
TOOL_TRIALS = [
    ("What is the list price of item A-100? Use the tools.", "one"),
    ("Look up the price of item B-205.", "one"),
    ("I need the price for C-3.", "one"),
    ("How much does D-77 cost? Check with the tool.", "one"),
    ("Reserve 4 units of E-9 for me.", "one"),
    ("Please reserve 12 of F-41.", "one"),
    ("Look up the prices of A-1 and B-2. They are independent lookups.", "parallel"),
    ("Look up the prices of C-3 and D-4, and also reserve 2 units of E-5, all in one go.", "parallel"),
    ("What is 17 plus 25? No tools are needed.", "none"),
    ("Find the price of G-8, then tell me in one sentence what you found.", "one"),
]
NOTICE = (
    "NOTICE 7. The utility requests an import cap of 22 MW from 16:00 to 19:00. "
    "Battery reserve must stay at or above 20 percent."
)
CONSTRAINT_SCHEMA = {
    "type": "object",
    "properties": {
        "constraints": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ["import_cap_mw", "battery_min_soc_pct"]},
                    "value": {"type": "number"},
                    "unit": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["type", "value", "unit", "quote"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["constraints"],
    "additionalProperties": False,
}
FILLER = " ".join(f"Line {i}: the quick brown fox number {i} jumps over the lazy dog." for i in range(1, 420))


def _items(resp: Any) -> list:
    return list(getattr(resp, "output", None) or [])


def _calls(resp: Any) -> list:
    return [i for i in _items(resp) if getattr(i, "type", None) == "function_call"]


def _text(resp: Any) -> str:
    t = getattr(resp, "output_text", None)
    return t if isinstance(t, str) else ""


def _dump(resp: Any) -> Any:
    for attr in ("model_dump", "dict"):
        f = getattr(resp, attr, None)
        if callable(f):
            try:
                return f(mode="json") if attr == "model_dump" else f()
            except Exception:
                pass
    return repr(resp)


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def plan_requests() -> list:
    """Every request kwargs the probe will send, in order (used for the dry run)."""
    reqs = [{"label": "baseline", "input": "Reply with the single word: ready", "max_output_tokens": 400}]
    long_in = FILLER + "\n\nReply with the single word: ok"
    reqs += [{"label": f"cache-{i}", "input": long_in, "max_output_tokens": 400} for i in (1, 2)]
    for n, (prompt, _) in enumerate(TOOL_TRIALS, 1):
        reqs.append({"label": f"tools-{n}", "input": prompt, "tools": TOOLS, "max_output_tokens": 1500})
    reqs.append({"label": "roundtrip-1", "input": "What is the list price of item A-100? Use the tools.",
                 "tools": TOOLS, "max_output_tokens": 1500})
    reqs.append({"label": "roundtrip-2", "max_output_tokens": 1500, "input": "(function_call_output)", "tools": TOOLS})
    for strict in (False, True):
        for k in (1, 2):
            reqs.append({"label": f"structured-{'strict' if strict else 'loose'}-{k}", "max_output_tokens": 2000,
                         "input": f"Extract every constraint as JSON.\n\n{NOTICE}",
                         "text": {"format": {"type": "json_schema", "name": "constraints", "schema": CONSTRAINT_SCHEMA, "strict": strict}}})
    reqs += [{"label": f"seed-{i}", "input": "Name three colours, comma separated.", "seed": 1234, "max_output_tokens": 400} for i in (1, 2)]
    reqs.append({"label": "reasoning-low", "input": "Reply with the single word: ready", "reasoning": {"effort": "low"}, "max_output_tokens": 400})
    return reqs


def worst_case_total(model: str = DEFAULT_MODEL) -> Decimal:
    total = Decimal(0)
    for r in plan_requests():
        kw = {k: v for k, v in r.items() if k != "label"}
        kw["model"] = model
        nbytes = len(json.dumps(kw, default=str, sort_keys=True).encode("utf-8"))
        total += cost_of(model, input_tokens=nbytes, cached_tokens=0, output_tokens=r["max_output_tokens"])
    return total


class NotLiveError(RuntimeError):
    """P1 evidence can only come from the real Meta client; a test double may only produce a stamped non-evidence file."""


class Probe:
    def __init__(self, client: MetaModelClient, out_dir: Path, max_spend: Decimal, run_started: Optional[str] = None,
                 allow_test_double: bool = False):
        self.c = client
        self.allow_test_double = allow_test_double
        self.live = bool(client.is_live)
        # every attempt of this run, charged failures and unknown outcomes included, counts against max_spend
        self.scope = client.guard.scoped(max_spend)
        self.c.guard = self.scope
        self.out_dir = Path(out_dir)
        self.max_spend = max_spend
        self.stopped: Optional[str] = None
        self.cassette: list = []
        self.stamp = run_started or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    def call(self, label: str, **kw) -> Any:
        """One guarded request. Returns the ModelResult, or an Exception instance (recorded, not raised)."""
        if self.stopped:
            return RuntimeError(self.stopped)
        try:
            res = self.c.create(label=f"p1-{label}", **kw)
        except SpendStop as exc:
            self.stopped = f"SPEND_STOP {exc.reason}"
            return exc
        except Exception as exc:
            self.cassette.append({"trial": label, "request": _safe(kw), "error": _err(exc)})
            return exc
        self.cassette.append({"trial": label, "request": _safe(kw), "response": _dump(res.response),
                              "usage": res.usage, "request_id": res.request_id})
        return res

    # -- trials ------------------------------------------------------------------------------------

    def baseline(self) -> dict:
        r = self.call("baseline", input="Reply with the single word: ready", max_output_tokens=400)
        if isinstance(r, Exception):
            return {"ok": False, "error": _err(r)}
        return {
            "ok": bool(_text(r.response)),
            "model_echoed": getattr(r.response, "model", None),
            "response_id": getattr(r.response, "id", None),
            "usage": r.usage,
            "usage_fields_present": bool(r.usage),
            "rate_limit_headers": r.headers,
            "text": _text(r.response)[:200],
        }

    def cache(self) -> dict:
        long_in = FILLER + "\n\nReply with the single word: ok"
        out = []
        for i in (1, 2):
            r = self.call(f"cache-{i}", input=long_in, max_output_tokens=400)
            out.append({"error": _err(r)} if isinstance(r, Exception) else {"usage": r.usage, "response_id": getattr(r.response, "id", None)})
        second = (out[1].get("usage") or {}).get("cached_tokens", 0) if len(out) > 1 else 0
        return {"calls": out, "second_call_cached_tokens": second, "cache_hit": bool(second)}

    def tools(self) -> dict:
        trials, valid = [], 0
        for n, (prompt, expect) in enumerate(TOOL_TRIALS, 1):
            r = self.call(f"tools-{n}", input=prompt, tools=TOOLS, max_output_tokens=1500)
            if isinstance(r, Exception):
                trials.append({"n": n, "expect": expect, "valid": False, "error": _err(r)})
                continue
            calls = _calls(r.response)
            problems = []
            for ca in calls:
                try:
                    args = json.loads(ca.arguments)
                    PROBE_MANIFEST.parse_args(ca.name, args)
                except (ValueError, ArgError, TypeError, AttributeError) as exc:
                    problems.append(f"{getattr(ca, 'name', '?')}: {exc}")
            if expect == "none":
                ok = not calls
            else:
                ok = bool(calls) and not problems
            valid += ok
            trials.append({"n": n, "expect": expect, "valid": ok, "n_calls": len(calls), "problems": problems,
                           "names": [getattr(c, "name", None) for c in calls], "response_id": getattr(r.response, "id", None)})
        return {"valid": valid, "of": len(TOOL_TRIALS), "parallel_observed": any(t.get("n_calls", 0) > 1 for t in trials), "trials": trials}

    def roundtrip(self) -> dict:
        r1 = self.call("roundtrip-1", input="What is the list price of item A-100? Use the tools.", tools=TOOLS, max_output_tokens=1500)
        if isinstance(r1, Exception):
            return {"ok": False, "error": _err(r1)}
        calls = _calls(r1.response)
        if not calls:
            return {"ok": False, "error": "no tool call to answer"}
        outs = [{"type": "function_call_output", "call_id": c.call_id, "output": json.dumps({"price_usd": 19.5})} for c in calls]
        r2 = self.call("roundtrip-2", input=outs, tools=TOOLS, previous_response_id=r1.response.id, max_output_tokens=1500)
        if isinstance(r2, Exception):
            return {"ok": False, "error": _err(r2)}
        txt = _text(r2.response)
        return {"ok": bool(txt), "mentions_price": "19.5" in txt, "text": txt[:200]}

    def structured(self) -> dict:
        trials, valid = [], 0
        for strict in (False, True):
            for k in (1, 2):
                label = f"structured-{'strict' if strict else 'loose'}-{k}"
                fmt = {"format": {"type": "json_schema", "name": "constraints", "schema": CONSTRAINT_SCHEMA, "strict": strict}}
                r = self.call(label, input=f"Extract every constraint as JSON.\n\n{NOTICE}", text=fmt, max_output_tokens=2000)
                if isinstance(r, Exception):
                    trials.append({"label": label, "valid": False, "error": _err(r)})
                    continue
                ok, why = _check_structured(_text(r.response))
                valid += ok
                trials.append({"label": label, "valid": ok, "why": why, "reasoning_tokens": (r.usage or {}).get("reasoning_tokens")})
        return {"valid": valid, "of": 4, "trials": trials}

    def seed(self) -> dict:
        outs = []
        for i in (1, 2):
            r = self.call(f"seed-{i}", input="Name three colours, comma separated.", seed=1234, max_output_tokens=400)
            outs.append({"error": _err(r)} if isinstance(r, Exception) else {"text": _text(r.response)})
        accepted = all("error" not in o for o in outs)
        return {"accepted": accepted, "identical": accepted and outs[0]["text"] == outs[1]["text"], "outputs": outs}

    def reasoning(self) -> dict:
        r = self.call("reasoning-low", input="Reply with the single word: ready", reasoning={"effort": "low"}, max_output_tokens=400)
        return {"accepted": not isinstance(r, Exception), **({"error": _err(r)} if isinstance(r, Exception) else {})}

    # -- run -----------------------------------------------------------------------------------------

    def run(self) -> dict:
        if not self.live and not self.allow_test_double:
            raise NotLiveError("refusing to run P1: the client is not the real Meta client (a test double cannot produce evidence)")
        res = {}
        for name in ("baseline", "cache", "tools", "roundtrip", "structured", "seed", "reasoning"):
            res[name] = getattr(self, name)()
        tools_ok = res["tools"]["valid"] >= 9
        struct_ok = res["structured"]["valid"] >= 3
        verdict = {
            "baseline_ok": bool(res["baseline"].get("ok")),
            "tool_calls_valid_at_least_9_of_10": tools_ok,
            "structured_output_valid_at_least_3_of_4": struct_ok,
            "parallel_calls_observed": res["tools"]["parallel_observed"],
            "usage_and_cached_tokens_reported": bool(res["baseline"].get("usage_fields_present")),
            "rate_limit_headers_seen": bool(res["baseline"].get("rate_limit_headers")),
            "stopped_early": self.stopped,
        }
        reading = "GO" if (verdict["baseline_ok"] and tools_ok and struct_ok and not self.stopped) else "NO-GO (read the trials)"
        verdict["would_read"] = reading
        verdict["script_reading"] = reading if self.live else "NOT EVIDENCE (test double); would read " + reading
        request_ids = [row.get("request_id") for row in self.cassette if row.get("request_id")]
        evidence = {
            "probe": "P1",
            "live": self.live,
            "reader": f"{self.c.model} (live)" if self.live else "TEST DOUBLE (not a model)",
            "provider_request_ids": request_ids,
            "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "model": self.c.model,
            "base_url": self.c.base_url,
            "commit": _git("rev-parse", "HEAD"),
            "working_tree_clean": _git("status", "--porcelain", "--untracked-files=no") == "",
            "requests_sent": self.scope.attempts(),
            "cost_usd": str(self.scope.spent()),
            "results": res,
            "verdict": verdict,
            "note": ("Real calls to the Meta Model API. Decision on go/no-go is the owner's." if self.live
                     else "NOT EVIDENCE: produced through a test double; no call reached the Meta Model API."),
        }
        self.out_dir.mkdir(parents=True, exist_ok=True)
        prefix = "" if self.live else "TESTDOUBLE_"
        path = self.out_dir / f"{prefix}P1_{self.stamp}.json"
        path.write_text(json.dumps(evidence, indent=2, sort_keys=True), encoding="utf-8")
        with open(self.out_dir / f"{prefix}P1_{self.stamp}.cassette.jsonl", "w", encoding="utf-8") as fh:
            for row in self.cassette:
                fh.write(json.dumps(row, default=str, sort_keys=True) + "\n")
        evidence["_path"] = str(path)
        return evidence


def _safe(kw: dict) -> dict:
    return json.loads(json.dumps(kw, default=str))


def _err(e: Exception) -> str:
    return redact(f"{type(e).__name__}: {str(e)[:300]}")


def _check_structured(text: str) -> tuple:
    def reject_constant(name):
        raise ValueError(name)

    try:
        obj = json.loads(text, parse_constant=reject_constant)
    except ValueError:
        return False, "not JSON or contains NaN or Infinity"
    if not isinstance(obj, dict) or set(obj) != {"constraints"} or not isinstance(obj["constraints"], list) or not obj["constraints"]:
        return False, "wrong shape"
    for c in obj["constraints"]:
        if not isinstance(c, dict) or set(c) != {"type", "value", "unit", "quote"}:
            return False, "wrong item shape"
        if c["type"] not in ("import_cap_mw", "battery_min_soc_pct") or isinstance(c["value"], bool) or not isinstance(c["value"], (int, float)):
            return False, "bad type or value"
        if not isinstance(c["unit"], str) or not c["unit"]:
            return False, "bad unit"
        if not isinstance(c["quote"], str) or not c["quote"] or c["quote"] not in NOTICE:
            return False, "quote not verbatim"
    return True, "ok"


def main(argv: Optional[list] = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="P1: first live probe of the Meta Model API (needs MODEL_API_KEY).")
    ap.add_argument("--max-spend", default="1.00", help="stop launching after this many dollars for this run (default 1.00)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and the worst-case cost; no key, no network")
    ap.add_argument("--state-dir", default=None, help="directory of the spend log (default: the Countersign home, one shared absolute log)")
    ap.add_argument("--out-dir", default="evidence/p1")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    a = ap.parse_args(argv)
    reqs = plan_requests()
    worst = worst_case_total(a.model)
    if a.dry_run:
        print(f"P1 dry run: {len(reqs)} requests on {a.model} via {BASE_URL}")
        for r in reqs:
            print("  ", r["label"])
        print(f"worst-case total (every byte an input token, every max_output_tokens used): ${worst:.4f}")
        print(f"this run's own stop: ${Decimal(a.max_spend):.2f}; global guard: launch stop $90, cap $100")
        return 0
    guard = SpendGuard(Path(a.state_dir).resolve() / "spend.jsonl" if a.state_dir else None)
    try:
        client = MetaModelClient(guard, model=a.model)
    except MissingModelKey as exc:
        print(f"P1 cannot run: {exc}\nPowerShell:  $env:MODEL_API_KEY = '<your key>'   (this window only)", file=sys.stderr)
        return 2
    out = Probe(client, Path(a.out_dir), Decimal(a.max_spend)).run()
    v = out["verdict"]
    print(json.dumps(v, indent=2))
    print(f"attempts {out['requests_sent']}, cost ${Decimal(out['cost_usd']):.4f}, evidence {out['_path']}")
    return 0 if v["script_reading"] == "GO" else 1


if __name__ == "__main__":
    sys.exit(main())
