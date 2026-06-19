"""이동평균선 정·역배열 + 밀집도 분석 (PDF §1.5).

EMA 4개 (5, 20, 60, 120) 기준:
- 정배열: EMA5 > EMA20 > EMA60 > EMA120 → 강한 상승 추세
- 역배열: EMA5 < EMA20 < EMA60 < EMA120 → 강한 하락 추세
- 부분배열: 일부만 일치 → 약한 추세
- 밀집도: 4개 EMA가 가까이 모임 → 변동성 임박 (가산 X, 정보용)

봇 적용:
- 정배열 + 가격 > EMA5: long +5
- 역배열 + 가격 < EMA5: short +5
- 부분배열: ±2
- 혼조: 0

Refs: PDF §1.5 이동평균선
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from engine.observe.analysis.technical import ema_series


# 표준 4개 EMA
EMA_PERIODS = (5, 20, 60, 120)


@dataclass(frozen=True)
class MAAlignment:
    ema5: float
    ema20: float
    ema60: float
    ema120: float
    current_price: float
    is_perfect_long: bool      # EMA5>20>60>120 + price>EMA5
    is_perfect_short: bool     # EMA5<20<60<120 + price<EMA5
    long_score: int            # 가산점
    short_score: int           # 가산점
    compression_pct: float     # 4개 EMA 범위 / EMA120 (밀집도)
    description: str


def compute_ma_alignment(closes: Sequence[float]) -> Optional[MAAlignment]:
    """EMA 4개 + 정/역배열 판별."""
    if len(closes) < EMA_PERIODS[-1] + 5:   # 120+여유
        return None

    series = list(closes)
    current = series[-1]
    ema_vals = {}
    for p in EMA_PERIODS:
        s = ema_series(series, p)
        if not s:
            return None
        ema_vals[p] = s[-1]

    e5 = ema_vals[5]
    e20 = ema_vals[20]
    e60 = ema_vals[60]
    e120 = ema_vals[120]

    # 정배열 / 역배열 판정
    long_strict = e5 > e20 > e60 > e120 and current > e5
    short_strict = e5 < e20 < e60 < e120 and current < e5

    # 부분 일치: 인접 쌍 중 같은 방향 개수 (3개 쌍)
    long_pairs = sum([e5 > e20, e20 > e60, e60 > e120])
    short_pairs = sum([e5 < e20, e20 < e60, e60 < e120])

    long_score = 0
    short_score = 0
    desc = ""

    # 보조 필터 — 다른 가산(일목 +5, 다이버전스 +15)과 균형 위해 작게
    if long_strict:
        long_score = 3
        desc = "정배열 + 가격 위"
    elif short_strict:
        short_score = 3
        desc = "역배열 + 가격 아래"
    elif long_pairs == 3 and current > e5:
        long_score = 1
        desc = "정배열 약함"
    elif short_pairs == 3 and current < e5:
        short_score = 1
        desc = "역배열 약함"
    else:
        desc = "혼조"

    ema_range = max(e5, e20, e60, e120) - min(e5, e20, e60, e120)
    compression_pct = (ema_range / e120 * 100.0) if e120 > 0 else 0.0

    return MAAlignment(
        ema5=e5, ema20=e20, ema60=e60, ema120=e120,
        current_price=current,
        is_perfect_long=long_strict,
        is_perfect_short=short_strict,
        long_score=long_score,
        short_score=short_score,
        compression_pct=compression_pct,
        description=desc,
    )
