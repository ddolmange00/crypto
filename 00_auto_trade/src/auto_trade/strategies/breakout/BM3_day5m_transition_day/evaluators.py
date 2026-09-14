"""Trigger and invalidation evaluators owned by BM3_day5m_transition_day."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import mark_inside_band_evaluator


TRIGGER_EVALUATORS = {
    (
        "bm3_supertrend_flip_limit",
        "mark_inside_supertrend_flip_leg",
    ): mark_inside_band_evaluator,
}
INVALIDATION_EVALUATORS = {
    "bm3_closed_bar_breaks_supertrend_line": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
