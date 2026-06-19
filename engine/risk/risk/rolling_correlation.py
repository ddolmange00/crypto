"""IMP-068: Rolling Pearson correlation over daily log-returns.

Maintains a process-wide cache of per-symbol daily close sequences.
``correlation_guard.get_correlation()`` consults
:func:`compute_correlation` first when the dynamic toggle is ON;
falls back to the static matrix when the cache is cold or sequences
are too short.

Cache contract
--------------
- The bot's scan loop calls :func:`update_closes(symbol, candles_1d)`
  whenever it captures a fresh ``MarketSnapshot``.
- The cache stores only the trailing ``MAX_CLOSES`` closes per symbol
  (default 90 — comfortably above the 30-day Pearson window).
- ``compute_correlation`` caches its result for ``CACHE_TTL_SEC``
  (default 3600s = 1h) to amortise cost in tight loops; the cache
  invalidates whenever a new close arrives via ``update_closes``.

Sign / value range
------------------
- Returns ``None`` when either symbol has fewer than ``window``
  closes or returns are degenerate (zero variance).
- Otherwise returns ρ in ``[-1.0, 1.0]``.
"""
from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from typing import Deque, Dict, Iterable, Optional, Tuple

MAX_CLOSES = 90
CACHE_TTL_SEC = 3600


def is_dynamic_enabled() -> bool:
    return os.getenv("CRYPTO_CORRELATION_DYNAMIC_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


def get_window_days(default: int = 30) -> int:
    raw = os.getenv("CRYPTO_CORRELATION_WINDOW_DAYS")
    if raw is None or raw == "":
        return default
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return default
    if v < 5 or v > MAX_CLOSES:
        return default
    return v


# ── module-level cache ────────────────────────────────────────────────

_lock = threading.RLock()
_closes: Dict[str, Deque[float]] = {}
_rho_cache: Dict[Tuple[str, str, int], Tuple[float, float]] = {}
# key -> (rho, timestamp_monotonic)


def _norm(s: str) -> str:
    return (s or "").strip().upper()


def _key(a: str, b: str) -> Tuple[str, str]:
    a, b = _norm(a), _norm(b)
    return (a, b) if a <= b else (b, a)


def update_closes(symbol: str, candles_1d: Iterable) -> None:
    """Push the latest daily closes for ``symbol`` into the cache.

    ``candles_1d`` is any iterable of objects exposing a ``close`` float
    attribute (matches :class:`engine.observe.scanner.market_data.Candle`).
    """
    sym = _norm(symbol)
    if not sym:
        return
    closes = []
    for c in candles_1d or []:
        try:
            closes.append(float(getattr(c, "close")))
        except (AttributeError, TypeError, ValueError):
            continue
    if not closes:
        return
    closes = closes[-MAX_CLOSES:]
    with _lock:
        _closes[sym] = deque(closes, maxlen=MAX_CLOSES)
        # Invalidate any cached rho involving this symbol.
        for k in list(_rho_cache.keys()):
            if sym in k[:2]:
                del _rho_cache[k]


def _log_returns(seq: Iterable[float]) -> list:
    out = []
    prev = None
    for x in seq:
        if prev is not None and prev > 0 and x > 0:
            out.append(math.log(x / prev))
        prev = x
    return out


def _pearson(xs: list, ys: list) -> Optional[float]:
    n = min(len(xs), len(ys))
    if n < 3:
        return None
    xs = xs[-n:]
    ys = ys[-n:]
    mx = sum(xs) / n
    my = sum(ys) / n
    sxy = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    sxx = sum((xs[i] - mx) ** 2 for i in range(n))
    syy = sum((ys[i] - my) ** 2 for i in range(n))
    if sxx <= 0 or syy <= 0:
        return None
    rho = sxy / math.sqrt(sxx * syy)
    # Clamp tiny float drift outside [-1, 1].
    if rho > 1.0:
        rho = 1.0
    elif rho < -1.0:
        rho = -1.0
    return rho


def compute_correlation(a: str, b: str, window: Optional[int] = None) -> Optional[float]:
    """Pearson ρ over the most-recent ``window`` log-returns. ``None`` when
    either symbol lacks data or returns are degenerate.

    Self-correlation returns 1.0 for symmetry with the static module.
    """
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return None
    if a == b:
        return 1.0
    w = int(window) if window else get_window_days()
    cache_key = (*_key(a, b), w)
    now = time.monotonic()
    with _lock:
        cached = _rho_cache.get(cache_key)
        if cached is not None and (now - cached[1]) < CACHE_TTL_SEC:
            return cached[0]
        seq_a = list(_closes.get(a, ()))
        seq_b = list(_closes.get(b, ()))

    # We need ``window`` returns → window+1 closes.
    need = w + 1
    if len(seq_a) < need or len(seq_b) < need:
        return None
    seq_a = seq_a[-need:]
    seq_b = seq_b[-need:]
    rho = _pearson(_log_returns(seq_a), _log_returns(seq_b))
    if rho is None:
        return None
    with _lock:
        _rho_cache[cache_key] = (rho, now)
    return rho


def clear() -> None:
    """Test helper — wipe cache state."""
    with _lock:
        _closes.clear()
        _rho_cache.clear()


__all__ = (
    "is_dynamic_enabled",
    "get_window_days",
    "update_closes",
    "compute_correlation",
    "clear",
    "MAX_CLOSES",
    "CACHE_TTL_SEC",
)
