from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.builder import build_symbol_snapshot
from auto_trade.market_data.health import DataHealthState, FieldRequirement
from auto_trade.market_data.indicators import (
    bar_flow_lookback,
    DEFAULT_EMA_STACK_PERIODS,
    build_bar_flow_facts,
    ema_stack,
    warmed_ema_stack,
)
from auto_trade.market_data.models import (
    BarFlowFacts,
    BookLevel,
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    OrderBookSnapshot,
    Timeframe,
)
from auto_trade.market_data.orderbook_imbalance import build_orderbook_imbalance
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed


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


@pytest.mark.parametrize("time_field", ["available_at", "coverage_start", "coverage_end", "last_received_at"])
def test_rawless_condition_witness_cannot_bypass_capture_boundary(time_field):
    from auto_trade.market_data.models import LiquidationCascadeFact
    from auto_trade.market_data.conditions import classify_market_conditions

    fact = LiquidationCascadeFact(usable=True, active=True, reason="counterexample",
        cascade_side="long_liquidation", **{time_field: NOW + timedelta(seconds=1)})
    with pytest.raises(ValueError, match="cannot follow captured_at"):
        classify_market_conditions(candles_1h=(), funding=None, captured_at=NOW,
                                   liquidation_cascade=fact)
    with pytest.raises(ValueError, match="cannot follow captured_at"):
        build_symbol_snapshot(symbol="BTCUSDT", captured_at=NOW, monotonic_now=10.,
            fields={}, candles={}, requirements=(),
            market_conditions=replace(_conditions(), liquidation_cascade=fact))


def test_condition_witness_rejects_reversed_coverage():
    from auto_trade.market_data.models import LiquidationCascadeFact
    with pytest.raises(ValueError, match="coverage_end"):
        LiquidationCascadeFact(usable=False, active=False, reason="invalid",
            coverage_start=NOW, coverage_end=NOW - timedelta(seconds=1))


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


# ───────────────── DC-4 trend facts mount + frame_id byte-identity ─────────────────


def _ramp_bars(count: int) -> tuple[CandleBar, ...]:
    """``count`` H1 bars closing on a +0.5/bar ramp with a constant 4.0 true range."""
    return tuple(
        CandleBar(
            NOW - timedelta(hours=count + 1 - index),
            NOW - timedelta(hours=count - index),
            100.0 + 0.5 * index - 1.0,
            100.0 + 0.5 * index + 2.0,
            100.0 + 0.5 * index - 2.0,
            100.0 + 0.5 * index,
            10.0,
        )
        for index in range(count)
    )


def _ramp_snapshot(orderbook_imbalance=None):
    return build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": _observed(101.0, NOW - timedelta(seconds=1))},
        candles={Timeframe.H1: _ramp_bars(39)},
        requirements=(FieldRequirement("mark", 5, 5),),
        market_conditions=_conditions(),
        captured_at=NOW,
        monotonic_now=11.0,
        orderbook_imbalance=orderbook_imbalance,
    )


def test_builder_mounts_per_timeframe_trend_facts_over_the_truncated_window() -> None:
    snapshot = _ramp_snapshot()
    facts = snapshot.trend_facts[Timeframe.H1]

    # A fact per timeframe the snapshot carries candles for — no extras, no missing.
    assert set(snapshot.trend_facts) == set(snapshot.candles)
    # Derived from the SAME closed window the snapshot exposes (not the raw fetch).
    closes = tuple(bar.close for bar in snapshot.candles[Timeframe.H1])
    assert facts.ema_periods == DEFAULT_EMA_STACK_PERIODS
    assert facts.ema_values == warmed_ema_stack(closes, DEFAULT_EMA_STACK_PERIODS)
    assert facts.ema(9) is not None and facts.ema(50) is None  # 39 bars
    assert facts.slope_atr_per_bar is None  # below the fixed Wilder suffix


def test_builder_trend_facts_follow_the_watermark_truncation() -> None:
    # The bar newer than the required field's event_time is dropped, so the derived stack must be
    # the stack of the SURVIVING bars — never of the raw window (that would be a lookahead read).
    bars = _ramp_bars(39)
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": _observed(101.0, bars[-1].open_time)},
        candles={Timeframe.H1: bars},
        requirements=(FieldRequirement("mark", 100000, 100000),),
        market_conditions=_conditions(),
        captured_at=NOW,
        monotonic_now=11.0,
    )

    kept = snapshot.candles[Timeframe.H1]
    assert len(kept) == 38
    assert snapshot.trend_facts[Timeframe.H1].ema_values == warmed_ema_stack(
        tuple(bar.close for bar in kept), DEFAULT_EMA_STACK_PERIODS
    )


def test_builder_frame_id_is_byte_unchanged_by_the_trend_facts_mount() -> None:
    # Golden captured at 28cfbb51 (pre-DC-4) on this exact fixture. The trend facts are a pure
    # function of the hashed candles, so admitting them to the fingerprint would add zero
    # discriminating power while invalidating every persisted frame reference.
    assert _ramp_snapshot().frame_id == "frame-702843da898079c3628d4a0e"


