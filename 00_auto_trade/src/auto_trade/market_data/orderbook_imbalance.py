"""D6 unbiased order-book imbalance census over scheduled scan depth snapshots."""

from __future__ import annotations

from datetime import datetime, timedelta
import math

from auto_trade.market_data.models import OrderBookImbalanceFact, OrderBookSnapshot
from auto_trade.market_data.quality import ReceptionStatus

OBI_FORMULA_VERSION = "symmetric_mid_notional_v1"
OBI_WINDOW_BPS = 10.0
OBI_MAX_AGE_SECONDS = 15.0
#: One-sided depth levels requested per census snapshot.
#:
#: WAS 100 until 2026-09-05 (D-1). 100 levels is a level COUNT, but the band below is a PRICE
#: distance, and the two only agree when the venue's tick is coarse relative to price. At a
#: BTCUSDT tick of 0.1 those 100 levels span ~10 USDT, i.e. ~1bp at a six-figure mark — far
#: short of the +-10bp band — so ``bid_band_covered``/``ask_band_covered`` (line ~111) failed and
#: every BTC sample graded ``depth_band_truncated`` while coarse-tick symbols (XRP/SOL) graded
#: ``observed``. That is not a measurement of the book, it is a SYMBOL FILTER: the census
#: systematically excluded exactly the symbols with the finest price grid.
#:
#: 500 is the next venue depth tier (Binance USD-M weight 10 vs 5 at 100; the six-symbol scan at
#: the 45s cadence spends ~60 weight/45s = ~80/min on depth against a 2400/min IP budget, so the
#: raise is ~3% of budget). The band definition and the ``usable`` predicate are UNCHANGED — only
#: how much book is asked for.
#:
#: ⚠️ NOT proven sufficient for BTC. 500 levels x 0.1 tick spans ~50 USDT ~= 4.5bp at a 110k mark,
#: still inside the +-10bp band, so a fully-populated BTC book can continue to grade truncated.
#: The fact records ``requested_limit`` and the two ``*_band_covered`` flags, so the residual is
#: MEASURABLE from the census itself rather than assumed away — read those before deciding whether
#: the next step is limit=1000 (weight 20) or a symbol-relative band.
OBI_DEPTH_LIMIT = 500

REASON_OBSERVED = "observed"
REASON_FETCH_FAILED = "depth_fetch_failed"
REASON_EMPTY_BOOK = "empty_or_one_sided_book"
REASON_RECEIVE_TIME_MISSING = "receive_time_missing"
REASON_FUTURE = "receive_time_in_future"
REASON_STALE = "depth_stale"
REASON_EMPTY_WINDOW = "empty_symmetric_band"
REASON_BAND_TRUNCATED = "depth_band_truncated"
REASON_DERIVATION_FAILED = "obi_derivation_failed"


def unavailable(
    symbol: str,
    available_at: datetime,
    reason: str,
    *,
    book: OrderBookSnapshot | None = None,
    max_age_seconds: float = OBI_MAX_AGE_SECONDS,
    requested_limit: int = OBI_DEPTH_LIMIT,
    bid_band_covered: bool = False,
    ask_band_covered: bool = False,
    source: str = "rest_depth",
    book_kind: str | None = None,
    sync_state: str | None = None,
    gap_count: int = 0,
    resync_count: int = 0,
    reception_status: ReceptionStatus | None = None,
) -> OrderBookImbalanceFact:
    received_at = None if book is None else book.received_at
    return OrderBookImbalanceFact(
        symbol=symbol,
        usable=False,
        reason=reason,
        formula_version=OBI_FORMULA_VERSION,
        window_bps=OBI_WINDOW_BPS,
        bid_notional=None,
        ask_notional=None,
        imbalance=None,
        spread_bps=None,
        bid_levels=0 if book is None else len(book.bids),
        ask_levels=0 if book is None else len(book.asks),
        last_update_id=None if book is None else book.last_update_id,
        received_at=received_at,
        available_at=available_at,
        fresh_until=(
            None
            if received_at is None
            else received_at + timedelta(seconds=max_age_seconds)
        ),
        requested_limit=requested_limit, source=source,
        bid_band_covered=bid_band_covered,
        ask_band_covered=ask_band_covered,
        book_kind=(
            book_kind
            if book_kind is not None
            else ("unavailable" if source == "none" else "partial_snapshot")
        ),
        sync_state=(
            sync_state
            if sync_state is not None
            else ("unavailable" if source == "none" else "snapshot_only")
        ),
        gap_count=gap_count,
        resync_count=resync_count,
        reception_status=(
            reception_status
            if reception_status is not None
            else (
                ReceptionStatus.MISSING
                if received_at is None
                else ReceptionStatus.DELIVERED
            )
        ),
    )


