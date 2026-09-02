"""D6 OBI fact: symmetric notional band, causal receive clock and typed abstention."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.observe.models import BookLevel, OrderBookSnapshot
from auto_trade.observe.orderbook_imbalance import (
    REASON_BAND_TRUNCATED,
    REASON_EMPTY_BOOK,
    REASON_FUTURE,
    REASON_OBSERVED,
    REASON_STALE,
    build_orderbook_imbalance,
)
from tests.auto_trade.scan_fixtures import BASE


def _book(*, received_at=BASE, bids=None, asks=None) -> OrderBookSnapshot:
    return OrderBookSnapshot(
        last_update_id=7,
        bids=tuple(bids if bids is not None else (BookLevel(99.99, 3.0), BookLevel(99.95, 1.0))),
        asks=tuple(asks if asks is not None else (BookLevel(100.01, 1.0), BookLevel(100.05, 1.0))),
        received_at=received_at,
    )


def test_symmetric_mid_band_measures_signed_notional_without_a_trade_side() -> None:
    fact = build_orderbook_imbalance("btcusdt", _book(), as_of=BASE)

    assert fact.usable and fact.reason == REASON_OBSERVED
    assert fact.symbol == "BTCUSDT"
    assert fact.bid_notional > fact.ask_notional
    assert 0.0 < fact.imbalance <= 1.0
    assert fact.bid_levels == 2 and fact.ask_levels == 2
    assert fact.last_update_id == 7
    assert fact.available_at == BASE
    assert fact.fresh_until > BASE


def test_stale_or_one_sided_book_is_reasoned_not_zero_imbalance() -> None:
    stale = build_orderbook_imbalance(
        "BTCUSDT", _book(received_at=BASE - timedelta(minutes=1)), as_of=BASE
    )
    assert not stale.usable and stale.reason == REASON_STALE
    assert stale.imbalance is None
    assert stale.last_update_id == 7
    assert stale.received_at == BASE - timedelta(minutes=1)
    assert stale.fresh_until == BASE - timedelta(seconds=45)

    empty = build_orderbook_imbalance("BTCUSDT", _book(bids=()), as_of=BASE)
    assert not empty.usable and empty.reason == REASON_EMPTY_BOOK
    assert empty.bid_notional is None and empty.ask_notional is None


def test_invalid_non_positive_window_is_rejected() -> None:
    with pytest.raises(ValueError):
        build_orderbook_imbalance("BTCUSDT", _book(), as_of=BASE, window_bps=0.0)


def test_limit_truncated_band_is_reasoned_not_published_as_full_window() -> None:
    bids = tuple(BookLevel(99.99 - index * 0.0001, 1.0) for index in range(100))
    asks = tuple(BookLevel(100.01 + index * 0.0001, 1.0) for index in range(100))

    fact = build_orderbook_imbalance(
        "BTCUSDT", _book(bids=bids, asks=asks), as_of=BASE, requested_limit=100
    )

    assert not fact.usable and fact.reason == REASON_BAND_TRUNCATED
    assert fact.bid_levels == fact.ask_levels == fact.requested_limit == 100
    assert not fact.bid_band_covered and not fact.ask_band_covered
    assert fact.last_update_id == 7 and fact.received_at == BASE


def test_receive_clock_after_capture_is_typed_future_with_provenance() -> None:
    future = BASE + timedelta(microseconds=1)
    fact = build_orderbook_imbalance(
        "BTCUSDT", _book(received_at=future), as_of=BASE
    )

    assert not fact.usable and fact.reason == REASON_FUTURE
    assert fact.available_at == BASE
    assert fact.received_at == future and fact.last_update_id == 7


@pytest.mark.parametrize(
    "changes",
    (
        {"bid_notional": -1.0},
        {"ask_notional": -1.0},
        {"spread_bps": -1.0},
        {"fresh_until": BASE - timedelta(seconds=1)},
        {"bid_levels": True},
        {"last_update_id": True},
        {"bid_band_covered": False},
    ),
)
def test_usable_fact_rejects_physically_impossible_values(changes) -> None:
    valid = build_orderbook_imbalance("BTCUSDT", _book(), as_of=BASE)
    with pytest.raises(ValueError):
        replace(valid, **changes)
