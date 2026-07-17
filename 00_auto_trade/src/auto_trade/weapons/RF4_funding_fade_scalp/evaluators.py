"""Trigger and invalidation evaluators owned by RF4_funding_fade_scalp."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import mark_inside_band_evaluator


TRIGGER_EVALUATORS = {
    (
        "rf4_funding_fade_limit",
        "mark_inside_band_fade_entry",
    ): mark_inside_band_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_bar_breaks_funding_fade_boundary": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
