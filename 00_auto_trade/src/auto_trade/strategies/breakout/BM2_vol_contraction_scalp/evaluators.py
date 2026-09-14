"""Trigger and invalidation evaluators owned by BM2_vol_contraction_scalp."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import mark_inside_band_evaluator


TRIGGER_EVALUATORS = {
    (
        "bm2_squeeze_breakout_limit",
        "mark_inside_squeeze_breakout_leg",
    ): mark_inside_band_evaluator,
}
INVALIDATION_EVALUATORS = {
    "bm2_closed_bar_breaks_structural_stop": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
