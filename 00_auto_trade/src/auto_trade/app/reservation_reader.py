"""EffectStore-backed ReservationSnapshotReader for the portfolio reducer (I-4a).

Thin read-only adapter binding ``SqliteEffectStore.read_active_reservations`` to the reducer's
``ReservationSnapshotReader`` protocol (``risk/portfolio_reducer.py:37-38``). Reservations are
current pending risk, not point-in-time market data, so the watermark is not a filter here; it
is only validated timezone-aware to mirror the reducer's read contract.
"""

from __future__ import annotations

from datetime import datetime
from typing import Sequence

from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.risk.models import RiskReservation


class EffectStoreReservationReader:
    """Adapt the durable effect store to the reducer's ReservationSnapshotReader."""

    def __init__(self, effect_store: SqliteEffectStore) -> None:
        if not isinstance(effect_store, SqliteEffectStore):
            raise TypeError("effect_store must be a SqliteEffectStore")
        self._effect_store = effect_store

    def current(self, watermark: datetime) -> Sequence[RiskReservation]:
        if watermark.tzinfo is None or watermark.utcoffset() is None:
            raise ValueError("watermark must be timezone-aware")
        return self._effect_store.read_active_reservations()


__all__ = ["EffectStoreReservationReader"]
