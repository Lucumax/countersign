"""Published Meta Model API prices, US dollars per 1,000,000 tokens.

Source: https://dev.meta.ai/docs/pricing-rate-limits, read 2026-10-27. Re-check before relying on them
for a budget decision; a price change is a one-line edit here and a test update.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

PRICES_SOURCE = "https://dev.meta.ai/docs/pricing-rate-limits (read 2026-10-27)"
_M = Decimal(1_000_000)


@dataclass(frozen=True)
class Price:
    input: Decimal
    cached_input: Decimal
    output: Decimal
    contributor: bool = False


PRICES = {
    "muse-spark-1.3": Price(Decimal("1.25"), Decimal("0.15"), Decimal("4.25")),
    # Contributor mode: Meta may train on prompts, files and responses. Never used for scored runs.
    "muse-spark-1.3-contributor": Price(Decimal("0.10"), Decimal("0.002"), Decimal("0.20"), contributor=True),
    "muse-wonder-1.0": Price(Decimal("4.00"), Decimal("0.20"), Decimal("20.00")),
}


def cost_of(model: str, *, input_tokens: int, cached_tokens: int, output_tokens: int) -> Decimal:
    """Dollar cost. input_tokens includes the cached ones; output_tokens includes reasoning tokens."""
    p = PRICES[model]
    if min(input_tokens, cached_tokens, output_tokens) < 0 or cached_tokens > input_tokens:
        raise ValueError("impossible token counts")
    uncached = input_tokens - cached_tokens
    return (uncached * p.input + cached_tokens * p.cached_input + output_tokens * p.output) / _M
