"""Trigger and invalidation evaluators owned by L1_fvg_reclaim_day."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import ladder_add_never_arms_evaluator, mark_inside_band_evaluator
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY


TRIGGER_EVALUATORS = {
    (
        "fvg_reclaim_entry_window",
        "anchor_fresh_and_mark_inside_fvg_band",
    ): mark_inside_band_evaluator,
    LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_bar_beyond_fvg_far_edge": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
