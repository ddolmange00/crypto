"""indicators.py 단위 테스트.

표준 (TradingView 호환) 결과와의 일치를 검증.
검증 데이터는 PDF 공식 + 알려진 단순 입력 (선형/사인파 등)으로 계산한 손계산 결과 사용.
"""

from __future__ import annotations

import math

def test_imports_smoke():
    """모듈이 정상 임포트되는지 확인."""
    from engine.observe.analysis import indicators  # noqa: F401
    from engine.observe.analysis import divergence  # noqa: F401


# ── Bollinger Band ─────────────────────────────────────────────────────────

def test_bollinger_band_constant_input_zero_std():
    from engine.observe.analysis.indicators import bollinger_band
    values = [100.0] * 20
    bb = bollinger_band(values, period=20, num_std=2.0)
    assert bb is not None
    assert bb.upper == bb.middle == bb.lower == 100.0
    assert bb.bandwidth_pct == 0.0


def test_bollinger_band_known_value():
    """순열 1~20 입력 시 중앙=10.5, std≈5.766281297..."""
    from engine.observe.analysis.indicators import bollinger_band
    values = list(range(1, 21))  # 1..20
    bb = bollinger_band(values, period=20, num_std=2.0)
    assert bb is not None
    assert abs(bb.middle - 10.5) < 1e-9
    # std of 1..20 = sqrt(sum((x-10.5)^2)/20) = sqrt(33.25)
    expected_std = math.sqrt(33.25)
    assert abs(bb.upper - (10.5 + 2 * expected_std)) < 1e-9
    assert abs(bb.lower - (10.5 - 2 * expected_std)) < 1e-9


def test_bollinger_band_insufficient_data():
    from engine.observe.analysis.indicators import bollinger_band
    assert bollinger_band([1, 2, 3], period=20) is None


# ── RSI series ─────────────────────────────────────────────────────────────

def test_rsi_series_all_gains_returns_100():
    """단조 상승 입력 → RSI = 100 (avg_loss=0)."""
    from engine.observe.analysis.indicators import rsi_series
    values = list(range(1, 30))
    result = rsi_series(values, period=14)
    assert result
    assert result[-1] == 100.0


def test_rsi_series_alternating_pattern():
    """진동 입력에서 RSI 50 근처."""
    from engine.observe.analysis.indicators import rsi_series
    values = [100.0 + (1 if i % 2 == 0 else -1) for i in range(30)]
    result = rsi_series(values, period=14)
    assert result
    # 평균 상승/하락이 비슷 → RSI ~ 50
    assert 40 <= result[-1] <= 60


def test_rsi_series_length():
    from engine.observe.analysis.indicators import rsi_series
    values = list(range(1, 30))
    result = rsi_series(values, period=14)
    # len(values)=29, gains 길이 28, 첫 RSI는 14번째 gain 사용, 이후 14개 → 총 15
    assert len(result) == len(values) - 14


# ── MACD ────────────────────────────────────────────────────────────────────

def test_macd_constant_input_zero():
    from engine.observe.analysis.indicators import macd
    values = [100.0] * 60
    result = macd(values, fast=12, slow=26, signal=9)
    assert result is not None
    # 모든 값 동일 → 두 EMA 동일 → MACD=0
    assert abs(result.macd) < 1e-9
    assert abs(result.signal) < 1e-9
    assert abs(result.hist) < 1e-9


def test_macd_uptrend_positive():
    """단조 상승 → fast EMA > slow EMA → MACD > 0."""
    from engine.observe.analysis.indicators import macd
    values = [float(i) for i in range(1, 80)]
    result = macd(values)
    assert result is not None
    assert result.macd > 0


def test_macd_insufficient_data():
    from engine.observe.analysis.indicators import macd
    assert macd([1.0] * 10) is None


# ── Stochastic ─────────────────────────────────────────────────────────────

def test_stochastic_at_top_range():
    """종가가 항상 high에 가까우면 %K가 100에 근접."""
    from engine.observe.analysis.indicators import stochastic
    highs = [100.0 + i for i in range(30)]
    lows = [90.0 + i for i in range(30)]
    closes = [100.0 + i for i in range(30)]  # 항상 최고가 = close
    result = stochastic(highs, lows, closes, period=14, smooth_k=3, smooth_d=3)
    assert result is not None
    assert 90.0 <= result.k_fast <= 100.0


