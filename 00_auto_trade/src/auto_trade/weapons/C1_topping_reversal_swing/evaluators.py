"""C1 trigger and invalidation evaluator ownership."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import (
    ladder_add_never_arms_evaluator,
    new_closed_reclaim_evaluator,
)
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY


TRIGGER_EVALUATORS = {
    (
        "c1_topping_neckline_retest",
        "new_closed_15m_rejects_neckline_after_break",
    ): new_closed_reclaim_evaluator,
    (
        "c1_bottoming_neckline_retest",
        "new_closed_15m_holds_neckline_after_break",
    ): new_closed_reclaim_evaluator,
    # rung 은 05 워처가 무장하지 않는다 — 08 관리 레인이 동적 판정으로 발화시킨다(C2 와 동일).
    LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_15m_above_topping_pattern_boundary": closed_boundary_invalidation_evaluator,
    "closed_15m_below_bottoming_pattern_boundary": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
