"""Trigger and invalidation evaluators owned by BM1_momentum_burst_scalp."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import new_closed_reclaim_evaluator


TRIGGER_EVALUATORS = {
    (
        "bm1_shallow_impulse_retrace",
        "new_closed_15m_reclaims_retrace_after_source_impulse",
    ): new_closed_reclaim_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_15m_breaks_impulse_origin_with_prior_atr_buffer": (
        closed_boundary_invalidation_evaluator
    ),
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
