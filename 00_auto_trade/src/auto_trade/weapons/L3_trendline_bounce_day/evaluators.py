"""Trigger and invalidation evaluators owned by L3_trendline_bounce_day."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import (
    closed_reclaim_at_or_after_not_before_evaluator,
    ladder_add_never_arms_evaluator,
)
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY


TRIGGER_EVALUATORS = {
    (
        "trendline_retest_hold",
        "closed_bar_rejects_projected_trendline_band",
    ): closed_reclaim_at_or_after_not_before_evaluator,
    LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_bar_beyond_projected_trendline_buffer": (
        closed_boundary_invalidation_evaluator
    ),
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
