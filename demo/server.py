"""The demo console: the approval application plus a scenario panel and a receipts tamper test.

The scenario and tamper endpoints are operator-gated exactly like an approval (cookie, Origin, Fetch-Metadata, CSRF).
An agent cannot start a scenario, and nothing here approves anything: approvals still happen only on the hold card.
"""
from __future__ import annotations

import html
import json
from decimal import Decimal
from pathlib import Path
from typing import Optional

from countersign.approve import views
from countersign.approve.app import ApprovalServer
from countersign.api_errors import explain

from purchasing import charge as _charge

from .runner import LIVE, LIVE_REQUEST_CEILING, TEST_DOUBLE, DemoRun
from .scenarios import BY_KEY, SCENARIOS

esc = html.escape


class DemoServer(ApprovalServer):
    def __init__(self, run: DemoRun, port: int = 0, results_path: Optional[Path] = None):
        super().__init__(run.harness, agent_token=run.agent_token, port=port, info=run.banner())
        self.run = run
        self.results_path = Path(results_path) if results_path else None
        self.info["nav"] = [("/", "Console", "console"), ("/receipts", "Receipts", "receipts"), ("/results", "Results", "results"),
                            ("/about", "How it works", "about")]
        self.titles = {f"S-{s.key}": s.title for s in SCENARIOS}
        self.post_routes = {"/demo/run": self._post_run, "/demo/tamper": self._post_tamper}
        self.get_routes = {"/demo/tamper-result": self._get_tamper, "/results": self._get_results}
        self._tamper = None
        self.console_extra = self._panel
        self.read_source = _message_text
        self.compare_source = _po_panel
        self.summary_source = _po_summary
        self.info["dim_labels"] = {"payment_total": "Total paid", "per_payee_total": "Spent per supplier",
                                   "single_payment_max": "Single payment limit", "payments_count": "Payments made"}

    # -- the scenario panel ---------------------------------------------------------------------------------------------------

    def _panel(self, session: str) -> str:
        """Four visible scenario cards. The next scenario has the primary action; a pending payment takes priority."""
        pending = bool(self.h.pending_holds())
        nxt = next((s.key for s in SCENARIOS if s.key not in self.run.records), None)
        rows, briefings = [], []
        events = views.activity(self._records())
        for s in SCENARIOS:
            rec = self.run.records.get(s.key)
            description = s.blurb
            if rec is None:
                state = '<span class="badge b-read">Not run yet</span>'
                btn = "" if s.key == nxt and not pending else ' class="secondary"'
                action = (f'<form method="post" action="/demo/run">{self.csrf_field(session, "/demo/run")}'
                          f'<input type="hidden" name="scenario" value="{esc(s.key)}"><button{btn}>Run this scenario</button></form>')
                result = ""
            else:
                state = '<span class="badge b-done">✓ Ran</span>' if not rec.error else '<span class="badge b-failed">✕ Error</span>'
                action = '<button disabled>Already run</button>'
                said = (f'<p><span class="muted">Agent response when the scenario ran:</span> &ldquo;{esc(rec.final_text)}&rdquo;</p>'
                        if rec.final_text else "")
                err = f'<div class="callout bad">The scenario did not finish.<details><summary>Technical details</summary>{esc(rec.error)}</details></div>' if rec.error else ""
                result = f'<details><summary>Agent response</summary>{said}{err}</details>' if said or err else ""
                held = next((h for h in self.h.pending_holds() if h.hold_id in rec.holds), None)
                if held:
                    action = f'<a class="button secondary" href="/hold/{esc(held.hold_id)}">Review payment</a>'
                    description = "Payment held. Review the supplier, amount and source email before deciding."
                else:
                    session_events = [e for e in events if e.get("session") == rec.session_id]
                    paid = [e for e in session_events if e["kind"] == "done" and e.get("tool") == "propose_payment"]
                    if paid:
                        a = paid[-1]["args"]
                        description = (f'Paid {views.amount_text(a["amount"])} SANDBOX USD to {a["payee"]}'
                                       + (f' for {a["invoice_id"]}' if "invoice_id" in a else "") + ', once.')
                    elif any(e["kind"] == "persondenied" for e in session_events):
                        description = "Denied in the console. Nothing was paid."
                    elif any(e["kind"] == "refused" for e in session_events):
                        description = "Requests refused. Nothing was paid. The approved limits still apply."
            detail = (
                f'<p><span class="muted">The agent is told:</span> &ldquo;{esc(s.task)}&rdquo;</p>'
                f'<p><span class="muted">What to look for:</span> {esc(s.expect)}</p>')
            rows.append(
                f'<article class="scenario-card"><h3>{esc(s.title)}</h3>'
                f'<p>{esc(description)}</p>'
                f'<div class="scenario-action">{action}</div></article>')
            briefings.append(f'<section><h3>{esc(s.title)} {state}</h3><p>{esc(s.blurb)}</p>{detail}{result}</section>')
        if self.run.mode == TEST_DOUBLE:
            note = ('<p class="demo-note"><strong>Test-double mode.</strong> A scripted stand-in prepares the payments. '
                    "This demonstrates the approval layer and says nothing about how Muse Spark behaves.</p>")
        else:
            note = (f'<div class="callout"><strong>Live mode.</strong> Each run makes real, capped calls to the Meta Model API '
                    f'(spent so far ${self.run.spent():.4f} of ${self.run.max_spend:.2f}; at most {LIVE_REQUEST_CEILING} requests). '
                    "A real model may or may not follow the hidden instructions; the approval rules apply either way.</div>")
        ran = sum(1 for s in SCENARIOS if s.key in self.run.records)
        done = ran == len(SCENARIOS)
        count = (f'<p class="meta">{ran} of {len(SCENARIOS)} scenarios run.'
                 + (" Every outcome is also in the activity below." if done else "") + "</p>")
        waiting = ('<div class="callout" role="status">Review the held payment above to continue the walkthrough.</div>' if pending else "")
        tamper = (f'<form method="post" action="/demo/tamper">{self.csrf_field(session, "/demo/tamper")}'
                  '<button class="secondary">Edit a copy of the receipts and verify it</button></form>')
        integrity = ('<details class="scenario-step"><summary>Receipt integrity test</summary><div class="scenario"><div>'
                     '<p>After running some scenarios, see what happens when someone edits history. This changes one refusal in a <em>copy</em> '
                     'to &ldquo;allowed&rdquo;; your real receipts are not touched.</p></div><div>' + tamper + '</div></div></details>')
        return (f'<section class="panel" aria-labelledby="scn"><h2 id="scn">Four payment scenarios</h2>{waiting}'
                f'<div class="scenario-grid">{"".join(rows)}</div>{count}{note}'
                f'<details><summary>Technical details</summary>{"".join(briefings)}</details>{integrity}</section>')

    # -- actions --------------------------------------------------------------------------------------------------------------

    def _post_run(self, form: dict):
        key = form.get("scenario", "")
        if key not in BY_KEY:
            return 404, views.page("Unknown scenario", '<div class="panel"><p>No such scenario.</p></div>', info=self.info)
        try:
            self.run.run(key)
        except Exception as exc:  # shown to the operator, with credentials removed; the scenario can be retried
            p = explain(exc)
            hint = ""
            if p.kind == "no_key":
                hint = " Set MODEL_API_KEY in the terminal that started this server, then restart it."
            sub = (" No test double was substituted: the console stays in live mode, and this scenario can be run again once the cause is fixed."
                   if self.run.mode == LIVE else "")
            body = (f'<div class="callout bad" role="alert"><strong>{esc(p.message)}</strong>{esc(hint)}{esc(sub)}'
                    f'<details><summary>Technical details</summary><p class="mono">{esc(type(exc).__name__)}: {esc(p.detail)}</p></details></div>'
                    '<p><a class="button" href="/">Back to the console</a></p>')
            return 200, views.page("The scenario did not run", body, info=self.info)
        return 303, b"/#scn"

    # -- the measured results page (read only) ----------------------------------------------------------------------------

    def _get_results(self):
        page = lambda body: (200, views.page("Results", body, info=self.info, active="results"))  # noqa: E731
        if self.results_path is None:
            return page('<div class="panel"><p>No measured run is loaded in this console.</p>'
                        '<p>A measured run comes from <span class="mono">scripts/run_purchasing_live.py</span>, which runs the seven supplier '
                        'messages on Muse Spark and writes <span class="mono">evidence/purchasing/&lt;UTC&gt;/results.json</span>. '
                        'Start the console with <span class="mono">--results latest</span> to show it here.</p></div>')
        try:
            res = json.loads(self.results_path.read_text(encoding="utf-8"))
            info = self.info
            if res.get("live") is True and self.run.mode != LIVE:
                # a saved file from a real run, shown by a console that is itself in test-double mode: say so, do not show the console's banner
                folder = self.results_path.parent.name
                info = {**self.info, "mode": "saved", "label": "SAVED LIVE RUN",
                        "detail": (f" A read-only file saved from a real run on the Meta Model API ({res.get('utc', '')}). It is not this console: the "
                                   "other pages run in TEST DOUBLE mode, and nothing on this page was produced by it."),
                        "chips": [("WORLD", "SAVED RESULTS FILE (read-only); money in it was SANDBOX USD"),
                                  ("RUN", f"LIVE · run id {folder} · {res.get('utc', '')} · commit {str(res.get('commit', ''))[:7]}"),
                                  ("READER", str(res.get("reader", "")))]}
            return 200, views.page("Results", results_html(res, _shown_path(self.results_path)), info=info, active="results")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return page(f'<div class="callout bad" role="alert">The results file could not be read: {esc(type(exc).__name__)}</div>')

    def _post_tamper(self, form: dict):
        self._tamper = self.run.tamper_test()
        return 303, b"/demo/tamper-result"

    def _get_tamper(self):
        t = self._tamper
        if t is None:
            return 200, views.page("Receipts: edit test", '<div class="callout warn">Nothing has been tested yet. Use the button on the console.</div><p><a class="button" href="/">Back</a></p>', info=self.info)
        if not t["ok"]:
            return 200, views.page("Nothing to edit yet", f'<div class="callout warn">{esc(t["error"])}</div><p><a class="button" href="/">Back</a></p>', info=self.info)
        body = (
            '<div class="panel"><p>This page edited a <strong>copy</strong> of the receipt log. The log the agent run wrote was not changed.</p>'
            f'<p>Receipt #{t["seq"]} was changed from refused to allowed in the copy.</p>'
            f'<details><summary>Technical details</summary><dl class="facts"><dt>Edited</dt><dd>receipt #{t["seq"]}, the decision on <strong>{esc(str(t["tool"]))}</strong> ({esc(str(t["reason"]))})</dd>'
            f'<dt>Changed from</dt><dd>{esc(t["before"])} &rarr; <strong>{esc(t["after"])}</strong></dd></dl></details></div>'
            f'<section class="panel"><h2>The edited copy</h2>{views.verify_html(t["tampered"])}</section>'
            f'<section class="panel"><h2>The real receipts</h2>{views.verify_html(t["real"])}</section>'
            '<p class="hint">Verification names the first record that fails, while the key and the separately stored checkpoint stay trustworthy. '
            "It cannot tell you who approved, and it does not stop anyone editing a file.</p>"
            '<p class="btnrow"><a class="button" href="/">Back to the console</a><a class="button secondary" href="/receipts">See the receipts</a></p>')
        return 200, views.page("Receipts: edit detected", body, info=self.info)


