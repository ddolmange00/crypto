"""engine/observe/analysis/positioning.py — A5 포지셔닝/오더플로 공유 계산 (순수 함수).

군중(global LSR) ↔ 스마트머니(top-trader position LSR) 괴리 + taker 흐름 4분면을
**한 곳**에서 계산한다(중복 0). 신규 fade 엔진(코어)과 기존 LSR/funding/squeeze
엔진(필터)이 동일 함수를 호출 → attribution 학습 오염 없이 일관 신호.

설계 원칙
--------
- **순수 함수**: I/O·상태·로깅 없음. 입력→출력만. (관측 로깅은 호출부 책임.)
- **마법수 0**: 임계는 부호(sign)·분위수·robust z-score 로만. 절대 컷오프는 호출부가
  분위수로 판정해 bool 로 전달(`*_significant`). 여기엔 하드 임계 없음.
- **명시 None**: 불충분/비유한 입력은 조용한 fallback 없이 명시적으로 None → 호출부 skip(0-A).

부호 규약 (divergence)
---------------------
``div = ln(crowd_lsr / top_lsr)``
- div > 0 : 군중이 스마트머니보다 더 롱(과매수 군집) → **fade=SHORT** 편향.
- div < 0 : 군중이 더 숏 → **fade=LONG** 편향.
- div = 0 : 군중≈스마트머니(괴리 없음).
로그비라 대칭(crowd=2·top → +0.69, crowd=0.5·top → −0.69)이고 스케일 적절(비율은 곱셈적).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Sequence

# MAD→σ 일치 상수(정규분포 기준). 튜닝값 아님 — 통계 표준 상수(robust z 표준화용).
_MAD_TO_SIGMA = 1.4826


def compute_divergence(crowd_lsr: Optional[float], top_lsr: Optional[float]) -> Optional[float]:
    """군중↔스마트머니 LSR 로그 괴리 = ln(crowd/top). 입력 None/≤0/비유한 → None.

    crowd_lsr: globalLongShortAccountRatio(군중 계정수 기준).
    top_lsr:   topLongShortPositionRatio(상위 트레이더 포지션규모 기준 = 스마트머니).
    LSR 은 양의 비율이므로 ≤0 은 무효. 반환 부호 규약은 모듈 docstring 참조.
    """
    if crowd_lsr is None or top_lsr is None:
        return None
    if not (math.isfinite(crowd_lsr) and math.isfinite(top_lsr)):
        return None
    if crowd_lsr <= 0.0 or top_lsr <= 0.0:
        return None
    # ln(a/b)=ln(a)−ln(b): 나눗셈 선행(Codex S2)을 피해 극단 입력 overflow/underflow→inf/ValueError
    # 차단. 두 입력 모두 유한·양수 가드 후라 각 log 유한 → 차도 유한.
    return math.log(crowd_lsr) - math.log(top_lsr)


class FlowQuadrant(str, Enum):
    """가격×OI 4분면 — 신규 포지셔닝 vs 청산(언와인드) 구분(가짜돌파 필터의 핵심)."""
    NEW_LONG = "new_long"        # price↑ OI↑ : 신규 매수(진짜 수요)
    SHORT_COVER = "short_cover"  # price↑ OI↓ : 숏커버(가짜 강세 — 신규수요 아님)
    NEW_SHORT = "new_short"      # price↓ OI↑ : 신규 매도
    LONG_LIQ = "long_liq"        # price↓ OI↓ : 롱 청산(언와인드)
    UNKNOWN = "unknown"          # OI/price 무의미 → 분류 불가


@dataclass(frozen=True)
class TakerFlow:
    """가격×OI 4분면 + taker(능동) 흐름이 그 분면의 예상 공격자측과 일치하는지."""
    quadrant: FlowQuadrant
    taker_confirms: bool   # taker 부호가 분면 방향(매수측/매도측)과 일치하면 True


def classify_taker_flow(
    taker_ratio: Optional[float],
    delta_oi: Optional[float],
    price_change: Optional[float],
    *,
    oi_significant: bool = True,
    price_significant: bool = True,
) -> TakerFlow:
    """가격×OI 부호로 4분면 분류 + taker 공격자측 확인.

    - quadrant 는 **가격·OI 부호**만으로 결정(교과서 신규-vs-언와인드). 절대 임계 없음.
    - ``oi_significant``/``price_significant`` = 호출부가 분위수로 판정한 "의미있는 변화" bool.
      둘 중 하나라도 False/입력 None → UNKNOWN(노이즈 분류 금지).
    - ``taker_confirms`` = taker 부호(>1 매수우세 / <1 매도우세)가 분면의 공격자측과 일치.
      매수측 분면(NEW_LONG·SHORT_COVER)은 taker>1, 매도측(NEW_SHORT·LONG_LIQ)은 taker<1 기대.
      taker None 또는 정확히 1.0(중립)이면 confirms=False.
    """
    if (delta_oi is None or price_change is None
            or not oi_significant or not price_significant):
        return TakerFlow(FlowQuadrant.UNKNOWN, False)
    if not (math.isfinite(delta_oi) and math.isfinite(price_change)):
        return TakerFlow(FlowQuadrant.UNKNOWN, False)
    if delta_oi == 0.0 or price_change == 0.0:
        return TakerFlow(FlowQuadrant.UNKNOWN, False)

    up_price = price_change > 0.0
    up_oi = delta_oi > 0.0
    if up_price and up_oi:
        quad = FlowQuadrant.NEW_LONG
    elif up_price and not up_oi:
        quad = FlowQuadrant.SHORT_COVER
    elif (not up_price) and up_oi:
        quad = FlowQuadrant.NEW_SHORT
    else:
        quad = FlowQuadrant.LONG_LIQ

    confirms = False
    if taker_ratio is not None and math.isfinite(taker_ratio) and taker_ratio > 0.0:
        buy_dominant = taker_ratio > 1.0
        buy_side_quad = quad in (FlowQuadrant.NEW_LONG, FlowQuadrant.SHORT_COVER)
        confirms = (buy_dominant == buy_side_quad) and (taker_ratio != 1.0)
    return TakerFlow(quad, confirms)


def divergence_zscore(
    div: Optional[float],
    history: Sequence[float],
    *,
    min_samples: int = 20,
) -> Optional[float]:
    """현재 괴리의 robust z-score = (div − median) / (MAD·1.4826).

    - ``history`` = **과거** 괴리 관측치만(현재/미래 미포함 — lookahead 차단은 호출부 책임).
    - 표본 < ``min_samples`` 또는 MAD=0(분산 없음) 또는 div 비유한 → None(불충분 → 판정 보류).
    - median+MAD 라 outlier robust(평균/표준편차보다 한산대 스파이크에 강건).
    """
    if div is None or not math.isfinite(div):
        return None
    vals = [h for h in history if h is not None and math.isfinite(h)]
    # Codex S3: min_samples≤0 을 외부서 넘겨도 빈 history 에서 median 계산 IndexError 방지.
    if not vals or len(vals) < max(1, min_samples):
        return None
    s = sorted(vals)
    med = _median_sorted(s)
    abs_dev = sorted(abs(v - med) for v in vals)
    mad = _median_sorted(abs_dev)
    if mad <= 0.0:
        return None
    return (div - med) / (mad * _MAD_TO_SIGMA)


def _median_sorted(s: Sequence[float]) -> float:
    """정렬된 시퀀스의 중앙값."""
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0


__all__ = [
    "compute_divergence",
    "FlowQuadrant",
    "TakerFlow",
    "classify_taker_flow",
    "divergence_zscore",
]
