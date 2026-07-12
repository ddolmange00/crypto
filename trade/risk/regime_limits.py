"""AB-0027 / IMP-377 D8 — regime-dependent 포트폴리오 리스크 한도 (TIGHTEN-ONLY).

주인님 "파산방지 바닥": 매크로 risk-OFF(VIX≥25 / SPX≤−1%)는 자본이 죽는 구간 → 포트폴리오
admissible surface 를 **좁힌다**(동시진입 cap↓, 단일심볼 집중↓). risk-ON/NEUTRAL 은 정적값 그대로.

⛔ 지배 불변식(모든 코드가 이걸 지킨다): **default 로 D8 은 한도를 같거나 더 타이트하게만, 절대 더
느슨하게 못 한다.** 위험한 방향(loosen)은 *구조적으로 off*(설정규율이 아니라 코드로). loosen 은
4중 게이트(ENABLED + ENFORCE + ALLOW_LOOSEN + factor>1.0)일 때만 발현.

slice 1 = **concurrent + single_symbol** (count/pct, 결정적·최저버그위험). correlation 은 IMP-075
tier 셀이 *이미* regime-aware(BTC 0.90→0.85→0.80 ON→NEUTRAL→OFF)라 **D8 미터치**(충돌회피). heat
(slice2)·전환윈도우(slice3)는 후속(heat=fail-closed 수학·default 비활성, window=신규 state).

2-플래그(observe→enforce): `CRYPTO_D8_DYNAMIC_LIMITS_ENABLED`(master, default on) +
`CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE`. observe=would-tighter 계산·로깅, 정적값 반환(무변경).
"""
from __future__ import annotations

import logging
import math
import os
from typing import Optional

logger = logging.getLogger(__name__)

# OFF-regime tighten factor (per limit). NEUTRAL/ON default 1.0(identity=정적).
_DEFAULT_OFF_FACTORS = {"concurrent": 0.60, "single_symbol": 0.67}
# 과타이트닝(lockout) 바닥 — tighten-only 라도 이 밑으론 안 내려간다.
_FLOOR_CONCURRENT = 1
_FLOOR_SINGLE_SYMBOL_PCT = 0.05


def _flag_on(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def dynamic_limits_enabled() -> bool:
    return _flag_on("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", True)


def _enforce() -> bool:
    return _flag_on("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", True)  # 2026-07-02 도리: enforce ON(조임만 — ALLOW_LOOSEN=False 유지)


def _allow_loosen() -> bool:
    return _flag_on("CRYPTO_D8_ALLOW_LOOSEN", False)


def _normalize_regime(regime: Optional[str]) -> str:
    """on | neutral | off. 누락/garbage → neutral(identity). **garbage→off 안 함**(버그값
    으로 unrequested 타이트닝 방지 — D8 은 *확정* OFF 에서만 타이트닝)."""
    r = str(regime or "neutral").strip().lower()
    return r if r in ("on", "neutral", "off") else "neutral"


def _regime_factor(limit: str, regime: Optional[str]) -> float:
    """tighten-only 유효 factor (default ≤1.0). loosen(>1.0)은 ALLOW_LOOSEN 일 때만, 아니면 1.0."""
    reg = _normalize_regime(regime)
    if reg == "off":
        default = _DEFAULT_OFF_FACTORS.get(limit, 1.0)
        env = os.environ.get(f"CRYPTO_D8_{limit.upper()}_FACTOR_OFF")
    else:
        default = 1.0
        env = os.environ.get(f"CRYPTO_D8_{limit.upper()}_FACTOR_{reg.upper()}")
    f = default
    if env:
        try:
            v = float(env)
            if math.isfinite(v) and v > 0:   # Codex S2: inf 차단(finite·양수만)
                f = v
        except (TypeError, ValueError):
            pass
    # ⛔ tighten-only: loosen(factor>1.0)은 ALLOW_LOOSEN 4중게이트 아니면 정적(1.0)으로 클램프.
    if f > 1.0 and not _allow_loosen():
        f = 1.0
    return f


def resolve_concurrent_cap(static_cap: int, regime: Optional[str], *,
                           open_count: int = 0, symbol: str = "") -> int:
    """동시진입 cap 의 regime 타이트닝. off/비활성/static≤0 → static 그대로(비활성 한도 활성화 금지).

    enforce → max(floor, round(static×factor)) (tighten-only). observe → static(로깅만).
    """
    if not dynamic_limits_enabled() or static_cap is None or static_cap <= 0:
        return static_cap
    factor = _regime_factor("concurrent", regime)
    if factor == 1.0:
        return static_cap
    try:
        floor = max(1, int(os.environ.get("CRYPTO_D8_CONCURRENT_FLOOR", "1")))
    except (TypeError, ValueError):
        floor = 1
    floor = min(floor, static_cap)   # Codex S2: floor 는 한도 초과 불가(floor-기반 루즈닝 차단)
    tighter = max(floor, int(round(static_cap * factor)))
    if not _allow_loosen():
        tighter = min(static_cap, tighter)   # tighten-only 천장(defense-in-depth)
    if not _enforce():
        logger.info("d8_observe_would_tighten limit=concurrent regime=%s static=%d tighter=%d "
                    "open=%d would_block=%s symbol=%s",
                    _normalize_regime(regime), static_cap, tighter, open_count,
                    open_count >= tighter, symbol)
        return static_cap
    return tighter


def resolve_single_symbol_pct(static_pct: float, regime: Optional[str], *,
                              symbol: str = "") -> float:
    """단일심볼 최대비중 pct 의 regime 타이트닝. off/비활성/static≤0 → static 그대로.

    enforce → max(floor_pct, static×factor) (tighten-only). observe → static(로깅만).
    """
    if not dynamic_limits_enabled() or static_pct is None or static_pct <= 0:
        return static_pct
    factor = _regime_factor("single_symbol", regime)
    if factor == 1.0:
        return static_pct
    try:
        floor = float(os.environ.get("CRYPTO_D8_SINGLE_SYMBOL_FLOOR_PCT", "0.05"))
    except (TypeError, ValueError):
        floor = 0.05
    if not (math.isfinite(floor) and floor > 0):   # Codex S2: inf/NaN 차단
        floor = 0.05
    floor = min(floor, static_pct)   # Codex S2: floor 는 한도 초과 불가(floor-기반 루즈닝 차단)
    tighter = max(floor, static_pct * factor)
    # tighten-only 천장 보강(loosen 아닌 경우 static 초과 금지 — defense-in-depth).
    if not _allow_loosen():
        tighter = min(static_pct, tighter)
    if not _enforce():
        logger.info("d8_observe_would_tighten limit=single_symbol regime=%s static=%.3f tighter=%.3f symbol=%s",
                    _normalize_regime(regime), static_pct, tighter, symbol)
        return static_pct
    return tighter


__all__ = (
    "dynamic_limits_enabled",
    "resolve_concurrent_cap",
    "resolve_single_symbol_pct",
)
