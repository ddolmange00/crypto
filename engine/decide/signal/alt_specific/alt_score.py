"""알트코인 전용 종합 스코어 계산기.

8개 alpha 축으로 종합 스코어 산출 → AltSignalResult 반환.
외부 의존성 없음 — raw dict 입력, dataclass 출력.

학술 backing:
  - RVOL threshold: Karpoff (1987) volume-price relation
  - OI direction: Bessembinder (1992) futures OI asymmetry
  - BTC correlation: Corbet et al. (2018) crypto market microstructure
  - Funding contrarian: Funding rate mean-reversion (historical avg ≈ 0.01%)
"""

import logging
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

# 각 축 최대 점수: 8축 × 12.5 = 100점 만점
_AXIS_MAX = 12.5

# 블로킹 임계값
_SPREAD_BLOCK_PCT = 0.001       # 0.1% — bid-ask spread 유동성 부족 기준
_FUNDING_EXTREME_ABS = 0.0005  # abs(funding) > 0.05% → crowded trade
_BTC_MISALIGN_SCORE_THRESHOLD = 40.0

# 등급 기준
_GRADE_A_THRESHOLD = 70.0
_GRADE_B_THRESHOLD = 50.0


@dataclass
class AltSignalResult:
    symbol: str
    total_score: float          # 0~100
    side: str                   # "long" / "short" / "neutral"
    confidence: float           # 0~1.0
    axis_scores: dict           # 각 축별 점수 (0~12.5 per axis)
    block_entry: bool           # 진입 차단 여부
    block_reason: str           # 차단 이유 ("" if not blocked)
    grade: str                  # "A" / "B" / "C"


def _score_rvol(rvol: Optional[float]) -> float:
    """RVOL >= 2.0 → 만점. 1.0 미만 → 0. 선형 보간.

    Karpoff (1987): 거래량 급등은 가격 이동성과 강한 양의 상관.
    """
    if rvol is None:
        return 0.0
    if rvol >= 2.0:
        return _AXIS_MAX
    if rvol < 1.0:
        return 0.0
    # 1.0 ~ 2.0 선형 보간
    return _AXIS_MAX * (rvol - 1.0) / 1.0


def _score_oi_surge(oi_change_pct: Optional[float], side: str) -> float:
    """OI 급증 + 방향 정렬 여부.

    Bessembinder (1992): OI 증가 방향이 실제 포지션 축적 방향.
    Long 의도 + OI 증가 → 정렬. OI 감소 → 청산 압력 (낮은 점수).
    """
    if oi_change_pct is None:
        return 0.0
    abs_change = abs(oi_change_pct)
    # 방향 정렬 여부
    if side == "long" and oi_change_pct > 0:
        aligned = True
    elif side == "short" and oi_change_pct < 0:
        aligned = True
    else:
        aligned = False

    magnitude_score = min(abs_change / 5.0, 1.0) * _AXIS_MAX  # 5% 변화 = 만점
    return magnitude_score if aligned else magnitude_score * 0.3


def _score_liquidation(liquidation_signal: Optional[str], side: str) -> float:
    """청산 캐스케이드 후 reentry 기회.

    반대 방향 청산 = 강한 reentry 신호.
    같은 방향 청산 = 추가 하락/상승 압력 위험.
    """
    if liquidation_signal is None or liquidation_signal == "neutral":
        return _AXIS_MAX * 0.3  # 중립 — 부분 점수

    # 청산 방향이 진입 방향과 반대여야 reentry 기회
    # (short 포지션 청산 → long reentry 기회)
    if (side == "long" and liquidation_signal == "short") or \
       (side == "short" and liquidation_signal == "long"):
        return _AXIS_MAX  # 최적 reentry
    return 0.0  # 같은 방향 청산 = 위험


def _score_btc_alignment(btc_direction: Optional[str], side: str) -> float:
    """BTC 방향성 정렬 여부.

    Corbet et al. (2018): 알트는 BTC 역행 시 실패율 높음.
    """
    if btc_direction is None or btc_direction == "neutral":
        return _AXIS_MAX * 0.5  # 중립 — 절반 점수

    if (side == "long" and btc_direction == "up") or \
       (side == "short" and btc_direction == "down"):
        return _AXIS_MAX
    return 0.0  # 역행


