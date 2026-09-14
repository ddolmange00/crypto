"""Trigger and invalidation evaluators owned by L4_scalp3m_mr_scalp."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import mark_inside_band_evaluator, new_closed_reclaim_evaluator


MARK_WINDOW_TRIGGER_KEY = (
    "scalp3m_closed_rejection_entry",
    "mark_inside_rejection_body_window",
)
# Durable scenarios written before the semantic-key correction remain readable and converge
# through the exact same evaluator. This is a schema alias, not a second execution behaviour.
LEGACY_MARK_WINDOW_TRIGGER_KEY = (
    "scalp3m_closed_rejection_entry",
    "mark_remains_inside_closed_rejection_body",
)

TRIGGER_EVALUATORS = {
    MARK_WINDOW_TRIGGER_KEY: mark_inside_band_evaluator,
    LEGACY_MARK_WINDOW_TRIGGER_KEY: mark_inside_band_evaluator,
    (
        "scalp3m_outer_band_deeper_pocket",
        "new_closed_3m_outer_band_reclaim_after_source_trigger",
    ): new_closed_reclaim_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_3m_breaks_rejection_extreme_with_prior_atr_buffer": (
        closed_boundary_invalidation_evaluator
    ),
}


__all__ = [
    "INVALIDATION_EVALUATORS",
    "LEGACY_MARK_WINDOW_TRIGGER_KEY",
    "MARK_WINDOW_TRIGGER_KEY",
    "TRIGGER_EVALUATORS",
]
