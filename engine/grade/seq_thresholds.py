"""SEQ RR threshold constants shared by timing and entry-quality consumers."""

from __future__ import annotations

import os

__all__ = ("SEQ_LIVE_RR_MIN", "SEQ_RR_ENTER_NOW", "SEQ_RR_ABS_MIN")


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        if v != v or v <= 0:
            return default
        return v
    except (TypeError, ValueError):
        return default


SEQ_LIVE_RR_MIN = _env_float("CRYPTO_SEQ_LIVE_RR_MIN", 1.3)
SEQ_RR_ENTER_NOW = _env_float("CRYPTO_SEQ_RR_ENTER_NOW", 2.0)
SEQ_RR_ABS_MIN = _env_float("CRYPTO_SEQ_RR_ABS_MIN", 1.0)
