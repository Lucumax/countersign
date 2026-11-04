"""Client for the Meta Model API through the OpenAI SDK (documented endpoint and key variable).

  base URL   https://api.meta.ai/v1          model  muse-spark-1.3
  key        MODEL_API_KEY (environment only; never read from a file, never logged)

Every attempt, retries included, goes through the spend guard: reserve the worst case, send,
settle the actual usage. SDK-level retries are switched off (max_retries=0) so nothing is billed
behind the guard's back; this client retries 429 and 5xx itself, one reservation per attempt.

Only requests whose cost can be bounded are sent: a fixed allow-list of parameters (no extra_body,
no hosted tools, no streaming or background mode, no images or files), function tools only, and
previous_response_id only for a response this client produced, in which case the replayed context
is added to the reservation.

Outcome accounting: a documented client-error status (400, 401, 403, 404, 409, 413, 415, 422, 429)
is treated as not billed. Anything else that fails after sending (5xx or gateway errors, timeouts,
connection errors) may have been billed upstream and is charged at the worst case.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Mapping, Optional

from .prices import cost_of
from .spend_guard import SpendGuard

BASE_URL = "https://api.meta.ai/v1"
DEFAULT_MODEL = "muse-spark-1.3"
ENV_KEY = "MODEL_API_KEY"
MAX_OUTPUT_TOKENS = 100_000
DEFAULT_TIMEOUT = 120.0
UNBILLED_STATUSES = frozenset({400, 401, 403, 404, 409, 413, 415, 422, 429})
ALLOWED_PARAMS = frozenset({
    "model", "input", "max_output_tokens", "tools", "tool_choice", "parallel_tool_calls", "text", "reasoning",
    "temperature", "top_p", "seed", "instructions", "store", "metadata", "prompt_cache_key",
    "prompt_cache_retention", "previous_response_id",
})
_MEDIA_TYPES = frozenset({"input_image", "input_file", "image_url", "input_audio", "file", "image"})
# input items whose cost is bounded by their own bytes; anything that pulls server-side context (item_reference, hosted tool calls) is refused
_ITEM_TYPES = frozenset({None, "message", "function_call", "function_call_output", "reasoning"})
_PART_TYPES = frozenset({"input_text", "output_text", "text", "summary_text"})


class MissingModelKey(RuntimeError):
    pass


@dataclass
class ModelResult:
    response: Any
    usage: Optional[dict]
    cost: Decimal
    request_id: Optional[str]
    headers: dict = field(default_factory=dict)
    attempts: int = 1


def make_openai_client(*, env: Optional[Mapping[str, str]] = None, base_url: str = BASE_URL,
                       factory: Optional[Callable[..., Any]] = None, timeout: float = DEFAULT_TIMEOUT):
    env = os.environ if env is None else env
    key = env.get(ENV_KEY)
    if not key:
        raise MissingModelKey(f"set {ENV_KEY} in your own terminal environment (never in a file)")
    if not base_url.startswith("https://"):
        raise ValueError("base_url must be https")
    if factory is None:
        from openai import OpenAI  # imported here so the harness core needs no SDK

        factory = OpenAI
    return factory(base_url=base_url, api_key=key, max_retries=0, timeout=timeout)


def _usage_dict(resp: Any) -> Optional[dict]:
    u = getattr(resp, "usage", None)
    if u is None:
        return None
    try:
        det_in = getattr(u, "input_tokens_details", None)
        det_out = getattr(u, "output_tokens_details", None)
        return {
            "input_tokens": int(u.input_tokens),
            "cached_tokens": int(getattr(det_in, "cached_tokens", 0) or 0),
            "output_tokens": int(u.output_tokens),
            "reasoning_tokens": int(getattr(det_out, "reasoning_tokens", 0) or 0),
        }
    except (AttributeError, TypeError, ValueError):
        return None


def _interesting_headers(h: Any) -> dict:
    out = {}
    try:
        items = h.items()
    except AttributeError:
        return out
    for k, v in items:
        lk = str(k).lower()
        if "ratelimit" in lk or "rate-limit" in lk or lk in ("retry-after", "x-request-id", "request-id"):
            out[lk] = str(v)
    return out


def _has_media(x: Any) -> bool:
    if isinstance(x, dict):
        if x.get("type") in _MEDIA_TYPES:
            return True
        return any(_has_media(v) for v in x.values())
    if isinstance(x, list):
        return any(_has_media(v) for v in x)
    return False


def validate_request(kw: Mapping[str, Any], known_contexts: Mapping[str, int]) -> None:
    extra = set(kw) - ALLOWED_PARAMS
    if extra:
        raise ValueError(f"parameters not allowed (cost cannot be bounded): {sorted(extra)}")
    for t in kw.get("tools") or []:
        if not isinstance(t, dict) or t.get("type") != "function":
            raise ValueError("only function tools are allowed (hosted tools are billed separately)")
    if _has_media(kw.get("input")):
        raise ValueError("image, file and audio inputs are not allowed (cost cannot be bounded)")
    inp = kw.get("input")
    if isinstance(inp, list):
        for item in inp:
            if not isinstance(item, dict) or item.get("type") not in _ITEM_TYPES:
                raise ValueError("input item type not allowed (it could pull in context that is billed but not counted)")
            content = item.get("content")
            if isinstance(content, list):
                for part in content:
                    if not isinstance(part, dict) or part.get("type") not in _PART_TYPES:
                        raise ValueError("input content part not allowed")
    elif inp is not None and not isinstance(inp, str):
        raise ValueError("input must be text or a list of items")
    prev = kw.get("previous_response_id")
    if prev is not None and prev not in known_contexts:
        raise ValueError("previous_response_id must name a response produced by this client (its context must be reserved)")


class MetaModelClient:
    def __init__(self, guard, *, transport: Any = None, env: Optional[Mapping[str, str]] = None,
                 factory: Optional[Callable[..., Any]] = None, model: str = DEFAULT_MODEL, max_attempts: int = 3,
                 sleep: Callable[[float], None] = time.sleep, base_url: str = BASE_URL):
        self.guard = guard  # a SpendGuard, or a ScopedSpend over one
        self.model = model
        self.base_url = base_url
        self.max_attempts = max_attempts
        self._sleep = sleep
        self._ctx: dict = {}  # response id -> upper bound on the tokens a follow-up would replay
        self.failed_charges = Decimal(0)  # what the guard charged for failed attempts (5xx, network: worst case); the caller reports it
        self._live_transport = None
        if transport is None:
            transport = make_openai_client(env=env, base_url=base_url, factory=factory)
            if factory is None and base_url == BASE_URL:
                self._live_transport = transport  # the real SDK client for the documented endpoint, built right here
        self._transport = transport

    @property
    def is_live(self) -> bool:
        """True only for the real SDK client this object built for https://api.meta.ai/v1. It cannot be set, and replacing
        the transport afterwards makes it False."""
        return self._live_transport is not None and self._transport is self._live_transport

    @property
    def is_test_double(self) -> bool:
        return not self.is_live

    def __repr__(self) -> str:
        return f"MetaModelClient(model={self.model!r}, base_url={self.base_url!r})"

    def create(self, *, input: Any, max_output_tokens: int, label: Optional[str] = None,
               model: Optional[str] = None, **extra: Any) -> ModelResult:
        if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int) or not (0 < max_output_tokens <= MAX_OUTPUT_TOKENS):
            raise ValueError(f"max_output_tokens must be an integer in 1..{MAX_OUTPUT_TOKENS}")
        model = model or self.model
        kw = {"model": model, "input": input, "max_output_tokens": max_output_tokens, **extra}
        validate_request(kw, self._ctx)
        nbytes = len(json.dumps(kw, default=str, sort_keys=True).encode("utf-8"))
        replay = self._ctx.get(kw.get("previous_response_id"), 0)
        last: Optional[BaseException] = None
        for attempt in range(1, self.max_attempts + 1):
            r = self.guard.reserve(model, input_bytes=nbytes + replay, max_output_tokens=max_output_tokens, label=label)
            try:
                raw = self._transport.responses.with_raw_response.create(**kw)
            except Exception as exc:  # classify, settle, maybe retry
                status = getattr(exc, "status_code", None)
                if status in UNBILLED_STATUSES:
                    self.guard.settle(r, billed=False)
                else:
                    self.failed_charges += self.guard.settle(r, usage=None)  # may have been billed: worst case
                retry = status is None or status == 429 or status >= 500
                last = exc
                if not retry or attempt == self.max_attempts:
                    raise
                self._sleep(self._retry_after(exc, attempt))
                continue
            settled = False
            try:
                resp = raw.parse()
                usage = _usage_dict(resp)
                self.guard.settle(r, usage=usage)
                settled = True
                cost = (
                    cost_of(model, input_tokens=usage["input_tokens"], cached_tokens=usage["cached_tokens"],
                            output_tokens=usage["output_tokens"])
                    if usage else r.worst
                )
            finally:
                if not settled:  # the response arrived but could not be accounted: charge the worst case, never leave it open
                    try:
                        self.guard.settle(r, usage=None)
                    except Exception:
                        pass
            rid = getattr(resp, "id", None)
            if isinstance(rid, str):
                self._ctx[rid] = replay + nbytes + max_output_tokens
            headers = _interesting_headers(getattr(raw, "headers", {}))
            return ModelResult(resp, usage, cost, headers.get("x-request-id") or headers.get("request-id"), headers, attempt)
        raise last  # pragma: no cover

    @staticmethod
    def _retry_after(exc: Exception, attempt: int) -> float:
        try:
            h = exc.response.headers  # type: ignore[attr-defined]
            v = {str(k).lower(): x for k, x in h.items()}.get("retry-after")
            if v is not None:
                return min(float(v), 60.0)
        except (AttributeError, ValueError, TypeError):
            pass
        return min(2.0 ** (attempt - 1), 30.0)
