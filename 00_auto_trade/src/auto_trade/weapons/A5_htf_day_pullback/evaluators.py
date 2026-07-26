"""Trigger and invalidation evaluators owned by A5_htf_day_pullback.

WPN-1 (2026-07-27): the entry leg is confirmed by a NEW closed 15m bar that trades
back into the break leg and closes beyond it, not by the mark merely sitting inside
the band. The break leg is the just-broken bar itself, so a mark-inside confirmation
has only two reachable states — an immediate chase with zero confirmation, or a fill
that happens precisely because the breakout failed. Live join evidence points at the
first: the observed leg arm-to-fill median was 20s (all <= 49s). The closed-bar
reclaim is Brooks' "the breakout bar's extreme is taken out again" test.
"""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import ladder_add_never_arms_evaluator, new_closed_reclaim_evaluator
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY


TRIGGER_EVALUATORS = {
    (
        "a5_pullback_breakout_limit",
        "new_closed_15m_reclaims_pullback_breakout_leg",
    ): new_closed_reclaim_evaluator,
    LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
}
INVALIDATION_EVALUATORS = {
    "a5_closed_bar_breaks_pullback_swing": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
