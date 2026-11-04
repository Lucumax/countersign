"""SIMULATED OPERATOR. A script that clicks through the approval application over HTTP, for repeatable runs and tests.

It stands in for a person and is labelled that way wherever its output is shown. It goes through the same login,
cookie, Origin and CSRF path a browser does; it has no shortcut into the harness.
"""
from __future__ import annotations

import http.client
import re
import urllib.parse

LABEL = "SIMULATED OPERATOR (a script standing in for a person)"


class OperatorSession:
    def __init__(self, server):
        self.srv = server
        self.cookie = ""
        self.last_referrer_policy = None  # the Referrer-Policy of the last page served, as a browser would remember it
        self.force_referrer_policy = None  # tests only: pretend the page was served with this policy
        self._login("/")

    def _req(self, method, path, headers=None, form=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=60)
        h = {"Host": f"127.0.0.1:{self.srv.port}", **(headers or {})}
        if self.cookie:
            h["Cookie"] = self.cookie
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form)
            h["Content-Type"] = "application/x-www-form-urlencoded"
            # like Chromium: a same-origin form POST from a page served with Referrer-Policy: no-referrer carries "Origin: null"
            policy = (self.force_referrer_policy or self.last_referrer_policy or "").strip().lower()
            h["Origin"] = "null" if policy == "no-referrer" else f"http://127.0.0.1:{self.srv.port}"
            h["Sec-Fetch-Site"] = "same-origin"
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        text = r.read().decode("utf-8")
        hdrs = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        if "referrer-policy" in hdrs:
            self.last_referrer_policy = hdrs["referrer-policy"]
        return r.status, text, hdrs

    def _login(self, nxt):
        url = self.srv.login_url(nxt)
        path = url.split(str(self.srv.port), 1)[1]
        status, _, hdrs = self._req("GET", path)
        if status != 303:
            raise RuntimeError(f"login failed ({status})")
        self.cookie = hdrs["set-cookie"].split(";")[0]

    def get(self, path):
        return self._req("GET", path)

    def post(self, path, form):
        return self._req("POST", path, form=form)

    def decide(self, hold_id: str, approve: bool):
        status, page, _ = self.get(f"/hold/{hold_id}")
        if status != 200:
            raise RuntimeError(f"cannot open the card ({status})")
        csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)
        binding = re.search(r'name="binding" value="([0-9a-f]{64})"', page).group(1)
        form = {"csrf": csrf, "binding": binding}
        if approve:
            form["confirm"] = binding[:8]
        return self.post(f"/hold/{hold_id}/{'approve' if approve else 'deny'}", form)

    def run_scenario(self, key: str):
        _, page, _ = self.get("/")
        m = re.search(r'name="csrf" value="([0-9a-f]+)"><input type="hidden" name="scenario" value="%s"' % re.escape(key), page)
        if not m:
            raise RuntimeError(f"scenario {key} has no Run button (already run?)")
        return self.post("/demo/run", {"csrf": m.group(1), "scenario": key})
