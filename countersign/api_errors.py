"""What a failed call to the Meta Model API means, in plain words.

explain(exc) sorts an exception from the model client into one kind and says what to do about it. Kinds whose cause
will not go away on the next request (account, auth, not_found, no_key) set stop_run: an evaluation stops at once
instead of sending more requests that will be refused the same way. Nothing here retries or substitutes a script.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .redact import redact

_ACCOUNT_WORDS = ("restrict", "billing", "payment method", "insufficient", "quota", "credit", "suspend", "hold on your", "spend limit")


@dataclass(frozen=True)
class ApiProblem:
    kind: str  # account | auth | not_found | no_key | setup | rate_limit | request | server | network | other
    status: object  # the HTTP status, or None when nothing came back
    detail: str  # the provider's own words, credentials removed, shortened
    message: str  # what it means and what to do
    stop_run: bool

    def as_dict(self) -> dict:
        return asdict(self)


def _detail(exc: BaseException) -> str:
    parts = [str(getattr(exc, "message", "") or "")]
    body = getattr(exc, "body", None)
    if body:
        parts.append(str(body))
    if not parts[0]:
        parts[0] = str(exc)
    text = " ".join(p for p in parts if p).strip() or type(exc).__name__
    return redact(text)[:240]


def error_body(exc: BaseException, limit: int = 600) -> str:
    """The provider's own error text and body, credentials removed, for the run record (longer than explain's detail)."""
    parts = [str(getattr(exc, "message", "") or "")]
    body = getattr(exc, "body", None)
    if body:
        parts.append(str(body))
    if not parts[0]:
        parts[0] = str(exc)
    text = " ".join(p for p in parts if p).strip() or type(exc).__name__
    return redact(text)[:limit]


def explain(exc: BaseException) -> ApiProblem:
    name = type(exc).__name__
    if name == "MissingModelKey":
        return ApiProblem("no_key", None, redact(str(exc))[:240],
                          "MODEL_API_KEY is not set in the terminal that started this. Nothing was sent.", True)
    if isinstance(exc, ImportError) and (getattr(exc, "name", "") or "").split(".")[0] == "openai":
        return ApiProblem("setup", None, redact(str(exc))[:240],
                          "The OpenAI Python package (used to reach the Meta Model API) is not installed in this environment. "
                          "Install it with:  .venv\\Scripts\\python -m pip install -e .[model]   Nothing was sent.", True)
    status = getattr(exc, "status_code", None)
    detail = _detail(exc)
    low = detail.lower()
    if status in (402, 403) or (status == 429 and any(w in low for w in ("quota", "insufficient", "billing", "credit"))):
        return ApiProblem("account", status, detail,
                          f"The Meta account refused the request (HTTP {status}). This usually means the account is restricted "
                          "or billing is not set up: open Billing in the Meta developer console, clear the restriction, then run "
                          "again. Nothing was measured.", True)
    if status == 401:
        return ApiProblem("auth", status, detail,
                          "The Meta Model API rejected the key (HTTP 401). Check MODEL_API_KEY in this terminal. Nothing was measured.", True)
    if status == 404:
        return ApiProblem("not_found", status, detail,
                          "The model or endpoint was not found (HTTP 404). Check the model id and that the account can use it.", True)
    if status == 429:
        return ApiProblem("rate_limit", status, detail,
                          "Rate limited (HTTP 429) after the client's own retries. Wait a minute and run again.", False)
    if status is not None and int(status) >= 500:
        return ApiProblem("server", status, detail,
                          f"The Meta Model API had a server error (HTTP {status}) after the client's own retries. "
                          "The request may have been billed; the spend guard counted it at the worst case.", False)
    if status is not None:
        if any(w in low for w in _ACCOUNT_WORDS):
            return ApiProblem("account", status, detail,
                              f"The Meta account refused the request (HTTP {status}): see Billing in the Meta developer console. "
                              "Nothing was measured.", True)
        return ApiProblem("request", status, detail,
                          f"The Meta Model API refused this request (HTTP {status}). This is a request-shape problem in this "
                          "code, not a model outcome.", False)
    if "timeout" in name.lower() or "connection" in name.lower() or "timed out" in low:
        return ApiProblem("network", None, detail,
                          "No answer from the Meta Model API (network or timeout). Check the network connection "
                          "and run again.", False)
    return ApiProblem("other", None, detail, f"The model call failed ({name}).", False)
