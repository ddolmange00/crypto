"""Funding accrual (signed; observed funding vs actual settlement separated)."""
from __future__ import annotations


def accrue(open_qty: float, funding_per_bar: float) -> float:
    return open_qty * funding_per_bar
