"""trade/manage/lifecycle_state.py — 포지션 생애 4-상태 단일 SSOT (백서 06 §2-3).

문제(백서 2-1-b · engine/execute/execution/position_state.py): RUNNER/EXHAUSTION 판정이 5곳
(adaptive_time_stop·tp_downward·pre_tp_trail_defer·pre_tp_giveback·classify_runner_state)에서 각자
재계산 → same-tick 모순(한 모듈 RUNNER·다른 모듈 EXHAUSTION)·임계 drift 가 구조적으로 가능.

본 모듈이 그 판정을 **단일 SSOT** 로 통합한다: ``check_and_act`` 가 매 틱 ``classify_state`` 를 1회
호출해 상태를 확정하고, RUNNER/EXHAUSTION 에 민감한 소비자(adaptive_time_stop 연장·tp_downward 하향·
pre_tp_trail_defer 보류)에 그 판정을 **주입**한다 → 각 모듈이 독립 재계산하지 않아 모순이 불가능하다.

상태 정의(백서 §2-3 표):
- ``SEED``        : fill grace 내(진입 노이즈 흡수) — 아직 이익 미확보.
- ``PROOF``       : grace 경과·이익 미확보(fav < proof_r) — 패자 조기 식별 구간.
- ``TREND_ALIVE`` : fav≥proof AND trend_aligned AND giveback≤cap — 러너(승자 보호·연장).
- ``EXHAUSTION``  : fav≥proof AND (trend 미정렬 OR giveback>cap) — 소진(익절 확보).

임계(proof_r/giveback_cap) = **단일 env 쌍**:
  ``CRYPTO_MANAGE_PROOF_R``(default 0.5) · ``CRYPTO_MANAGE_GIVEBACK_CAP``(default 0.5).
  구 per-module env 는 **deprecated** — 통합 키 미설정 시 ``_env_float_chain`` 이 아래 순서로 순차
  조회(레거시 오버라이드 무손실, 실배선). 통합·구 키 전부 미설정이면 0.5 불변(골든마스터 패리티):
    · proof_r     : MANAGE_PROOF_R > ``CRYPTO_ATS_PROOF_R`` > ``CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R``
    · giveback_cap: MANAGE_GIVEBACK_CAP > ``CRYPTO_ATS_GIVEBACK_R`` >
                    ``CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R`` > ``CRYPTO_TP_DOWN_GIVEBACK_R``

순수 함수·부작용 0. ``classify_runner_state``(position_state.py)의 RUNNER/EXHAUSTION/NEUTRAL 코어와
byte-identical(그 함수가 본 코어에 위임 — 5번째 중복 제거).
"""
from __future__ import annotations

import math
import os
from typing import Optional

# 4-상태 (백서 §2-3)
SEED = "SEED"
PROOF = "PROOF"
TREND_ALIVE = "TREND_ALIVE"
EXHAUSTION = "EXHAUSTION"

# 레거시 RUNNER/EXHAUSTION/NEUTRAL (관측·로그 하위호환 — runner_state_of 로 매핑)
RUNNER = "RUNNER"
NEUTRAL = "NEUTRAL"


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _env_float_chain(names: tuple[str, ...], default: float) -> float:
    """순차 조회: 첫 '설정(non-empty)' env 키의 값을 반환, 전부 미설정이면 default.

    신 키 > 구 키(deprecated) 순으로 넘긴다 — 통합 env 미설정 시 레거시 오버라이드를 무손실로 존중
    (docstring 계약 '미설정 시 fallback 으로만 존중' 을 실배선). 설정됐으나 파싱불가/NaN/inf 인 키는
    _env_float 이 default 로 접지(다음 키로 넘기지 않음 — 단일 키 거동과 byte-identical)."""
    for name in names:
        raw = os.getenv(name)
        if raw is not None and raw.strip() != "":
            return _env_float(name, default)
    return default


def manage_proof_r(default: float = 0.5) -> float:
    """RUNNER 입증 최소 favorable_r (단일 SSOT). ``CRYPTO_MANAGE_PROOF_R`` → 구 ``CRYPTO_ATS_PROOF_R``
    → 구 ``CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R`` (deprecated fallback 순차) → default 0.5.
    기본값 = ats 검증값 재사용(0-A, 하드코딩 아님)."""
    return _env_float_chain(
        ("CRYPTO_MANAGE_PROOF_R", "CRYPTO_ATS_PROOF_R", "CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R"),
        default,
    )


