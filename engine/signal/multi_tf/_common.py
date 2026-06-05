"""Shared helpers for the multi_tf signal package.

Only utility code lives here — every engine still owns its own evaluate()
to preserve the project's "one engine = one file" convention.
"""

from __future__ import annotations

import os
from typing import Optional


def _build_allowed_symbols() -> frozenset:
    """CRYPTO_MTF_ALLOWED_SYMBOLS env로 오버라이드 가능.
    미설정 시 운영 4종 기본값. 콤마 구분, 예: BTCUSDT,ETHUSDT,DOGEUSDT"""
    raw = os.getenv("CRYPTO_MTF_ALLOWED_SYMBOLS", "").strip()
    if raw:
        return frozenset(s.strip().upper() for s in raw.split(",") if s.strip())
    return frozenset({"BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"})

ALLOWED_SYMBOLS = _build_allowed_symbols()


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def env_flag(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def average_volume(volumes, lookback: int) -> Optional[float]:
    """Mean of the *previous* ``lookback`` volumes (excludes the current bar).

    Returns None if there are not enough bars.
    """
    if len(volumes) < lookback + 1:
        return None
    window = volumes[-1 - lookback:-1]
    if not window:
        return None
    return sum(window) / len(window)
