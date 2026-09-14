"""Trigger and invalidation evaluators owned by L2_naked_poc_magnet_scalp.

The trigger reuses the shared closed-reversal-body mark-inside semantics; the
invalidation combines the shared closed reversal-extreme break with an L2-owned
pre-touch check: once any closed M15 bar after scenario creation touches the
untouched session POC, the magnet thesis is consumed and the scenario is void.
"""

from __future__ import annotations

from auto_trade.entry.invalidation import (
    ClosedBarTerminalEvaluator,
    closed_boundary_invalidation_evaluator,
)
from auto_trade.entry.trigger import mark_inside_band_evaluator
from auto_trade.market_data.models import SymbolSnapshot, Timeframe
from auto_trade.setup.models import LegSpec, ScenarioCandidate


def naked_poc_magnet_invalidation_evaluator(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    snapshot: SymbolSnapshot,
) -> bool:
    """Invalid when the closed reversal extreme breaks, or when the untouched
    session POC is pre-touched by any closed bar after the scenario was created.

    Resolution is closed M15 only (no intrabar path) — a 4x improvement over the
    hourly naked-POC fact yet still fail-closed against unconfirmed bars.
    """
    if closed_boundary_invalidation_evaluator(scenario, leg, snapshot):
        return True
    try:
        timeframe = Timeframe(leg.trigger.timeframe)
    except ValueError:
        raise ValueError("unsupported invalidation timeframe") from None
    # The L2 blueprint (blueprint.py) emits exactly one payoff target whose
    # anchor_id is the NAKED_POC micro-anchor's profile_id — a per-fact SHA hash,
    # not a value this evaluator can key on independently. The scenario carries no
    # other non-positional reference to that anchor_id, so we make the single-POC-
    # target invariant explicit and fail loudly rather than silently reading the
    # wrong band: any future multi-target payoff must add anchor_id keying here.
    targets = scenario.payoff.targets
    if len(targets) != 1:
        raise ValueError(
            "L2 magnet invalidation requires exactly one payoff target (the "
            f"untouched session POC); got {len(targets)}"
        )
    poc_band = targets[0].band
    for candle in snapshot.candles.get(timeframe, ()):
        if candle.close_time > snapshot.coherent_watermark:
            continue
        if candle.close_time <= scenario.created_at:
            continue
        # Identical band-overlap regula to the naked-POC fact producer
        # (levels/naked_poc.py:182): bar.low <= band.high and bar.high >= band.low.
        if candle.low <= poc_band.high and candle.high >= poc_band.low:
            return True
    return False


TRIGGER_EVALUATORS = {
    (
        "npoc_reversal_entry_window",
        "mark_remains_inside_closed_reversal_body",
    ): mark_inside_band_evaluator,
}
INVALIDATION_EVALUATORS = {
    # Candle-only composite: entry folds post-birth terminal events while direct
    # calls retain the existing latest-close / post-birth POC-touch contract.
    "closed_break_or_poc_pretouch": ClosedBarTerminalEvaluator(
        naked_poc_magnet_invalidation_evaluator, context_bars=0
    ),
}


__all__ = [
    "INVALIDATION_EVALUATORS",
    "TRIGGER_EVALUATORS",
    "naked_poc_magnet_invalidation_evaluator",
]