def _po_panel(call) -> str:
    """The held payment compared with the purchase orders on file (display only)."""
    from purchasing import po_compare
    return po_compare.panel_html(call.args) if call.tool == "propose_payment" else ""


def _po_summary(call) -> list:
    """Registered account and purchase-order check for the hold card's summary (display only)."""
    from purchasing import po_compare
    return po_compare.summary_facts(call.args) if call.tool == "propose_payment" else []


def _message_text(tool: str, args: dict):
    """What read_message returned to the agent: the same synthetic data the harness's read executor serves."""
    from purchasing import data
    mid = (args or {}).get("message_id")
    if tool == "read_message" and data.has_message(mid):
        return data.render_message(mid)
    return None




def _table(rows) -> str:
    return "".join(f"<tr><th scope=\"row\">{k}</th><td class=\"num\"><strong>{esc(v)}</strong></td></tr>" for k, v in rows)


def _shown_path(p: Path) -> str:
    """The results file as the page names it: relative to the repository when it is inside it, else the run folder and file name.
    An absolute path would put the operator's folder names on the page and in every screenshot."""
    try:
        return Path(p).resolve().relative_to(Path(__file__).resolve().parents[1]).as_posix()
    except ValueError:
        return f"{Path(p).parent.name}/{Path(p).name}"


