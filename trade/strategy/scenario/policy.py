"""Shared scenario policy thresholds."""
from __future__ import annotations

import os


def scenario_min_sl_pct() -> float:
    """Minimum scenario stop distance as a fraction of entry/mark.

    Reuses ``CRYPTO_STOP_FLOOR_PCT`` so scenario enqueue/fire checks stay aligned
    with the calibrated stop-noise floor.
    """
    raw = os.getenv("CRYPTO_STOP_FLOOR_PCT", "0.0035")
    try:
        value = float(raw)
        return value if 0.0 < value < 0.1 else 0.0035
    except (TypeError, ValueError):
        return 0.0035


__all__ = ["scenario_min_sl_pct"]