def build_orderbook_imbalance(
    symbol: str,
    book: OrderBookSnapshot,
    *,
    as_of: datetime,
    window_bps: float = OBI_WINDOW_BPS,
    max_age_seconds: float = OBI_MAX_AGE_SECONDS,
    requested_limit: int = OBI_DEPTH_LIMIT,
    source: str = "rest_depth",
    book_kind: str | None = None,
    sync_state: str | None = None,
    gap_count: int = 0,
    resync_count: int = 0,
) -> OrderBookImbalanceFact:
    """Measure bid-vs-ask notional in equal bps bands around the quoted mid."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    if not math.isfinite(window_bps) or window_bps <= 0.0:
        raise ValueError("window_bps must be finite and positive")
    if not math.isfinite(max_age_seconds) or max_age_seconds < 0.0:
        raise ValueError("max_age_seconds must be finite and non-negative")
    if (
        isinstance(requested_limit, bool)
        or not isinstance(requested_limit, int)
        or requested_limit <= 0
    ):
        raise ValueError("requested_limit must be a positive integer")
    if book.received_at is None:
        return unavailable(
            symbol, as_of, REASON_RECEIVE_TIME_MISSING, book=book, requested_limit=requested_limit, source=source,
            book_kind=book_kind, sync_state=sync_state, gap_count=gap_count, resync_count=resync_count,
        )
    if book.received_at > as_of:
        return unavailable(
            symbol, as_of, REASON_FUTURE, book=book, max_age_seconds=max_age_seconds,
            requested_limit=requested_limit, source=source
            , book_kind=book_kind, sync_state=sync_state, gap_count=gap_count, resync_count=resync_count
        )
    if (as_of - book.received_at).total_seconds() > max_age_seconds:
        return unavailable(
            symbol, as_of, REASON_STALE, book=book,
            max_age_seconds=max_age_seconds, requested_limit=requested_limit, source=source
            , book_kind=book_kind, sync_state=sync_state, gap_count=gap_count, resync_count=resync_count
        )
    if not book.bids or not book.asks:
        return unavailable(
            symbol, book.received_at, REASON_EMPTY_BOOK, book=book,
            max_age_seconds=max_age_seconds, requested_limit=requested_limit, source=source
            , book_kind=book_kind, sync_state=sync_state, gap_count=gap_count, resync_count=resync_count
        )
    best_bid = book.bids[0].price
    best_ask = book.asks[0].price
    mid = (best_bid + best_ask) / 2.0
    band_fraction = window_bps / 10000.0
    bid_floor = mid * (1.0 - band_fraction)
    ask_ceiling = mid * (1.0 + band_fraction)
    bid_band_covered = len(book.bids) < requested_limit or book.bids[-1].price <= bid_floor
    ask_band_covered = len(book.asks) < requested_limit or book.asks[-1].price >= ask_ceiling
    if not bid_band_covered or not ask_band_covered:
        return unavailable(
            symbol,
            book.received_at,
            REASON_BAND_TRUNCATED,
            book=book,
            max_age_seconds=max_age_seconds,
            requested_limit=requested_limit, source=source,
            bid_band_covered=bid_band_covered,
            ask_band_covered=ask_band_covered,
            book_kind=book_kind, sync_state=sync_state, gap_count=gap_count, resync_count=resync_count,
        )
    bids = tuple(level for level in book.bids if level.price >= bid_floor)
    asks = tuple(level for level in book.asks if level.price <= ask_ceiling)
    bid_notional = sum(level.price * level.quantity for level in bids)
    ask_notional = sum(level.price * level.quantity for level in asks)
    denominator = bid_notional + ask_notional
    if not bids or not asks or denominator <= 0.0:
        return unavailable(
            symbol,
            book.received_at,
            REASON_EMPTY_WINDOW,
            book=book,
            max_age_seconds=max_age_seconds,
            requested_limit=requested_limit, source=source,
            bid_band_covered=bid_band_covered,
            ask_band_covered=ask_band_covered,
            book_kind=book_kind, sync_state=sync_state, gap_count=gap_count, resync_count=resync_count,
        )
    return OrderBookImbalanceFact(
        symbol=symbol,
        usable=True,
        reason=REASON_OBSERVED,
        formula_version=OBI_FORMULA_VERSION,
        window_bps=window_bps,
        bid_notional=bid_notional,
        ask_notional=ask_notional,
        imbalance=(bid_notional - ask_notional) / denominator,
        spread_bps=(best_ask - best_bid) / mid * 10000.0,
        bid_levels=len(bids),
        ask_levels=len(asks),
        last_update_id=book.last_update_id,
        received_at=book.received_at,
        available_at=book.received_at,
        fresh_until=book.received_at + timedelta(seconds=max_age_seconds),
        requested_limit=requested_limit, source=source,
        bid_band_covered=bid_band_covered,
        ask_band_covered=ask_band_covered,
        book_kind=(
            book_kind
            if book_kind is not None
            else ("incremental_local_book" if source == "local_book" else "partial_snapshot")
        ),
        sync_state=(
            sync_state
            if sync_state is not None
            else ("synced" if source == "local_book" else "snapshot_only")
        ),
        gap_count=gap_count,
        resync_count=resync_count,
        reception_status=ReceptionStatus.DELIVERED,
    )


__all__ = [
    "OBI_DEPTH_LIMIT",
    "OBI_FORMULA_VERSION",
    "OBI_MAX_AGE_SECONDS",
    "OBI_WINDOW_BPS",
    "REASON_EMPTY_BOOK",
    "REASON_EMPTY_WINDOW",
    "REASON_FETCH_FAILED",
    "REASON_BAND_TRUNCATED",
    "REASON_DERIVATION_FAILED",
    "REASON_FUTURE",
    "REASON_OBSERVED",
    "REASON_RECEIVE_TIME_MISSING",
    "REASON_STALE",
    "build_orderbook_imbalance",
    "unavailable",
]
