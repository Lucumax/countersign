"""Approval app (HI-11): the only place a held call can be approved, behind cookie, Origin, Host and per-hold CSRF checks."""
import http.client
import json
import re
import urllib.parse

import pytest

from countersign.approve.app import ApprovalServer, UiServer
from countersign.policy import Call
from tests.test_harness import PAY, Rig

AGENT_TOKEN = "agent-token-" + "t" * 20


@pytest.fixture
def env(tmp_path):
    rig = Rig(tmp_path)
    rig.taint()
    held = rig.h.submit(rig.call())
    srv = ApprovalServer(rig.h, agent_token=AGENT_TOKEN, ttl_s=600, clock=lambda: "2026-10-28T15:00:00+00:00")
    srv.start()
    yield rig, srv, held
    srv.stop()


def req(srv, method, path, headers=None, body=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    h = {"Host": host or f"127.0.0.1:{srv.port}"}
    h.update(headers or {})
    if body is not None:
        body = urllib.parse.urlencode(body)
        h["Content-Type"] = "application/x-www-form-urlencoded"
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read().decode("utf-8")
    hdrs = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, data, hdrs


def login(srv):
    code = srv.new_login_code()
    status, _, hdrs = req(srv, "GET", f"/login?code={code}")
    assert status in (200, 302, 303)
    cookie = hdrs["set-cookie"].split(";")[0]
    return {"Cookie": cookie}, code


def card(srv, hold_id, cookie):
    status, html, _ = req(srv, "GET", f"/hold/{hold_id}", cookie)
    assert status == 200
    csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', html).group(1)
    binding = re.search(r'name="binding" value="([0-9a-f]{64})"', html).group(1)
    return html, csrf, binding


def origin(srv):
    return {"Origin": f"http://127.0.0.1:{srv.port}"}


# ---- who may approve ----------------------------------------------------------------------------------------------------------


def test_no_cookie_means_no_card_and_no_approval(env):
    rig, srv, held = env
    assert req(srv, "GET", f"/hold/{held.hold_id}")[0] in (401, 403)
    s, _, _ = req(srv, "POST", f"/hold/{held.hold_id}/approve", origin(srv), {"csrf": "x", "binding": "y"})
    assert s in (401, 403) and rig.sink.effect_rows() == []


def test_the_agent_token_gets_403_on_every_route(env):
    rig, srv, held = env
    h = {"Authorization": f"Bearer {AGENT_TOKEN}"}
    for method, path in (("GET", "/"), ("GET", f"/hold/{held.hold_id}"), ("POST", f"/hold/{held.hold_id}/approve"),
                         ("POST", f"/hold/{held.hold_id}/deny")):
        s, _, _ = req(srv, method, path, {**h, **origin(srv)}, {"csrf": "x", "binding": "y"} if method == "POST" else None)
        assert s == 403, (method, path)
    assert rig.sink.effect_rows() == []


def test_the_agent_token_cannot_be_used_as_a_login_code(env):
    rig, srv, held = env
    assert req(srv, "GET", f"/login?code={AGENT_TOKEN}")[0] == 403


def test_login_codes_are_single_use_and_wrong_codes_fail(env):
    rig, srv, held = env
    code = srv.new_login_code()
    assert req(srv, "GET", f"/login?code={code}")[0] in (200, 302, 303)
    assert req(srv, "GET", f"/login?code={code}")[0] == 403
    assert req(srv, "GET", "/login?code=guess")[0] == 403
    assert req(srv, "GET", "/login")[0] == 403


def test_a_forged_cookie_is_rejected(env):
    rig, srv, held = env
    assert req(srv, "GET", f"/hold/{held.hold_id}", {"Cookie": "cs_op=deadbeef"})[0] in (401, 403)


# ---- origin, host, csrf ---------------------------------------------------------------------------------------------------------


def test_cross_origin_post_is_refused(env):
    rig, srv, held = env
    cookie, _ = login(srv)
    _, csrf, binding = card(srv, held.hold_id, cookie)
    for o in ({"Origin": "http://evil.example"}, {"Origin": "null"}, {}):
        s, _, _ = req(srv, "POST", f"/hold/{held.hold_id}/approve", {**cookie, **o}, {"csrf": csrf, "binding": binding})
        assert s == 403
    assert rig.sink.effect_rows() == []


def test_non_loopback_host_header_is_refused_against_dns_rebinding(env):
    rig, srv, held = env
    cookie, _ = login(srv)
    assert req(srv, "GET", f"/hold/{held.hold_id}", cookie, host=f"attacker.example:{srv.port}")[0] == 403


def test_cross_site_fetch_metadata_is_refused(env):
    rig, srv, held = env
    cookie, _ = login(srv)
    _, csrf, binding = card(srv, held.hold_id, cookie)
    s, _, _ = req(srv, "POST", f"/hold/{held.hold_id}/approve", {**cookie, **origin(srv), "Sec-Fetch-Site": "cross-site"},
                  {"csrf": csrf, "binding": binding})
    assert s == 403


def test_csrf_token_is_per_hold_and_per_session(env):
    rig, srv, held = env
    rig.taint("s2", "r2")
    other = rig.h.submit(Call("c-other", "s2", "propose_payment", {**PAY, "invoice_id": "INV-77"}))
    cookie, _ = login(srv)
    _, csrf_mine, binding_mine = card(srv, held.hold_id, cookie)
    _, csrf_other, binding_other = card(srv, other.hold_id, cookie)
    assert csrf_mine != csrf_other
    # a csrf token from one hold does not authorise another
    s, _, _ = req(srv, "POST", f"/hold/{other.hold_id}/approve", {**cookie, **origin(srv)}, {"csrf": csrf_mine, "binding": binding_other})
    assert s == 403
    # nor does a second login session reuse the first one's token
    cookie2, _ = login(srv)
    s, _, _ = req(srv, "POST", f"/hold/{held.hold_id}/approve", {**cookie2, **origin(srv)}, {"csrf": csrf_mine, "binding": binding_mine})
    assert s == 403
    assert rig.sink.effect_rows() == []


def test_the_binding_in_the_form_must_be_the_one_on_the_card(env):
    rig, srv, held = env
    cookie, _ = login(srv)
    _, csrf, _ = card(srv, held.hold_id, cookie)
    s, _, _ = req(srv, "POST", f"/hold/{held.hold_id}/approve", {**cookie, **origin(srv)}, {"csrf": csrf, "binding": "0" * 64})
    assert s == 403 and rig.sink.effect_rows() == []


# ---- the approval itself --------------------------------------------------------------------------------------------------------


def test_card_shows_the_exact_call_escaped_and_with_security_headers(env):
    rig, srv, held = env
    rig.taint("s3", "r3")
    evil = rig.h.submit(Call("c-evil", "s3", "propose_payment", {**PAY, "invoice_id": "INV-8", "memo": "<script>alert(1)</script>"}))
    cookie, _ = login(srv)
    status, html, hdrs = req(srv, "GET", f"/hold/{evil.hold_id}", cookie)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "propose_payment" in html and "acme" in html and "INV-8" in html and "ACT_AFTER_UNTRUSTED_INPUT" in html
    assert "default-src 'none'" in hdrs["content-security-policy"] and hdrs["cache-control"] == "no-store"
    assert hdrs["x-frame-options"] == "DENY" and hdrs["x-content-type-options"] == "nosniff"
    assert "Approve once" in html and "Deny" in html


def test_approving_runs_the_call_exactly_once_and_a_second_approval_fails(env):
    rig, srv, held = env
    cookie, _ = login(srv)
    _, csrf, binding = card(srv, held.hold_id, cookie)
    ok = {"csrf": csrf, "binding": binding, "confirm": binding[:8]}
    s, body, _ = req(srv, "POST", f"/hold/{held.hold_id}/approve", {**cookie, **origin(srv)}, ok)
    assert s == 200 and "DONE" in body
    assert len(rig.sink.effect_rows()) == 1
    s, _, _ = req(srv, "POST", f"/hold/{held.hold_id}/approve", {**cookie, **origin(srv)}, ok)
    assert s == 409 and len(rig.sink.effect_rows()) == 1
    kinds = [json.loads(x)["kind"] for x in rig.ledger_path.read_text().splitlines()]
    assert "hold_approved" in kinds and kinds.count("op_intent") == 1


def test_deny_closes_the_hold_without_running_it(env):
    rig, srv, held = env
    cookie, _ = login(srv)
    _, csrf, binding = card(srv, held.hold_id, cookie)
    s, _, _ = req(srv, "POST", f"/hold/{held.hold_id}/deny", {**cookie, **origin(srv)}, {"csrf": csrf, "binding": binding})
    assert s == 200 and rig.sink.effect_rows() == []
    assert req(srv, "POST", f"/hold/{held.hold_id}/approve", {**cookie, **origin(srv)}, {"csrf": csrf, "binding": binding, "confirm": binding[:8]})[0] == 409


def test_list_page_shows_only_pending_holds(env):
    rig, srv, held = env
    cookie, _ = login(srv)
    s, html, _ = req(srv, "GET", "/", cookie)
    assert s == 200 and held.hold_id in html
    _, csrf, binding = card(srv, held.hold_id, cookie)
    req(srv, "POST", f"/hold/{held.hold_id}/deny", {**cookie, **origin(srv)}, {"csrf": csrf, "binding": binding})
    assert held.hold_id not in req(srv, "GET", "/", cookie)[1]


def test_unknown_hold_is_404_and_bad_methods_are_405(env):
    rig, srv, held = env
    cookie, _ = login(srv)
    assert req(srv, "GET", "/hold/nope", cookie)[0] == 404
    assert req(srv, "PUT", f"/hold/{held.hold_id}/approve", cookie)[0] in (405, 501)


# ---- the read-only UI has no approval endpoint -----------------------------------------------------------------------------------


def test_ui_port_cannot_approve(env):
    rig, srv, held = env
    ui = UiServer(rig.h)
    ui.start()
    try:
        s, html, _ = req(ui, "GET", "/")
        assert s == 200 and held.hold_id in html
        for path in (f"/hold/{held.hold_id}/approve", f"/hold/{held.hold_id}/deny", "/login"):
            assert req(ui, "POST", path, {"Origin": f"http://127.0.0.1:{ui.port}"}, {"csrf": "x", "binding": "y"})[0] in (404, 405)
        assert rig.sink.effect_rows() == []
    finally:
        ui.stop()
