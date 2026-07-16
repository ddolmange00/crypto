from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.observe.orderbook import (
    BookSyncState,
    DepthEvent,
    DepthLevelUpdate,
    DepthSnapshot,
    LocalOrderBook,
    SequenceGapError,
)


NOW = datetime(2026, 7, 16, tzinfo=timezone.utc)


def _event(first, final, previous, *, bids=(), asks=()):
    return DepthEvent(first, final, previous, tuple(bids), tuple(asks), NOW)


def _snapshot(last=100):
    return DepthSnapshot(
        last_update_id=last,
        bids=((99.0, 2.0), (98.0, 3.0)),
        asks=((101.0, 2.0), (102.0, 3.0)),
        event_time=NOW,
    )


def test_buffers_diff_then_applies_snapshot_and_contiguous_events():
    book = LocalOrderBook()
    book.buffer(_event(99, 101, 98, bids=((99.0, 4.0),)))
    book.buffer(_event(102, 103, 101, asks=((101.0, 1.5),)))

    book.apply_snapshot(_snapshot())

    assert book.state is BookSyncState.SYNCED
    assert book.last_update_id == 103
    assert book.view().bids[0].quantity == 4.0
    assert book.view().asks[0].quantity == 1.5


def test_drops_events_older_than_snapshot():
    book = LocalOrderBook()
    book.buffer(_event(90, 95, 89, bids=((99.0, 8.0),)))
    book.buffer(_event(99, 101, 98, bids=((99.0, 4.0),)))
    book.apply_snapshot(_snapshot())
    assert book.view().bids[0].quantity == 4.0


def test_sequence_gap_marks_book_gapped_and_requires_resync():
    book = LocalOrderBook()
    book.buffer(_event(99, 101, 98))
    book.apply_snapshot(_snapshot())

    with pytest.raises(SequenceGapError):
        book.apply(_event(102, 103, 999))

    assert book.state is BookSyncState.GAPPED
    with pytest.raises(RuntimeError, match="not synchronized"):
        book.view()


def test_zero_quantity_removes_level_and_quantity_is_absolute():
    book = LocalOrderBook()
    book.buffer(_event(99, 101, 98))
    book.apply_snapshot(_snapshot())
    book.apply(
        _event(
            102,
            102,
            101,
            bids=(DepthLevelUpdate(99.0, 0.0), DepthLevelUpdate(97.0, 7.0)),
        )
    )
    view = book.view()
    assert [level.price for level in view.bids] == [98.0, 97.0]
    assert view.bids[1].quantity == 7.0


def test_duplicate_old_event_is_idempotently_ignored():
    book = LocalOrderBook()
    seed = _event(99, 101, 98, bids=((99.0, 4.0),))
    book.buffer(seed)
    book.apply_snapshot(_snapshot())
    before = book.view()
    book.apply(seed)
    assert book.view() == before


def test_crossed_book_marks_invalid_and_requires_resync():
    book = LocalOrderBook()
    book.buffer(_event(99, 101, 98))
    book.apply_snapshot(_snapshot())
    with pytest.raises(ValueError, match="crossed"):
        book.apply(_event(102, 102, 101, bids=((103.0, 1.0),)))
    assert book.state is BookSyncState.GAPPED