def manage_giveback_cap(default: float = 0.5) -> float:
    """peak 대비 되돌림 허용(초과=EXHAUSTION). ``CRYPTO_MANAGE_GIVEBACK_CAP`` → 구 ``CRYPTO_ATS_GIVEBACK_R``
    → 구 ``CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R`` → 구 ``CRYPTO_TP_DOWN_GIVEBACK_R`` (deprecated fallback
    순차) → default 0.5."""
    return _env_float_chain(
        ("CRYPTO_MANAGE_GIVEBACK_CAP", "CRYPTO_ATS_GIVEBACK_R",
         "CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R", "CRYPTO_TP_DOWN_GIVEBACK_R"),
        default,
    )


def classify_runner_core(
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    proof_r: float,
    giveback_cap: float,
) -> str:
    """RUNNER | EXHAUSTION | NEUTRAL 단일 판정 (구 classify_runner_state 코어, byte-identical).

    - NEUTRAL   : fav 미상/비유한 또는 fav < proof_r (의미있는 이익 전 — 분류 보류).
    - peak 미상/오염 → giveback 평가 불가 → RUNNER 확정 불가 → EXHAUSTION(ats 와 동일 보수).
    - RUNNER    : fav≥proof AND trend_aligned is True AND giveback≤cap.
    - EXHAUSTION: fav≥proof AND (trend 미정렬 OR giveback>cap).
    """
    if favorable_r is None or not math.isfinite(float(favorable_r)):
        return NEUTRAL
    fav = float(favorable_r)
    if fav < proof_r:
        return NEUTRAL
    # peak 미상/오염 → giveback 평가 불가 → RUNNER 확정 불가(EXHAUSTION, ats:177 동일 보수).
    if max_favorable_r is None or not math.isfinite(float(max_favorable_r)):
        return EXHAUSTION
    giveback = max(0.0, float(max_favorable_r) - fav)
    if trend_aligned is True and giveback <= giveback_cap:
        return RUNNER
    return EXHAUSTION


def classify_state(
    *,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    within_grace: bool = False,
    tp1_hit: bool = False,
    proof_r: Optional[float] = None,
    giveback_cap: Optional[float] = None,
) -> str:
    """포지션 생애 4-상태 SSOT. RUNNER→TREND_ALIVE · EXHAUSTION→EXHAUSTION · NEUTRAL(이익 미확보)→
    SEED(grace 내) / PROOF(grace 경과). ``tp1_hit`` 은 상태 축과 직교(트레일 담당만 가름) — 상태 라벨엔
    미반영(백서 §2-3 "트레일 = TP1 이벤트 축, 상태 직교")."""
    pr = proof_r if proof_r is not None else manage_proof_r()
    gc = giveback_cap if giveback_cap is not None else manage_giveback_cap()
    core = classify_runner_core(favorable_r, max_favorable_r, trend_aligned, pr, gc)
    if core == RUNNER:
        return TREND_ALIVE
    if core == EXHAUSTION:
        return EXHAUSTION
    # NEUTRAL(이익 미확보): grace 내면 SEED, 아니면 PROOF.
    return SEED if within_grace else PROOF


def runner_state_of(state: str) -> str:
    """4-상태 → 레거시 RUNNER/EXHAUSTION/NEUTRAL (관측·로그 하위호환)."""
    if state == TREND_ALIVE:
        return RUNNER
    if state == EXHAUSTION:
        return EXHAUSTION
    return NEUTRAL


def is_trend_alive(state: str) -> bool:
    return state == TREND_ALIVE


def is_exhaustion(state: str) -> bool:
    return state == EXHAUSTION


__all__ = [
    "SEED", "PROOF", "TREND_ALIVE", "EXHAUSTION", "RUNNER", "NEUTRAL",
    "manage_proof_r", "manage_giveback_cap",
    "classify_runner_core", "classify_state", "runner_state_of",
    "is_trend_alive", "is_exhaustion",
]
