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

Default OFF (CLAUDE.md §0-C — paper-monitored before enabling). Toggle
via ``CRYPTO_DRAWDOWN_DAMPER_ENABLED``. Custom schedule via
``CRYPTO_DRAWDOWN_DAMPER_SCHEDULE`` as a comma-separated list,
e.g. ``"1.0,1.0,0.75,0.5,0.25"`` (index = consecutive_losses).
"""
from __future__ import annotations

import os
from typing import List


DEFAULT_SCHEDULE: List[float] = [1.0, 1.0, 0.75, 0.50, 0.25]


def is_enabled() -> bool:
    return os.getenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "0").strip().lower() in (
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


__all__ = (
    "DEFAULT_SCHEDULE",
    "is_enabled",
    "get_schedule",
    "get_size_multiplier",
)
