"""Exact decimal arithmetic for budgets: no silent rounding.

The default decimal context has 28 digits and rounds quietly, so 10**28 + 1 can equal 10**28 and an
excess disappears. This context has 80 digits and traps Inexact: an operation that would round raises
instead, and the policy treats the exception as a denial (fail closed).
"""
from __future__ import annotations

from decimal import (
    Context,
    DivisionByZero,
    Decimal,
    Inexact,
    InvalidOperation,
    Overflow,
    ROUND_HALF_EVEN,
)

CTX = Context(prec=80, rounding=ROUND_HALF_EVEN, Emin=-999999, Emax=999999,
              traps=[Inexact, Overflow, InvalidOperation, DivisionByZero])


def add(a: Decimal, b: Decimal) -> Decimal:
    return CTX.add(a, b)


def sub(a: Decimal, b: Decimal) -> Decimal:
    return CTX.subtract(a, b)


def mul(a: Decimal, b: Decimal) -> Decimal:
    return CTX.multiply(a, b)
