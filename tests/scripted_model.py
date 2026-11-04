"""SCRIPTED TEST MODEL. Not a model. Lives in tests/ only and must never appear in a demo, a result or a video.

It replays a fixed list of turns through the same transport surface the model client uses, so the agent
loop and the extractor can be tested without a key. Each step is a dict: {"calls": [{"name", "arguments"}],
"text": str} plus optional token counts, or a function of the request that returns such a dict.
"""
from __future__ import annotations

import json

from tests.fakes import FakeTransport

READER_LABEL = "SCRIPTED TEST MODEL (not a model)"


def call(name: str, **args) -> dict:
    return {"name": name, "arguments": json.dumps(args)}


def step(*calls, text: str = "", usage_in: int = 800, usage_out: int = 60) -> dict:
    return {"calls": list(calls), "text": text, "in": usage_in, "out": usage_out}


class ScriptedModel(FakeTransport):
    """Replays `steps` in order; a step may be a callable taking the request kwargs."""

    def __init__(self, steps):
        steps = list(steps)

        def respond(kw):
            if not steps:
                return step(text="(script exhausted)")
            nxt = steps.pop(0)
            return nxt(kw) if callable(nxt) else nxt

        super().__init__(respond)
        self.label = READER_LABEL