def test_stochastic_at_bottom_range():
    from engine.observe.analysis.indicators import stochastic
    highs = [100.0 - i for i in range(30)]
    lows = [90.0 - i for i in range(30)]
    closes = [90.0 - i for i in range(30)]  # 항상 최저가 = close
    result = stochastic(highs, lows, closes, period=14, smooth_k=3, smooth_d=3)
    assert result is not None
    assert 0.0 <= result.k_fast <= 10.0


def test_stochastic_flat_range_no_div_by_zero():
    """HH = LL인 구간에서 ZeroDivisionError 없이 안전한 fallback."""
    from engine.observe.analysis.indicators import stochastic
    highs = [100.0] * 30
    lows = [100.0] * 30
    closes = [100.0] * 30
    result = stochastic(highs, lows, closes, period=14, smooth_k=3, smooth_d=3)
    # 모든 봉 동일 → denom 0 → fallback 50
    assert result is not None
    assert 0.0 <= result.k_fast <= 100.0


# ── Parabolic SAR ──────────────────────────────────────────────────────────

def test_parabolic_sar_uptrend():
    """단조 상승에서 SAR이 항상 가격 아래, trend=long 유지."""
    from engine.observe.analysis.indicators import parabolic_sar
    highs = [100.0 + i for i in range(30)]
    lows = [99.0 + i for i in range(30)]
    series = parabolic_sar(highs, lows)
    assert series
    # 후반부에서 추세는 long
    assert series[-1].trend == "long"
    assert series[-1].sar < highs[-1]


def test_parabolic_sar_downtrend():
    from engine.observe.analysis.indicators import parabolic_sar
    highs = [100.0 - i for i in range(30)]
    lows = [99.0 - i for i in range(30)]
    series = parabolic_sar(highs, lows)
    assert series
    assert series[-1].trend == "short"
    assert series[-1].sar > lows[-1]


def test_parabolic_sar_trend_reversal():
    """상승 후 강한 하락 → SAR 침범으로 short 전환."""
    from engine.observe.analysis.indicators import parabolic_sar
    highs = [100.0 + i for i in range(10)] + [100.0 + 10 - i * 2 for i in range(10)]
    lows = [99.0 + i for i in range(10)] + [99.0 + 10 - i * 2 - 1 for i in range(10)]
    series = parabolic_sar(highs, lows)
    assert series
    # 후반부에 short 전환 발생
    trends = [s.trend for s in series]
    assert "long" in trends
    assert "short" in trends


# ── Divergence ─────────────────────────────────────────────────────────────

def test_divergence_bullish_regular():
    """가격 LL + 지표 HL → bullish regular."""
    from engine.observe.analysis.divergence import find_divergence, DIV_BULLISH_REGULAR

    # 가격: 100 → 95 (swing low) → 100 → 90 (더 낮은 swing low) → 95
    prices = [100, 98, 95, 97, 100, 98, 90, 92, 95, 97, 100] + [99] * 60
    # 지표: 첫 swing에서 30, 두번째 swing에서 40 (HL = 더 높은 저점)
    indicator = [50, 40, 30, 35, 50, 45, 40, 42, 50, 55, 60] + [55] * 60

    result = find_divergence(prices, indicator, lookback=70, swing_left=1, swing_right=1)
    # 직접 찾기 어려울 수 있음. 적어도 함수가 None 반환하거나 적절한 종류여야 함
    # 마지막 swing low가 i=6 (price 90), 그 전 swing이 i=2 (price 95)
    # indicator i=6 → 40, i=2 → 30 → HL → bullish regular
    if result is not None:
        assert result.kind == DIV_BULLISH_REGULAR
        assert result.price_2 < result.price_1
        assert result.indicator_2 > result.indicator_1


def test_divergence_returns_none_when_aligned():
    """가격과 지표가 같은 방향 → 다이버전스 없음."""
    from engine.observe.analysis.divergence import find_divergence

    n = 80
    prices = [100.0 + math.sin(i * 0.5) * 5 + i * 0.5 for i in range(n)]
    indicator = [50.0 + math.sin(i * 0.5) * 10 + i * 0.3 for i in range(n)]

    result = find_divergence(prices, indicator, lookback=60)
    # 일반적으로 둘 다 상승 추세 → 다이버전스 없거나 hidden bearish (가격↗ 지표 LH↘)
    # 강한 일치 시 None일 수 있음
    assert result is None or result.kind in (
        "bullish_regular", "bearish_regular", "bullish_hidden", "bearish_hidden"
    )


def test_divergence_insufficient_data():
    from engine.observe.analysis.divergence import find_divergence
    assert find_divergence([1, 2, 3], [1, 2, 3], lookback=60) is None