def _score_funding(funding_rate: Optional[float], side: str) -> float:
    """펀딩비 방향 + contrarian 신호.

    funding_rate > 0 → long 과열 (short 유리).
    funding_rate < 0 → short 과열 (long 유리).
    mean-reversion 원리: 극단값 = 반대방향 진입 유리.
    """
    if funding_rate is None:
        return 0.0

    # 극단값 여부 (abs > 0.05%): contrarian 방향 = 만점, 같은 방향 = 0 (블로킹 처리됨)
    if abs(funding_rate) > _FUNDING_EXTREME_ABS:
        # contrarian
        if (side == "long" and funding_rate < 0) or \
           (side == "short" and funding_rate > 0):
            return _AXIS_MAX
        return 0.0  # 같은 방향 → block에서 처리

    # 일반 범위: 방향 정렬 (약한 신호)
    if (side == "long" and funding_rate < 0) or \
       (side == "short" and funding_rate > 0):
        return _AXIS_MAX * 0.7
    if (side == "long" and funding_rate > 0) or \
       (side == "short" and funding_rate < 0):
        return _AXIS_MAX * 0.3
    return _AXIS_MAX * 0.5  # funding == 0.0


def _score_sector(sector_aligned: Optional[bool]) -> float:
    """섹터 동반 방향 정렬 여부."""
    if sector_aligned is None:
        return _AXIS_MAX * 0.4
    return _AXIS_MAX if sector_aligned else 0.0


def _score_spread(spread_pct: Optional[float]) -> float:
    """bid-ask spread <= 0.05% → 만점. 0.1% 이상 → 0 (블로킹 처리됨).

    진입 가능 유동성 기준.
    """
    if spread_pct is None:
        return _AXIS_MAX * 0.5
    if spread_pct <= 0.0005:  # 0.05%
        return _AXIS_MAX
    if spread_pct >= _SPREAD_BLOCK_PCT:  # 0.1%
        return 0.0
    # 선형 보간 (0.05% ~ 0.1%)
    ratio = 1.0 - (spread_pct - 0.0005) / (0.0005)
    return _AXIS_MAX * ratio


def _score_tfi(tfi: Optional[float], side: str) -> float:
    """Taker Flow Imbalance (-1 ~ 1) 방향 정렬.

    tfi > 0 → taker buy 우세 (long 유리).
    tfi < 0 → taker sell 우세 (short 유리).
    """
    if tfi is None:
        return 0.0
    # 방향 정렬
    if side == "long":
        aligned_score = max(tfi, 0.0)  # 0~1
    elif side == "short":
        aligned_score = max(-tfi, 0.0)  # 0~1
    else:
        aligned_score = 0.0
    return _AXIS_MAX * aligned_score


def _determine_side(
    rvol: Optional[float],
    oi_change_pct: Optional[float],
    tfi: Optional[float],
    btc_direction: Optional[str],
    liquidation_signal: Optional[str],
    funding_rate: Optional[float],
    requested_side: str,
) -> str:
    """종합 신호 기반 최종 side 결정.

    요청된 side가 있으면 그것을 우선. 입력 신호 기반 보조 판단.
    """
    if requested_side in ("long", "short"):
        return requested_side

    # 신호 기반 추론
    long_signals = 0
    short_signals = 0

    if tfi is not None:
        if tfi > 0.2:
            long_signals += 1
        elif tfi < -0.2:
            short_signals += 1

    if oi_change_pct is not None:
        if oi_change_pct > 1.0:
            long_signals += 1
        elif oi_change_pct < -1.0:
            short_signals += 1

    if btc_direction == "up":
        long_signals += 1
    elif btc_direction == "down":
        short_signals += 1

    if funding_rate is not None:
        if funding_rate < -_FUNDING_EXTREME_ABS:
            long_signals += 1  # contrarian
        elif funding_rate > _FUNDING_EXTREME_ABS:
            short_signals += 1  # contrarian

    if long_signals > short_signals:
        return "long"
    if short_signals > long_signals:
        return "short"
    return "neutral"


