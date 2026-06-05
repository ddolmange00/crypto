"""IMP-030 — 신호 간 상관관계 쿨다운.

같은 signal_engine 의 동일 symbol/direction 진입을 N분 안 반복 차단.
duplicate_position_guard (보유 중 차단) 와 별개 — 청산 후 즉시 재진입 방지.

§0-A: cooldown 분 단위는 env override. default 보수 (15분).
"""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger("crypto.engine.risk.signal_cooldown")


_LAST_ENTRY: dict[tuple[str, str, str], datetime] = {}
_LOCK = threading.Lock()


def _cooldown_minutes() -> int:
    try:
        v = int(os.environ.get("CRYPTO_SIGNAL_COOLDOWN_MIN", "15"))
        return max(0, v)
    except (TypeError, ValueError):
        return 15


def is_enabled() -> bool:
    return os.environ.get("CRYPTO_SIGNAL_COOLDOWN_ENABLED", "0") in ("1", "true", "yes")


def record_entry(symbol: str, side: str, engine: str, *, ts: Optional[datetime] = None) -> None:
    """진입 시각 기록 (체결 후 호출)."""
    ts = ts or datetime.now(timezone.utc)
    key = (symbol.upper(), side.lower(), engine)
    with _LOCK:
        _LAST_ENTRY[key] = ts


def is_blocked(symbol: str, side: str, engine: str, *, now: Optional[datetime] = None) -> bool:
    """cooldown 안이면 True (차단). 비활성/시간 경과 시 False."""
    if not is_enabled():
        return False
    cooldown_min = _cooldown_minutes()
    if cooldown_min <= 0:
        return False
    now = now or datetime.now(timezone.utc)
    key = (symbol.upper(), side.lower(), engine)
    with _LOCK:
        last = _LAST_ENTRY.get(key)
    if last is None:
        return False
    elapsed_min = (now - last).total_seconds() / 60
    return elapsed_min < cooldown_min


def reset() -> None:
    """테스트용."""
    with _LOCK:
        _LAST_ENTRY.clear()
