"""AB-0027 / IMP-377 D5 — 변동성 타겟팅 사이징 (vol_state 이산 리스크예산 배수).

주인님 "어그레시브하게 먹되 파산선 사수" + "3장세 대응". 정적 risk_pct → 레짐(vol_state)별
위험선호 동적화: 혼란(panic)엔 예산↓(자본보존), 안정(calm)엔 예산↑(엣지 신뢰).

⚠️ 이중계산 회피(핵심 quant 안전 — Codex 검증): 기존 qty 는 이미 risk_per_unit(=SL거리, ATR기반)
으로 **연속적으로 ∝ 1/ATR** (executor _position_size). 따라서 D5 가 inverse-ATR 을 곱하면 qty∝1/ATR²
(panic 에서 ~9.8²≈96x 과소사이징 — 실측 ATR% panic/calm=9.8x). 그래서 D5 는 **vol_state 버킷
라벨(percentile rank, 무차원)의 step function** — 버킷 내 상수라 d(factor)/d(ATR)≈0. D1(threshold_resolver)
은 SL geometry(분모)를, D5 는 risk_budget(분자)을 움직인다 = 같은 분수의 다른 항(직교).

D1·D5 직교(분모 vs 분자) 확인. **단 vol_state 는 confluence_boost 와 일부 중첩**(Codex S2):
confluence 는 vol_state 를 0~4 count 의 1 binary edge(calm/normal vs 그외)로, D5 는 4단계 magnitude
전체를 읽는다. 둘 다 combined_mult 에 곱 → **둘 다 live 면 vol_state 가 사이징에 2회 영향**
(worst panic: confluence 0.70 × D5 0.55 = 0.385x). R9(2026-06-23) confluence·D5 둘 다 live 전환 →
이 중첩은 **의도된 보수 레이어로 수용**(택일안 ①): 둘 다 *축소* 방향(panic 자본보존 = "파산선 사수")이라
안전 위험 아님이고 design intent("혼란엔 예산↓")와 정렬. 최종 안전망 = _CLAMP[0.40,1.25] per-factor +
combined_mult clamp(IMP-378). size-up(calm>1.0)은 별도 opt-in 이라 stack-up 폭주 불가.

on/off (default ON=live, downside-only). R9(2026-06-23, 대표님 도리): observe 중간상태 제거 —
검증설계(vol-targeting, Moreira&Muir 2017: 고변동 레짐 노출 축소 = research consensus)는 live 고정.
순수 판정 — 적용은 executor.
⚠️ **커버리지 갭(Codex S2)**: WS 1m scalp 실행경로(bot.py execute_signal(signal, ctx))는 snapshot
미전달 → D5 snapshot None → 1.0(무영향). live 여도 scan 경로만 vol-target, WS fast-path 는 baseline.
안전(no-op)하나 후속에서 vol_state 를 WS 경로에 배선해야 일관.
**live 기본 = downside-only**(size-up 서브플래그 default OFF) → factor≤1.0 → RiskEngine 사전검증
우회(Q1) 구조적 무력화. size-up(calm>1.0)은 Q1 codex-safety 해소 후 `CRYPTO_VOL_TARGET_SIZE_UP_ENABLED=1`.
off(env CRYPTO_VOL_TARGET_SIZING_ENABLED=0)=rollback(factor 미적용=1.0).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Tuple

# vol_state → 리스크예산 배수. panic↓(자본보존)·calm↑(완만, size-up 옵트인 시만). placeholder →
# observe cohort(reconstructor net-R by vol_state) 보정 전 honest default.
_DEFAULT_FACTOR_BY_STATE = {
    "calm": 1.15,
    "normal": 1.00,
    "elevated": 0.80,
    "panic": 0.55,
    "unknown": 1.00,
}
# hard clamp — 상한=위험한 size-up 천장(confluence 와 동일 1.25), 하한=과소사이징 바닥.
_CLAMP_LO, _CLAMP_HI = 0.40, 1.25


def vol_target_sizing_enabled() -> bool:
    """on/off (default ON=live downside-only). R9(2026-06-23, 대표님 도리): observe 중간상태 제거 —
    검증설계(vol-targeting) live 고정, 단순 on/off 만. off(env CRYPTO_VOL_TARGET_SIZING_ENABLED=0)=
    rollback(factor 미적용=1.0)."""
    raw = os.environ.get("CRYPTO_VOL_TARGET_SIZING_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _size_up_enabled() -> bool:
    """enforce 내 size-up(factor>1.0) 허용 여부. **default OFF(downside-only)** — Q1 우회 무력화.

    size-up 은 RiskEngine 사전검증보다 큰 포지션을 만들 수 있어(Q1) codex-safety 해소 전 금지.
    """
    raw = os.environ.get("CRYPTO_VOL_TARGET_SIZE_UP_ENABLED")
    if raw is None:
        return False
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _factor_for_state(state: str) -> float:
    st = str(state or "unknown").strip().lower()
    base = _DEFAULT_FACTOR_BY_STATE.get(st, 1.0)
    env = os.environ.get(f"CRYPTO_VOL_TARGET_FACTOR_{st.upper()}")
    if env:
        try:
            v = float(env)
        except (TypeError, ValueError):
            return base
        if not math.isfinite(v):   # NaN/inf 차단
            return base
        base = v
    # 항상 hard clamp (env·default 모두) — 폭주/소멸 방지.
    return max(_CLAMP_LO, min(_CLAMP_HI, base))


@dataclass(frozen=True)
class VolTargetResult:
    vol_state: str
    factor: float          # vol_state→clamp 후 raw factor (enforce 적용 전)


def evaluate_vol_target(snapshot) -> VolTargetResult:
    """snapshot.vol_state → 리스크예산 factor. 순수. None/부재 → unknown(factor 1.0=중립)."""
    if snapshot is None:
        return VolTargetResult(vol_state="unknown", factor=1.0)
    state = str(getattr(snapshot, "vol_state", "unknown") or "unknown").strip().lower()
    if state not in _DEFAULT_FACTOR_BY_STATE:
        state = "unknown"
    return VolTargetResult(vol_state=state, factor=_factor_for_state(state))


def get_vol_target_factor(snapshot) -> Tuple[float, VolTargetResult]:
    """executor 호출 — (적용 factor, 판정결과). off → 1.0(rollback), on(default) → factor.

    live 기본 = downside-only: factor>1.0 은 size-up 서브플래그 OFF 면 1.0 으로 클램프(Q1 안전).
    """
    res = evaluate_vol_target(snapshot)
    if not vol_target_sizing_enabled():
        return 1.0, res
    factor = res.factor
    if factor > 1.0 and not _size_up_enabled():
        factor = 1.0   # downside-only (default) — RiskEngine 사전검증 우회 차단
    return factor, res


__all__ = (
    "VolTargetResult",
    "vol_target_sizing_enabled",
    "evaluate_vol_target",
    "get_vol_target_factor",
)
