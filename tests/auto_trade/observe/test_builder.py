from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.observe.builder import build_symbol_snapshot
from auto_trade.observe.health import DataHealthState, FieldRequirement
from auto_trade.observe.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    Timeframe,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed


NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def _observed(value, event_at, received_monotonic=10.0):
    return Observed(
        value,
        FieldMeta(
            source="binance_futures_public",
            event_time=event_at,
            received_time=NOW,
            received_monotonic=received_monotonic,
            sequence=1,
            quality=FieldQuality.VALID,
        ),
    )


def _conditions():
    return MarketConditionSet(MarketRegime.TREND, frozenset(), ("trend",), NOW, 1)


def _bar(close_at):
    return CandleBar(
        close_at - timedelta(hours=1),
        close_at,
        100.0,
        102.0,
        99.0,
        101.0,
        10.0,
    )


def test_builder_derives_deterministic_watermark_health_and_frame_id() -> None:
    fields = {
        "mark": _observed(101.0, NOW - timedelta(seconds=1)),
        "funding": _observed(0.0001, NOW - timedelta(seconds=2)),
    }
    requirements = (
        FieldRequirement("mark", 5, 5),
        FieldRequirement("funding", 5, 5),
    )
    values = dict(
        symbol="btcusdt",
        fields=fields,
        candles={Timeframe.H1: (_bar(NOW - timedelta(hours=1)),)},
        requirements=requirements,
        market_conditions=_conditions(),
        captured_at=NOW,
        monotonic_now=11.0,
    )

    first = build_symbol_snapshot(**values)
    second = build_symbol_snapshot(**values)

    assert first == second
    assert first.symbol == "BTCUSDT"
    assert first.coherent_watermark == NOW - timedelta(seconds=2)
    assert first.data_health.state is DataHealthState.HEALTHY
    assert first.frame_id.startswith("frame-")


def test_builder_drops_closed_bars_newer_than_required_field_watermark() -> None:
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": _observed(101.0, NOW - timedelta(minutes=5))},
        candles={
            Timeframe.H1: (
                _bar(NOW - timedelta(hours=1)),
                _bar(NOW - timedelta(minutes=1)),
            )
        },
        requirements=(FieldRequirement("mark", 600, 600),),
        market_conditions=_conditions(),
        captured_at=NOW,
        monotonic_now=11.0,
    )

    assert len(snapshot.candles[Timeframe.H1]) == 1
    assert snapshot.candles[Timeframe.H1][0].close_time <= snapshot.coherent_watermark


def test_missing_or_unknown_time_required_field_is_unusable() -> None:
    unknown = Observed(
        101.0,
        FieldMeta(
            source="binance_futures_public",
            event_time=None,
            received_time=NOW,
            received_monotonic=10.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": unknown},
        candles={},
        requirements=(FieldRequirement("mark", 5, 5),),
        market_conditions=_conditions(),
        captured_at=NOW,
        monotonic_now=11.0,
    )

    assert snapshot.data_health.state is DataHealthState.UNUSABLE
    assert snapshot.data_health.invalid_fields == ("mark",)
