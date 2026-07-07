"""IMP-066 — Drawdown Damper.

Sits *between* a single losing trade and the existing
``max_consecutive_losses`` hard kill. After N consecutive losses the
position-sizer applies a multiplier (<1.0) to risk_pct so a losing
streak doesn't compound at full size.

Default schedule (configurable via env):

    consecutive_losses → multiplier
        0, 1   → 1.00  (untouched)
        2      → 0.75
        3      → 0.50
        4      → 0.25
        5+     → already blocked by max_consecutive_losses gate

Default ON as part of the risk system. Explicit env OFF is rollback only.
Custom schedule via
``CRYPTO_DRAWDOWN_DAMPER_SCHEDULE`` as a comma-separated list,
e.g. ``"1.0,1.0,0.75,0.5,0.25"`` (index = consecutive_losses).
"""
from __future__ import annotations

import os
from typing import List, Optional


DEFAULT_SCHEDULE: List[float] = [1.0, 1.0, 0.75, 0.50, 0.25]

# ── P3-⑤ (스파인 B-⑤): equity drawdown 기반 사이징 taper 기본값 ──────────
# 이론 prior — Stage-2 실측 튜닝 대상. FULL default(0.15)은 live-dd kill 문턱과 정합.
_DD_TAPER_START_DEFAULT = 0.05
_DD_TAPER_FULL_DEFAULT = 0.15
_DD_TAPER_FLOOR_DEFAULT = 0.25


def is_enabled() -> bool:
    return os.getenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _parse_schedule(raw: str) -> List[float]:
    out: List[float] = []
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            v = float(token)
        except (TypeError, ValueError):
            return list(DEFAULT_SCHEDULE)
        if v < 0.0:
            v = 0.0
        elif v > 1.0:
            v = 1.0
        out.append(v)
    return out if out else list(DEFAULT_SCHEDULE)


def get_schedule() -> List[float]:
    raw = os.getenv("CRYPTO_DRAWDOWN_DAMPER_SCHEDULE", "")
    if not raw:
        return list(DEFAULT_SCHEDULE)
    return _parse_schedule(raw)


def get_size_multiplier(consecutive_losses: int) -> float:
    """Resolve the size multiplier for the current streak.

    Pure function — no side effects, no env reads beyond the toggle.
    Returns 1.0 when disabled or when the streak is shorter than the
    schedule's leading 1.0 region.
    """
    if not is_enabled():
        return 1.0
    if consecutive_losses < 0:
        return 1.0
    sched = get_schedule()
    if not sched:
        return 1.0
    # Clamp index to last schedule slot for streaks longer than schedule.
    idx = min(consecutive_losses, len(sched) - 1)
    return float(sched[idx])


# ── P3-⑤ (스파인 B-⑤): equity drawdown → 사이징 taper ──────────────────
# LiveDrawdownMonitor 의 현재 dd(peak 대비 하락률)를 사이즈 배수로 변환. streak-기반
# get_size_multiplier 와 **min 결합**(executor 소비부) — 곱이 아니라 min(이중감쇠 방지, lead 판정).
# 사이즈를 늘리는 경로가 아니다(항상 ≤ 1.0).


def dd_taper_enabled() -> bool:
    """DD→사이징 taper master 토글. default ON. =0 → dd_factor 항상 1.0(구 거동)."""
    return os.getenv("CRYPTO_DD_SIZE_TAPER_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def get_dd_taper_params() -> "tuple[float, float, float]":
    """(start, full, floor) — env override 가능. floor 는 [0, 1] 로 clamp(사이즈 상향 금지)."""
    start = _env_float("CRYPTO_DD_TAPER_START", _DD_TAPER_START_DEFAULT)
    full = _env_float("CRYPTO_DD_TAPER_FULL", _DD_TAPER_FULL_DEFAULT)
    floor = _env_float("CRYPTO_DD_TAPER_FLOOR", _DD_TAPER_FLOOR_DEFAULT)
    floor = min(1.0, max(0.0, floor))
    return start, full, floor


def get_dd_factor(dd_pct: Optional[float]) -> float:
    """DD 기반 사이징 taper factor (이론 prior — Stage-2 실측 튜닝 대상).

    dd_factor = 1 − (1−floor)×clamp((dd−start)/(full−start), 0, 1)
      - dd ≤ start        → 1.0 (감쇠 없음)
      - start < dd < full  → 선형 감쇠 (1.0 → floor)
      - dd ≥ full          → floor

    fail-open: disabled / dd_pct is None(monitor OFF·미가동·peak 미형성) / dd ≤ start → 1.0.
    항상 [floor, 1.0] 범위 — 사이즈를 늘리지 않는다.
    """
    if not dd_taper_enabled():
        return 1.0
    if dd_pct is None:
        return 1.0
    start, full, floor = get_dd_taper_params()
    denom = full - start
    if denom <= 0.0:
        # 퇴화 설정(full ≤ start) — 계단함수로 폴백(dd ≥ full → floor, else 1.0).
        return floor if dd_pct >= full else 1.0
    frac = (dd_pct - start) / denom
    frac = min(1.0, max(0.0, frac))
    return 1.0 - (1.0 - floor) * frac


__all__ = (
    "DEFAULT_SCHEDULE",
    "is_enabled",
    "get_schedule",
    "get_size_multiplier",
    "dd_taper_enabled",
    "get_dd_taper_params",
    "get_dd_factor",
)
