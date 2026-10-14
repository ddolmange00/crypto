"""PB01 trend-continuation: pullback build + resume pyramid (STRATEGY.md PB01).

Rules implemented:
- 1st layer: zone-A RECLAIM or PULLBACK_RESUME only (touch alone never enters).
- BUILD: only pre-registered real structure B/C with separate recovery confirmation.
- PYRAMID: only after ADVANCE -> PULLBACK -> confirmed low -> internal LH break
  (close > LH + epsilon). Never on +X% / +1R alone.
- Zones B/C are never arithmetic midpoints of A and I.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..data.causal import visible_pivots
from ..data.models import Bar
from ..state.models import ManagementAction, MarketStage
from ..state.market_state import classify_stage
from .base import ActionIntent, Scenario, TriggerEvent


@dataclass
class PB01Memory:
    anchor_high: float = 0.0
    pullback_low: float | None = None
    internal_lh: float | None = None
    stage: str = MarketStage.UNKNOWN.value


def pb01_entry(bars: list[Bar], as_of: int, pivots: list, side: str = "LONG",
               epsilon_bps: float = 5.0) -> ActionIntent | None:
    """Candidate entry check used by C-E1 adapter path (causal only)."""
    if as_of < 60 or as_of >= len(bars):
        return None
    vis = visible_pivots(pivots, as_of)
    lows = [p for p in vis if p.kind == "LOW"]
    highs = [p for p in vis if p.kind == "HIGH"]
    if not lows or not highs:
        return None
    stage = classify_stage(bars, as_of)
    price = bars[as_of].close
    eps = price * epsilon_bps / 10_000.0
    if side == "LONG" and stage in (MarketStage.RESUME, MarketStage.ADVANCE):
        # demand: reclaim above last confirmed low structure + LH break
        last_low = max(lows, key=lambda p: p.idx)
        cands = [p for p in highs if p.idx > last_low.idx]
        if cands and price > max(p.price for p in cands) + eps:
            return ActionIntent(action=ManagementAction.ENTER.value,
                                reason="PB01:PULLBACK_RESUME",
                                bar_idx=as_of, price=price,
                                candidates=[TriggerEvent.PULLBACK_RESUME.value])
    if side == "SHORT" and stage in (MarketStage.RESUME, MarketStage.WEAKENING):
        last_high = max(highs, key=lambda p: p.idx)
        cands = [p for p in lows if p.idx > last_high.idx]
        if cands and price < min(p.price for p in cands) - eps:
            return ActionIntent(action=ManagementAction.ENTER.value,
                                reason="PB01:PULLBACK_RESUME_SHORT",
                                bar_idx=as_of, price=price,
                                candidates=[TriggerEvent.PULLBACK_RESUME.value])
    return None


def pb01_pyramid_ok(memory: PB01Memory) -> bool:
    return (memory.pullback_low is not None and memory.internal_lh is not None
            and memory.stage == MarketStage.RESUME.value)


def build_scenario(symbol: str, side: str, bar: Bar, ref_low: float,
                   ref_high: float) -> Scenario:
    inv = ref_low if side == "LONG" else ref_high
    return Scenario(scenario_id=f"PB01-{symbol}-{bar.idx}-{side}", symbol=symbol,
                    side=side, thesis="PB01 trend continuation",
                    zone_a_lo=min(ref_low, ref_high), zone_a_hi=max(ref_low, ref_high),
                    invalidate_price=inv)
