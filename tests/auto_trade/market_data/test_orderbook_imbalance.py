"""D6 OBI fact: symmetric notional band, causal receive clock and typed abstention."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.market_data.models import BookLevel, OrderBookSnapshot
from auto_trade.market_data.orderbook_imbalance import (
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
    assert fact.reception_status.value == "delivered"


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


def _fine_tick_book(*, levels: int, tick: float = 0.1, mid: float = 110_000.0):
    """A BTC-shaped book: ``levels`` one-sided rows on a 0.1 tick around a six-figure mid.

    This is the geometry the census actually meets — the finest price grid in the universe at the
    highest price — and it is precisely the case where a LEVEL COUNT and the +-10bp PRICE band
    disagree.
    """
    half = tick / 2.0
    bids = tuple(BookLevel(mid - half - index * tick, 1.0) for index in range(levels))
    asks = tuple(BookLevel(mid + half + index * tick, 1.0) for index in range(levels))
    return _book(bids=bids, asks=asks)


def test_the_census_no_longer_excludes_fine_tick_symbols_by_construction() -> None:
    # D-1 REGRESSION LOCK. At a 0.1 tick and a 110k mid, 100 levels span ~10 USDT ~= 0.9bp — less
    # than a tenth of the +-10bp band — so EVERY BTC sample graded depth_band_truncated while
    # coarse-tick symbols graded observed. That is a symbol filter wearing a census's clothes.
    # The test states the defect as arithmetic on the request, not as an outcome, because the
    # outcome depends on how populated the live book is; what must never regress is the requested
    # depth being too small to reach the band even in the BEST case (every tick populated).
    from auto_trade.market_data.orderbook_imbalance import OBI_DEPTH_LIMIT, OBI_WINDOW_BPS

    mid, tick = 110_000.0, 0.1
    band_usdt = mid * OBI_WINDOW_BPS / 10_000.0
    best_case_reach_usdt = OBI_DEPTH_LIMIT * tick

    truncated_at_100 = build_orderbook_imbalance(
        "BTCUSDT",
        _fine_tick_book(levels=100, tick=tick, mid=mid),
        as_of=BASE,
        requested_limit=100,
    )
    assert truncated_at_100.reason == REASON_BAND_TRUNCATED  # the old tier, still unusable

    # The raise must be a real multiple of the old reach, not a cosmetic bump.
    assert best_case_reach_usdt >= 5.0 * (100 * tick)
    # ⚠️ HONEST BOUND: 500 x 0.1 = 50 USDT is still short of the 110 USDT band, so BTC can remain
    # truncated on a fully-populated book. That residual is asserted rather than hidden, so this
    # test tells the truth about what the fix did and did not buy.
    assert best_case_reach_usdt < band_usdt


def test_a_book_thinner_than_the_request_still_counts_as_covered() -> None:
    # The coverage predicate is "did we see the whole band OR the whole book" — raising the
    # request must not turn an exhausted (genuinely thin) book into a truncation.
    fact = build_orderbook_imbalance(
        "BTCUSDT",
        _fine_tick_book(levels=10, tick=0.1, mid=110_000.0),
        as_of=BASE,
        requested_limit=500,
    )
    assert fact.usable and fact.reason == REASON_OBSERVED
    assert fact.bid_band_covered and fact.ask_band_covered
    assert fact.requested_limit == 500


def test_the_fact_records_which_book_it_measured() -> None:
    """Provenance (2026-09-05 quant S3-3): ``source`` says REST photograph vs local diff-stream book vs
    no book — a consumer must never have to infer it from ``bid_levels > requested_limit``."""
    book = _fine_tick_book(levels=10, tick=0.1, mid=110_000.0)
    default = build_orderbook_imbalance("BTCUSDT", book, as_of=BASE, requested_limit=500)
    assert default.source == "rest_depth"
    assert default.book_kind == "partial_snapshot"
    assert default.sync_state == "snapshot_only"
    local = build_orderbook_imbalance(
        "BTCUSDT", book, as_of=BASE, requested_limit=500, source="local_book"
    )
    assert local.source == "local_book" and local.usable
    assert local.book_kind == "incremental_local_book"
    assert local.sync_state == "synced"
    # unavailable facts carry the same provenance (the truncated/stale reason is about the book
    # that WAS measured), and "none" is the only source a bookless fact may declare.
    from auto_trade.market_data.orderbook_imbalance import unavailable

    assert unavailable("BTCUSDT", BASE, "depth_fetch_failed", source="none").source == "none"
    assert unavailable("BTCUSDT", BASE, "depth_stale", book=book, source="local_book").source == "local_book"
    with pytest.raises(ValueError, match="source"):
        replace(default, source="websocket")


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
