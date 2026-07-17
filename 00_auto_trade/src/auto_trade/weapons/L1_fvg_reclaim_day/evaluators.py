"""Trigger and invalidation evaluators owned by L1_fvg_reclaim_day."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import mark_inside_band_evaluator


TRIGGER_EVALUATORS = {
    (
        "fvg_reclaim_entry_window",
        "anchor_fresh_and_mark_inside_fvg_band",
    ): mark_inside_band_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_bar_beyond_fvg_far_edge": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
