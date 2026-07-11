"""order_flow.py + cvd_divergence_signal.py + liquidation_map.py 단위 테스트."""

from __future__ import annotations

from dataclasses import dataclass

from engine.observe.analysis.liquidation_map import (
    estimate_liquidation_zones,
    nearest_long_liq_distance_pct,
    nearest_short_liq_distance_pct,
)
from engine.observe.analysis.order_flow import (
    compute_cvd_series,
    compute_simple_ofi,
    cvd_values,
)
from trade.strategy.engines.cvd_divergence_signal import CVDDivergenceSignalEngine


@dataclass
class _MockCandle:
    open: float
    high: float
    low: float
    close: float
    volume: float = 100.0


# ── CVD ────────────────────────────────────────────────────────────────────

def test_cvd_all_bullish_candles_positive():
    """전부 양봉 → CVD 단조 증가."""
    candles = [_MockCandle(open=100, high=101, low=100, close=101, volume=50) for _ in range(10)]
    series = compute_cvd_series(candles)
    assert len(series) == 10
    assert series[-1].cumulative == 500
    # 단조 증가
    for i in range(1, len(series)):
        assert series[i].cumulative > series[i - 1].cumulative


def test_cvd_all_bearish_candles_negative():
    candles = [_MockCandle(open=101, high=101, low=100, close=100, volume=50) for _ in range(10)]
    series = compute_cvd_series(candles)
    assert series[-1].cumulative == -500


def test_cvd_doji_no_change():
    """양봉=음봉 동일 volume → CVD 0 근처 진동."""
    candles = []
    for i in range(10):
        if i % 2 == 0:
            candles.append(_MockCandle(open=100, high=101, low=100, close=101, volume=50))
        else:
            candles.append(_MockCandle(open=101, high=101, low=100, close=100, volume=50))
    series = compute_cvd_series(candles)
    assert series[-1].cumulative == 0


def test_cvd_values_helper():
    candles = [_MockCandle(open=100, high=101, low=100, close=101, volume=10) for _ in range(5)]
    values = cvd_values(candles)
    assert values == [10, 20, 30, 40, 50]


# ── OFI ────────────────────────────────────────────────────────────────────

def test_ofi_buy_pressure_positive():
    candles = [_MockCandle(open=100, high=101, low=100, close=101, volume=50) for _ in range(5)]
    ofi = compute_simple_ofi(candles, lookback=5)
    assert ofi == 1.0   # 전부 매수


def test_ofi_sell_pressure_negative():
    candles = [_MockCandle(open=101, high=101, low=100, close=100, volume=50) for _ in range(5)]
    ofi = compute_simple_ofi(candles, lookback=5)
    assert ofi == -1.0


def test_ofi_balanced_zero():
    candles = []
    for i in range(6):
        if i % 2 == 0:
            candles.append(_MockCandle(open=100, high=101, low=100, close=101, volume=50))
        else:
            candles.append(_MockCandle(open=101, high=101, low=100, close=100, volume=50))
    ofi = compute_simple_ofi(candles, lookback=6)
    assert abs(ofi) < 0.01


def test_ofi_insufficient_data():
    assert compute_simple_ofi([], lookback=5) is None


# ── Liquidation Map ───────────────────────────────────────────────────────

def test_liq_zones_long_below_short_above():
    """long 청산은 entry 아래, short 청산은 위."""
    candles = [_MockCandle(open=100, high=101, low=99, close=100, volume=50) for _ in range(50)]
    lmap = estimate_liquidation_zones(candles, avg_entry_lookback=50)
    assert lmap is not None
    for z in lmap.long_zones:
        assert z.price < lmap.avg_entry_estimate
    for z in lmap.short_zones:
        assert z.price > lmap.avg_entry_estimate


def test_liq_higher_leverage_closer_to_entry():
    """레버리지 높을수록 청산가가 진입가에 가까움."""
    candles = [_MockCandle(open=100, high=100, low=100, close=100, volume=50) for _ in range(20)]
    lmap = estimate_liquidation_zones(candles, avg_entry_lookback=20)
    assert lmap is not None
    # long zones는 가격 내림차순 (높은 lev이 entry에 더 가까움 = 더 높은 가격)
    lev_to_price = {z.leverage: z.price for z in lmap.long_zones}
    assert lev_to_price[100] > lev_to_price[50] > lev_to_price[10] > lev_to_price[5]


def test_nearest_liq_distance_helpers():
    candles = [_MockCandle(open=100, high=100, low=100, close=100, volume=50) for _ in range(20)]
    lmap = estimate_liquidation_zones(candles)
    dist_long = nearest_long_liq_distance_pct(lmap)
    dist_short = nearest_short_liq_distance_pct(lmap)
    assert dist_long is not None and dist_long > 0   # 100x → 1% 거리
    assert dist_short is not None and dist_short > 0


def test_liq_insufficient_data():
    assert estimate_liquidation_zones([_MockCandle(100, 100, 100, 100)]) is None


# ── CVD Signal Engine smoke ──────────────────────────────────────────────

def test_engine_unsupported_symbol():
    e = CVDDivergenceSignalEngine()

    class S:
        symbol = "DOGEUSDT"
        candles_15m = ()
        candles_1h = ()
        candles_4h = ()
        candles_1d = ()

    assert e.evaluate(S()) is None


def test_engine_insufficient_data():
    e = CVDDivergenceSignalEngine()

    class S:
        symbol = "BTCUSDT"
        candles_15m = ()
        candles_1h = ()
        candles_4h = ()
        candles_1d = ()

    assert e.evaluate(S()) is None
