"""Binance USD-M local order-book synchronization state machine."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Iterable, List, Optional, Tuple, Union

from auto_trade.market_data.models import BookLevel, OrderBookSnapshot


#: Pre-sync buffer bound (events). While the book is not SYNCED every diff frame is retained so
#: the REST snapshot can be spliced onto an overlapping event; at ``depth@100ms`` that is 10
#: events/second/symbol, so an unbounded buffer grows without limit whenever the snapshot fetch
#: keeps failing (no consumer ever drains it). 2000 = ~200s of frames, far more than the splice
#: needs, and trimming the OLDEST is safe: ``apply_snapshot`` only ever splices onto an event that
#: brackets a JUST-FETCHED ``lastUpdateId``, which is always at the young end of the buffer.
MAX_BUFFERED_DEPTH_EVENTS = 2000


class SequenceGapError(RuntimeError):
    pass


class BookSyncState(str, Enum):
    EMPTY = "empty"
    BUFFERING = "buffering"
    SYNCED = "synced"
    GAPPED = "gapped"
    RESYNCING = "resyncing"


@dataclass(frozen=True)
class BookSyncEvidence:
    """Auditable synchronization state for a depth-derived field."""

    state: BookSyncState
    last_update_id: Optional[int]
    buffered_events: int
    gap_count: int
    resync_count: int
    last_gap_reason: Optional[str]
    received_at: Optional[datetime]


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
        self.gap_count = 0
        self.resync_count = 0
        self.last_gap_reason: Optional[str] = None

    def buffer(self, event: DepthEvent) -> None:
        if self.state is BookSyncState.SYNCED:
            self.apply(event)
            return
        self._buffer.append(event)
        if len(self._buffer) > MAX_BUFFERED_DEPTH_EVENTS:
            del self._buffer[: len(self._buffer) - MAX_BUFFERED_DEPTH_EVENTS]
        self.state = BookSyncState.BUFFERING

    @property
    def buffered_events(self) -> int:
        """How many pre-sync diff events are retained (0 once SYNCED drains them)."""
        return len(self._buffer)

    def apply_snapshot(self, snapshot: DepthSnapshot) -> None:
        recovering = self.gap_count > self.resync_count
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
            reason = "no buffered depth event overlaps snapshot update id"
            if recovering:
                self.state = BookSyncState.GAPPED
                self.last_gap_reason = reason
            else:
                self._mark_gap(reason)
            raise SequenceGapError(reason)

        first = pending[first_index]
        self._apply_levels(first)
        self.last_update_id = first.final_update_id
        self.state = BookSyncState.SYNCED
        try:
            self._validate_current()
        except ValueError as exc:
            if recovering:
                self.state = BookSyncState.GAPPED
                self.last_gap_reason = str(exc)
            else:
                self._mark_gap(str(exc))
            raise
        if recovering:
            self.resync_count += 1
        for event in pending[first_index + 1 :]:
            self.apply(event)

    def apply(self, event: DepthEvent) -> None:
        if self.state is not BookSyncState.SYNCED or self.last_update_id is None:
            raise RuntimeError("order book is not synchronized")
        if event.final_update_id <= self.last_update_id:
            return
        if event.previous_final_update_id != self.last_update_id:
            reason = (
                f"depth sequence gap: expected pu={self.last_update_id}, "
                f"got {event.previous_final_update_id}"
            )
            self._mark_gap(reason)
            raise SequenceGapError(reason)
        self._apply_levels(event)
        self.last_update_id = event.final_update_id
        try:
            self._validate_current()
        except ValueError as exc:
            self._mark_gap(str(exc))
            raise

    def evidence(self, *, received_at: Optional[datetime] = None) -> BookSyncEvidence:
        return BookSyncEvidence(
            state=self.state,
            last_update_id=self.last_update_id,
            buffered_events=len(self._buffer),
            gap_count=self.gap_count,
            resync_count=self.resync_count,
            last_gap_reason=self.last_gap_reason,
            received_at=received_at,
        )

    def _mark_gap(self, reason: str) -> None:
        self.state = BookSyncState.GAPPED
        self.gap_count += 1
        self.last_gap_reason = reason

    def view(
        self, depth: Optional[int] = None, *, received_at: Optional[datetime] = None
    ) -> OrderBookSnapshot:
        """Point-in-time view of the synchronized book.

        ``received_at`` is the LOCAL wall-clock instant the last applied diff frame was received
        (never a venue event time) — the exact meaning ``OrderBookSnapshot.received_at`` carries
        for the REST fetcher. It stays optional/``None`` for the pre-existing callers that only
        need the levels; a consumer that grades staleness (the D6 depth census) must pass it, or
        the fact grades ``receive_time_missing``.
        """
        if self.state is not BookSyncState.SYNCED or self.last_update_id is None:
            raise RuntimeError("order book is not synchronized")
        return self._make_view(depth, received_at=received_at)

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

    def _make_view(
        self, depth: Optional[int], *, received_at: Optional[datetime] = None
    ) -> OrderBookSnapshot:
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
            received_at=received_at,
        )

    def _validate_current(self) -> None:
        """Reject a crossed book — the ONLY invariant a diff frame can break.

        LIVE INCIDENT (2026-09-05 08:19~08:43 KST, py-spy on PID 31476): this used to build a
        full ``OrderBookSnapshot`` view (sort BOTH sides + one ``BookLevel`` per level) on EVERY
        applied diff frame. A 1000-level seed grows to thousands of levels under the diff stream,
        so at ~28 depth frames/s across five symbols the collector thread held the GIL for 91% of
        the process's CPU (2,791s of 3,061s); every other lane's sqlite reads crawled to 1~3s,
        manage/exit/scan ticks timed out five in a row, the manage worker exhausted its restart
        budget and tripped ``worker_critical:manage`` on the kill authority — the observation plane
        took the judgment plane down with it.

        Ordering and uniqueness are guaranteed by construction (one dict per side keyed by price;
        the view sorts at READ time, once per symbol per scan tick), so the per-frame check is
        reduced to the crossed-book test on the two touches: O(n) key scans in C, no allocation.
        """
        if self._bids and self._asks and max(self._bids) >= min(self._asks):
            raise ValueError("crossed order book")

