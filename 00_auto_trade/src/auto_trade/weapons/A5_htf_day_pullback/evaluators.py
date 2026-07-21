"""Trigger and invalidation evaluators owned by A5_htf_day_pullback."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import ladder_add_never_arms_evaluator, mark_inside_band_evaluator
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY


TRIGGER_EVALUATORS = {
    (
        "a5_pullback_breakout_limit",
        "mark_inside_pullback_breakout_leg",
    ): mark_inside_band_evaluator,
    LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
}
INVALIDATION_EVALUATORS = {
    "a5_closed_bar_breaks_pullback_swing": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
