"""IMP-056: Alt/BTC 15분봉 상대강도(Relative Strength) 계산기.

메이저알트 단타 핵심 필터.
BTC 대비 알트의 상대적 강도를 측정하여 "BTC 횡보 중 알트 독주"와
"BTC 동조 돌파" 두 패턴을 구분한다.

계산 방식:
  RS = alt_close / btc_close  (단순 가격비율)
  RS_EMA5 로 추세 방향 판단
  RS 5봉 변화율로 강도 측정

결과 해석:
  trend="up"   : 알트가 BTC보다 강함 → 메이저알트 롱 우호
  trend="down" : 알트가 BTC보다 약함 → BTC 하락 시 알트 숏 우호
  trend="neutral" : 방향성 불명확

API:
    compute_alt_btc_rs(alt_candles, btc_candles, period=5) → AltBtcRsResult
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

__all__ = ("AltBtcRsResult", "compute_alt_btc_rs")

# 상대강도 변화율 임계값
_RS_STRONG_PCT = 0.5   # 5봉 대비 RS 0.5% 이상 변화 → strong
_RS_WEAK_PCT = -0.5    # 반대

# EMA 계산을 위한 최소 봉 수
_MIN_CANDLES = 10


@dataclass(frozen=True)
class AltBtcRsResult:
    """Alt/BTC 상대강도 계산 결과."""
    trend: str               # "up" / "down" / "neutral"
    rs_5bar_change_pct: Optional[float]  # 5봉 전 대비 RS 변화율
    strong: bool             # |rs_5bar_change_pct| >= _RS_STRONG_PCT
    rs_current: Optional[float]  # 현재 Alt/BTC 비율 (감사/로그용)
    insufficient_data: bool  # 데이터 부족 시 True


def _ema(values: list[float], period: int) -> list[float]:
    """단순 EMA 계산. 최소 period개 이상 필요."""
    if not values or period <= 0:
        return []
    result = []
    k = 2.0 / (period + 1)
    current = values[0]
    result.append(current)
    for v in values[1:]:
        current = v * k + current * (1 - k)
        result.append(current)
    return result


def compute_alt_btc_rs(
    alt_candles: Sequence[object],
    btc_candles: Sequence[object],
    period: int = 5,
) -> AltBtcRsResult:
    """Alt/BTC 15분봉 상대강도 계산.

    Parameters
    ----------
    alt_candles:
        알트코인 MarketSnapshot.candles_15m (최소 15개 권장).
    btc_candles:
        BTC MarketSnapshot.candles_15m (alt와 동일 길이).
    period:
        EMA 기간 (default=5, 5봉 ≈ 75분 추세 평활화).

    Returns
    -------
    AltBtcRsResult
    """
    _NEUTRAL = AltBtcRsResult(
        trend="neutral",
        rs_5bar_change_pct=None,
        strong=False,
        rs_current=None,
        insufficient_data=True,
    )

    if not alt_candles or not btc_candles:
        return _NEUTRAL

    # 공통 길이로 맞추기
    n = min(len(alt_candles), len(btc_candles))
    if n < _MIN_CANDLES:
        return _NEUTRAL

    alt_list = list(alt_candles)[-n:]
    btc_list = list(btc_candles)[-n:]

    # RS 시리즈 계산
    rs_series: list[float] = []
    for a, b in zip(alt_list, btc_list):
        a_close = getattr(a, "close", None)
        b_close = getattr(b, "close", None)
        if a_close is None or b_close is None or b_close <= 0:
            return _NEUTRAL
        rs_series.append(float(a_close) / float(b_close))

    if len(rs_series) < _MIN_CANDLES:
        return _NEUTRAL

    # EMA 적용
    rs_ema = _ema(rs_series, period)
    if len(rs_ema) < period + 1:
        return _NEUTRAL

    rs_current = rs_series[-1]
    rs_now_ema = rs_ema[-1]
    rs_prev_ema = rs_ema[-period - 1] if len(rs_ema) > period else rs_ema[0]

    # 5봉 전 대비 변화율
    if rs_prev_ema <= 0:
        return _NEUTRAL

    rs_change_pct = (rs_now_ema - rs_prev_ema) / rs_prev_ema * 100.0

    # 방향 판단
    if rs_change_pct >= _RS_STRONG_PCT:
        trend = "up"
    elif rs_change_pct <= _RS_WEAK_PCT:
        trend = "down"
    else:
        trend = "neutral"

    strong = abs(rs_change_pct) >= _RS_STRONG_PCT

    return AltBtcRsResult(
        trend=trend,
        rs_5bar_change_pct=round(rs_change_pct, 3),
        strong=strong,
        rs_current=round(rs_current, 8),
        insufficient_data=False,
    )
