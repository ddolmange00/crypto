"""engine/execution/conviction_sizer.py — L2 ConvictionSizer (매매 두뇌, 여러 근거→비중/배율).

⭐ 2026-05-30. TRADING_BRAIN_ARCHITECTURE.md Layer 2: 하나의 진입을 여러 근거가 받쳐줄수록
확신↑ → **비중(size)·배율(leverage)↑**. (수학: 여러 풀이근거가 받쳐주는 답에 확신.)

입력: `EntryDecision.conviction` (engine_profile.compute_conviction — 독립성 가중 강도합).
출력: size 배수 + leverage 보너스 단계.

직교 조합 (TRADING_BRAIN §3): `regime범위(L0) → 엔진발화 → weapon_weight(어느 유형 선택) →
**conviction(얼마나 크게)** → Kelly(리스크 상/하한)`. 곱이 아니라 역할 분리 —
conviction 은 *base risk 에 곱하는 배수*이고 Kelly/notional/abs 캡이 최종 상한을 강제한다.

안전: **엔트리 geometry/size 변경 = 고영향 → default OFF** (`CRYPTO_CONVICTION_SIZING_ENABLED`).
비활성 시 size_mult=1.0, leverage_bonus=0 (no-op). conviction 이 승률을 예측하는지 L3 검증 후 활성.
"""

from __future__ import annotations

import os
from typing import Optional


def conviction_sizing_enabled() -> bool:
    """conviction→size/leverage 적용 활성. 고영향(geometry) → default OFF."""
    raw = os.environ.get("CRYPTO_CONVICTION_SIZING_ENABLED")
    if raw is None:
        return False
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _f(env: str, default: float) -> float:
    try:
        return float(os.environ.get(env, str(default)))
    except (TypeError, ValueError):
        return default


def conviction_ref() -> float:
    """기준 conviction (≈ 단일 강한 근거). 이 값에서 size_mult=1.0."""
    return max(0.01, _f("CRYPTO_CONVICTION_REF", 1.0))


def size_min_mult() -> float:
    return max(0.0, _f("CRYPTO_CONVICTION_SIZE_MIN", 0.7))


def size_max_mult() -> float:
    return max(1.0, _f("CRYPTO_CONVICTION_SIZE_MAX", 1.5))


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def conviction_size_multiplier(conviction: Optional[float]) -> float:
    """conviction → base risk 에 곱할 size 배수. 비활성/None 시 1.0(no-op).

    매핑: conviction=0 → min, =ref → 1.0, =2*ref → max (구간 선형 보간 + clamp[min,max]).
    확신 낮으면 비중↓, 높으면 비중↑. 최종 size 는 Kelly/notional/abs 캡이 별도 강제(직교).
    """
    if not conviction_sizing_enabled() or conviction is None:
        return 1.0
    ref = conviction_ref()
    lo, hi = size_min_mult(), size_max_mult()
    conv = max(0.0, float(conviction))
    if conv <= ref:
        mult = lo + (1.0 - lo) * (conv / ref)          # [0,ref] → [min,1.0]
    else:
        mult = 1.0 + (hi - 1.0) * min(1.0, (conv - ref) / ref)  # [ref,2ref] → [1.0,max]
    return round(_clamp(mult, lo, hi), 4)


def conviction_leverage_bonus(conviction: Optional[float]) -> int:
    """고확신 시 레버리지 +단계 ([feedback_high_return] 확신·등급별 차등 배율). 비활성/저확신 0.

    conviction ≥ 1.5×ref → +1, ≥ 2×ref → +2 (cap). 최종 레버리지는 tier policy 상한이 강제.
    """
    if not conviction_sizing_enabled() or conviction is None:
        return 0
    ref = conviction_ref()
    conv = float(conviction)
    if conv >= 2.0 * ref:
        return 2
    if conv >= 1.5 * ref:
        return 1
    return 0


__all__ = [
    "conviction_sizing_enabled",
    "conviction_size_multiplier",
    "conviction_leverage_bonus",
    "conviction_ref",
]
