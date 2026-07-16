"""Binance USD-M local order-book synchronization state machine."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Iterable, List, Optional, Tuple, Union

from auto_trade.observe.models import BookLevel, OrderBookSnapshot


class SequenceGapError(RuntimeError):
    pass


class BookSyncState(str, Enum):
    EMPTY = "empty"
    BUFFERING = "buffering"
    SYNCED = "synced"
    GAPPED = "gapped"
    RESYNCING = "resyncing"


@dataclass(frozen=True)
class DepthLevelUpdate:
    price: float
    quantity: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("depth price must be finite and positive")
        if not math.isfinite(self.quantity) or self.quantity < 0:
            raise ValueError("depth quantity must be finite and non-negative")


RawLevel = Union[DepthLevelUpdate, Tuple[float, float]]


def _updates(values: Iterable[RawLevel]) -> Tuple[DepthLevelUpdate, ...]:
    return tuple(value if isinstance(value, DepthLevelUpdate) else DepthLevelUpdate(*value) for value in values)


def _aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("event_time must be timezone-aware")


@dataclass(frozen=True)
class DepthEvent:
    first_update_id: int
    final_update_id: int
    previous_final_update_id: int
    bids: Tuple[RawLevel, ...]
    asks: Tuple[RawLevel, ...]
    event_time: datetime

    def __post_init__(self) -> None:
        if min(self.first_update_id, self.final_update_id, self.previous_final_update_id) < 0:
            raise ValueError("update ids must be non-negative")
        if self.final_update_id < self.first_update_id:
            raise ValueError("final_update_id must not precede first_update_id")
        _aware(self.event_time)
        object.__setattr__(self, "bids", _updates(self.bids))
        object.__setattr__(self, "asks", _updates(self.asks))


@dataclass(frozen=True)
class DepthSnapshot:
    last_update_id: int
    bids: Tuple[RawLevel, ...]
    asks: Tuple[RawLevel, ...]
    event_time: datetime

    def __post_init__(self) -> None:
        if self.last_update_id < 0:
            raise ValueError("last_update_id must be non-negative")
        _aware(self.event_time)
        object.__setattr__(self, "bids", _updates(self.bids))
        object.__setattr__(self, "asks", _updates(self.asks))


class LocalOrderBook:
    def __init__(self) -> None:
        self.state = BookSyncState.EMPTY
        self.last_update_id: Optional[int] = None
        self._bids: dict[float, float] = {}
        self._asks: dict[float, float] = {}
        self._buffer: List[DepthEvent] = []

    def buffer(self, event: DepthEvent) -> None:
        if self.state is BookSyncState.SYNCED:
            self.apply(event)
            return
        self._buffer.append(event)
        self.state = BookSyncState.BUFFERING

    def apply_snapshot(self, snapshot: DepthSnapshot) -> None:
        self.state = BookSyncState.RESYNCING
        self._bids = {level.price: level.quantity for level in snapshot.bids if level.quantity > 0}
        self._asks = {level.price: level.quantity for level in snapshot.asks if level.quantity > 0}
        self.last_update_id = snapshot.last_update_id

        pending = [event for event in self._buffer if event.final_update_id >= snapshot.last_update_id]
        self._buffer = []
        first_index = next(
            (
                index
                for index, event in enumerate(pending)
                if event.first_update_id <= snapshot.last_update_id <= event.final_update_id
            ),
            None,
        )
        if first_index is None:
            self.state = BookSyncState.GAPPED
            raise SequenceGapError("no buffered depth event overlaps snapshot update id")

        first = pending[first_index]
        self._apply_levels(first)
        self.last_update_id = first.final_update_id
        self.state = BookSyncState.SYNCED
        self._validate_current()
        for event in pending[first_index + 1 :]:
            self.apply(event)

    def apply(self, event: DepthEvent) -> None:
        if self.state is not BookSyncState.SYNCED or self.last_update_id is None:
            raise RuntimeError("order book is not synchronized")
        if event.final_update_id <= self.last_update_id:
            return
        if event.previous_final_update_id != self.last_update_id:
            self.state = BookSyncState.GAPPED
            raise SequenceGapError(
                f"depth sequence gap: expected pu={self.last_update_id}, got {event.previous_final_update_id}"
            )
        self._apply_levels(event)
        self.last_update_id = event.final_update_id
        try:
            self._validate_current()
        except ValueError:
            self.state = BookSyncState.GAPPED
            raise

    def view(self, depth: Optional[int] = None) -> OrderBookSnapshot:
        if self.state is not BookSyncState.SYNCED or self.last_update_id is None:
            raise RuntimeError("order book is not synchronized")
        return self._make_view(depth)

    def _apply_levels(self, event: DepthEvent) -> None:
        self._apply_side(self._bids, event.bids)
        self._apply_side(self._asks, event.asks)

    @staticmethod
    def _apply_side(side: dict[float, float], updates: Tuple[DepthLevelUpdate, ...]) -> None:
        for update in updates:
            if update.quantity == 0:
                side.pop(update.price, None)
            else:
                side[update.price] = update.quantity

    def _make_view(self, depth: Optional[int]) -> OrderBookSnapshot:
        bid_items = sorted(self._bids.items(), reverse=True)
        ask_items = sorted(self._asks.items())
        if depth is not None:
            if depth <= 0:
                raise ValueError("depth must be positive")
            bid_items = bid_items[:depth]
            ask_items = ask_items[:depth]
        return OrderBookSnapshot(
            last_update_id=int(self.last_update_id or 0),
            bids=tuple(BookLevel(price, quantity) for price, quantity in bid_items),
            asks=tuple(BookLevel(price, quantity) for price, quantity in ask_items),
        )

    def _validate_current(self) -> None:
        self._make_view(None)

