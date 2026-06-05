"""Small dependency-free technical analysis primitives."""

from __future__ import annotations

import math
from typing import Iterable, List, Optional, Sequence


def _as_float(value: object) -> Optional[float]:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def candle_values(candles: Sequence[object], attr: str) -> List[float]:
    values: List[float] = []
    for candle in candles:
        value = _as_float(getattr(candle, attr, None))
        if value is not None:
            values.append(value)
    return values


def sma(values: Iterable[float], period: int) -> Optional[float]:
    series = list(values)
    if period <= 0 or len(series) < period:
        return None
    return sum(series[-period:]) / period


def ema_series(values: Iterable[float], period: int) -> List[float]:
    series = list(values)
    if not series:
        return []
    if period <= 0:
        raise ValueError("EMA period must be positive")
    k = 2 / (period + 1)

    if len(series) < period:
        # 데이터가 period보다 적으면 첫 값부터 시작 (기존 방식 유지)
        result = [series[0]]
        for value in series[1:]:
            result.append(value * k + result[-1] * (1 - k))
        return result

    # SMA로 초기값 계산 후 EMA 적용 — 초기 수렴 품질 개선
    sma_init = sum(series[:period]) / period
    result = [sma_init]
    for value in series[period:]:
        result.append(value * k + result[-1] * (1 - k))
    return result


def ema(values: Iterable[float], period: int) -> Optional[float]:
    series = ema_series(values, period)
    if not series:
        return None
    return series[-1]


def trend_direction_from_candles(
    candles: Sequence[object], fast: int = 20, slow: int = 50
) -> Optional[str]:
    """캔들 → 추세 방향 (EMA 정배열 기준, 봇 표준 trend_pullback/breakdown 과 동일).

    Returns:
        "bullish"  — EMA(fast) > EMA(slow)
        "bearish"  — EMA(fast) < EMA(slow)
        None       — 데이터 부족(< slow) / 동률 / 산출 불가 (중립=판단 보류)
    """
    closes = candle_values(candles, "close")
    if len(closes) < slow:
        return None
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    if ema_fast is None or ema_slow is None:
        return None
    if ema_fast > ema_slow:
        return "bullish"
    if ema_fast < ema_slow:
        return "bearish"
    return None


def rsi(values: Iterable[float], period: int = 14) -> Optional[float]:
    """Wilder's smoothed RSI (SMA init → Wilder's EMA rolling).

    초기 avg_gain/avg_loss: 첫 period개 단순 평균 (SMA init)
    이후: avg_gain = (avg_gain * (period-1) + new_gain) / period (Wilder's EMA)
    TradingView 등 표준 RSI와 동일한 결과.
    """
    series = list(values)
    if period <= 0 or len(series) < period + 1:
        return None
    gains: List[float] = []
    losses: List[float] = []
    for index in range(1, len(series)):
        change = series[index] - series[index - 1]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))

    # SMA init: 첫 period개의 단순 평균
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    # Wilder's EMA rolling: period+1번째 변화량부터 적용
    for index in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[index]) / period
        avg_loss = (avg_loss * (period - 1) + losses[index]) / period

    if avg_loss <= 0:
        return 100.0
    relative_strength = avg_gain / avg_loss
    return 100 - (100 / (1 + relative_strength))


def true_ranges(candles: Sequence[object]) -> List[float]:
    ranges: List[float] = []
    if len(candles) < 2:
        return ranges
    for index in range(1, len(candles)):
        current = candles[index]
        previous = candles[index - 1]
        high = _as_float(getattr(current, "high", None))
        low = _as_float(getattr(current, "low", None))
        previous_close = _as_float(getattr(previous, "close", None))
        if high is None or low is None or previous_close is None:
            continue
        ranges.append(
            max(
                high - low,
                abs(high - previous_close),
                abs(low - previous_close),
            )
        )
    return ranges


def atr(candles: Sequence[object], period: int = 14) -> Optional[float]:
    ranges = true_ranges(candles)
    if not ranges:
        return None
    window = ranges[-period:] if period > 0 else ranges
    return sum(window) / len(window)


