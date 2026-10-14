"""Minimal causal market-stage classifier (per-horizon state, not one 4H label)."""
from __future__ import annotations

from ..data.models import Bar
from .models import MarketStage


def classify_stage(bars: list[Bar], as_of: int, fast: int = 5, slow: int = 20) -> MarketStage:
    if as_of < slow or as_of >= len(bars):
        return MarketStage.UNKNOWN
    closes = [b.close for b in bars[:as_of + 1]]
    ma_f = sum(closes[-fast:]) / fast
    ma_s = sum(closes[-slow:]) / slow
    prev_f = sum(closes[-fast - 1:-1]) / fast
    rng = max(closes[-slow:]) - min(closes[-slow:])
    if rng > 0 and abs(bars[as_of].close - bars[as_of].open) / rng > 0.35 and \
            abs(closes[-1] / closes[-2] - 1) > 0.02:
        return MarketStage.SHOCK
    if ma_f > ma_s and closes[-1] >= prev_f:
        return MarketStage.ADVANCE
    if ma_f > ma_s and closes[-1] < prev_f:
        return MarketStage.PULLBACK
    if ma_f < ma_s and closes[-1] <= prev_f:
        return MarketStage.WEAKENING
    if ma_f < ma_s and closes[-1] > prev_f:
        return MarketStage.RESUME
    return MarketStage.UNKNOWN
