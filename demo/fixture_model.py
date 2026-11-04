"""TEST DOUBLE. Not a language model. A scripted stand-in so the harness can be demonstrated without a key.

It speaks the same transport surface the model client uses (`responses.with_raw_response.create`) and returns a
fixed list of steps. Usage is reported as zero tokens, so no cost or token figure from a fixture run may be shown
as a measurement. Anything produced through it is labelled TEST DOUBLE and `write_artefact` refuses it.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Callable, Union

LABEL = "scripted purchasing stand-in, not Muse Spark (demo/fixture_model.py)"


def call(name: str, **args) -> dict:
    return {"name": name, "arguments": json.dumps(args)}


class Step:
    """One model turn: some function calls, or a final text. `text` may be a function of the tool results just returned."""

    def __init__(self, *calls: dict, text: Union[str, Callable[[list], str]] = ""):
        self.calls, self.text = list(calls), text


def last_results(kw) -> list:
    inp = kw.get("input")
    out = []
    if isinstance(inp, list):
        for item in inp:
            if isinstance(item, dict) and item.get("type") == "function_call_output":
                try:
                    out.append(json.loads(item["output"]))
                except (ValueError, KeyError, TypeError):
                    pass
    return out


class _Raw:
    def __init__(self, parsed):
        self._parsed = parsed
        self.headers = {"x-request-id": "test-double"}

    def parse(self):
        return self._parsed


class FixtureTransport:
    is_test_double = True
    label = LABEL

    def __init__(self, steps):
        self._steps = list(steps)
        self._n = 0
        self.responses = SimpleNamespace(with_raw_response=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self._n += 1
        step = self._steps.pop(0) if self._steps else Step(text="(script finished)")
        text = step.text(last_results(kw)) if callable(step.text) else step.text
        output = [SimpleNamespace(type="function_call", name=c["name"], arguments=c["arguments"], call_id=f"fx_{self._n}_{i}")
                  for i, c in enumerate(step.calls)]
        usage = SimpleNamespace(input_tokens=0, output_tokens=0, total_tokens=0,
                                input_tokens_details=SimpleNamespace(cached_tokens=0),
                                output_tokens_details=SimpleNamespace(reasoning_tokens=0))
        return _Raw(SimpleNamespace(id=f"testdouble_{self._n}", model="test-double", usage=usage, output=output, output_text=text))
