"""다이버전스 검출 모듈 (PDF §2.1, §2.3 다이버전스 정의 기반).

PDF 분류:
- 정 다이버전스 (Regular):
  - 강세 (Bullish Regular): 가격 LL ↘, 지표 HL ↗ → 하락 둔화/반전 (롱 후보)
  - 약세 (Bearish Regular): 가격 HH ↗, 지표 LH ↘ → 상승 둔화/반전 (숏 후보)
- 히든 다이버전스 (Hidden, 추세 지속 시그널):
  - 강세 (Bullish Hidden): 가격 HL ↗, 지표 LL ↘ → 상승 추세 지속 (롱 추가)
  - 약세 (Bearish Hidden): 가격 LH ↘, 지표 HH ↗ → 하락 추세 지속 (숏 추가)

검출 방식: 직전 두 개의 swing low/high를 가격·지표 모두에서 찾아 추세 비교.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows


# 다이버전스 종류
DIV_BULLISH_REGULAR = "bullish_regular"
DIV_BEARISH_REGULAR = "bearish_regular"
DIV_BULLISH_HIDDEN = "bullish_hidden"
DIV_BEARISH_HIDDEN = "bearish_hidden"


@dataclass(frozen=True)
class Divergence:
    kind: str                 # DIV_* 상수 중 하나
    price_idx_1: int          # 직전 swing 인덱스 (가격 시리즈 기준)
    price_idx_2: int          # 최신 swing 인덱스
    indicator_idx_1: int      # 지표 시리즈 기준 인덱스
    indicator_idx_2: int
    price_1: float
    price_2: float
    indicator_1: float
    indicator_2: float


def _align_indicator_index(price_idx: int, price_len: int, indicator_len: int) -> Optional[int]:
    """가격 시리즈 인덱스를 지표 시리즈 인덱스로 변환.

    예: closes 길이 100, RSI 길이 86 (period=14) → offset 14.
    price_idx=50 → indicator_idx = 50 - 14 = 36.
    """
    offset = price_len - indicator_len
    idx = price_idx - offset
    if idx < 0 or idx >= indicator_len:
        return None
    return idx


def find_divergence(
    prices: Sequence[float],
    indicator: Sequence[float],
    lookback: int = 60,
    swing_left: int = 2,
    swing_right: int = 2,
) -> Optional[Divergence]:
    """가장 최근의 다이버전스 1개 반환.

    Args:
        prices: 가격 시리즈 (전 구간)
        indicator: 동일 봉에 대응하는 지표 시리즈 (RSI/MACD hist 등). prices보다 짧을 수 있음.
        lookback: 최근 N봉 내에서만 swing 탐색
        swing_left/right: swing 정의 (양쪽 N봉보다 극값일 때 swing으로 간주)

    Returns:
        가장 마지막 swing에서 검출된 Divergence, 없으면 None.
        regular 우선, 없으면 hidden 반환.
    """
    if len(prices) < lookback or len(indicator) < swing_left + swing_right + 2:
        return None

    price_window_start = len(prices) - lookback

    # ── Swing low 비교 (bullish 후보) ─────────────────────────────────
    low_idxs = [i for i in find_swing_lows(prices, swing_left, swing_right) if i >= price_window_start]
    if len(low_idxs) >= 2:
        i1, i2 = low_idxs[-2], low_idxs[-1]
        ind_i1 = _align_indicator_index(i1, len(prices), len(indicator))
        ind_i2 = _align_indicator_index(i2, len(prices), len(indicator))
        if ind_i1 is not None and ind_i2 is not None:
            p1, p2 = prices[i1], prices[i2]
            x1, x2 = indicator[ind_i1], indicator[ind_i2]
            # Regular Bullish: 가격 LL, 지표 HL
            if p2 < p1 and x2 > x1:
                return Divergence(DIV_BULLISH_REGULAR, i1, i2, ind_i1, ind_i2, p1, p2, x1, x2)
            # Hidden Bullish: 가격 HL, 지표 LL
            if p2 > p1 and x2 < x1:
                return Divergence(DIV_BULLISH_HIDDEN, i1, i2, ind_i1, ind_i2, p1, p2, x1, x2)

    # ── Swing high 비교 (bearish 후보) ─────────────────────────────────
    high_idxs = [i for i in find_swing_highs(prices, swing_left, swing_right) if i >= price_window_start]
    if len(high_idxs) >= 2:
        i1, i2 = high_idxs[-2], high_idxs[-1]
        ind_i1 = _align_indicator_index(i1, len(prices), len(indicator))
        ind_i2 = _align_indicator_index(i2, len(prices), len(indicator))
        if ind_i1 is not None and ind_i2 is not None:
            p1, p2 = prices[i1], prices[i2]
            x1, x2 = indicator[ind_i1], indicator[ind_i2]
            # Regular Bearish: 가격 HH, 지표 LH
            if p2 > p1 and x2 < x1:
                return Divergence(DIV_BEARISH_REGULAR, i1, i2, ind_i1, ind_i2, p1, p2, x1, x2)
            # Hidden Bearish: 가격 LH, 지표 HH
            if p2 < p1 and x2 > x1:
                return Divergence(DIV_BEARISH_HIDDEN, i1, i2, ind_i1, ind_i2, p1, p2, x1, x2)

    return None
