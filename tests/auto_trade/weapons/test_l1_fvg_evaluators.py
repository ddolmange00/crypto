from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.entry.trigger import ladder_add_never_arms_evaluator, mark_inside_band_evaluator
from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY
from auto_trade.observe.health import DataHealth, DataHealthState
from auto_trade.observe.models import (
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed
from auto_trade.scenario.models import LegRole, LegSpec, PriceBand, TriggerSpec
from auto_trade.strategy.models import Side
from auto_trade.strategy.spec import StrategyState
from auto_trade.weapons.L1_fvg_reclaim_day.evaluators import (
    INVALIDATION_EVALUATORS,
    TRIGGER_EVALUATORS,
)
from auto_trade.weapons.L1_fvg_reclaim_day.manifest import SPEC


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
    assessment = mark_inside_band_evaluator(
        _leg(),
        Side.LONG,
        _mark_only_snapshot(),
    )

    assert assessment.confirmed is True
    assert SPEC.state is StrategyState.ACTIVE
    assert SPEC.disabled_reason == ""
    assert TRIGGER_EVALUATORS == {
        (
            "fvg_reclaim_entry_window",
            "anchor_fresh_and_mark_inside_fvg_band",
        ): mark_inside_band_evaluator,
        LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
    }
    assert INVALIDATION_EVALUATORS == {
        "closed_bar_beyond_fvg_far_edge": closed_boundary_invalidation_evaluator,
    }
