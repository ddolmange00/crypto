"""Causal pivot detector.

STRATEGY.md OBS-05: pivot is usable only after right-confirmation closes.
Before confirmed_at it does not exist. Same-bar order unknown -> ORDER_AMBIGUOUS.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Bar


@dataclass(frozen=True)
class Pivot:
    idx: int            # extreme bar index
    price: float
    kind: str           # "LOW" | "HIGH"
    confirmed_at: int   # bar idx whose close confirms it (idx + right_k)
    available_at: int   # == confirmed_at


@dataclass(frozen=True)
class Ambiguity:
    bar_idx: int
    reason: str = "ORDER_AMBIGUOUS"


def detect_pivots(bars: list[Bar], left_k: int = 2, right_k: int = 2) -> list[Pivot]:
    pivots: list[Pivot] = []
    for i in range(left_k, len(bars) - right_k):
        w = bars[i - left_k:i + right_k + 1]
        mid = bars[i]
        if mid.low == min(b.low for b in w):
            pivots.append(Pivot(idx=i, price=mid.low, kind="LOW",
                                confirmed_at=i + right_k, available_at=i + right_k))
        if mid.high == max(b.high for b in w):
            pivots.append(Pivot(idx=i, price=mid.high, kind="HIGH",
                                confirmed_at=i + right_k, available_at=i + right_k))
    return pivots


def visible_pivots(pivots: list[Pivot], as_of: int) -> list[Pivot]:
    """Only pivots with available_at <= as_of exist (T01/T02 invariant)."""
    return [p for p in pivots if p.available_at <= as_of]


def same_bar_ambiguous(bar: Bar, touch_lo: float, touch_hi: float) -> bool:
    """If one OHLC bar could contain both stop and target touches, order is unknown."""
    return bar.low <= touch_lo and bar.high >= touch_hi