def test_obi_absence_preserves_legacy_identity_and_raw_change_moves_frame_id() -> None:
    def fact(bid_quantity: float):
        book = OrderBookSnapshot(
            last_update_id=9,
            bids=(BookLevel(99.99, bid_quantity),),
            asks=(BookLevel(100.01, 1.0),),
            received_at=NOW,
        )
        return build_orderbook_imbalance("BTCUSDT", book, as_of=NOW)

    legacy = _ramp_snapshot()
    first = _ramp_snapshot(fact(2.0))
    second = _ramp_snapshot(fact(3.0))

    assert legacy.frame_id == "frame-702843da898079c3628d4a0e"
    assert len({legacy.frame_id, first.frame_id, second.frame_id}) == 3


def test_snapshot_rejects_trend_facts_for_a_timeframe_it_has_no_candles_for() -> None:
    snapshot = _ramp_snapshot()
    with pytest.raises(ValueError, match="no candles"):
        replace(snapshot, trend_facts={Timeframe.M5: snapshot.trend_facts[Timeframe.H1]})


# ───────────────── DC-2 per-bar flow facts mount + frame_id byte-identity ─────────────────


def _flow_ramp_bars(count: int) -> tuple[CandleBar, ...]:
    """The same ramp, with the DC-1 taker aggregates the live kline response carries."""
    return tuple(
        replace(
            bar,
            volume=10.0,
            taker_buy_volume=(10.0 + (2.0, -2.0, 0.0)[index % 3]) / 2.0,
            trade_count=20 + index,
            quote_volume=10.0 * bar.close,
        )
        for index, bar in enumerate(_ramp_bars(count))
    )


def _flow_snapshot(bars: tuple[CandleBar, ...] = ()):
    return build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": _observed(101.0, NOW - timedelta(seconds=1))},
        candles={Timeframe.H1: bars or _flow_ramp_bars(39)},
        requirements=(FieldRequirement("mark", 5, 5),),
        market_conditions=_conditions(),
        captured_at=NOW,
        monotonic_now=11.0,
    )


def test_builder_mounts_per_timeframe_bar_flow_facts_over_the_truncated_window() -> None:
    # 60봉 = 정책 CVD 지평(50봉) + 여유. 39봉이던 구 fixture 는 지평이 ATR 기간(14)에 묶여 있을
    # 때만 통했다 — 창을 지평에 맞춰 늘리지, 지평을 창에 맞춰 줄이지 않는다.
    snapshot = _flow_snapshot(_flow_ramp_bars(60))
    facts = snapshot.bar_flow_facts[Timeframe.H1]

    # A fact per timeframe with candles — the same mount contract as the DC-4 trend block.
    assert set(snapshot.bar_flow_facts) == set(snapshot.candles)
    assert isinstance(facts, BarFlowFacts)
    # Derived from the SAME closed window the snapshot exposes (never the raw fetch).
    assert facts == build_bar_flow_facts(snapshot.candles[Timeframe.H1], tf=Timeframe.H1)
    assert facts.lookback == bar_flow_lookback(Timeframe.H1)
    assert facts.delta_ratio is not None and facts.delta_z is not None
    assert facts.cvd_slope is not None and facts.divergence is not None
    # The z's sample size is the truncated window minus the newest bar.
    assert facts.delta_z_baseline_bars == len(snapshot.candles[Timeframe.H1]) - 1


def test_builder_bar_flow_facts_follow_the_watermark_truncation() -> None:
    bars = _flow_ramp_bars(39)
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": _observed(101.0, bars[-1].open_time)},
        candles={Timeframe.H1: bars},
        requirements=(FieldRequirement("mark", 100000, 100000),),
        market_conditions=_conditions(),
        captured_at=NOW,
        monotonic_now=11.0,
    )

    kept = snapshot.candles[Timeframe.H1]
    assert len(kept) == 38
    # The truncated bar must not reach the flow reads (that would be a lookahead read).
    assert snapshot.bar_flow_facts[Timeframe.H1] == build_bar_flow_facts(kept, tf=Timeframe.H1)
    assert snapshot.bar_flow_facts[Timeframe.H1] != build_bar_flow_facts(bars, tf=Timeframe.H1)


def test_builder_bar_flow_facts_abstain_on_a_window_without_taker_aggregates() -> None:
    facts = _ramp_snapshot().bar_flow_facts[Timeframe.H1]

    assert facts.lookback == bar_flow_lookback(Timeframe.H1)
    assert (facts.delta_ratio, facts.delta_z, facts.cvd_slope, facts.divergence) == (
        None,
        None,
        None,
        None,
    )
    assert facts.delta_z_baseline_bars == 0


def test_builder_frame_id_is_byte_unchanged_by_the_bar_flow_mount() -> None:
    # The frame identifies the MARKET FRAME: the DC-1 per-bar flow aggregates and this derived block
    # are deliberately outside the fingerprint, so the SAME OHLCV window fingerprints identically
    # whether or not the source carried the taker aggregates (and every persisted frame reference
    # from before this slice stays valid).
    assert _flow_snapshot().frame_id == _ramp_snapshot().frame_id
    assert _flow_snapshot().frame_id == "frame-702843da898079c3628d4a0e"


def test_snapshot_rejects_bar_flow_facts_for_a_timeframe_it_has_no_candles_for() -> None:
    snapshot = _flow_snapshot()
    with pytest.raises(ValueError, match="no candles"):
        replace(
            snapshot, bar_flow_facts={Timeframe.M5: snapshot.bar_flow_facts[Timeframe.H1]}
        )