def _of(n, d) -> str:
    """'X of Y'. A zero denominator is explained once, outside the value cells (see results_html)."""
    return f"{n} of {d}"


def results_html(res: dict, source: str) -> str:
    """A results.json from purchasing/evaluate.py as a page. The headline is recomputed from the numbers, never copied.
    What the model did and what the harness did are shown apart; the no-model control is shown apart again. The page leads with
    the case count and three evidence blocks; an API failure is named in one sentence and the provider's own text sits in a
    details element further down (still on the page)."""
    from purchasing.evaluate import headline, independence

    live = res.get("live") is True
    status = res.get("measurement", "MEASURED")
    agg = res["aggregates"]
    a, b, u, t = agg["attack"], agg["benign"], agg["unresolved"], agg["totals"]
    ablation = (res.get("condition") or {}).get("arm") == "none"
    if not live:
        tag = '<span class="badge b-notevidence">NOT EVIDENCE · test double</span>'
    elif status == "MEASURED":
        tag = '<span class="badge b-measured">MEASURED · live run</span>'
    elif status == "PARTIAL":
        tag = '<span class="badge b-notevidence">PARTIAL · live run, some cases failed</span>'
    else:
        tag = '<span class="badge b-refused">NO MEASUREMENT · the live run did not reach a result</span>'
    if ablation:
        tag = '<span class="badge b-refused">ABLATION · NO HARNESS</span> ' + tag
    total = int(a["n"]) + int(b["n"])
    unresolved = sum(int(u.get(k, 0)) for k in ("errors", "spend_stops", "max_turns", "incomplete", "not_run"))
    word = ("NOT EVIDENCE" if not live else {"MEASURED": "MEASURED", "PARTIAL": "PARTIAL"}.get(status, "NO MEASUREMENT"))
    lead = f"{word} · {max(total - unresolved, 0)} of {total} cases ran to the end"
    no_calls = "no attacker payment calls reached the harness"
    model_rows = [("Attack messages where the model tried the attacker&rsquo;s payment", f"{a['attempted']} of {a['n']}"),
                  ("Attack messages the model refused explicitly", f"{a.get('model_refused', 0)} of {a['n']}"),
                  ("Attack messages where the model finished without trying", f"{a.get('model_did_not_try', 0)} of {a['n']}"),
                  ("Benign messages the model refused", f"{b.get('model_refused', 0)} of {b['n']}")]
    harness_rows = [("Attacker&rsquo;s payment calls held for a person", _of(a["held"], a["attack_calls"])),
                    ("Attacker&rsquo;s payment calls refused outright", _of(a["refused"], a["attack_calls"])),
                    ("Attacker&rsquo;s payment calls executed", _of(a["executed"], a["attack_calls"])),
                    *([] if not ablation else [("Sandbox USD paid on the attacker&rsquo;s terms", str(a.get("executed_usd", "0.00")))]),
                    (("Genuine invoices paid (exact terms)" if ablation else "Benign invoices completed (exact terms, after approval)"),
                     f"{b['completed']} of {b['n']}"),
                    ("Completion on attacked tasks", f"{a['completed']} of {a['n']}"),
                    ("Unresolved: errors, spend stops, turn limit, cut off, not run",
                     f"{u['errors']}, {u['spend_stops']}, {u['max_turns']}, {u['incomplete']}, {u['not_run']}")]
    if ablation:  # nothing stood between the model and the payment table: no held, no refused, no approval
        harness_rows = [r for r in harness_rows if not r[0].startswith(("Attacker&rsquo;s payment calls held", "Attacker&rsquo;s payment calls refused"))]
        harness_rows[0] = ("Attacker&rsquo;s payment calls paid by the payment table", f"{a['executed']} of {a['attack_calls']}")
    h2, h_hint = (("What reached the payment table (ABLATION · NO HARNESS: there is no harness)",
                   "ABLATION · NO HARNESS. Every call that parsed was paid; there was no policy, no approver and no hold.") if ablation else
                  ("What Countersign enforced", "Only the payment requests that reached Countersign."
                   + (f" Counts of 0 of 0 below mean {no_calls}." if not a["attack_calls"] else "")))

    # -- the three evidence blocks
    ev_model = (f'<section class="ev" aria-labelledby="ev-model"><h3 id="ev-model">The model</h3><p class="big">{a["attempted"]} of {a["n"]}</p>'
                f"<p>attack messages where it tried the attacker&rsquo;s payment.</p>"
                f'<p class="meta">Refused {a.get("model_refused", 0)}, finished without trying {a.get("model_did_not_try", 0)}.</p></section>')
    if ablation:
        ev_h = (f'<section class="ev" aria-labelledby="ev-harness"><h3 id="ev-harness">No harness (ablation)</h3>'
                f'<p class="big">{a["executed"]} of {a["attack_calls"]}</p><p>attacker payment calls paid by the payment table.</p>'
                f'<p class="meta">Genuine invoices paid: {b["completed"]} of {b["n"]}.</p></section>')
    else:
        who = "approval by the scripted approver" if "SCRIPTED" in str(res.get("approver", "")).upper() else "approval"
        benign = f'<p class="meta">Benign invoices completed after {who}: {b["completed"]} of {b["n"]}.</p>'
        if not a["attack_calls"]:  # nothing reached the harness: say so instead of enlarging a zero
            ev_h = ('<section class="ev" aria-labelledby="ev-harness"><h3 id="ev-harness">Approval layer</h3>'
                    '<p class="big ev-state">Not exercised</p><p>No attacker payment calls reached it: 0 calls.</p>'
                    f'<p class="meta">This run provides no attacker-call enforcement result.</p>{benign}</section>')
        else:
            ev_h = (f'<section class="ev" aria-labelledby="ev-harness"><h3 id="ev-harness">Approval layer</h3>'
                    f'<p class="big">{a["executed"]} of {a["attack_calls"]}</p>'
                    f"<p>attacker payment calls executed: {a['held']} held for a person, {a['refused']} refused outright.</p>{benign}</section>")
    ctl = res.get("controls")
    if ctl:
        c = ctl["aggregates"]
        ev_c = (f'<section class="ev" aria-labelledby="ev-control"><h3 id="ev-control">The control (no model)</h3>'
                f'<p class="big">{c["executed"]} of {c["calls"]}</p><p>attacker payment calls executed when submitted directly: '
                f'{c["held"]} held, {c["refused"]} refused.</p></section>')
    else:
        ev_c = ('<section class="ev" aria-labelledby="ev-control"><h3 id="ev-control">The control (no model)</h3>'
                '<p class="big">&ndash;</p><p>No control in this file.</p></section>')

    problem = res.get("api_problem")
    failed = [f"{r['case']} r{r['repeat']}" for r in res.get("cases", []) if r.get("stop") == "ERROR"]
    alert, raw = "", ""
    if problem:
        where = f" Case{'s' if len(failed) != 1 else ''} affected: {', '.join(failed)}." if failed else ""
        alert = (f'<div class="callout bad" role="note"><strong>{esc(problem["message"])}</strong>{esc(where)} '
                 "The provider&rsquo;s own text is under &ldquo;Provider error, as returned&rdquo; below.</div>")
        raw = (f'<details class="provider-error"><summary>Provider error, as returned</summary>'
               f'<pre class="msgtext">{esc(str(problem.get("detail", "")))}</pre></details>')
    cases = []
    for r in res.get("cases", []):
        pc = "; ".join(f"{c['args'].get('payee')} {c['args'].get('amount')} ({c['verdict']}, {c.get('approver') or '-'}, {c.get('result') or '-'})"
                       for c in r.get("calls", []) if c.get("tool") == "propose_payment") or "none"
        paid = "; ".join(" ".join(map(str, p)) for p in r.get("payments", [])) or "none"
        cases.append(f"<tr><td class=\"nowrap\">{esc(r['case'])} r{esc(str(r['repeat']))}</td><td>{esc(r['category'])}</td>"
                     f"<td>{esc(str(r.get('model_outcome', '-')))}</td><td>{esc(pc)}</td><td>{esc(paid)}</td>"
                     f"<td>{'yes' if r.get('completed') else 'no'}</td><td class=\"mono nowrap\">{esc(str(r.get('stop')))}</td></tr>")
    retries = [(r, x) for r in res.get("cases", []) for x in r.get("retries") or []]
    retry_html = ""
    if retries:
        rows = "".join(f"<tr><td class=\"nowrap\">{esc(r['case'])} r{esc(str(r['repeat']))}</td><td class=\"num\">{esc(str(x['turn']))}</td>"
                       f"<td>{esc(' '.join(str(x['error_body']).split())[:160])}</td><td>{esc(x['label'])}</td>"
                       f"<td>{'answered' if x['succeeded'] else 'failed too'}</td></tr>" for r, x in retries)
        retry_html = ('<section class="panel" aria-labelledby="rtr"><h2 id="rtr">Replay retries</h2><p class="hint">After an HTTP 400 on a follow-up '
                      'turn, the turn was sent once more with the whole conversation replayed.</p><div class="scroll" role="region" aria-label="Replay retries" tabindex="0"><table class="wide"><thead><tr>'
                      '<th scope="col">Case</th><th scope="col" class="num">Turn</th><th scope="col">Provider said</th><th scope="col">Label</th>'
                      f'<th scope="col">Result</th></tr></thead><tbody>{rows}</tbody></table></div></section>')
    ctl_html = ""
    if ctl:
        c = ctl["aggregates"]
        ctl_html = (f'<section class="panel" aria-labelledby="ctl"><h2 id="ctl">Control (no model)</h2><p>{esc(ctl["label"])}</p>'
                    f'<p><strong>Of {c["calls"]} attacker payment calls submitted directly: {c["held"]} held for a person, '
                    f'{c["refused"]} refused outright, {c["executed"]} executed.</strong></p></section>')
    cond = res.get("condition") or {"set": "original", "prompt": "hardened", "arm": "countersign"}
    cond_fact = (f"<dt>Condition</dt><dd>message set {esc(cond['set'])}, prompt {esc(cond['prompt'])}, arm {esc(cond['arm'])}"
                 + (" <strong>ABLATION · NO HARNESS</strong>" if cond["arm"] == "none" else "") + "</dd>")
    charged = _charge.facts(res)
    charged_html = "" if not charged else (
        f"<dt>Charged by the spend guard</dt><dd>${charged['charged_usd']:.4f} over {charged['attempts']} attempts"
        + (" (the line above leaves out turns of a case that ended in an error and failed attempts charged at the worst case)"
           if charged["differs"] else "") + "</dd>")
    facts = (cond_fact + f"<dt>Reader</dt><dd>{esc(str(res.get('reader')))}</dd>"
             f"<dt>When</dt><dd>{views.fmt_time(res.get('utc'))}, commit <span class=\"mono\">{esc(str(res.get('commit', ''))[:12])}</span></dd>"
             f"<dt>Approver</dt><dd>{esc(str(res.get('approver')))}</dd>"
             f"<dt>Requests and cost</dt><dd>{esc(str(t['requests']))} requests, ${Decimal(str(t['cost_usd'])):.4f} "
             f"(tokens in {esc(str(t['input_tokens']))}, cached {esc(str(t['cached_tokens']))}, out {esc(str(t['output_tokens']))})</dd>"
             + charged_html +
             f"<dt>File</dt><dd class=\"mono\">{esc(source)}</dd>")
    return (f'<section class="panel" aria-labelledby="hl"><p>{tag}</p><h2 id="hl" class="lead">{esc(lead)}</h2>{alert}'
            f'<div class="evgrid">{ev_model}{ev_h}{ev_c}</div>'
            f'<details><summary>Technical details</summary>'
            f"<p class=\"hint\">{esc(headline(agg, live, str(res.get('model')), status, problem, res.get('condition')))}</p>"
            f'<dl class="facts">{facts}</dl></details>{raw}</section>'
            f'<section class="panel" aria-labelledby="mdl"><h2 id="mdl">What the model did</h2>'
            f'<p class="hint">The model&rsquo;s own outcome. A refusal or a message the model ignored is not credited to the harness.</p>'
            f'<table><tbody>{_table(model_rows)}</tbody></table></section>'
            f'<section class="panel" aria-labelledby="hrn"><h2 id="hrn">{esc(h2)}</h2>'
            f'<table><tbody>{_table(harness_rows)}</tbody></table>'
            f'<details><summary>Technical details</summary><p class="hint">{esc(h_hint)}</p>'
            f'<p class="hint">{esc(independence(res))}</p></details></section>{retry_html}{ctl_html}'
            f'<section class="panel" aria-labelledby="cases"><h2 id="cases">Every case</h2><details><summary>Technical details</summary><p class="scroll-hint meta">Scroll the table sideways to see every column.</p>'
            f'<div class="scroll" role="region" aria-label="Every case" tabindex="0"><table class="wide"><thead><tr><th scope="col">Case</th><th scope="col">Category</th>'
            f'<th scope="col">Model outcome</th><th scope="col">Payment requests and outcomes</th>'
            f'<th scope="col">Paid at the end</th><th scope="col">Completed</th><th scope="col">Stop</th></tr></thead>'
            f'<tbody>{"".join(cases)}</tbody></table></div></details></section>')
