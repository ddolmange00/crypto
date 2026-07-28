"""Trigger and invalidation evaluators owned by R_gex_reversal_scalp.

The entry leg is confirmed by a NEW closed 15m bar that leaves the reversal body on the pin side
(A5/A6/C1/C2 discipline): the body IS the bar that just turned, so ``mark_inside_band`` would arm
either an immediate chase or a fill that only happens because the turn failed.
"""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import new_closed_reclaim_evaluator


TRIGGER_EVALUATORS = {
    (
        "r_gex_pin_fade_limit",
        "new_closed_15m_leaves_reversal_body_toward_pin",
    ): new_closed_reclaim_evaluator,
}
INVALIDATION_EVALUATORS = {
    "r_gex_closed_bar_runs_past_swing_from_pin": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
