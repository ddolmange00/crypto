"""차트분석.pdf 기반 표준 보조지표 라이브러리.

PDF §2.2 ~ §2.6 (볼린저밴드 / RSI / MACD / Parabolic SAR / Stochastic) 공식을 그대로 구현.
TradingView 등 표준 구현과 동일한 결과를 목표로 한다.

dependency-free. 기존 `technical.py`의 sma/ema/ema_series/rsi를 재사용.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

from engine.observe.analysis.technical import _as_float, ema_series, sma


# ───────────────────────────────────────────────────────────────────────────
# Bollinger Band (PDF §2.2)
# MB = SMA(close, 20),  UB = MB + 2*STD,  LB = MB - 2*STD
# ───────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class BollingerBand:
    upper: float
    middle: float
    lower: float
    bandwidth_pct: float   # (UB - LB) / MB * 100


def _std(values: Sequence[float], mean: float) -> float:
    n = len(values)
    if n <= 1:
        return 0.0
    return math.sqrt(sum((v - mean) ** 2 for v in values) / n)


def bollinger_band(
    values: Iterable[float],
    period: int = 20,
    num_std: float = 2.0,
) -> Optional[BollingerBand]:
    series = list(values)
    if period <= 0 or len(series) < period:
        return None
    window = series[-period:]
    middle = sum(window) / period
    std = _std(window, middle)
    upper = middle + num_std * std
    lower = middle - num_std * std
    bandwidth_pct = ((upper - lower) / middle * 100.0) if middle > 0 else 0.0
    return BollingerBand(upper=upper, middle=middle, lower=lower, bandwidth_pct=bandwidth_pct)


def bollinger_series(
    values: Iterable[float],
    period: int = 20,
    num_std: float = 2.0,
) -> List[BollingerBand]:
    series = list(values)
    out: List[BollingerBand] = []
    if period <= 0 or len(series) < period:
        return out
    for end in range(period, len(series) + 1):
        window = series[end - period:end]
        middle = sum(window) / period
        std = _std(window, middle)
        upper = middle + num_std * std
        lower = middle - num_std * std
        bw = ((upper - lower) / middle * 100.0) if middle > 0 else 0.0
        out.append(BollingerBand(upper=upper, middle=middle, lower=lower, bandwidth_pct=bw))
    return out


# ───────────────────────────────────────────────────────────────────────────
# RSI series (PDF §2.3) — technical.rsi()의 series 버전 (다이버전스 검출용)
# ───────────────────────────────────────────────────────────────────────────

def rsi_series(values: Iterable[float], period: int = 14) -> List[float]:
    """Wilder's smoothed RSI series.

    Returns: 길이 len(series) - period의 RSI 값 리스트.
    technical.rsi() 와 동일 알고리즘, series 형태.
    """
    series = list(values)
    if period <= 0 or len(series) < period + 1:
        return []

    gains: List[float] = []
    losses: List[float] = []
    for i in range(1, len(series)):
        change = series[i] - series[i - 1]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    result: List[float] = []
    if avg_loss <= 0:
        result.append(100.0)
    else:
        rs = avg_gain / avg_loss
        result.append(100 - (100 / (1 + rs)))

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        if avg_loss <= 0:
            result.append(100.0)
        else:
            rs = avg_gain / avg_loss
            result.append(100 - (100 / (1 + rs)))
    return result


# ───────────────────────────────────────────────────────────────────────────
# MACD (PDF §2.4)
# MACD_line = EMA(12) - EMA(26),  Signal = EMA(MACD_line, 9),  Hist = MACD - Signal
# ───────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class MACDValue:
    macd: float
    signal: float
    hist: float


def macd_series(
    values: Iterable[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> List[MACDValue]:
    series = list(values)
    if slow <= 0 or fast <= 0 or signal <= 0:
        return []
    if len(series) < slow + signal:
        return []

    ema_fast = ema_series(series, fast)
    ema_slow = ema_series(series, slow)
    # ema_series는 모두 길이 len(series) 반환 (SMA init부터 시작)
    # MACD line은 두 EMA 길이를 맞춰서 계산
    n = min(len(ema_fast), len(ema_slow))
    macd_line = [ema_fast[len(ema_fast) - n + i] - ema_slow[len(ema_slow) - n + i] for i in range(n)]
    if len(macd_line) < signal:
        return []
    signal_line = ema_series(macd_line, signal)
    # signal_line은 macd_line과 같은 길이
    m = min(len(macd_line), len(signal_line))
    out: List[MACDValue] = []
    for i in range(m):
        macd_v = macd_line[len(macd_line) - m + i]
        sig_v = signal_line[len(signal_line) - m + i]
        out.append(MACDValue(macd=macd_v, signal=sig_v, hist=macd_v - sig_v))
    return out


def macd(
    values: Iterable[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> Optional[MACDValue]:
    series = macd_series(values, fast, slow, signal)
    return series[-1] if series else None


# ───────────────────────────────────────────────────────────────────────────
# Stochastic (PDF §2.6)
# %K_fast = 100 * (close - LL(T)) / (HH(T) - LL(T))
# %D_fast = SMA(%K_fast, n)
# %K_slow = SMA(%K_fast, m)   ← Slow Stochastic
# %D_slow = SMA(%D_fast, m)
# PDF 예시 파라미터: (5,3,3), (10,6,6), (20,12,12) ← 삼형제
# ───────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class StochasticValue:
    k_fast: float    # raw %K
    d_fast: float    # %D fast (= %K slow)
    d_slow: float    # %D slow


def _hh(values: Sequence[float], period: int, end: int) -> float:
    return max(values[end - period + 1:end + 1])


def _ll(values: Sequence[float], period: int, end: int) -> float:
    return min(values[end - period + 1:end + 1])


def stochastic_series(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
    smooth_k: int = 3,
    smooth_d: int = 3,
) -> List[StochasticValue]:
    n = min(len(highs), len(lows), len(closes))
    if n < period + smooth_k + smooth_d:
        return []

    # raw %K
    raw_k: List[float] = []
    for i in range(period - 1, n):
        hh = max(highs[i - period + 1:i + 1])
        ll = min(lows[i - period + 1:i + 1])
        denom = hh - ll
        if denom <= 0:
            raw_k.append(raw_k[-1] if raw_k else 50.0)
        else:
            raw_k.append(100.0 * (closes[i] - ll) / denom)

    # %D fast = SMA(raw_k, smooth_k)  → 이게 표준 "fast stochastic의 %D" / "slow stoch의 %K"
    d_fast: List[float] = []
    for i in range(smooth_k - 1, len(raw_k)):
        d_fast.append(sum(raw_k[i - smooth_k + 1:i + 1]) / smooth_k)

    # %D slow = SMA(d_fast, smooth_d)
    d_slow: List[float] = []
    for i in range(smooth_d - 1, len(d_fast)):
        d_slow.append(sum(d_fast[i - smooth_d + 1:i + 1]) / smooth_d)

    # 결과는 d_slow 길이에 맞춤
    out: List[StochasticValue] = []
    offset_k = len(raw_k) - len(d_slow)
    offset_d = len(d_fast) - len(d_slow)
    for i in range(len(d_slow)):
        out.append(StochasticValue(
            k_fast=raw_k[offset_k + i],
            d_fast=d_fast[offset_d + i],
            d_slow=d_slow[i],
        ))
    return out


def stochastic(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
    smooth_k: int = 3,
    smooth_d: int = 3,
) -> Optional[StochasticValue]:
    series = stochastic_series(highs, lows, closes, period, smooth_k, smooth_d)
    return series[-1] if series else None


# ───────────────────────────────────────────────────────────────────────────
# Parabolic SAR (PDF §2.5)
# AF_init=0.02, AF_step=0.02, AF_max=0.20
# 매수 구간: SAR[t+1] = SAR[t] + AF * (EP - SAR[t])
#           신고가 갱신 시 EP 갱신 + AF 증가 (max 0.2)
# 캔들이 SAR 침범 시 매수↔매도 전환, SAR ← 직전 구간 극값
# ───────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class SARValue:
    sar: float
    trend: str       # "long" | "short"


def parabolic_sar(
    highs: Sequence[float],
    lows: Sequence[float],
    af_init: float = 0.02,
    af_step: float = 0.02,
    af_max: float = 0.20,
) -> List[SARValue]:
    n = min(len(highs), len(lows))
    if n < 2:
        return []

    # 초기 추세 결정: 두 번째 봉의 고/저로 판단
    if highs[1] >= highs[0]:
        trend = "long"
        sar = lows[0]
        ep = highs[1]
    else:
        trend = "short"
        sar = highs[0]
        ep = lows[1]
    af = af_init

    out: List[SARValue] = [SARValue(sar=sar, trend=trend)]

    for i in range(1, n):
        prev_sar = sar
        sar = prev_sar + af * (ep - prev_sar)

        if trend == "long":
            # SAR은 직전 2봉 저점보다 위에 갈 수 없음
            if i >= 2:
                sar = min(sar, lows[i - 1], lows[i - 2])
            else:
                sar = min(sar, lows[i - 1])

            if lows[i] < sar:
                # 추세 전환: short
                trend = "short"
                sar = ep                # 이전 EP가 새 SAR
                ep = lows[i]
                af = af_init
            else:
                if highs[i] > ep:
                    ep = highs[i]
                    af = min(af + af_step, af_max)
        else:  # short
            if i >= 2:
                sar = max(sar, highs[i - 1], highs[i - 2])
            else:
                sar = max(sar, highs[i - 1])

            if highs[i] > sar:
                trend = "long"
                sar = ep
                ep = highs[i]
                af = af_init
            else:
                if lows[i] < ep:
                    ep = lows[i]
                    af = min(af + af_step, af_max)

        out.append(SARValue(sar=sar, trend=trend))

    return out


# ───────────────────────────────────────────────────────────────────────────
# ADX / DMI (Wilder, period=14) — 추세 강도 지표
# Ref: #81 ADX Trend Strength
#
# +DM = high[t] - high[t-1]  (>0이고 -DM보다 크면, 아니면 0)
# -DM = low[t-1] - low[t]    (>0이고 +DM보다 크면, 아니면 0)
# TR = max(high-low, |high-prev_close|, |low-prev_close|)
# Smoothed TR/+DM/-DM = Wilder smoothing (SMA init → EMA period-1)
# +DI = 100 * S(+DM) / S(TR)
# -DI = 100 * S(-DM) / S(TR)
# DX  = 100 * |+DI - -DI| / (+DI + -DI)
# ADX = Wilder smoothing of DX
# ───────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ADXValue:
    adx: float        # 추세 강도 (>25 강한 추세, <20 횡보)
    plus_di: float    # +DI 상승 추세 강도
    minus_di: float   # -DI 하락 추세 강도


def adx(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> Optional[ADXValue]:
    n = min(len(highs), len(lows), len(closes))
    if n < 2 * period + 1:
        return None

    plus_dms: List[float] = []
    minus_dms: List[float] = []
    trs: List[float] = []
    for i in range(1, n):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]
        plus_dm = up_move if (up_move > 0 and up_move > down_move) else 0.0
        minus_dm = down_move if (down_move > 0 and down_move > up_move) else 0.0
        plus_dms.append(plus_dm)
        minus_dms.append(minus_dm)
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        trs.append(tr)

    if len(trs) < period:
        return None

    # Wilder smoothing (SMA init → EMA(period-1) rolling)
    s_tr = sum(trs[:period])
    s_plus = sum(plus_dms[:period])
    s_minus = sum(minus_dms[:period])

    dxs: List[float] = []
    for i in range(period, len(trs)):
        s_tr = s_tr - (s_tr / period) + trs[i]
        s_plus = s_plus - (s_plus / period) + plus_dms[i]
        s_minus = s_minus - (s_minus / period) + minus_dms[i]
        if s_tr <= 0:
            continue
        plus_di = 100.0 * s_plus / s_tr
        minus_di = 100.0 * s_minus / s_tr
        denom = plus_di + minus_di
        if denom <= 0:
            dx = 0.0
        else:
            dx = 100.0 * abs(plus_di - minus_di) / denom
        dxs.append(dx)

    if len(dxs) < period:
        return None

    # ADX = Wilder smoothing of DX
    adx_val = sum(dxs[:period]) / period
    for d in dxs[period:]:
        adx_val = (adx_val * (period - 1) + d) / period

    # 마지막 plus_di / minus_di
    plus_di_last = 100.0 * s_plus / s_tr if s_tr > 0 else 0.0
    minus_di_last = 100.0 * s_minus / s_tr if s_tr > 0 else 0.0
    return ADXValue(adx=adx_val, plus_di=plus_di_last, minus_di=minus_di_last)


# ───────────────────────────────────────────────────────────────────────────
# Helpers: 종가 시리즈에서 swing high/low 검출 (다이버전스 등에서 사용)
# ───────────────────────────────────────────────────────────────────────────

def find_swing_highs(values: Sequence[float], left: int = 2, right: int = 2,
                     strict: bool = True) -> List[int]:
    """양쪽 left/right 봉보다 높은 봉의 인덱스 리스트. strict=True 는 `>`(기존 거동),
    strict=False 는 `>=` — 평평한 고점 tie 포함(center==max(window) 5-bar fractal 거동과 동치)."""
    n = len(values)
    out: List[int] = []
    for i in range(left, n - right):
        v = values[i]
        if strict:
            ok = (all(v > values[i - k] for k in range(1, left + 1)) and
                  all(v > values[i + k] for k in range(1, right + 1)))
        else:
            ok = (all(v >= values[i - k] for k in range(1, left + 1)) and
                  all(v >= values[i + k] for k in range(1, right + 1)))
        if ok:
            out.append(i)
    return out


def find_swing_lows(values: Sequence[float], left: int = 2, right: int = 2,
                    strict: bool = True) -> List[int]:
    """strict=True 는 `<`(기존), strict=False 는 `<=` — 평평한 저점 tie 포함(center==min 거동과 동치)."""
    n = len(values)
    out: List[int] = []
    for i in range(left, n - right):
        v = values[i]
        if strict:
            ok = (all(v < values[i - k] for k in range(1, left + 1)) and
                  all(v < values[i + k] for k in range(1, right + 1)))
        else:
            ok = (all(v <= values[i - k] for k in range(1, left + 1)) and
                  all(v <= values[i + k] for k in range(1, right + 1)))
        if ok:
            out.append(i)
    return out


# ── IMP-B1 (2026-05-25): Keltner Channel ────────────────────────────────

@dataclass(frozen=True)
class KeltnerBand:
    """Keltner Channel 한 시점의 middle/upper/lower."""
    middle: float
    upper: float
    lower: float


def keltner_channel(
    candles: Sequence,
    period: int = 20,
    atr_period: int = 14,
    multiplier: float = 2.0,
) -> Optional[KeltnerBand]:
    """Keltner Channel (Chester Keltner) — ATR 기반 동적 채널.

    설계 (리포트 §3.1 3번 권장 조합):
        middle = EMA(close, period)
        upper  = middle + multiplier × ATR(atr_period)
        lower  = middle - multiplier × ATR(atr_period)

    Bollinger Band (stdev 기반) 대비 ATR 기반이므로 *변동성 폭* 자체를 반영하여
    트렌딩 시장에서 채널 밖 close 가 더 명확히 나타남. 5m/15m 단타에 적합.

    Args:
        candles: high/low/close 속성 있는 캔들 sequence
        period: middle EMA 기간 (default 20)
        atr_period: ATR 기간 (default 14)
        multiplier: 채널 폭 배수 (default 2.0)

    Returns:
        KeltnerBand 또는 None (데이터 부족).
    """
    from engine.observe.analysis.technical import wilder_atr
    if not candles or len(candles) < max(period, atr_period) + 1:
        return None
    closes = [_as_float(c.close) for c in candles]
    ema_vals = ema_series(closes, period)
    if not ema_vals:
        return None
    middle = ema_vals[-1]
    atr_val = wilder_atr(candles, atr_period)
    if atr_val is None or atr_val <= 0:
        return None
    upper = middle + multiplier * atr_val
    lower = middle - multiplier * atr_val
    return KeltnerBand(middle=middle, upper=upper, lower=lower)


def keltner_channel_series(
    candles: Sequence,
    period: int = 20,
    atr_period: int = 14,
    multiplier: float = 2.0,
) -> List[KeltnerBand]:
    """Keltner Channel 시계열 — 마지막 N봉의 channel.

    rolling 계산. 데이터 부족 시 빈 리스트.
    """
    from engine.observe.analysis.technical import wilder_atr
    min_bars = max(period, atr_period) + 1
    if not candles or len(candles) < min_bars:
        return []
    closes = [_as_float(c.close) for c in candles]
    ema_vals = ema_series(closes, period)
    out: List[KeltnerBand] = []
    # rolling: 각 i (period 이후) 에서 ema_vals[i] + ATR(candles[:i+1], atr_period)
    # wilder_atr 는 마지막 N봉 기준이므로 슬라이스 후 호출 — 성능 비주의 작은 사이즈 시 OK.
    for i in range(min_bars, len(candles) + 1):
        sub_candles = candles[:i]
        atr_val = wilder_atr(sub_candles, atr_period)
        if atr_val is None or atr_val <= 0:
            continue
        m = ema_vals[i - 1] if i - 1 < len(ema_vals) else ema_vals[-1]
        out.append(KeltnerBand(
            middle=m,
            upper=m + multiplier * atr_val,
            lower=m - multiplier * atr_val,
        ))
    return out