def compute_alt_score(
    symbol: str,
    rvol: Optional[float],
    oi_change_pct: Optional[float],
    liquidation_signal: Optional[str],
    btc_direction: Optional[str],
    side: str,
    funding_rate: Optional[float],
    sector_aligned: Optional[bool],
    spread_pct: Optional[float],
    tfi: Optional[float],
) -> AltSignalResult:
    """알트코인 전용 종합 스코어 계산.

    Args:
        symbol: 종목 심볼 (예: "SOLUSDT")
        rvol: 상대거래량 (1.0 = 평균). None 허용.
        oi_change_pct: OI 변화율 (%). None 허용.
        liquidation_signal: "long" / "short" / "neutral". None 허용.
        btc_direction: "up" / "down" / "neutral". None 허용.
        side: 의도 진입 방향 "long" / "short".
        funding_rate: 펀딩비 (0.01% = 0.0001). None 허용.
        sector_aligned: 섹터 동반 방향 여부. None 허용.
        spread_pct: bid-ask spread 소수형 (0.001 = 0.1%). None 허용.
        tfi: taker flow imbalance (-1 ~ 1). None 허용.

    Returns:
        AltSignalResult
    """
    # side 정규화
    effective_side = _determine_side(
        rvol, oi_change_pct, tfi, btc_direction,
        liquidation_signal, funding_rate, side
    )

    # 8축 점수 계산
    axis_scores = {
        "rvol": _score_rvol(rvol),
        "oi_surge": _score_oi_surge(oi_change_pct, effective_side),
        "liquidation": _score_liquidation(liquidation_signal, effective_side),
        "btc_alignment": _score_btc_alignment(btc_direction, effective_side),
        "funding": _score_funding(funding_rate, effective_side),
        "sector": _score_sector(sector_aligned),
        "spread": _score_spread(spread_pct),
        "tfi": _score_tfi(tfi, effective_side),
    }

    total_score = sum(axis_scores.values())

    # 블로킹 조건 검사
    block_entry = False
    block_reason = ""

    # 조건 1: spread > 0.1% → 유동성 부족
    if spread_pct is not None and spread_pct > _SPREAD_BLOCK_PCT:
        block_entry = True
        block_reason = f"spread_too_wide: {spread_pct:.4%} > {_SPREAD_BLOCK_PCT:.4%}"

    # 조건 2: BTC 역방향 + 점수 낮음 — ⭐veto 제거(도리#1, 2026-07-10 대표님).
    # 방향=setup 주도(지지선 롱은 하락장에서도 정당한 역추세 좋은자리). major_alt 는 이미 P1b
    # (2026-06-29, alt_gate.py:550)에서 btc_misalign veto→OBSERVE 전환했는데 small_alt(이 경로)만
    # block_entry=True 가 남아있던 비대칭 잔재 → 원천차단이 하락장 지지선 롱을 사멸시킴. 이제 관측만
    # (기록). btc 정렬은 _score_btc_alignment 의 소프트 점수로만 반영(hard veto 아님).
    if not block_entry:
        btc_misaligned = (
            (effective_side == "long" and btc_direction == "down") or
            (effective_side == "short" and btc_direction == "up")
        )
        if btc_misaligned and total_score < _BTC_MISALIGN_SCORE_THRESHOLD:
            logger.info(
                "[alt_score] OBSERVE(no-veto) %s %s — btc_misaligned(%s) + low_score(%.1f)",
                symbol, effective_side, btc_direction, total_score,
            )

    # 조건 3: 펀딩 극단값에서 같은 방향 진입 → crowded trade
    if not block_entry and funding_rate is not None:
        if abs(funding_rate) > _FUNDING_EXTREME_ABS:
            same_dir = (
                (effective_side == "long" and funding_rate > 0) or
                (effective_side == "short" and funding_rate < 0)
            )
            if same_dir:
                block_entry = True
                block_reason = (
                    f"funding_extreme_crowded: {funding_rate:.6f}, side={effective_side}"
                )

    # 등급 산출
    if total_score >= _GRADE_A_THRESHOLD:
        grade = "A"
    elif total_score >= _GRADE_B_THRESHOLD:
        grade = "B"
    else:
        grade = "C"

    # confidence: total_score / 100, 블로킹 시 0
    confidence = min(total_score / 100.0, 1.0) if not block_entry else 0.0

    return AltSignalResult(
        symbol=symbol,
        total_score=round(total_score, 2),
        side=effective_side,
        confidence=round(confidence, 4),
        axis_scores={k: round(v, 4) for k, v in axis_scores.items()},
        block_entry=block_entry,
        block_reason=block_reason,
        grade=grade,
    )
