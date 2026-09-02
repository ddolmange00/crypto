"""C2 trigger and invalidation evaluator ownership."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import ladder_add_never_arms_evaluator, new_closed_reclaim_evaluator
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY


TRIGGER_EVALUATORS = {
    (
        "c2_bear_cont_retest",
        "new_closed_15m_rejects_broken_support_after_break",
    ): new_closed_reclaim_evaluator,
    (
        "c2_bull_cont_retest",
        "new_closed_15m_holds_broken_resistance_after_break",
    ): new_closed_reclaim_evaluator,
    LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_15m_above_bear_continuation_boundary": closed_boundary_invalidation_evaluator,
    "closed_15m_below_bull_continuation_boundary": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
