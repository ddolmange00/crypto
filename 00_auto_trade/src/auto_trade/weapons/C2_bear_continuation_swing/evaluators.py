"""C2 trigger and invalidation evaluator ownership."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import new_closed_reclaim_evaluator


TRIGGER_EVALUATORS = {
    (
        "c2_bear_cont_retest",
        "new_closed_15m_rejects_broken_support_after_break",
    ): new_closed_reclaim_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_15m_above_bear_continuation_boundary": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
