"""Trigger and invalidation evaluators owned by A6_breakdown_short_swing."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import mark_inside_band_evaluator


TRIGGER_EVALUATORS = {
    (
        "a6_breakdown_retest_limit",
        "mark_inside_breakdown_leg",
    ): mark_inside_band_evaluator,
}
INVALIDATION_EVALUATORS = {
    "a6_closed_bar_recovers_breakdown_stop": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
