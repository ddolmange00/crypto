from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.market_data.orderbook import (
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
    assert book.evidence().gap_count == 1
    assert "expected pu=101" in (book.evidence().last_gap_reason or "")
    with pytest.raises(RuntimeError, match="not synchronized"):
        book.view()

    book.buffer(_event(103, 104, 102))
    book.apply_snapshot(_snapshot(last=103))
    evidence = book.evidence(received_at=NOW)
    assert evidence.state is BookSyncState.SYNCED
    assert evidence.gap_count == 1
    assert evidence.resync_count == 1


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


def test_applying_a_diff_never_materializes_the_whole_book(monkeypatch):
    """2026-09-05 라이브 사고 잠금: apply 마다 전체 북을 정렬·객체화(``_make_view``)하던 검증이
    수집 스레드에서 프로세스 CPU 91% 를 먹어 manage 워커를 죽였다. 프레임당 검사는 교차 여부
    (두 touch 비교)만이고, 뷰는 읽는 쪽이 요청할 때 한 번만 만든다."""
    book = LocalOrderBook()
    book.buffer(_event(99, 101, 98))
    book.apply_snapshot(_snapshot())
    views: list[int] = []
    original = LocalOrderBook._make_view

    def counting(self, depth, *, received_at=None):
        views.append(1)
        return original(self, depth, received_at=received_at)

    monkeypatch.setattr(LocalOrderBook, "_make_view", counting)
    # 200 contiguous diffs that grow the book on both sides — none may build a view.
    for index in range(200):
        update_id = 102 + index
        book.apply(
            _event(
                update_id,
                update_id,
                update_id - 1,
                bids=((90.0 - index * 0.01, 1.0),),
                asks=((110.0 + index * 0.01, 1.0),),
            )
        )
    assert views == []
    assert book.state is BookSyncState.SYNCED
    # The reader still gets a correctly ordered, uncrossed view — exactly one build per read.
    snapshot = book.view(depth=3)
    assert len(views) == 1
    assert [level.price for level in snapshot.bids] == [99.0, 98.0, 90.0]
    assert [level.price for level in snapshot.asks] == [101.0, 102.0, 110.0]
    # ...and a crossed frame is still refused with the same contract.
    with pytest.raises(ValueError, match="crossed"):
        book.apply(_event(302, 302, 301, asks=((98.5, 1.0),)))
    assert book.state is BookSyncState.GAPPED

