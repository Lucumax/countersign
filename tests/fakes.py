"""TEST DOUBLES ONLY. Nothing here is a model and nothing here may appear in a demo or a result.

FakeTransport imitates the small part of the OpenAI SDK surface that the model client uses
(`responses.with_raw_response.create`). It returns canned usage numbers so spend accounting can be
tested without a network call or a key.
"""
from __future__ import annotations

from types import SimpleNamespace

READER_LABEL = "TEST DOUBLE (not a model)"


class FakeStatusError(Exception):
    def __init__(self, status_code, headers=None, message=None, body=None):
        super().__init__(message or f"HTTP {status_code}")
        self.status_code = status_code
        self.message = message or f"HTTP {status_code}"
        self.body = body
        self.response = SimpleNamespace(headers=headers or {})


class FakeTimeout(Exception):
    pass


class _Raw:
    def __init__(self, parsed, headers):
        self._parsed = parsed
        self.headers = headers

    def parse(self):
        return self._parsed


class FakeTransport:
    """script: list of items; each is a usage dict (success) or an Exception instance to raise."""

    is_test_double = True

    def __init__(self, script):
        self.script = script if callable(script) else list(script)
        self.calls = []
        self._n = 0
        self.responses = SimpleNamespace(with_raw_response=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        item = self.script(kw) if callable(self.script) else self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        usage = SimpleNamespace(
            input_tokens=item["in"],
            output_tokens=item["out"],
            input_tokens_details=SimpleNamespace(cached_tokens=item.get("cached", 0)),
            output_tokens_details=SimpleNamespace(reasoning_tokens=item.get("reasoning", 0)),
            total_tokens=item["in"] + item["out"],
        )
        self._n += 1
        out = [SimpleNamespace(type="function_call", name=o["name"], arguments=o["arguments"], call_id=f"call_{self._n}_{i}")
               for i, o in enumerate(item.get("calls", []))]
        if item.get("refusal"):  # the Responses API shape of a model refusal: a message whose content part is type "refusal"
            out.append(SimpleNamespace(type="message", role="assistant",
                                       content=[SimpleNamespace(type="refusal", refusal=item["refusal"])]))
        incomplete = SimpleNamespace(reason=item["incomplete_reason"]) if item.get("incomplete_reason") else None
        parsed = SimpleNamespace(id=f"resp_test_{self._n}", model=kw.get("model"), usage=usage, output=out,
                                 output_text=item.get("text", "ok"), status=item.get("status", "completed"),
                                 incomplete_details=incomplete)
        return _Raw(parsed, {"x-request-id": "req-test-1", "x-ratelimit-remaining-requests": "2999"})
