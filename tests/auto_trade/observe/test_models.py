from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.observe.health import DataHealth, DataHealthState
from auto_trade.observe.models import (
    BookLevel,
    CandleBar,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    OrderBookSnapshot,
    SymbolSnapshot,
    Timeframe,
    validate_closed_candles,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed


NOW = datetime(2026, 7, 16, 0, 0, tzinfo=timezone.utc)


def _bar(open_time=NOW - timedelta(minutes=1), close_time=NOW):
    return CandleBar(
        open_time=open_time,
        close_time=close_time,
        open=100.0,
        high=102.0,
        low=99.0,
        close=101.0,
        volume=12.0,
    )


def test_closed_candle_must_end_before_watermark():
    validate_closed_candles((_bar(),), watermark=NOW)

    with pytest.raises(ValueError, match="watermark"):
        validate_closed_candles((_bar(close_time=NOW + timedelta(seconds=1)),), watermark=NOW)


def test_candle_series_is_strictly_increasing():
    bar = _bar()
    with pytest.raises(ValueError, match="strictly increasing"):
        validate_closed_candles((bar, bar), watermark=NOW)


def test_candle_rejects_impossible_ohlc():
    with pytest.raises(ValueError, match="high"):
        CandleBar(
            open_time=NOW - timedelta(minutes=1),
            close_time=NOW,
            open=100.0,
            high=99.0,
            low=98.0,
            close=100.0,
            volume=1.0,
        )


def test_orderbook_rejects_crossed_quotes():
    with pytest.raises(ValueError, match="crossed"):
        OrderBookSnapshot(
            last_update_id=10,
            bids=(BookLevel(price=101.0, quantity=1.0),),
            asks=(BookLevel(price=100.0, quantity=1.0),),
        )


def test_orderbook_requires_sorted_unique_levels():
    with pytest.raises(ValueError, match="descending"):
        OrderBookSnapshot(
            last_update_id=10,
            bids=(BookLevel(price=99.0, quantity=1.0), BookLevel(price=100.0, quantity=1.0)),
            asks=(BookLevel(price=101.0, quantity=1.0),),
        )


def test_snapshot_never_replaces_missing_mark_with_zero_or_candle_close():
    mark = Observed(
        value=None,
        meta=FieldMeta(
            source="binance_futures_public",
            event_time=NOW,
            received_time=NOW,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.MISSING,
        ),
    )
    snapshot = SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields={"mark": mark},
        candles={Timeframe.M1: (_bar(),)},
        data_health=DataHealth(DataHealthState.UNUSABLE, missing_fields=("mark",)),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.UNKNOWN,
            overlays=frozenset({MarketOverlay.DATA_DEGRADED}),
            evidence=("mark_missing",),
            entered_at=NOW,
            revision=1,
        ),
    )
    assert snapshot.fields["mark"].value is None
    assert snapshot.candles[Timeframe.M1][-1].close == 101.0


def test_snapshot_rejects_future_regime_state():
    with pytest.raises(ValueError, match="market condition entered_at"):
        SymbolSnapshot(
            frame_id="future-regime",
            symbol="BTCUSDT",
            captured_at=NOW,
            coherent_watermark=NOW,
            fields={},
            candles={Timeframe.M1: (_bar(),)},
            data_health=DataHealth(DataHealthState.HEALTHY),
            market_conditions=MarketConditionSet(
                primary_regime=MarketRegime.TREND,
                overlays=frozenset(),
                evidence=("future-regime",),
                entered_at=NOW + timedelta(microseconds=1),
                revision=1,
            ),
        )


def test_snapshot_collections_are_immutable_copies():
    fields = {}
    candles = {Timeframe.M1: [_bar()]}
    snapshot = SymbolSnapshot(
        frame_id="frame-2",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields=fields,
        candles=candles,
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.UNKNOWN,
            overlays=frozenset(),
            evidence=(),
            entered_at=NOW,
            revision=0,
        ),
    )
    fields["late"] = object()
    candles[Timeframe.M1].append(_bar(NOW, NOW + timedelta(minutes=1)))
    assert "late" not in snapshot.fields
    assert len(snapshot.candles[Timeframe.M1]) == 1
    assert snapshot.frame_id == "frame-2"


def test_market_conditions_support_overlapping_states():
    state = MarketConditionSet(
        primary_regime=MarketRegime.TREND,
        overlays=frozenset(
            {MarketOverlay.VOL_SHOCK, MarketOverlay.LIQUIDITY_DROUGHT, MarketOverlay.DATA_DEGRADED}
        ),
        evidence=("spread_p99", "depth_p01"),
        entered_at=NOW,
        revision=2,
    )
    assert MarketOverlay.VOL_SHOCK in state.overlays
    assert MarketOverlay.LIQUIDITY_DROUGHT in state.overlays
