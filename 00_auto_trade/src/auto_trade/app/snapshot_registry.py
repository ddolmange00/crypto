"""Thread-safe latest-snapshot SSOT shared by scan, watch, and the portfolio reducer (I-4a).

Scan captures one internally-coherent :class:`SymbolSnapshot` per symbol per tick (candles
clipped to that snapshot's ``coherent_watermark``, fields point-in-time). This registry keeps
the latest such snapshot per symbol so both downstream consumers read ONE source — no mark
dualization between the scenario watcher and the risk reducer:

  * the scenario-watch tick consumes :meth:`latest` — the freshest snapshot per symbol used
    to re-grade stored legs (``watch.run_scenario_watch_tick``'s ``snapshots`` argument);
  * the portfolio reducer's ``MarkSnapshotReader`` consumes :meth:`current` — the subset whose
    ``coherent_watermark`` is at-or-before the requested watermark AND no older than the injected
    ``mark_freshness_policy`` allows (frame-age freshness). This is the COHERENT contract: an open
    position is marked against a point-in-time frame that is (a) not from the future of the decision
    clock and (b) still fresh. The reducer receives WALL ``now`` as its watermark — the per-symbol
    capture clock makes ``coherent_watermark`` an observation instant strictly earlier than that wall
    now, so the earlier ``coherent_watermark == watermark`` exact-match contract omitted EVERY symbol
    while a position was open (the reducer then failed closed with ``mark snapshot unavailable`` on the
    open position, tripping ``reducer_unavailable`` on the kill tick and raising on entry/manage). A
    symbol whose latest snapshot is in the future of the watermark or older than the freshness bound is
    omitted, so a position with no fresh coherent mark still fails closed inside the reducer rather than
    being marked against a stale (or lookahead) frame — the frame-freshness gate now lives HERE (this
    ``current`` contract), the reducer only future-guards what this returns (single freshness SSOT).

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

from auto_trade.market_data.models import SymbolSnapshot
from auto_trade.market_data.quality import FreshnessPolicy


class CoherentSnapshotRegistry:
    """In-memory latest-per-symbol snapshot store (mark SSOT for watch + reducer)."""

    def __init__(self, mark_freshness_policy: FreshnessPolicy) -> None:
        if not isinstance(mark_freshness_policy, FreshnessPolicy):
            raise TypeError("mark_freshness_policy must be a FreshnessPolicy")
        self._lock = threading.Lock()
        self._latest: dict[str, SymbolSnapshot] = {}
        # Frame-age bound for :meth:`current` — the SAME mark-freshness SSOT the watch tick re-grades
        # the mark against (``bootstrap._mark_freshness_policy`` → builder MARK requirement). ``current``
        # keeps only marks whose frame age (watermark − coherent_watermark) is within the transport-age
        # bound, so a held position is never marked against a stale frame (no new dial).
        self._mark_freshness_policy = mark_freshness_policy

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

    def current(
        self, watermark: datetime, *, max_age_seconds: float | None = None
    ) -> Mapping[str, SymbolSnapshot]:
        """Return the latest snapshots that are coherent AND fresh at ``watermark``.

        The reducer's ``MarkSnapshotReader`` contract (coherent): a mark is returned iff its
        ``coherent_watermark`` is (a) at-or-before ``watermark`` (never from the future of the
        decision clock — a lookahead guard, ALWAYS enforced) AND (b) no older than the frame-age
        bound. The bound is the mark-freshness policy's ``max_transport_age_seconds`` by DEFAULT
        (``max_age_seconds is None`` — the ENTRY lookahead contract, unchanged: the entry reducer
        read keeps the 90s bound), or a WIDER ``max_age_seconds`` when the caller passes one. The
        wider bound is the network 순단 복원력 Fix②: the KILL tick marks an OPEN position's
        equity/drawdown against a LAST-GOOD mark for tens-to-hundreds of seconds through a transient
        feed gap (the protective STOP is a resting candle-triggered order, so the mechanical safety
        floor does NOT depend on this mark — it feeds portfolio equity/drawdown/heat, which tolerates
        staleness). The future-guard (a) is NEVER relaxed — no lookahead either way. Any symbol
        failing either test is simply absent, so a held open position with no acceptable coherent
        mark still fails closed at the reducer (``MarkUnavailable``) rather than being marked against
        a future frame.
        """
        if watermark.tzinfo is None or watermark.utcoffset() is None:
            raise ValueError("watermark must be timezone-aware")
        if max_age_seconds is None:
            max_frame_age = self._mark_freshness_policy.max_transport_age_seconds
        else:
            if max_age_seconds <= 0:
                raise ValueError("max_age_seconds must be positive")
            # The wider hold bound never TIGHTENS below the entry freshness policy (a caller asking
            # for tolerance must not accidentally get a stricter filter than the default).
            max_frame_age = max(
                max_age_seconds, self._mark_freshness_policy.max_transport_age_seconds
            )
        with self._lock:
            return MappingProxyType(
                {
                    symbol: snapshot
                    for symbol, snapshot in self._latest.items()
                    if snapshot.coherent_watermark <= watermark
                    and (watermark - snapshot.coherent_watermark).total_seconds()
                    <= max_frame_age
                }
            )


__all__ = ["CoherentSnapshotRegistry"]