def wilder_atr(candles: Sequence[object], period: int = 14) -> Optional[float]:
    """Wilder's smoothed ATR (SMA init → Wilder's EMA rolling).

    trend_pullback.py의 atr() 로직을 technical.py로 이관.
    초기값: 첫 period개 True Range의 단순 평균 (SMA)
    이후: atr_val = (atr_val * (period-1) + tr) / period (Wilder's EMA)
    """
    if len(candles) < period + 1:
        return None

    trs: List[float] = []
    for i in range(1, len(candles)):
        high = _as_float(getattr(candles[i], "high", None))
        low = _as_float(getattr(candles[i], "low", None))
        prev_close = _as_float(getattr(candles[i - 1], "close", None))
        if high is None or low is None or prev_close is None:
            continue
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))

    if len(trs) < period:
        return sum(trs) / len(trs) if trs else None

    # SMA init
    atr_val = sum(trs[:period]) / period
    # Wilder's EMA rolling
    for tr in trs[period:]:
        atr_val = (atr_val * (period - 1) + tr) / period
    return atr_val


def rolling_atr_pct(candles: Sequence[object], period: int = 14) -> List[float]:
    if period <= 0 or len(candles) < period + 1:
        return []
    ranges = true_ranges(candles)
    closes = candle_values(candles, "close")
    out: List[float] = []
    for end in range(period, len(ranges) + 1):
        atr_value = sum(ranges[end - period:end]) / period
        close_index = end
        if close_index >= len(closes):
            continue
        close = closes[close_index]
        if close > 0:
            out.append((atr_value / close) * 100)
    return out


# ── IMP-B2 (2026-05-25): ALMA (Arnaud Legoux Moving Average) ─────────────

def _alma_weights(window: int, offset: float, sigma: float) -> List[float]:
    """ALMA 가우시안 가중치 사전 계산.

    Arnaud Legoux & Dimitris Kouzis-Loukas (2009):
        m = floor(offset × (window - 1))   # peak position
        s = window / sigma
        weight[i] = exp(-((i - m)^2) / (2 × s^2))
    """
    m = math.floor(offset * (window - 1))
    s = window / sigma if sigma > 0 else 1.0
    return [math.exp(-((i - m) ** 2) / (2.0 * s * s)) for i in range(window)]


def alma(
    values: Iterable[float],
    window: int = 9,
    offset: float = 0.85,
    sigma: float = 6.0,
) -> Optional[float]:
    """ALMA — EMA 대비 lag 적고 노이즈 적은 적응형 MA.

    리포트 §3.1 (3번 권장 조합) "ALMA + Stochastic":
        ALMA 돌파와 Stochastic 교차를 이용해 진입.

    Args:
        values: float sequence (시계열)
        window: 가중치 윈도우 크기 (default 9 — 단타)
        offset: peak 위치 [0,1] (default 0.85 — 우측 가중, 빠른 반응)
        sigma: 가우시안 폭 (default 6 — 노이즈 완화)

    Returns:
        마지막 시점 ALMA 값. 데이터 부족 시 None.
    """
    series = [_as_float(v) for v in values]
    series = [v for v in series if v is not None]
    if window <= 0 or len(series) < window:
        return None
    weights = _alma_weights(window, offset, sigma)
    norm = sum(weights)
    if norm <= 0:
        return None
    tail = series[-window:]
    weighted = sum(tail[i] * weights[i] for i in range(window))
    return weighted / norm


def alma_series(
    values: Iterable[float],
    window: int = 9,
    offset: float = 0.85,
    sigma: float = 6.0,
) -> List[float]:
    """ALMA 시계열 — sliding window rolling."""
    series = [_as_float(v) for v in values]
    series = [v for v in series if v is not None]
    if window <= 0 or len(series) < window:
        return []
    weights = _alma_weights(window, offset, sigma)
    norm = sum(weights)
    if norm <= 0:
        return []
    out: List[float] = []
    for end in range(window, len(series) + 1):
        sub = series[end - window:end]
        weighted = sum(sub[i] * weights[i] for i in range(window))
        out.append(weighted / norm)
    return out
