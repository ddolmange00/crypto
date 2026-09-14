from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    BarFlowFacts,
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
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed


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


def test_candle_flow_fields_default_to_absent():
    # Additive block: every pre-existing six-field construction stays valid and
    # reads as explicit absence (None), never a fabricated 0.0.
    bar = _bar()

    assert bar.quote_volume is None
    assert bar.trade_count is None
    assert bar.taker_buy_volume is None
    assert bar.taker_buy_quote_volume is None


def test_candle_accepts_a_coherent_flow_block():
    bar = CandleBar(
        open_time=NOW - timedelta(minutes=1),
        close_time=NOW,
        open=100.0,
        high=102.0,
        low=99.0,
        close=101.0,
        volume=12.0,
        quote_volume=1206.0,
        trade_count=30,
        taker_buy_volume=7.0,
        taker_buy_quote_volume=703.5,
    )

    assert bar.trade_count == 30
    assert bar.taker_buy_volume == 7.0


@pytest.mark.parametrize(
    "field",
    ("quote_volume", "taker_buy_volume", "taker_buy_quote_volume"),
)
@pytest.mark.parametrize("bad", (-1.0, float("nan"), float("inf")))
def test_candle_rejects_negative_or_nonfinite_flow_values(field, bad):
    with pytest.raises(ValueError, match=field):
        _bar_with(**{field: bad})


@pytest.mark.parametrize("bad", (-1, 2.5, True, "3"))
def test_candle_rejects_non_integer_trade_count(bad):
    with pytest.raises(ValueError, match="trade_count"):
        _bar_with(trade_count=bad)


def test_candle_rejects_taker_buy_volume_above_total_volume():
    with pytest.raises(ValueError, match="taker_buy_volume"):
        _bar_with(taker_buy_volume=12.5)  # volume is 12.0


def test_candle_rejects_taker_buy_quote_above_quote_volume():
    with pytest.raises(ValueError, match="taker_buy_quote_volume"):
        _bar_with(quote_volume=100.0, taker_buy_quote_volume=100.5)


def test_bar_flow_facts_accept_a_fully_absent_block():
    # Every member abstains independently, so a short / pre-DC-1 window is a well-formed fact.
    facts = BarFlowFacts(
        lookback=14,
        delta_ratio=None,
        delta_z=None,
        delta_z_baseline_bars=0,
        cvd_slope=None,
        divergence=None,
    )

    assert facts.lookback == 14
    assert facts.delta_z_baseline_bars == 0  # the z's sample size is recorded even when it abstained
    assert (facts.delta_ratio, facts.delta_z, facts.cvd_slope, facts.divergence) == (
        None,
        None,
        None,
        None,
    )


def _flow_facts(**overrides):
    payload = dict(
        lookback=14,
        delta_ratio=0.4,
        delta_z=1.5,
        delta_z_baseline_bars=29,
        cvd_slope=0.2,
        divergence=-0.3,
    )
    payload.update(overrides)
    return BarFlowFacts(**payload)


@pytest.mark.parametrize("bad", (1, 0, -3, 14.0, True))
def test_bar_flow_facts_reject_a_non_lookback(bad):
    with pytest.raises(ValueError, match="lookback"):
        _flow_facts(lookback=bad)


@pytest.mark.parametrize("bad", (-1, 2.5, True, None, "20"))
def test_bar_flow_facts_reject_a_non_count_baseline_size(bad):
    # The z's sample size is load-bearing metadata (pooling validity), so a non-count is a defect.
    with pytest.raises(ValueError, match="delta_z_baseline_bars"):
        _flow_facts(delta_z_baseline_bars=bad)


@pytest.mark.parametrize("field", ("delta_ratio", "delta_z", "cvd_slope", "divergence"))
@pytest.mark.parametrize("bad", (float("nan"), float("inf"), float("-inf")))
def test_bar_flow_facts_reject_a_non_finite_member(field, bad):
    with pytest.raises(ValueError, match=field):
        _flow_facts(**{field: bad})


@pytest.mark.parametrize("field", ("delta_ratio", "divergence"))
@pytest.mark.parametrize("bad", (1.5, -1.5))
def test_bar_flow_facts_reject_an_out_of_band_bounded_member(field, bad):
    # Both are bounded ratios by construction (imbalance / rank gap): out-of-band is a wiring defect.
    with pytest.raises(ValueError, match=field):
        _flow_facts(**{field: bad})


def _bar_with(**flow):
    return CandleBar(
        open_time=NOW - timedelta(minutes=1),
        close_time=NOW,
        open=100.0,
        high=102.0,
        low=99.0,
        close=101.0,
        volume=12.0,
        **flow,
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
