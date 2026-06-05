"""IMP-013 — Confirmation-candle gate (false-breakout filter).

Defers entry until the *bar that fired the signal* has closed and the
same (symbol, side) signal re-fires on the next bar. This protects
against false breakouts where a candle wicks past a level intrabar
but reverses before close.

Mechanism
---------
Cache: ``(symbol, side) → last_seen_candle_timestamp``.

For each evaluate(signal, snapshot):
1. Read ``snapshot.candles_15m[-1].timestamp`` as the bar fingerprint.
2. ``cache[key]`` empty → first sighting → cache it + return False
   (block entry).
3. ``cache[key]`` matches current bar → same bar still in progress →
   return False (still blocked).
4. ``cache[key]`` differs → previous bar closed AND signal re-fired on
   the new bar → confirmation passed → clear cache + return True.

Entries are stamped with ``time.monotonic()`` so stale fingerprints
older than ``TTL_SEC`` (default 3600s = 1h) are evicted on next
evaluate (avoids unbounded growth for symbols whose signal vanishes
before confirming).

Default OFF. Activate via ``CRYPTO_CONFIRMATION_CANDLE_ENABLED``.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, Optional, Tuple


TTL_SEC = 3600

# Cache: (symbol, side) -> (last_seen_candle_ts_str, monotonic_inserted_at)
_lock = threading.RLock()
_cache: Dict[Tuple[str, str], Tuple[str, float]] = {}


def is_enabled() -> bool:
    return os.getenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _evict_stale(now: float) -> None:
    """Drop entries older than TTL_SEC. Called under lock."""
    dead = [k for k, (_ts, ins) in _cache.items() if (now - ins) > TTL_SEC]
    for k in dead:
        _cache.pop(k, None)


def _last_bar_fingerprint(snapshot: Any) -> Optional[str]:
    """Use the last 15m candle's timestamp as a bar identifier."""
    candles = getattr(snapshot, "candles_15m", None)
    if not candles:
        return None
    last = candles[-1]
    ts = getattr(last, "timestamp", None)
    if ts is None:
        return None
    # ``Candle.timestamp`` is a ``datetime``; isoformat is stable + comparable.
    try:
        return ts.isoformat()
    except Exception:  # noqa: BLE001
        return str(ts)


def evaluate(signal: Any, snapshot: Any) -> bool:
    """Return True when entry is allowed, False when it should be deferred.

    Permissive defaults: when the gate is disabled or candles are not
    available, returns True (do not block).
    """
    if not is_enabled():
        return True
    if signal is None or snapshot is None:
        return True
    symbol = str(getattr(signal, "symbol", "")).upper()
    side = str(getattr(signal, "side", "")).lower()
    if not symbol or side not in ("long", "short"):
        return True
    bar_id = _last_bar_fingerprint(snapshot)
    if bar_id is None:
        return True  # nothing to compare → don't block

    key = (symbol, side)
    now = time.monotonic()
    with _lock:
        _evict_stale(now)
        prev = _cache.get(key)
        if prev is None:
            _cache[key] = (bar_id, now)
            return False  # first sighting on this bar — defer
        prev_bar, _inserted = prev
        if prev_bar == bar_id:
            return False  # same bar still in progress — keep deferring
        # New bar AND signal re-fired → confirmed.
        _cache.pop(key, None)
        return True


def reset() -> None:
    """Test helper — wipe cache state."""
    with _lock:
        _cache.clear()


__all__ = (
    "TTL_SEC",
    "is_enabled",
    "evaluate",
    "reset",
)
