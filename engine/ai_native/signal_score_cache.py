"""Phase 3-A signal-score cache for AI Native position review.

The scanner and WS signal paths produce entry-side scores before the position
manager runs.  This module keeps the latest fresh score per symbol/side so
``evaluate_position()`` can receive same/opposite signal pressure without
turning stale or missing data into a hard trigger.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional, Tuple


def signal_score_ttl_sec() -> int:
    """Freshness window for cached signal scores.

    Default 120s covers the normal 30s scan cadence while keeping old pressure
    from surviving for a long position-management window.  Operators can tune
    this without changing entry thresholds or action confidence floors.
    """
    try:
        value = int(os.environ.get("CRYPTO_AINC_SIGNAL_SCORE_TTL_SEC", "120"))
    except (TypeError, ValueError):
        return 120
    return max(1, value)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_symbol(symbol: Any) -> str:
    return str(symbol or "").strip().upper()


def normalize_signal_side(side: Any) -> Optional[str]:
    """Normalize signal/position side to ``long`` or ``short``."""
    raw = getattr(side, "value", side)
    text = str(raw or "").strip().lower()
    if text in {"long", "buy"} or text.endswith(".long"):
        return "long"
    if text in {"short", "sell"} or text.endswith(".short"):
        return "short"
    return None


def _opposite_side(side: str) -> str:
    return "short" if side == "long" else "long"


def _coerce_score(value: Any) -> int:
    try:
        score = int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0
    return max(0, min(100, score))


@dataclass(frozen=True)
class SignalScoreRecord:
    symbol: str
    side: str
    score: int
    engine_name: str
    recorded_at: datetime
    expires_at: datetime

    def is_fresh(self, now: Optional[datetime] = None) -> bool:
        return (now or _now_utc()) < self.expires_at

    def age_seconds(self, now: Optional[datetime] = None) -> float:
        return max(0.0, ((now or _now_utc()) - self.recorded_at).total_seconds())


@dataclass(frozen=True)
class SignalScorePressure:
    same_dir_signal_score: Optional[int] = None
    opposite_signal_score: Optional[int] = None
    same_dir_signal_age_sec: Optional[float] = None
    opposite_signal_age_sec: Optional[float] = None


class SignalScoreCache:
    """Thread-safe latest-score cache keyed by ``(symbol, side)``."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[tuple[str, str], SignalScoreRecord] = {}

    def clear(self) -> None:
        with self._lock:
            self._records.clear()

    def record_candidates(
        self,
        candidates: Iterable[Any],
        *,
        now: Optional[datetime] = None,
        ttl_seconds: Optional[int] = None,
    ) -> int:
        """Record the best current candidate score for each symbol/side.

        Returns the number of symbol/side records updated.  Invalid candidates
        are ignored; failures here should never affect scanning or execution.
        """
        now = now or _now_utc()
        ttl = int(ttl_seconds) if ttl_seconds is not None else signal_score_ttl_sec()
        ttl = max(1, ttl)
        expires = now + timedelta(seconds=ttl)
        best: dict[tuple[str, str], SignalScoreRecord] = {}

        for signal in list(candidates or ()):
            symbol = _normalize_symbol(getattr(signal, "symbol", ""))
            side = normalize_signal_side(getattr(signal, "side", ""))
            if not symbol or side is None:
                continue
            score = _coerce_score(getattr(signal, "analysis_score", 0))
            engine_name = str(getattr(signal, "engine_name", "") or "")
            key = (symbol, side)
            previous = best.get(key)
            if previous is None or score > previous.score:
                best[key] = SignalScoreRecord(
                    symbol=symbol,
                    side=side,
                    score=score,
                    engine_name=engine_name,
                    recorded_at=now,
                    expires_at=expires,
                )

        if not best:
            self.prune(now=now)
            return 0

        with self._lock:
            self._prune_locked(now)
            self._records.update(best)
        return len(best)

    def get_pressure(
        self,
        symbol: Any,
        position_side: Any,
        *,
        now: Optional[datetime] = None,
    ) -> Tuple[Optional[int], Optional[int]]:
        """Return ``(same_dir_score, opposite_score)`` if records are fresh."""
        pressure = self.get_pressure_detail(symbol, position_side, now=now)
        return pressure.same_dir_signal_score, pressure.opposite_signal_score

    def get_pressure_detail(
        self,
        symbol: Any,
        position_side: Any,
        *,
        now: Optional[datetime] = None,
    ) -> SignalScorePressure:
        """Return fresh scores plus age metadata for LLM trigger context."""
        symbol_key = _normalize_symbol(symbol)
        same_side = normalize_signal_side(position_side)
        if not symbol_key or same_side is None:
            return SignalScorePressure()

        now = now or _now_utc()
        opposite = _opposite_side(same_side)
        with self._lock:
            self._prune_locked(now)
            same = self._records.get((symbol_key, same_side))
            opp = self._records.get((symbol_key, opposite))

        same_fresh = same is not None and same.is_fresh(now)
        opp_fresh = opp is not None and opp.is_fresh(now)
        return SignalScorePressure(
            same_dir_signal_score=same.score if same_fresh else None,
            opposite_signal_score=opp.score if opp_fresh else None,
            same_dir_signal_age_sec=same.age_seconds(now) if same_fresh else None,
            opposite_signal_age_sec=opp.age_seconds(now) if opp_fresh else None,
        )

    def prune(self, *, now: Optional[datetime] = None) -> int:
        now = now or _now_utc()
        with self._lock:
            return self._prune_locked(now)

    def _prune_locked(self, now: datetime) -> int:
        stale = [key for key, record in self._records.items() if not record.is_fresh(now)]
        for key in stale:
            self._records.pop(key, None)
        return len(stale)


_default_cache = SignalScoreCache()


def record_signal_candidates(
    candidates: Iterable[Any],
    *,
    now: Optional[datetime] = None,
    ttl_seconds: Optional[int] = None,
) -> int:
    return _default_cache.record_candidates(candidates, now=now, ttl_seconds=ttl_seconds)


def get_signal_pressure(
    symbol: Any,
    position_side: Any,
    *,
    now: Optional[datetime] = None,
) -> Tuple[Optional[int], Optional[int]]:
    return _default_cache.get_pressure(symbol, position_side, now=now)


def get_signal_pressure_detail(
    symbol: Any,
    position_side: Any,
    *,
    now: Optional[datetime] = None,
) -> SignalScorePressure:
    return _default_cache.get_pressure_detail(symbol, position_side, now=now)


def reset_signal_score_cache() -> None:
    _default_cache.clear()


__all__ = [
    "SignalScoreCache",
    "SignalScorePressure",
    "SignalScoreRecord",
    "get_signal_pressure",
    "get_signal_pressure_detail",
    "normalize_signal_side",
    "record_signal_candidates",
    "reset_signal_score_cache",
    "signal_score_ttl_sec",
]
