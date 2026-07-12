"""trade/entry/kelly_sizing.py — 단일 Kelly 사이징 (계획 RR 기반).

⭐ E6 재설계(2026-07-12, 백서 04 §2-3③): 11-factor 곱 폐기 → 단일 Kelly 함수.
구 payoff-Kelly(`compute_kelly_size`, b=이력 avg_win/avg_loss)는 삭제하고, 계획 RR 기반
`kelly_fraction_from_rr` 로 대체한다(E5 판정: p̂=shrunk win_prior 단독, calibrate 없음).

학술 backing
- Kelly (1956) · Thorp (1962): f* = (b·p − q) / b, q = 1 − p.
- Half Kelly 권장(Maclean-Thorp-Ziemba 2010): full Kelly 는 max DD 거의 100% → ×0.5.
- 메타레이블링(López de Prado): 방향(side)과 크기(size) 분리, 승률(p̂)→사이즈 단일 사상.

본 모듈
- ``kelly_fraction_from_rr(rr, p_win)`` → raw Kelly fraction f = (rr·p − (1−p)) / rr.
  b = **계획 RR**(compute_rr, fire-시점 좌표), p = shrunk win_prior(win_prior.resolve_entry_p_win).
  음수 반환 가능(−EV 꼬리) — 진입 사이징(executor)이 [0, cap] 으로 clamp(floor=0).
- env SSOT 헬퍼: ``is_kelly_enabled`` · ``kelly_fraction``(0.5 Half) · ``kelly_max_pct``(0.05 cap)
  · ``kelly_min_sample``(R-history 상태 리포트용, trade_logger 공유).

토글
- env ``CRYPTO_KELLY_ENABLED=0`` → executor 사이징이 flat per-trade(백오프)로 폴백.
- env ``CRYPTO_KELLY_FRACTION`` (기본 0.5 = Half Kelly), 0.25 = Quarter Kelly.
"""

from __future__ import annotations

import math
import os
from typing import Optional


# ─────────────────────────────────────────────────────────────────────────────
# 환경변수 SSOT
# ─────────────────────────────────────────────────────────────────────────────
def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        if v != v or v < 0:
            return default
        return v
    except (TypeError, ValueError):
        return default


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


def is_kelly_enabled() -> bool:
    raw = os.getenv("CRYPTO_KELLY_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def kelly_fraction() -> float:
    """Kelly 다운스케일 (0.5 = Half / 0.25 = Quarter). [0.0, 1.0] 범위 강제."""
    raw = os.getenv("CRYPTO_KELLY_FRACTION")
    if raw is None or raw == "":
        return 0.5
    try:
        f = float(raw)
        if f != f:  # NaN
            return 0.5
    except (TypeError, ValueError):
        return 0.5
    return min(max(f, 0.0), 1.0)


def kelly_max_pct() -> float:
    """Hard cap (equity 비율). 기본 5%, 1.0 초과 차단."""
    return min(max(_env_float("CRYPTO_KELLY_MAX_PCT", 0.05), 0.0), 1.0)


def kelly_min_sample() -> int:
    """min sample (R-history 통계 유의성 리포트용, trade_logger 공유). 기본 20."""
    return max(_env_int("CRYPTO_KELLY_MIN_SAMPLE", 20), 1)


# ─────────────────────────────────────────────────────────────────────────────
# 핵심 계산 — 단일 Kelly (계획 RR 기반)
# ─────────────────────────────────────────────────────────────────────────────
def kelly_fraction_from_rr(rr: Optional[float], p_win: float) -> float:
    """단일 Kelly fraction f = (b·p − (1−p)) / b, b = 계획 RR(compute_rr).

    ``rr`` None/비유한/≤0(좌표 산정 불가) → 0.0 (사이징이 flat 폴백으로 처리).
    ``p_win`` 은 [0, 1] 로 클램프. 반환은 **raw f**(음수 가능 — −EV 꼬리) — 진입 사이징이
    [0, cap] 으로 clamp(floor=0). ``EV≥0 ⇒ f≥0`` 보장은 **기본 구성(fee_edge ON ∧ p̂≥ceiling 0.45)**
    에서 성립 — seq EV 는 live_rr(widen 전) 기준이라 단독으론 비보장(quant F3). 이탈 구성에선
    f<0 → size 0 = 안전 방향 과차단.
    """
    if rr is None:
        return 0.0
    try:
        b = float(rr)
        p = float(p_win)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(b) or b <= 0:
        return 0.0
    if not math.isfinite(p):
        return 0.0
    p = min(max(p, 0.0), 1.0)
    return (b * p - (1.0 - p)) / b
