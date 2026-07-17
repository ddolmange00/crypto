"""Trigger and invalidation evaluators owned by A5_htf_day_pullback."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import mark_inside_band_evaluator


TRIGGER_EVALUATORS = {
    (
        "a5_pullback_breakout_limit",
        "mark_inside_pullback_breakout_leg",
    ): mark_inside_band_evaluator,
}
INVALIDATION_EVALUATORS = {
    "a5_closed_bar_breaks_pullback_swing": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
