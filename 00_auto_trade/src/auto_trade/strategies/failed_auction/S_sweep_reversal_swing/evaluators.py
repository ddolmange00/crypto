"""Trigger and invalidation evaluators owned by S_sweep_reversal_swing."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import new_closed_reclaim_evaluator


TRIGGER_EVALUATORS = {
    (
        "liquidity_sweep_reclaim",
        "close_reenters_range_after_sweep",
    ): new_closed_reclaim_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_bar_beyond_boundary": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
