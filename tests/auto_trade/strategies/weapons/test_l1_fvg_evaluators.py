from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.trigger import ladder_add_never_arms_evaluator
from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.setup.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.setup.models import LegRole, LegSpec, PriceBand, TriggerSpec
from auto_trade.strategies.models import Side
from auto_trade.strategies.spec import StrategyState
from auto_trade.strategies.failed_auction.L1_fvg_reclaim_day.evaluators import (
    INVALIDATION_EVALUATORS,
    TRIGGER_EVALUATORS,
    birth_fvg_mark_window_evaluator,
)
from auto_trade.strategies.failed_auction.L1_fvg_reclaim_day.manifest import SPEC


NOW = datetime(2026, 7, 17, 6, tzinfo=timezone.utc)


def _leg() -> LegSpec:
    return LegSpec(
        leg_id="leg1",
        role=LegRole.LEG1,
        anchor_id="fvg:BTCUSDT:15m:fixture",
        band=PriceBand(101.0, 103.0, 102.0),
        trigger=TriggerSpec(
            "fvg_reclaim_entry_window",
            "anchor_fresh_and_mark_inside_fvg_band",
            900,
            "15m",
        ),
        allocation_frac=0.90,
        on_fail="cancel_leg",
    )


def _mark_only_snapshot() -> SymbolSnapshot:
    return SymbolSnapshot(
        frame_id="frame-l1-mark-only",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields={
            "mark": Observed(
                102.0,
                FieldMeta(
                    source="binance_futures_public",
                    event_time=NOW,
                    received_time=NOW,
                    received_monotonic=1.0,
                    sequence=None,
                    quality=FieldQuality.VALID,
                ),
            )
        },
        candles={},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND,
            frozenset(),
            ("trend",),
            NOW - timedelta(hours=1),
            1,
        ),
    )


def test_l1_active_mark_window_uses_owned_fail_closed_evaluators() -> None:
    assessment = birth_fvg_mark_window_evaluator(
        _leg(),
        Side.LONG,
        _mark_only_snapshot(),
    )

    assert assessment.confirmed is True
    assert assessment.facts["fvg_freshness_revalidated"] is False
    assert assessment.facts["fvg_freshness_scope"] == "detector_intermediate_bars_at_birth"
    assert assessment.facts["fvg_entry_check"] == "current_mark_inside_saved_band"
    assert SPEC.state is StrategyState.ACTIVE
    assert SPEC.disabled_reason == ""
    assert TRIGGER_EVALUATORS == {
        (
            "fvg_reclaim_entry_window",
            "anchor_fresh_and_mark_inside_fvg_band",
        ): birth_fvg_mark_window_evaluator,
        LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
    }
    assert INVALIDATION_EVALUATORS == {
        "closed_bar_beyond_fvg_far_edge": closed_boundary_invalidation_evaluator,
    }


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_fvg_birth_evidence_identifies_its_exact_wick_window(side) -> None:
    from tests.auto_trade.strategies.test_fvg_reclaim import (
        _bearish_reclaim_bars, _bullish_reclaim_bars, _evaluate,
    )

    bars = list(_bullish_reclaim_bars() if side is Side.LONG else _bearish_reclaim_bars())
    # The birth reclaim candle may pierce the far edge: it is explicitly excluded
    # by the existing detector policy, not evidence of a pristine current anchor.
    bars[-1] = replace(bars[-1], **({"low": 100.0} if side is Side.LONG else {"high": 104.0}))
    opinion = next(item for item in _evaluate(tuple(bars)) if item.side is side)
    anchor = opinion.micro_anchors[0]
    facts = opinion.detections[0].facts
    assert facts["fvg_freshness_scope"] == "intermediate_bars_before_birth_reclaim"
    assert facts["fvg_freshness_after"] == anchor.confirmed_at.isoformat()
    assert facts["fvg_freshness_through"] == bars[-2].close_time.isoformat()
    assert facts["fvg_reclaim_bar_excluded"] == bars[-1].close_time.isoformat()
    assert facts["fvg_freshness_price"] == ("low" if side is Side.LONG else "high")
    assert facts["fvg_freshness_boundary"] == (
        anchor.band.low if side is Side.LONG else anchor.band.high
    )
