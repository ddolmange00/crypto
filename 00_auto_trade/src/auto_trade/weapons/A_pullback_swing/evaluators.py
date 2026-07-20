"""Trigger and invalidation evaluators owned by A_pullback_swing."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import new_closed_reclaim_evaluator


TRIGGER_EVALUATORS = {
    ("touch_anchor", "close_reclaims_anchor"): new_closed_reclaim_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_bar_beyond_boundary": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
