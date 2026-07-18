"""Thread-safe latest-snapshot SSOT shared by scan, watch, and the portfolio reducer (I-4a).

Scan captures one internally-coherent :class:`SymbolSnapshot` per symbol per tick (candles
clipped to that snapshot's ``coherent_watermark``, fields point-in-time). This registry keeps
the latest such snapshot per symbol so both downstream consumers read ONE source — no mark
dualization between the scenario watcher and the risk reducer:

  * the scenario-watch tick consumes :meth:`latest` — the freshest snapshot per symbol used
    to re-grade stored legs (``watch.run_scenario_watch_tick``'s ``snapshots`` argument);
  * the portfolio reducer's ``MarkSnapshotReader`` consumes :meth:`current` — the subset
    whose ``coherent_watermark`` equals the requested watermark, satisfying the reducer's
    ``coherent_watermark == watermark`` guard (``risk/portfolio_reducer.py:307,435``). A
    symbol whose latest snapshot does not match the watermark is omitted, so an open position
    with no coherent mark fails closed inside the reducer (``mark snapshot unavailable``)
    rather than being marked against a stale frame.

Publication is latest-only and thread-safe: scan runs per-symbol in executor threads
(``app/scan.py`` ``run_in_executor``), so :meth:`publish` may be called concurrently; a
snapshot no newer than the stored one (out-of-order thread completion or an intra-frame
replay) never regresses the stored frame.
"""

from __future__ import annotations

import threading
from datetime import datetime
from types import MappingProxyType
from typing import Mapping

from auto_trade.observe.models import SymbolSnapshot


class CoherentSnapshotRegistry:
    """In-memory latest-per-symbol snapshot store (mark SSOT for watch + reducer)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: dict[str, SymbolSnapshot] = {}

    def publish(self, snapshot: SymbolSnapshot) -> None:
        """Store ``snapshot`` as the latest for its symbol (latest-only, thread-safe)."""
        if not isinstance(snapshot, SymbolSnapshot):
            raise TypeError("registry publishes SymbolSnapshot values only")
        symbol = snapshot.symbol  # SymbolSnapshot normalizes to upper in __post_init__
        with self._lock:
            existing = self._latest.get(symbol)
            # An out-of-order (older or equal) publish must not regress the stored frame.
            if existing is not None and snapshot.captured_at <= existing.captured_at:
                return
            self._latest[symbol] = snapshot

    def latest(self) -> Mapping[str, SymbolSnapshot]:
        """Return an immutable view of the latest snapshot per symbol (watch input)."""
        with self._lock:
            return MappingProxyType(dict(self._latest))

    def current(self, watermark: datetime) -> Mapping[str, SymbolSnapshot]:
        """Return the latest snapshots whose coherent_watermark equals ``watermark``.

        The reducer's ``MarkSnapshotReader`` contract: only watermark-coherent marks are
        returned, so the reducer's ``coherent_watermark == watermark`` guard is satisfiable
        and any non-coherent symbol is simply absent (fail-closed at the reducer).
        """
        if watermark.tzinfo is None or watermark.utcoffset() is None:
            raise ValueError("watermark must be timezone-aware")
        with self._lock:
            return MappingProxyType(
                {
                    symbol: snapshot
                    for symbol, snapshot in self._latest.items()
                    if snapshot.coherent_watermark == watermark
                }
            )


__all__ = ["CoherentSnapshotRegistry"]
