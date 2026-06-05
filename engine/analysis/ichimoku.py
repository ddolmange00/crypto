"""일목균형표 (Ichimoku Kinko Hyo) 9요소 계산 모듈 (PDF §3.2).

요소:
- 전환선 (Conversion, 9봉):  (HH9 + LL9) / 2
- 기준선 (Base, 26봉):       (HH26 + LL26) / 2
- 선행스팬1 (Span A):         (전환선 + 기준선) / 2, +26 shift
- 선행스팬2 (Span B, 52봉):   (HH52 + LL52) / 2, +26 shift
- 후행스팬 (Lagging):         close, -26 shift
- 구름대 (Cloud):             [min(SpanA, SpanB), max(SpanA, SpanB)]
- 양운 (Bullish):             SpanA > SpanB
- 음운 (Bearish):             SpanA < SpanB
- 호전/역전:                  Conversion > Base / <

봇 적용 (보조 필터 — 차단 X, 가산만):
- 가격 > Cloud + 양운 + 호전 → 강한 상승 → 롱 가산 +10
- 가격 > Cloud + 음운 → 추세 회복 중 → 롱 +3
- 가격 < Cloud + 음운 + 역전 → 강한 하락 → 숏 가산 +10
- 가격 < Cloud + 양운 → 추세 약화 → 숏 +3
- Cloud 내부 → 가산 0 (모호)

Ref: #87 PDF §3.2 일목균형표
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence


# 표준 파라미터 (PDF §3.2)
TENKAN_PERIOD = 9
KIJUN_PERIOD = 26
SENKOU_B_PERIOD = 52
SHIFT = 26


@dataclass(frozen=True)
class IchimokuValues:
    tenkan: float           # 전환선
    kijun: float            # 기준선
    span_a: float           # 선행스팬1 (현재 차트에 표시되는 값, 26봉 앞)
    span_b: float           # 선행스팬2
    chikou: float           # 후행스팬 (현재가)
    cloud_top: float        # max(span_a, span_b)
    cloud_bottom: float     # min(span_a, span_b)
    is_bullish_cloud: bool  # SpanA > SpanB (양운)
    close: float            # 현재가


def _hh_ll(highs: Sequence[float], lows: Sequence[float], period: int, end_idx: int) -> Optional[tuple]:
    """[end_idx-period+1 : end_idx+1] 구간의 (HH, LL)."""
    start = end_idx - period + 1
    if start < 0:
        return None
    return max(highs[start:end_idx + 1]), min(lows[start:end_idx + 1])


def compute_ichimoku(candles: Sequence[object]) -> Optional[IchimokuValues]:
    """일목 9요소 계산. 데이터 부족 시 None.

    SpanA/SpanB는 26봉 앞에 표시되지만, 본 함수는 "현재 시점에 적용되는 SpanA/B"를 반환
    (즉, 26봉 전 시점 기준으로 계산된 값). 이게 일목 트레이딩의 표준 해석.
    """
    n = len(candles)
    if n < SENKOU_B_PERIOD + SHIFT:
        return None

    highs = [getattr(c, "high", 0.0) for c in candles]
    lows = [getattr(c, "low", 0.0) for c in candles]
    closes = [getattr(c, "close", 0.0) for c in candles]
    last_idx = n - 1

    # 현재 시점의 전환선/기준선
    tenkan_hl = _hh_ll(highs, lows, TENKAN_PERIOD, last_idx)
    kijun_hl = _hh_ll(highs, lows, KIJUN_PERIOD, last_idx)
    if tenkan_hl is None or kijun_hl is None:
        return None
    tenkan = (tenkan_hl[0] + tenkan_hl[1]) / 2
    kijun = (kijun_hl[0] + kijun_hl[1]) / 2

    # 현재 차트에 표시되는 SpanA/B = SHIFT봉 전 시점에서 계산한 값
    past_idx = last_idx - SHIFT
    if past_idx < 0:
        return None
    past_tenkan_hl = _hh_ll(highs, lows, TENKAN_PERIOD, past_idx)
    past_kijun_hl = _hh_ll(highs, lows, KIJUN_PERIOD, past_idx)
    past_senkou_b_hl = _hh_ll(highs, lows, SENKOU_B_PERIOD, past_idx)
    if not all((past_tenkan_hl, past_kijun_hl, past_senkou_b_hl)):
        return None
    past_tenkan = (past_tenkan_hl[0] + past_tenkan_hl[1]) / 2
    past_kijun = (past_kijun_hl[0] + past_kijun_hl[1]) / 2
    span_a = (past_tenkan + past_kijun) / 2
    span_b = (past_senkou_b_hl[0] + past_senkou_b_hl[1]) / 2

    chikou = closes[last_idx]   # 후행스팬 (현재 봉의 close, 표시는 -26)
    cloud_top = max(span_a, span_b)
    cloud_bottom = min(span_a, span_b)

    return IchimokuValues(
        tenkan=tenkan,
        kijun=kijun,
        span_a=span_a,
        span_b=span_b,
        chikou=chikou,
        cloud_top=cloud_top,
        cloud_bottom=cloud_bottom,
        is_bullish_cloud=span_a > span_b,
        close=closes[last_idx],
    )


# ── 보조 필터 점수 계산 ──────────────────────────────────────────────────

def ichimoku_score_bonus(values: IchimokuValues) -> tuple:
    """현재 가격 위치와 구름/호전·역전 결합 → (long_bonus, short_bonus).

    Returns: (long_bonus_int, short_bonus_int)
    """
    above_cloud = values.close > values.cloud_top
    below_cloud = values.close < values.cloud_bottom
    in_cloud = not above_cloud and not below_cloud
    bullish_cross = values.tenkan > values.kijun     # 호전 (golden)
    bearish_cross = values.tenkan < values.kijun     # 역전 (dead)
    bullish_cloud = values.is_bullish_cloud
    bearish_cloud = not bullish_cloud

    long_bonus = 0
    short_bonus = 0

    # 1d 캔들 기반이므로 다른 가산점(+5 intraday, +5 div)에 비해 비중 절반으로
    if above_cloud and bullish_cloud and bullish_cross:
        long_bonus = 5   # 최강 상승
    elif above_cloud and (bearish_cloud or bullish_cross):
        long_bonus = 2
    elif below_cloud and bearish_cloud and bearish_cross:
        short_bonus = 5
    elif below_cloud and (bullish_cloud or bearish_cross):
        short_bonus = 2
    # in_cloud: 양쪽 가산 0 (모호한 구간)

    return long_bonus, short_bonus
