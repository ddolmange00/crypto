"""Partial reduce / trail candidates (MGMT-04). No auto full exit on target."""
from __future__ import annotations


def partial_qty(open_qty: float, fraction: float) -> float:
    if not 0 < fraction < 1:
        raise ValueError("partial fraction must be in (0,1)")
    return open_qty * fraction


def trail_candidate(side: str, ref_price: float, atr: float,
                    mult: float = 2.0) -> float:
    if side == "LONG":
        return ref_price - mult * atr
    return ref_price + mult * atr
