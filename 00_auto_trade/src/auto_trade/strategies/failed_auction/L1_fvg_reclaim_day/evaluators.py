"""Trigger and invalidation evaluators owned by L1_fvg_reclaim_day."""

from dataclasses import replace

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import ladder_add_never_arms_evaluator, mark_inside_band_evaluator
from auto_trade.entry.trigger import TriggerAssessment
from auto_trade.market_data.models import SymbolSnapshot
from auto_trade.setup.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY
from auto_trade.setup.models import LegSpec
from auto_trade.strategies.models import Side


def birth_fvg_mark_window_evaluator(
    leg: LegSpec, side: Side, snapshot: SymbolSnapshot
) -> TriggerAssessment:
    """Confirm the current entry window, with birth evidence explicitly scoped.

    The persisted confirmation key below is retained for durable scenarios. Its
    historical ``anchor_fresh`` wording refers to the detector's intermediate
    candles at birth, excluding the reclaim candle. This evaluator has no anchor
    lifecycle input and must never present a mark check as renewed freshness.
    Closed-boundary invalidation remains the declared continuation policy.
    """
    assessment = mark_inside_band_evaluator(leg, side, snapshot)
    return replace(
        assessment,
        facts={
            **assessment.facts,
            "fvg_freshness_scope": "detector_intermediate_bars_at_birth",
            "fvg_freshness_revalidated": False,
            "fvg_entry_check": "current_mark_inside_saved_band",
        },
    )


TRIGGER_EVALUATORS = {
    (
        "fvg_reclaim_entry_window",
        "anchor_fresh_and_mark_inside_fvg_band",
    ): birth_fvg_mark_window_evaluator,
    LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_bar_beyond_fvg_far_edge": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
