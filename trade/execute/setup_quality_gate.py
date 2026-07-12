"""Setup-quality 독립 게이트 — 자연흐름 untangle Step 2 (IMP-255).

문제: Step 1 의 favorability(100−long_bias_score)는 결국 시장 바이어스 반전 proxy라
"이 셋업 자체가 좋은가"가 아니다. Step 2 는 게이트의 **품질 측정**을 셋업 고유 지표로 교체.

설계(주인님 결정 = "독립 게이트"): 가중치 합성 없이 **두 객관 게이트**:
  1. 조건충족도 cond_sat = EngineProfile 검증 key_conditions 의 동일가중 평균(0..1).
     cond_trend_align 등은 *signal side 기준* 이라 side-neutral(숏도 하락정렬이면 높음).
  2. RR = reward/risk (완전 객관). tight-SL 게이밍은 entry_distance_floor(fee-aware)와 병행.
통과 = cond_sat ≥ cond_min AND rr ≥ rr_min. **가중치 0 = 직관 0** (#1 사고 트랩 회피).

범위: **검증 프로필(_PROFILES, name!=DEFAULT) 보유 엔진만** 적용. 그 외(contrarian/미프로필)는
legacy(현행) — generic trend_align 을 역추세 엔진에 잘못 씌우지 않기 위함(무회귀).
cond_min/rr_min 은 *임계(calibration)*이지 조건-중요도 가중이 아니다 → env 튜닝 + 관측으로 조정.
default ON (정합성/자연흐름 — testnet 이 검증환경). 롤백 CRYPTO_SETUP_QUALITY_GATE_ENABLED=0.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

_FALSE = {"", "0", "false", "no", "off"}


def setup_quality_gate_enabled() -> bool:
    return os.getenv("CRYPTO_SETUP_QUALITY_GATE_ENABLED", "1").strip().lower() not in _FALSE


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return v


def cond_min() -> float:
    # 조건충족 최소(중립 0.5 기준). 미정렬(trend opposite)·약조건 차단. 관측으로 튜닝.
    return _env_float("CRYPTO_SETUP_QUALITY_COND_MIN", 0.5)


def rr_min() -> float:
    return _env_float("CRYPTO_SETUP_QUALITY_RR_MIN", 1.0)


def has_verified_profile(engine_name: str) -> bool:
    """엔진이 #1/#2 감사로 검증된 EngineProfile 을 가지는가 (DEFAULT 폴백 아님)."""
    try:
        from engine.decide.signal.engine_profile import get_profile
        return get_profile(engine_name or "").name != "DEFAULT"
    except (NameError, AttributeError, ImportError, TypeError, KeyError):
        # 코드버그(engine_profile rename→ImportError, EngineProfile.name 계약
        # 드리프트→AttributeError 등)는 graceful 마스킹 금지 — 즉시 표면화(0-A).
        # get_profile 은 순수 dict.get(default) 라 데이터로 raise 불가 = 코드버그만 도달.
        # 조용한 False degrade → setup_quality 게이트 skip(품질검증 우회) 방지.
        raise
    except Exception:  # noqa: BLE001 — 예기치 못한 런타임 이상만 방어적 False
        return False


def condition_satisfaction(signal: Any, snapshot: Any) -> float:
    """엔진 검증 key_conditions 의 동일가중 평균 강도 (0..1). side-neutral."""
    from engine.decide.signal.engine_profile import (
        extract_condition_evidence,
        weighted_condition_strength,
    )
    eng = str(getattr(signal, "engine_name", "") or "")
    ev = extract_condition_evidence(eng, snapshot, signal)
    return weighted_condition_strength(eng, ev)


def compute_rr(signal: Any) -> float:
    """reward/risk (객관). 산출 불가/역전 시 0.0."""
    try:
        entry = float(getattr(signal, "entry_price", 0) or 0)
        sl = float(getattr(signal, "stop_loss", 0) or 0)
        tp1 = float(getattr(signal, "take_profit_1", 0) or 0)
    except (TypeError, ValueError):
        return 0.0
    side = str(getattr(signal, "side", "") or "").lower()
    if side in ("long", "buy"):
        risk = entry - sl
        reward = tp1 - entry
    else:
        risk = sl - entry
        reward = entry - tp1
    if risk <= 0 or reward <= 0:
        return 0.0
    return round(reward / risk, 4)


@dataclass(frozen=True)
class SetupQualityResult:
    passes: bool
    reason: str          # ok / setup_quality_blocked / rr_too_low
    cond_sat: float
    rr: float


def evaluate_setup_quality(signal: Any, snapshot: Any) -> SetupQualityResult:
    """독립 게이트: cond_sat ≥ cond_min AND rr ≥ rr_min."""
    rr = compute_rr(signal)
    if rr < rr_min():
        return SetupQualityResult(False, "rr_too_low", 0.0, rr)
    cs = condition_satisfaction(signal, snapshot)
    if cs < cond_min():
        return SetupQualityResult(False, "setup_quality_blocked", cs, rr)
    return SetupQualityResult(True, "ok", cs, rr)


__all__ = [
    "setup_quality_gate_enabled",
    "has_verified_profile",
    "condition_satisfaction",
    "compute_rr",
    "evaluate_setup_quality",
    "cond_min",
    "rr_min",
    "SetupQualityResult",
]
