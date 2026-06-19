"""엘리어트 파동 1~3파 검출 + 절대규칙 검증 (PDF §3.1 기반).

봇 적용 단순화 — 5파 전체 카운팅은 오탐이 너무 높음 (PDF도 명시).
실제 적용: 1파 종료 + 2파 되돌림 중 → 3파 진입 시그널 발굴.

절대규칙:
1. 2파는 1파 시작점 아래로 갈 수 없다 (long 기준)
2. 3파는 1·3·5파 중 가장 짧을 수 없다
3. 4파는 1파의 영역에 진입할 수 없다

진입 시점에서 검증 가능한 것: #1 (2파 종료 후).
3파 표준 목표: 1파 × 1.618배 (PDF §3.1)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows


# 2파 되돌림 허용 범위
WAVE2_MIN_PCT = 0.382
WAVE2_MAX_PCT = 0.786


@dataclass(frozen=True)
class ElliottWave:
    direction: str               # "uptrend" (long 1→3 가능) / "downtrend" (short)
    wave1_start_price: float     # P0
    wave1_end_price: float       # P1 (1파 끝 = 2파 시작)
    wave1_start_idx: int
    wave1_end_idx: int
    wave2_end_price: float       # P2 (2파 끝 = 3파 시작 후보)
    wave2_end_idx: int
    retracement_pct: float       # 2파 되돌림 비율 (0.382 ~ 0.786, WAVE2_MAX_PCT 기준)
    wave1_length: float          # |P1 - P0|
    wave3_target_1618: float     # 보수적 TP1 = P1 + 0.618×length (3파 1.618 목표의 38% 지점; 명칭은 레거시)
    wave3_target_2618: float     # P1 + 2.618×length
    current_price: float
    in_wave2_zone: bool          # 현재가가 0.382~0.786 되돌림 zone 안
    absolute_rules_passed: bool  # 절대규칙 #1 통과 여부


def detect_wave_pattern(
    candles: Sequence[object],
    lookback: int = 80,
    swing_left: int = 3,
    swing_right: int = 3,
) -> Optional[ElliottWave]:
    """1파 → 2파 패턴 검출 → 3파 진입 후보 반환.

    Long (uptrend) 검출 조건:
    - swing low (P0) → swing high (P1)이 명확히 존재
    - 그 후 swing low (P2)가 P1 이후에 형성
    - P2가 P0보다 위 (절대규칙 #1)
    - retracement (P1-P2)/(P1-P0) 가 0.382 ~ 0.786 범위
    """
    if len(candles) < lookback:
        return None

    window = candles[-lookback:]
    highs = [getattr(c, "high", 0.0) for c in window]
    lows = [getattr(c, "low", 0.0) for c in window]
    closes = [getattr(c, "close", 0.0) for c in window]
    if not closes:
        return None
    current_price = closes[-1]

    high_idxs = find_swing_highs(highs, swing_left, swing_right)
    low_idxs = find_swing_lows(lows, swing_left, swing_right)
    if len(low_idxs) < 2 or not high_idxs:
        return None

    # ── UPTREND 시도 ──────────────────────────────────────────────────
    # P0 = 1파 시작 swing low → P1 = 1파 끝 swing high → P2 = 2파 끝 swing low
    # 가장 최근의 swing low가 P2 후보
    last_ll_idx = low_idxs[-1]
    # P1 = P2 이전의 가장 가까운 swing high
    p1_candidates = [i for i in high_idxs if i < last_ll_idx]
    if p1_candidates:
        p1_idx = p1_candidates[-1]
        # P0 = P1 이전의 가장 가까운 swing low
        p0_candidates = [i for i in low_idxs if i < p1_idx]
        if p0_candidates:
            p0_idx = p0_candidates[-1]
            p0 = lows[p0_idx]
            p1 = highs[p1_idx]
            p2 = lows[last_ll_idx]
            wave1_length = p1 - p0
            if wave1_length > 0:
                wave2_length = p1 - p2
                retracement = wave2_length / wave1_length
                if WAVE2_MIN_PCT <= retracement <= WAVE2_MAX_PCT:
                    abs_rules_ok = p2 > p0
                    # 현재가가 P2 부근 (2파 진행 중 또는 막 종료)
                    in_zone = (p2 - wave1_length * 0.05) <= current_price <= (p1 - wave1_length * WAVE2_MIN_PCT * 0.8)
                    return ElliottWave(
                        direction="uptrend",
                        wave1_start_price=p0,
                        wave1_end_price=p1,
                        wave1_start_idx=p0_idx,
                        wave1_end_idx=p1_idx,
                        wave2_end_price=p2,
                        wave2_end_idx=last_ll_idx,
                        retracement_pct=retracement,
                        wave1_length=wave1_length,
                        wave3_target_1618=p1 + wave1_length * 0.618,  # P1 + 1파×0.618 = 3파 1.618 도착가의 38% 지점
                        wave3_target_2618=p1 + wave1_length * 1.618,  # 3파 끝 표준 (P1 + 1.618×1파)
                        current_price=current_price,
                        in_wave2_zone=in_zone,
                        absolute_rules_passed=abs_rules_ok,
                    )

    # ── DOWNTREND 시도 ────────────────────────────────────────────────
    last_hh_idx = high_idxs[-1]
    p1_candidates = [i for i in low_idxs if i < last_hh_idx]
    if p1_candidates:
        p1_idx = p1_candidates[-1]
        p0_candidates = [i for i in high_idxs if i < p1_idx]
        if p0_candidates:
            p0_idx = p0_candidates[-1]
            p0 = highs[p0_idx]
            p1 = lows[p1_idx]
            p2 = highs[last_hh_idx]
            wave1_length = p0 - p1  # 양수
            if wave1_length > 0:
                wave2_length = p2 - p1
                retracement = wave2_length / wave1_length
                if WAVE2_MIN_PCT <= retracement <= WAVE2_MAX_PCT:
                    abs_rules_ok = p2 < p0
                    in_zone = (p1 + wave1_length * WAVE2_MIN_PCT * 0.8) <= current_price <= (p2 + wave1_length * 0.05)
                    return ElliottWave(
                        direction="downtrend",
                        wave1_start_price=p0,
                        wave1_end_price=p1,
                        wave1_start_idx=p0_idx,
                        wave1_end_idx=p1_idx,
                        wave2_end_price=p2,
                        wave2_end_idx=last_hh_idx,
                        retracement_pct=retracement,
                        wave1_length=wave1_length,
                        wave3_target_1618=p1 - wave1_length * 0.618,
                        wave3_target_2618=p1 - wave1_length * 1.618,
                        current_price=current_price,
                        in_wave2_zone=in_zone,
                        absolute_rules_passed=abs_rules_ok,
                    )

    return None
