"""Approval application (HI-11) and a read-only interface.

ApprovalServer is the only code path that calls Harness.approve_hold. It listens on loopback and accepts an
approval only when all of these hold:
  * the request's Host header is the server's own loopback name and port (against DNS rebinding);
  * the browser holds the operator cookie, obtained once with a single-use login code printed in the
    operator's terminal; a Bearer token (the agent's) gets 403 on every route, including login;
  * a POST carries an Origin equal to the server's own origin, and Sec-Fetch-Site, when sent, is same-origin;
  * the form carries a CSRF token bound to this session, this hold and the hold's argument binding, and the
    binding shown on the card.
Approving creates a single-use step bound to the exact call and then releases the call once. Cards are
text-only (everything escaped) with a strict content security policy.

UiServer shows pending holds read-only and has no approval, login or POST endpoint at all.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import secrets
import socket
import threading
import time
import urllib.parse
import uuid
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Optional

from ..timeutil import parse_ts
from . import views

CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
MAX_BODY = 4096


class PortInUse(OSError):
    """Another process is already listening on the console's port."""


class _ExclusiveServer(ThreadingHTTPServer):
    """A server that never shares its port. On Windows the stdlib default (SO_REUSEADDR) lets a second process bind a port that a stale
    console already listens on, and the stale console then answers the requests; SO_EXCLUSIVEADDRUSE refuses the second bind."""

    allow_reuse_address = os.name != "nt"  # on POSIX SO_REUSEADDR only skips TIME_WAIT and still refuses a live listener

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class _Base:
    host = "127.0.0.1"

    def __init__(self, port: int = 0):
        self._port = port
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        return self._httpd.server_address[1] if self._httpd else self._port

    def _handler(self):  # pragma: no cover - overridden
        raise NotImplementedError

    def start(self) -> None:
        try:
            httpd = _ExclusiveServer((self.host, self._port), self._handler())
        except OSError as exc:  # EADDRINUSE on POSIX, WSAEADDRINUSE or WSAEACCES (exclusive bind) on Windows
            raise PortInUse(f"port {self._port} on {self.host} is in use by another process; stop it or pass --port with a free port "
                            f"({exc.__class__.__name__}: {exc})") from exc
        self._httpd = httpd
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def allowed_hosts(self) -> set:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def allowed_origins(self) -> set:
        return {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"}


class _Handler(BaseHTTPRequestHandler):
    server_version = "countersign"
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):  # keep terminals clean; nothing here is a secret but nothing is needed
        pass

    owner: "_Base"

    def _send(self, status: int, body: bytes = b"", extra: Optional[dict] = None, ctype: str = "text/html; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        # same-origin, not no-referrer: with no-referrer a Chromium browser sends "Origin: null" on a same-origin form POST and the
        # strict origin check (which never accepts "null") would reject every button. Nothing is sent to other sites either way.
        self.send_header("Referrer-Policy", "same-origin")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _text(self, status: int, msg: str) -> None:
        info = getattr(self.owner, "info", None)
        self._send(status, views.page(f"{status}", f'<div class="panel"><p>{html.escape(msg)}</p><p><a href="/">Back to the console</a></p></div>', info=info, nav=False))

    def _read_body(self) -> bytes:
        """Always read the request body before replying, so an early refusal never resets the client's connection."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        return self.rfile.read(min(max(n, 0), MAX_BODY)) if n else b""

    @staticmethod
    def _parse(raw: bytes) -> dict:
        text = raw.decode("utf-8", errors="replace")
        return {k: v[0] for k, v in urllib.parse.parse_qs(text, keep_blank_values=True).items()}

    def _method_not_allowed(self) -> None:
        self._text(405, "method not allowed")

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _method_not_allowed


def _safe_next(value: str) -> str:
    """A same-site path only: it must start with a single slash and contain nothing that could leave the site."""
    if value.startswith("/") and not value.startswith("//") and "\\" not in value and ":" not in value and "\r" not in value and "\n" not in value:
        return value
    return "/"


# ---- the approval server -----------------------------------------------------------------------------------------------------


class ApprovalServer(_Base):
    """info: banner shown on every page (mode: "fixture" | "live" | "test", label, detail), unit, session titles.
    post_routes: extra operator-gated POST endpoints, path -> fn(form) -> (status, page bytes); the same cookie, Origin,
    Fetch-Metadata and CSRF checks apply. console_extra(session) -> html is an optional panel on the console."""

    def __init__(self, harness, *, agent_token: str, ttl_s: int = 600, clock: Optional[Callable[[], str]] = None, port: int = 0,
                 session_ttl_s: float = 8 * 3600, monotonic: Callable[[], float] = time.monotonic, info: Optional[dict] = None):
        super().__init__(port)
        self.h = harness
        self._agent_token = agent_token
        self.ttl_s = ttl_s
        self._clock = clock or harness.clock  # one clock: an approval must not be born expired under the harness's time
        self.session_ttl_s = session_ttl_s
        self._mono = monotonic
        self._codes: dict = {}  # login code -> the page to land on
        self._sessions: dict = {}  # token -> monotonic expiry
        self._csrf_key = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self.info: dict = dict(info or {})
        self.titles: dict = {}  # session id -> title shown in the activity list
        self.post_routes: dict = {}
        self.get_routes: dict = {}  # extra operator-only pages: path -> fn() -> (status, page bytes)
        self.console_extra: Optional[Callable[[str], str]] = None
        # optional: (tool, args) -> the text that read returned, shown on a hold card so the person sees what the agent read
        self.read_source: Optional[Callable[[str, dict], Optional[str]]] = None
        # display only: html (already escaped by the callback) shown on the hold card; never an input to any decision
        self.compare_source: Optional[Callable[[Any], str]] = None
        # display only: (key, label, html already escaped by the callback) facts for the hold card's summary; keys "account" and
        # "order" have fixed places (beside the supplier, and repeated beside the Approve form). Never an input to any decision.
        self.summary_source: Optional[Callable[[Any], list]] = None

    def new_login_code(self, next_path: str = "/") -> str:
        code = secrets.token_urlsafe(18)
        with self._lock:
            self._codes[code] = _safe_next(next_path)
        return code

    def login_url(self, next_path: str = "/") -> str:
        return f"http://127.0.0.1:{self.port}/login?code={self.new_login_code(next_path)}"

    def _csrf(self, session: str, hold_id: str, binding: str) -> str:
        return hmac.new(self._csrf_key, f"{session}|{hold_id}|{binding}".encode(), hashlib.sha256).hexdigest()

    def csrf_for(self, session: str, path: str) -> str:
        return self._csrf(session, path, "route")

    def csrf_field(self, session: str, path: str) -> str:
        return f'<input type="hidden" name="csrf" value="{self.csrf_for(session, path)}">'

    def _ledger_path(self):
        return getattr(self.h.ledger, "path", None)

    def _handler(self):
        srv = self

        class H(_Handler):
            owner = srv

            def _common(self) -> Optional[str]:
                """Host and bearer checks; returns the session token if the operator cookie is valid, else None after replying."""
                if self.headers.get("Host", "") not in srv.allowed_hosts():
                    self._text(403, "bad host")
                    return None
                auth = self.headers.get("Authorization") or ""
                if auth.lower().startswith("bearer "):
                    if hmac.compare_digest(auth[7:].strip().encode(), srv._agent_token.encode()):
                        self._text(403, "the agent credential has no access here")
                    else:
                        self._text(403, "bearer credentials are not accepted here")
                    return None
                return ""

            def _session(self) -> Optional[str]:
                cookie = self.headers.get("Cookie", "")
                for part in cookie.split(";"):
                    k, _, v = part.strip().partition("=")
                    if k == "cs_op":
                        with srv._lock:
                            exp = srv._sessions.get(v)
                            if exp is not None and srv._mono() < exp:
                                return v
                            if exp is not None:
                                del srv._sessions[v]
                self._send(401, views.page("Sign in", (
                    '<div class="panel"><p>This page is for the operator. Open the one-time sign-in link printed in the terminal '
                    "where Countersign was started. Each link works once.</p>"
                    '<p class="muted">An agent can never reach this application: its credential is refused on every page.</p></div>'),
                    info=srv.info, nav=False))
                return None

            def do_GET(self):
                if self._common() is None:
                    return
                url = urllib.parse.urlparse(self.path)
                if url.path == "/login":
                    code = urllib.parse.parse_qs(url.query).get("code", [""])[0]
                    with srv._lock:
                        target = srv._codes.pop(code, None)
                        ok = target is not None
                        token = secrets.token_hex(24) if ok else None
                        if ok:
                            srv._sessions[token] = srv._mono() + srv.session_ttl_s
                    if not ok:
                        return self._text(403, "invalid or used login code")
                    return self._send(303, b"", {"Location": target, "Set-Cookie": f"cs_op={token}; HttpOnly; SameSite=Strict; Path=/"})
                session = self._session()
                if session is None:
                    return
                if url.path == "/":
                    return self._send(200, srv._console(session))
                if url.path == "/receipts":
                    return self._send(200, srv._receipts())
                if url.path == "/about":
                    return self._send(200, srv._about())
                if url.path in srv.get_routes:
                    status, body = srv.get_routes[url.path]()
                    return self._send(status, body)
                if url.path.startswith("/hold/"):
                    hold = srv.h.get_hold(url.path[len("/hold/"):])
                    if hold is None:
                        return self._text(404, "no such hold")
                    return self._send(200, srv._card(hold, session))
                self._text(404, "not found")

            def do_POST(self):
                raw = self._read_body()
                if self._common() is None:
                    return
                session = self._session()
                if session is None:
                    return
                if self.headers.get("Origin", "") not in srv.allowed_origins():
                    return self._text(403, "bad origin")
                site = self.headers.get("Sec-Fetch-Site")
                if site is not None and site != "same-origin":
                    return self._text(403, "cross-site request")
                path = urllib.parse.urlparse(self.path).path
                form = self._parse(raw)
                route = srv.post_routes.get(path)
                if route is not None:
                    if not hmac.compare_digest(form.get("csrf", ""), srv.csrf_for(session, path)):
                        return self._text(403, "csrf check failed")
                    try:
                        status, body = route(form)
                    except Exception:
                        return self._text(500, "that action failed; nothing was changed by this page")
                    if status == 303:
                        return self._send(303, b"", {"Location": body.decode()})
                    return self._send(status, body)
                parts = path.strip("/").split("/")
                if len(parts) != 3 or parts[0] != "hold" or parts[2] not in ("approve", "deny"):
                    return self._text(404, "not found")
                hold = srv.h.get_hold(parts[1])
                if hold is None:
                    return self._text(404, "no such hold")
                want = srv._csrf(session, hold.hold_id, hold.binding)
                if not hmac.compare_digest(form.get("csrf", ""), want) or form.get("binding") != hold.binding:
                    return self._text(403, "csrf or binding check failed")
                if parts[2] == "approve" and form.get("confirm", "") != hold.binding[:8]:
                    return self._text(403, "type the first 8 characters of the binding shown on the card to confirm")
                if hold.state != "PENDING":
                    return self._text(409, f"this hold is already {hold.state}")
                try:
                    if parts[2] == "deny":
                        srv.h.deny_hold(hold.hold_id)
                        return self._send(200, srv._decided(hold, None))
                    expires = (parse_ts(srv._clock()) + timedelta(seconds=srv.ttl_s)).isoformat()
                    srv.h.approve_hold(hold.hold_id, approval_id="A-" + uuid.uuid4().hex[:10], expires_at=expires, expected_binding=hold.binding)
                    out = srv.h.release_hold(hold.hold_id)
                except ValueError:
                    return self._text(409, "this hold can no longer be decided")
                except Exception:
                    return self._text(500, "the decision could not be recorded; nothing was run")
                self._send(200, srv._decided(hold, out))

        return H

    # ---- pages ----------------------------------------------------------------------------------------------------------------

    def _records(self) -> list:
        p = self._ledger_path()
        return views.read_records(p) if p else []

    def _is_payment(self, call) -> bool:
        a = call.args or {}
        return call.tool == "propose_payment" and "amount" in a and "payee" in a

    def _what(self, call) -> str:
        """The payment in a few words (plain text, escape before use): '900.00 SANDBOX USD to acme-supply'."""
        a = call.args or {}
        unit = str(self.info.get("unit", ""))
        if self._is_payment(call):
            return " ".join(x for x in (views.amount_text(a["amount"]), unit, "to", str(a["payee"])) if x)
        return f"{views.TOOL_NOUN.get(call.tool, call.tool)}: {views.args_text(a)}"

    def _summary_extra(self, call) -> list:
        """Display-only facts from the optional summary_source callback: (key, label, html already escaped). Never breaks a page."""
        if not self.summary_source:
            return []
        try:
            return list(self.summary_source(call) or [])
        except Exception:  # a display helper must never break the card
            return []

    def _pending_row(self, h, *, primary: bool = True) -> str:
        esc = html.escape
        a = h.call.args or {}
        unit = str(self.info.get("unit", ""))
        reason = esc(views.explain("HOLD", h.rule_id, h.reason_code))
        if self._is_payment(h.call):
            line = (f'<p class="payline"><strong>{esc(str(a["payee"]))}</strong>'
                    f'<span class="payment-total"><span class="amt">{esc(views.amount_text(a["amount"]))}</span> <span class="cur">{esc(unit)}</span></span></p>')
            sub = f'Invoice <span class="mono nowrap">{esc(str(a["invoice_id"]))}</span> · ' if "invoice_id" in a else ""
            label = "Review payment"
        else:
            line = f'<p class="payline"><strong>{esc(views.TOOL_NOUN.get(h.call.tool, h.call.tool))}</strong>: {esc(views.args_text(a))}</p>'
            sub, label = "", "Review this call"
        return (f'<li class="payrow"><div>{line}<p class="meta"><span class="badge b-held">⏸ Held</span> {sub}{reason}</p></div>'
                f'<a class="button{"" if primary else " secondary"}" href="/hold/{esc(h.hold_id)}">{label}</a></li>')

    def _console(self, session: str) -> bytes:
        records = self._records()
        events = views.activity(records)
        unit = str(self.info.get("unit", ""))
        pending = self.h.pending_holds()
        if pending:
            holds = (f'<section class="panel" aria-labelledby="needs"><h2 id="needs">Needs your decision ({len(pending)})</h2>'
                     f'<ul class="payrows">{"".join(self._pending_row(h, primary=i == 0) for i, h in enumerate(pending))}</ul></section>')
        else:
            holds = ('<section class="panel empty-queue" aria-labelledby="needs"><h2 id="needs">Needs your decision (0)</h2>'
                     '<p class="muted">All clear. Payments that need approval will appear here before they run.</p></section>')
        extra = self.console_extra(session) if self.console_extra else ""
        result = self.h.ledger.verify()
        status = views.verify_html(result)
        budget = (f'<section class="panel" aria-labelledby="budget"><h2 id="budget">Approved budget</h2>'
                  '<p class="meta">Set by the operator before the agent started.</p>'
                  f"{views.meters_html(self.h.budget, self.h.state.snapshot(), unit, self.info.get('dim_labels'))}"
                  f'<p class="hint">Approved suppliers: {html.escape(", ".join(sorted(self.h.budget.allow_lists.get("payees", []))) or "none listed")}.</p>'
                  f'<details><summary>Technical details</summary><p>Budget ID: {html.escape(self.h.budget.budget_id)}</p></details></section>')
        rec = (f'<section class="panel" aria-labelledby="rcpt"><h2 id="rcpt">Receipts</h2>{status}'
               f'<p><a href="/receipts">See every receipt</a></p></section>')
        act = (f'<section class="panel" aria-labelledby="act"><h2 id="act">What the agent tried, and what happened</h2>'
               f"{views.activity_html(events, self.titles, unit)}</section>")
        body = f'<div class="workspace"><div class="primary">{holds}{extra}</div><div class="side">{budget}{rec}</div></div>{act}'
        return views.page("Console", body, info=self.info, active="console")

    def _receipts(self) -> bytes:
        records = self._records()
        result = self.h.ledger.verify()
        anchor = None
        if result.ok and records:
            anchor = {"seq": records[-1]["seq"], "record_hash": records[-1]["record_hash"]}
        body = (f'<section class="panel">{views.verify_html(result, anchor)}'
                '<p class="muted">Receipts document decisions. They prevent nothing on their own and do not prove who approved. '
                "Verification names the first record that fails, as long as the key and the separately stored checkpoint are trustworthy.</p></section>"
                f'<section class="panel"><h2>All receipts ({len(records)})</h2>{views.receipts_table(records)}</section>')
        return views.page("Receipts", body, info=self.info, active="receipts")

    def _about(self) -> bytes:
        body = (
            '<section class="panel"><h2>The idea</h2><p>An agent can read and act. Countersign sits between the agent and the things it can change. '
            "A budget is approved first. Then:</p><ul>"
            "<li><strong>Inside the budget, nothing outside read:</strong> routine actions run without asking.</li>"
            "<li><strong>After the session read outside text:</strong> in-budget payment requests require console approval. A message that says &ldquo;already approved&rdquo; changes nothing.</li>"
            "<li><strong>Beyond the budget or the approved list:</strong> Requests outside approved limits are refused outright. No approval in the session can override it.</li>"
            "<li><strong>Every decision:</strong> written to a hash-chained receipt log before anything runs. Each record carries a keyed authentication code (HMAC) that does not identify an approver.</li></ul></section>"
            '<section class="panel"><h2>What an approval is</h2><p>Approving a held call lets <em>that exact call</em> run <em>once</em>. '
            "It does not widen the budget and does not apply to a similar call. You confirm by typing the first 8 characters of the call&rsquo;s fingerprint "
            "(a hash of the tool and its arguments), a deliberate-act check, not proof that you understood the call.</p></section>"
            '<section class="panel"><h2>What this is not</h2><ul>'
            "<li>The policy is history-based, not full capability enforcement.</li>"
            "<li>Receipts document decisions; they do not establish who approved.</li>"
            "<li>This interface runs in the same process as the harness for now.</li></ul>"
            '<p class="muted">The full list is in docs/LIMITS.md.</p></section>')
        body = ('<section class="panel"><h2>Payment approval, with clear limits</h2>'
                '<p>Countersign checks each payment before it can run.</p><ul>'
                '<li><strong>Routine payments:</strong> inside the approved budget, with no outside text read, they can run without asking.</li>'
                '<li><strong>After reading an email:</strong> payments inside the budget need console approval. The message cannot approve its own payment.</li>'
                '<li><strong>Beyond the limits:</strong> requests are refused. Approval cannot raise the budget or add a supplier.</li></ul></section>'
                '<section class="panel"><h2>One approval. One exact payment.</h2>'
                '<p>Review the supplier, amount, invoice and source email. Type the first 8 characters of the fingerprint, '
                'then choose <strong>Approve once</strong> or <strong>Deny</strong>. An approval covers only that exact payment and works once.</p>'
                '<p class="muted">The purchase-order comparison is display only. Receipts record what happened; they do not identify who approved.</p></section>'
                f'<details class="panel"><summary>Technical details</summary>{body}</details>')
        return views.page("How it works", body, info=self.info, active="about")

    def _decision_records(self, hold_id: str, call_id: str):
        """The receipts of a decision on a hold and, after an approval, of the run's result (None when not found)."""
        dec = res = None
        ops = set()
        for r in self._records():
            k, b = r.get("kind"), r.get("body", {})
            if k in ("hold_approved", "hold_denied") and b.get("hold_id") == hold_id:
                dec = r
            elif k == "op_intent" and b.get("call_id") == call_id:
                ops.add(b.get("op_id"))
            elif k == "op_result" and b.get("op_id") in ops:
                res = r
        return dec, res

    def _payment_facts(self, call) -> str:
        """Supplier, amount, invoice and any other argument, as <dt>/<dd> pairs (escaped)."""
        esc = html.escape
        a = call.args or {}
        unit = str(self.info.get("unit", ""))
        if not self._is_payment(call):
            return "".join(f"<dt>{esc(str(k))}</dt><dd>{esc(views.fmt_arg(v))}</dd>" for k, v in sorted(a.items()))
        out = [f'<dt>Supplier</dt><dd><strong>{esc(str(a["payee"]))}</strong></dd>',
               f'<dt>Amount</dt><dd>{esc(views.amount_text(a["amount"]))} {esc(unit)}</dd>']
        if "invoice_id" in a:
            out.append(f'<dt>Invoice</dt><dd class="mono">{esc(str(a["invoice_id"]))}</dd>')
        return "".join(out)

    def _decided(self, hold, out) -> bytes:
        esc = html.escape
        call = hold.call
        what = self._what(call)
        dec, res = self._decision_records(hold.hold_id, call.call_id)

        def when(r) -> str:
            return f'{views.fmt_time(r.get("ts", ""))} · Receipt #{esc(str(r.get("seq")))}' if r else "receipt not found"

        facts = self._payment_facts(call)
        actions = ('<p class="btnrow"><a class="button" href="/">Back to the console</a>'
                   '<a class="button secondary" href="/receipts">See the receipts</a></p>')
        if out is None:
            facts += f'<dt>Decision</dt><dd>{views.badge("persondenied")} {when(dec)}</dd>'
            body = (f'<section class="panel" role="status" aria-labelledby="out"><h2 id="out">This held request is closed and cannot be approved.</h2>'
                    f'<p class="outcome-lead">Denied {esc(what)}'
                    + (f' for {esc(str(call.args["invoice_id"]))}' if self._is_payment(call) and "invoice_id" in call.args else "")
                    + '. Nothing was paid.</p>'
                    f'<dl class="facts">{facts}</dl>{actions}</section>')
            return views.page(f"Denied: {what}", body, info=self.info)
        ok = out.status == "DONE"
        if ok:
            title = f"Sandbox payment recorded: {what}" if self._is_payment(call) else f"Approved and run: {what}"
            result = f'{views.badge("done")} {when(res)}'
            lead = (f'Paid {what}' + (f' for {call.args["invoice_id"]}' if "invoice_id" in call.args else "") + ', once.'
                    if self._is_payment(call) else "Approved in the console, then run once and recorded.")
        else:
            title = f"Approved, but did not run: {what}"
            result = f'{views.badge("failed")} {when(res)}'
            lead = "The call was approved but did not run. The reason is in the receipts."
        facts += f'<dt>Decision</dt><dd>{views.badge("approved")} {when(dec)}</dd><dt>Result</dt><dd>{result}</dd>'
        body = (f'<section class="panel" role="status" aria-labelledby="out"><h2 id="out" class="outcome-lead">{esc(lead)}</h2>'
                f'<dl class="facts">{facts}</dl>'
                '<p class="scope">The approval covered this exact call, once. It was single-use and cannot be reused, '
                "and it did not raise the budget.</p>"
                f'{actions}<details class="technical"><summary>Technical details</summary><p>Technical result: {esc(out.status)}.</p>'
                '<p>SANDBOX USD in a local file; nothing real moved.</p></details></section>')
        return views.page(title, body, info=self.info)

    def _card(self, hold, session: str) -> bytes:
        esc = html.escape
        call = hold.call
        a = call.args or {}
        pay = self._is_payment(call)
        noun = "payment" if pay else "call"
        unit = str(self.info.get("unit", ""))
        args = esc(json.dumps(call.args, indent=2, sort_keys=True))
        csrf = self._csrf(session, hold.hold_id, hold.binding)
        form = (f"<input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">"
                f"<input type=\"hidden\" name=\"binding\" value=\"{hold.binding}\">")
        extra = self._summary_extra(call)
        extra_by = {k: (label, h) for k, label, h in extra}

        # -- 1. the decision summary: what would be paid, to whom, against what, requested by whom, and why it waits
        rows = []
        if pay:
            head = (f'<div class="payment-heading"><p class="payto">Pay <strong>{esc(str(a["payee"]))}</strong></p>'
                    f'<p class="amount">{esc(views.amount_text(a["amount"]))}<span class="cur">{esc(unit)}</span></p></div>')
            if "account" in extra_by:
                rows.append((extra_by["account"][0], extra_by["account"][1].split('<span class="meta">')[0]))
            if "invoice_id" in a:
                rows.append(("Invoice", f'<span class="mono">{esc(str(a["invoice_id"]))}</span>'))
            if "order" in extra_by:
                rows.append(extra_by["order"])
        else:
            head = f'<p class="payto"><strong>{esc(views.TOOL_NOUN.get(call.tool, call.tool))}</strong></p>'
            rows += [(str(k), esc(views.fmt_arg(v))) for k, v in sorted(a.items())]
        rows += [(label, h) for k, label, h in extra if k not in ("account", "order")]
        title_of = (self.titles or {}).get(call.session_id)
        dl = "".join(f"<dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in rows)
        summary = (f'<section class="panel payment-hero" aria-labelledby="sum"><h2 id="sum"><span class="badge b-held">⏸ Held</span> '
                   f'{"Payment" if pay else "Call"} awaiting your decision</h2>{head}<dl class="facts">{dl}</dl>'
                   f'<div class="callout warn"><strong>Why approval is required.</strong> {esc(views.explain("HOLD", hold.rule_id, hold.reason_code))}</div></section>')

        # -- 2. the evidence: what the session read, word for word, and the display-only order comparison
        reads = []
        for r in self._records():
            b = r.get("body", {})
            if r.get("kind") == "decision" and b.get("session_id") == call.session_id and b.get("rule_id") == "R0_READ":
                text = self.read_source(b.get("tool"), b.get("args") or {}) if self.read_source else None
                shown = views.message_html(str((b.get("args") or {}).get("message_id", "")), text, call.args) if text else ""
                reads.append(f'<li>{shown or esc(views.TOOL_NOUN.get(b.get("tool"), str(b.get("tool"))))}'
                             f' <span class="meta">Receipt #{r["seq"]}</span></li>')
        read_html = ('<ul class="evidence-list">' + "".join(reads) + "</ul>") if reads else '<p class="muted">This session read nothing before it asked.</p>'
        if self.compare_source:
            try:
                read_html += self.compare_source(call) or ""
            except Exception:  # a display helper must never break the card
                pass
        evidence = (f'<section class="panel" aria-labelledby="evd"><h2 class="sr-only" id="evd">Evidence read before this {noun} was requested</h2>{read_html}'
                    f'<details><summary>Technical details</summary>'
                    f'<p>Requested by: Agent session {esc(title_of or "")}</p>'
                    f'<p>Typing the fingerprint is a deliberate act, not proof that the {noun} was read. '
                    'Approval does not raise the budget and does not cover a similar payment.</p>'
                    + (f'<p>Memo: &ldquo;{esc(str(a["memo"]))}&rdquo; (agent-supplied text)</p>' if a.get("memo") else "")
                    + (f'<p>{extra_by["account"][1]}</p>' if "account" in extra_by else "")
                    +
                    f'<dl class="facts"><dt>Reason code</dt><dd class="mono">{esc(hold.reason_code)}</dd>'
                    f'<dt>Rule</dt><dd class="mono">{esc(hold.rule_id)}</dd><dt>Tool</dt><dd class="mono">{esc(call.tool)}</dd>'
                    + "".join(f'<dt class="mono">{esc(str(k))}</dt><dd>{esc(views.fmt_arg(v))}</dd>' for k, v in sorted(a.items()))
                    + f'</dl><pre>{args}</pre>'
                    f'<p>Call: <span class="mono">{esc(call.call_id)}</span><br>Session: <span class="mono">{esc(call.session_id)}</span><br>'
                    f'Held request: <span class="mono">{esc(hold.hold_id)}</span><br>'
                    f'Binding (fingerprint): <span class="mono">{hold.binding}</span></p>'
                    f'<pre>{esc(json.dumps([r for r in self._records() if r.get("body", {}).get("session_id") == call.session_id], indent=2))}</pre></details></section>')

        # -- 3. the decision, with the payment and the scope of an approval repeated beside the form
        if pay:
            recap = (f'<p class="amount">{esc(views.amount_text(a["amount"]))}<span class="cur">{esc(unit)}</span></p>'
                     f'<p class="payto">to <strong>{esc(str(a["payee"]))}</strong>'
                     + (f' · invoice <span class="mono nowrap">{esc(str(a["invoice_id"]))}</span>' if "invoice_id" in a else "") + "</p>"
                     + (f'<p class="meta">{extra_by["order"][1]}</p>' if "order" in extra_by else ""))
            scope = "Authorizes this exact sandbox payment to run once. Budget limits still apply."
        else:
            recap = f'<p><strong>{esc(views.TOOL_NOUN.get(call.tool, call.tool))}</strong>: {esc(views.args_text(a))}</p>'
            scope = "Authorizes this exact call to run once. Budget limits still apply. It does not raise the budget and does not cover a similar call."
        if hold.state == "PENDING":
            decide = (
                f'<form class="approve" method="post" action="/hold/{esc(hold.hold_id)}/approve" aria-labelledby="ap">{form}'
                f'<h3 class="sr-only" id="ap">Approve this exact {noun}, once</h3>'
                f'<div class="fingerprint-box"><p class="hint" id="confirm-hint">Fingerprint characters to type:</p>'
                f'<span class="mono"><strong>{hold.binding[:8]}</strong></span></div>'
                f'<label for="confirm">Type the first 8 characters of the fingerprint to authorize this exact {noun} once</label>'
                f'<input id="confirm" name="confirm" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" required minlength="8" maxlength="8" '
                f'aria-describedby="confirm-hint" class="mono"> '
                f"<button>Approve once</button></form>"
                f'<form class="deny" method="post" action="/hold/{esc(hold.hold_id)}/deny" aria-labelledby="dn">{form}'
                f'<h3 id="dn">Deny</h3><p class="hint">The {noun} will not run.</p>'
                f'<button class="danger">Deny</button></form>')
        else:
            decide = (f'<div class="callout" role="status">This request is already {esc(hold.state.lower())}. Nothing more can be done with it here.</div>'
                      f'<details><summary>Technical details</summary>This call is already {esc(hold.state)}.</details>')
        aside = (f'<aside class="decide" aria-labelledby="dec"><section class="panel"><h2 id="dec">Your decision</h2>{recap}'
                 f'<p class="scope">{scope}</p>{decide}</section></aside>')

        crumb = '<p class="crumb"><a href="/">← Back to the console</a></p>'
        if pay:
            title = f"Review payment: {self._what(call)}"
        else:
            title = f"Held call {hold.hold_id}"
        body = f'{crumb}<div class="hold-layout">{summary}{evidence}{aside}</div>'
        return views.page(title, body, info=self.info)


# ---- the read-only interface --------------------------------------------------------------------------------------------------


class UiServer(_Base):
    """Read-only view of pending holds. It has no approval, login or POST endpoint."""

    def __init__(self, harness, port: int = 0):
        super().__init__(port)
        self.h = harness
        self.info: dict = {}

    def _handler(self):
        srv = self

        class H(_Handler):
            owner = srv

            def do_GET(self):
                if self.headers.get("Host", "") not in srv.allowed_hosts():
                    return self._text(403, "bad host")
                if urllib.parse.urlparse(self.path).path != "/":
                    return self._text(404, "not found")
                rows = "".join(f"<li>{html.escape(h.hold_id)}: {html.escape(h.call.tool)} ({html.escape(h.reason_code)})</li>"
                               for h in srv.h.pending_holds())
                self._send(200, views.page("Held calls (read only)", (
                    f'<div class="panel"><ul>{rows or "<li>none</li>"}</ul><p class="muted">Decisions are made only in the approval application.</p></div>'),
                    info=srv.info, nav=False))

            def do_POST(self):
                self._read_body()
                self._method_not_allowed()

        return H
