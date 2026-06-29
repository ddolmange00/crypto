"""IMP-012 — Grade-based position sizing differential.

Multiplier applied to ``combined_mult`` chain inside Executor based on
the signal's quality grade (from :mod:`engine.decide.signal.grade`).

Rationale
---------
Higher-grade signals (A+) have historically higher edge → allocate
more risk per trade. Lower-grade (B) → allocate less. C → scout-size
entry (P1a 2026-06-29: 구 0.0=차단 폐기; 약한 등급도 소액 진입 후
포지션관리로 수익전환 = graded-entry 비전). -EV/risk 플로어가 별도 보호.

Default schedule
----------------
- A+ → 1.20  (+20% over base risk_pct)
- A  → 1.00  (baseline)
- B  → 0.75  (-25%)
- C  → 0.25  (scout; CRYPTO_GRADE_SIZE_SCOUT, env=0 = 비상 롤백 qty 0)

Default ON as part of the sizing system. Explicit env OFF is rollback only.
Tune individual tiers with
``CRYPTO_GRADE_SIZE_A_PLUS`` / ``CRYPTO_GRADE_SIZE_A`` /
``CRYPTO_GRADE_SIZE_B`` / ``CRYPTO_GRADE_SIZE_SCOUT``.
"""
from __future__ import annotations

import os
from typing import Optional

from engine.decide.signal.grade import GRADE_A, GRADE_A_PLUS, GRADE_B, GRADE_C


DEFAULT_A_PLUS = 1.20
DEFAULT_A = 1.00
DEFAULT_B = 0.75


def is_enabled() -> bool:
    return os.getenv("CRYPTO_GRADE_SIZING_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    if v < 0.0:
        return default
    # Soft cap to avoid runaway sizing in misconfigurations.
    return min(v, 2.0)


def get_multiplier(grade: Optional[str]) -> float:
    """Resolve the multiplier for a grade. Returns 1.0 when disabled or
    when grade is unrecognised (no-op fallback)."""
    if not is_enabled():
        return 1.0
    if not grade:
        return 1.0
    if grade == GRADE_A_PLUS:
        return _env_float("CRYPTO_GRADE_SIZE_A_PLUS", DEFAULT_A_PLUS)
    if grade == GRADE_A:
        return _env_float("CRYPTO_GRADE_SIZE_A", DEFAULT_A)
    if grade == GRADE_B:
        return _env_float("CRYPTO_GRADE_SIZE_B", DEFAULT_B)
    if grade == GRADE_C:
        # P1a(2026-06-29): C=scout 소액 진입(구 0.0=차단 폐기). 약한 등급은 작게 진입 → 포지션관리가
        # 수익전환(graded-entry 비전). -EV(RR<1)·risk 플로어가 별도 보호. env=0 으로 비상 롤백(qty 0).
        return _env_float("CRYPTO_GRADE_SIZE_SCOUT", 0.25)
    return 1.0


__all__ = (
    "DEFAULT_A_PLUS",
    "DEFAULT_A",
    "DEFAULT_B",
    "is_enabled",
    "get_multiplier",
)
