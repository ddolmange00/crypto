"""관측 밀도 슬라이스 — public stream plane: lookahead, freshness fallback, book resync, policy.

The locks here are the four properties that make this plane safe to run beside a live paper-shadow
runtime: (a) an UNCLOSED bar can never enter the closed-bar cache, (b) every preferring read falls
back to the REST producer byte-identically when the plane is dead/stale, (c) a diff-sequence gap
leaves the local book unusable until it is re-spliced (blind is never measured), and (d) the URL
carries only allowlisted public streams — no credential, no signature, no account surface.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Tuple
from urllib.parse import urlsplit

import pytest

from auto_trade.infra.market_data import (
    PublicMarketDataRequestBuilder,
    PublicRestRequest,
)
from auto_trade.observe.models import (
    BookLevel,
    CandleBar,
    OrderBookSnapshot,
    Timeframe,
)
from auto_trade.observe.orderbook import (
    MAX_BUFFERED_DEPTH_EVENTS,
    BookSyncState,
    DepthEvent,
    LocalOrderBook,
)
from auto_trade.observe.orderbook_imbalance import (
    OBI_DEPTH_LIMIT,
    REASON_BAND_TRUNCATED,
    REASON_OBSERVED,
    build_orderbook_imbalance,
)
from auto_trade.observe.quality import FieldQuality
from auto_trade.observe.source_fields import INDEX_PRICE_FIELD, PRODUCER_MARK_FIELD
from auto_trade.observe.sources.base import TransportResponse
from auto_trade.observe.sources.binance_rest import BinancePublicRestSource
from auto_trade.observe.sources.binance_streams import (
    BOOK_TICKER_PREFER_MAX_AGE_SECONDS,
    KLINE_STREAMS,
    MARK_PREFER_MAX_AGE_SECONDS,
    STREAM_SOURCE_NAME,
    MarketStreamCache,
    MarketStreamCollector,
    StreamBackedPublicSource,
)

NOW = datetime(2026, 9, 5, 12, 0, 0, tzinfo=timezone.utc)
EVENT_AT = NOW - timedelta(seconds=0.5)
MONOTONIC = 1_000.0

PREMIUM_PATH = "/fapi/v1/premiumIndex"
BOOK_TICKER_PATH = "/fapi/v1/ticker/bookTicker"
KLINES_PATH = "/fapi/v1/klines"

REST_MARK = 110_000.0
REST_INDEX = 109_990.0
STREAM_MARK = 110_123.4
STREAM_INDEX = 110_100.0


class StubTransport:
    """Injected fake transport: path -> canned response, records every request path."""

    def __init__(self, bodies: Dict[str, str]) -> None:
        self._bodies = bodies
        self.paths: List[str] = []

    def fetch(self, request: PublicRestRequest) -> TransportResponse:
        path = urlsplit(request.url).path
        self.paths.append(path)
        return TransportResponse(
            status_code=200,
            body=self._bodies[path],
            headers=(),
            received_time=NOW,
            received_monotonic=MONOTONIC,
        )


def _ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def _bodies() -> Dict[str, str]:
    return {
        PREMIUM_PATH: json.dumps(
            {
                "symbol": "BTCUSDT",
                "markPrice": f"{REST_MARK}",
                "indexPrice": f"{REST_INDEX}",
                "lastFundingRate": "0.00010000",
                "time": _ms(EVENT_AT),
            }
        ),
        BOOK_TICKER_PATH: json.dumps(
            {
                "symbol": "BTCUSDT",
                "bidPrice": "110000.0",
                "bidQty": "1.5",
                "askPrice": "110000.1",
                "askQty": "2.5",
                "time": _ms(EVENT_AT),
            }
        ),
        KLINES_PATH: json.dumps(
            [
                [
                    _ms(NOW - timedelta(minutes=2)),
                    "100.0",
                    "110.0",
                    "90.0",
                    "105.0",
                    "12.0",
                ],
                [
                    _ms(NOW - timedelta(minutes=1)),
                    "105.0",
                    "115.0",
                    "95.0",
                    "111.0",
                    "8.0",
                ],
            ]
        ),
    }


def _source(cache: MarketStreamCache, *, monotonic: float = MONOTONIC):
    transport = StubTransport(_bodies())
    source = StreamBackedPublicSource(
        transport, cache=cache, monotonic=lambda: monotonic
    )
    return source, transport


def _rest_source():
    transport = StubTransport(_bodies())
    return (
        BinancePublicRestSource(transport, monotonic=lambda: MONOTONIC),
        transport,
    )


def _live_cache() -> MarketStreamCache:
    cache = MarketStreamCache()
    cache.mark_connected(NOW)
    return cache


def _mark_frame(mark: float = STREAM_MARK, index: float = STREAM_INDEX) -> str:
    return json.dumps(
        {
            "stream": "btcusdt@markPrice@1s",
            "data": {
                "e": "markPriceUpdate",
                "E": _ms(EVENT_AT),
                "s": "BTCUSDT",
                "p": f"{mark}",
                "i": f"{index}",
                "r": "0.00010000",
            },
        }
    )


def _kline_frame(*, closed: bool, open_time: datetime, close: str = "111.0") -> str:
    return json.dumps(
        {
            "stream": "btcusdt@kline_1m",
            "data": {
                "e": "kline",
                "E": _ms(EVENT_AT),
                "s": "BTCUSDT",
                "k": {
                    "t": _ms(open_time),
                    "i": "1m",
                    "o": "105.0",
                    "h": "115.0",
                    "l": "95.0",
                    "c": close,
                    "v": "8.0",
                    "x": closed,
                },
            },
        }
    )


def _book_ticker_frame(bid: str = "110001.0", ask: str = "110001.1") -> str:
    return json.dumps(
        {
            "stream": "btcusdt@bookTicker",
            "data": {
                "e": "bookTicker",
                "E": _ms(EVENT_AT),
                "s": "BTCUSDT",
                "b": bid,
                "B": "3.0",
                "a": ask,
                "A": "4.0",
            },
        }
    )


def _collector(cache: MarketStreamCache) -> MarketStreamCollector:
    return MarketStreamCollector(
        ("BTCUSDT",), cache=cache, clock=lambda: (NOW, MONOTONIC)
    )


# ── (a) lookahead 0: only a venue-CONFIRMED bar may enter the cache ─────────────────────────────


def test_forming_kline_is_never_admitted_to_the_closed_bar_cache() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    open_time = NOW - timedelta(minutes=1)

    collector._ingest(_kline_frame(closed=False, open_time=open_time))
    assert cache.closed_bars("BTCUSDT", Timeframe.M1) == ()

    collector._ingest(_kline_frame(closed=True, open_time=open_time))
    bars = cache.closed_bars("BTCUSDT", Timeframe.M1)
    assert len(bars) == 1
    assert bars[0].bar.open_time == open_time
    assert bars[0].bar.close_time == open_time + timedelta(minutes=1)
    # the confirmation lag is the measurement this slice exists to produce
    assert bars[0].confirmation_lag_seconds == pytest.approx(0.0, abs=1.0)


def test_kline_confirmation_whose_close_is_still_in_the_future_is_refused() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    # A bar flagged closed whose close_time sits past the receive clock cannot be a closed bar.
    collector._ingest(_kline_frame(closed=True, open_time=NOW))
    assert cache.closed_bars("BTCUSDT", Timeframe.M1) == ()


def test_closed_bar_mismatch_keeps_the_rest_series_and_warns(caplog) -> None:
    cache = _live_cache()
    collector = _collector(cache)
    open_time = NOW - timedelta(minutes=1)
    # The streamed close (112.0) disagrees with the fetched one (111.0). It stays INSIDE the bar's
    # high/low so the mismatch is a genuine data disagreement, not a rejected malformed bar.
    collector._ingest(_kline_frame(closed=True, open_time=open_time, close="112.0"))
    source, _transport = _source(cache)

    with caplog.at_level("WARNING"):
        series, _received = source.klines_with_received_time(
            "BTCUSDT", Timeframe.M1, 2
        )

    assert series[-1].close == 111.0  # REST wins, always, in this stage
    assert any("closed-bar mismatch" in record.message for record in caplog.records)


# ── (b) freshness preference with a byte-identical REST fallback ────────────────────────────────


def test_fresh_stream_mark_overlays_the_rest_premium_index_fields() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(_mark_frame())
    source, _transport = _source(
        cache, monotonic=MONOTONIC + MARK_PREFER_MAX_AGE_SECONDS / 2.0
    )

    fields = source.premium_index_fields("BTCUSDT")

    assert fields[PRODUCER_MARK_FIELD].value == STREAM_MARK
    assert fields[PRODUCER_MARK_FIELD].meta.source == STREAM_SOURCE_NAME
    assert fields[PRODUCER_MARK_FIELD].meta.quality is FieldQuality.VALID
    assert fields[INDEX_PRICE_FIELD].value == STREAM_INDEX
    # funding is deliberately NOT overlaid — it stays the REST reading
    assert fields["funding_rate"].meta.source != STREAM_SOURCE_NAME


def test_stale_stream_mark_falls_back_to_the_rest_reading() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(_mark_frame())
    source, _transport = _source(
        cache, monotonic=MONOTONIC + MARK_PREFER_MAX_AGE_SECONDS + 1.0
    )

    fields = source.premium_index_fields("BTCUSDT")

    assert fields[PRODUCER_MARK_FIELD].value == REST_MARK
    assert fields[PRODUCER_MARK_FIELD].meta.source != STREAM_SOURCE_NAME


def test_disconnected_plane_is_blind_not_quiet() -> None:
    """A cached-but-disconnected plane must not serve its last values as if they were live."""
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(_mark_frame())
    collector._ingest(_book_ticker_frame())
    cache.mark_disconnected()
    source, _transport = _source(cache)

    assert source.premium_index_fields("BTCUSDT")[PRODUCER_MARK_FIELD].value == REST_MARK
    assert source.book_ticker("BTCUSDT").bid_price == 110000.0


def test_fresh_stream_quote_pre_empts_the_book_ticker_get() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(_book_ticker_frame())
    source, transport = _source(
        cache, monotonic=MONOTONIC + BOOK_TICKER_PREFER_MAX_AGE_SECONDS / 2.0
    )

    quote = source.book_ticker("BTCUSDT")

    assert quote.bid_price == 110001.0 and quote.ask_price == 110001.1
    assert BOOK_TICKER_PATH not in transport.paths  # no GET was spent

    stale, stale_transport = _source(
        cache, monotonic=MONOTONIC + BOOK_TICKER_PREFER_MAX_AGE_SECONDS + 1.0
    )
    assert stale.book_ticker("BTCUSDT").bid_price == 110000.0
    assert BOOK_TICKER_PATH in stale_transport.paths


def test_dead_collector_leaves_every_read_byte_identical_to_the_rest_source() -> None:
    """The whole fail-soft claim in one assertion: an empty plane == the pre-stream build."""
    streamed, streamed_transport = _source(MarketStreamCache())
    rest, rest_transport = _rest_source()

    assert streamed.premium_index_fields("BTCUSDT") == rest.premium_index_fields(
        "BTCUSDT"
    )
    assert streamed.book_ticker("BTCUSDT") == rest.book_ticker("BTCUSDT")
    assert streamed.klines_with_received_time(
        "BTCUSDT", Timeframe.M1, 2
    ) == rest.klines_with_received_time("BTCUSDT", Timeframe.M1, 2)
    assert streamed.local_book_census("BTCUSDT") is None
    assert streamed_transport.paths == rest_transport.paths


# ── (c) local order book: splice, gap, resync, census ───────────────────────────────────────────


def _levels(best: float, *, count: int, step: float, up: bool) -> Tuple[Tuple[float, float], ...]:
    direction = 1.0 if up else -1.0
    return tuple(
        (round(best + direction * index * step, 1), 1.0) for index in range(count)
    )


def _depth_event(
    first: int, final: int, previous: int, *, bids=(), asks=()
) -> DepthEvent:
    return DepthEvent(
        first_update_id=first,
        final_update_id=final,
        previous_final_update_id=previous,
        bids=bids,
        asks=asks,
        event_time=EVENT_AT,
    )


def _snapshot(*, last_update_id: int, levels: int) -> OrderBookSnapshot:
    return OrderBookSnapshot(
        last_update_id=last_update_id,
        bids=tuple(
            BookLevel(price, quantity)
            for price, quantity in _levels(110_000.0, count=levels, step=0.1, up=False)
        ),
        asks=tuple(
            BookLevel(price, quantity)
            for price, quantity in _levels(110_000.1, count=levels, step=0.1, up=True)
        ),
        received_at=NOW,
    )


def _synchronize(cache: MarketStreamCache, *, levels: int) -> None:
    cache.record_depth_event("BTCUSDT", _depth_event(100, 110, 99), received_at=NOW)
    cache.record_depth_event("BTCUSDT", _depth_event(111, 120, 110), received_at=NOW)
    assert cache.depth_snapshot_due("BTCUSDT", MONOTONIC)
    assert cache.apply_depth_snapshot(
        "BTCUSDT", _snapshot(last_update_id=105, levels=levels)
    )


def test_local_book_census_is_none_until_the_snapshot_is_spliced() -> None:
    cache = _live_cache()
    cache.record_depth_event("BTCUSDT", _depth_event(100, 110, 99), received_at=NOW)
    assert cache.local_book_census("BTCUSDT") is None

    _synchronize(cache, levels=10)
    census = cache.local_book_census("BTCUSDT")
    assert census is not None
    assert census.received_at == NOW  # the census grades staleness, so it needs a receipt


def test_sequence_gap_unsyncs_the_book_and_schedules_a_resnapshot() -> None:
    cache = _live_cache()
    _synchronize(cache, levels=10)

    # pu(999) does not continue from the book's last update id -> gap
    cache.record_depth_event("BTCUSDT", _depth_event(200, 210, 999), received_at=NOW)
    assert cache.local_book_census("BTCUSDT") is None

    cache.record_depth_event("BTCUSDT", _depth_event(300, 310, 299), received_at=NOW)
    cache.record_depth_event("BTCUSDT", _depth_event(311, 320, 310), received_at=NOW)
    assert cache.depth_snapshot_due(
        "BTCUSDT", MONOTONIC + 60.0
    )  # spacing interval elapsed
    assert cache.apply_depth_snapshot(
        "BTCUSDT", _snapshot(last_update_id=305, levels=10)
    )
    assert cache.local_book_census("BTCUSDT") is not None


def test_resnapshot_attempts_are_rate_limited_per_symbol() -> None:
    cache = _live_cache()
    cache.record_depth_event("BTCUSDT", _depth_event(100, 110, 99), received_at=NOW)
    cache.record_depth_event("BTCUSDT", _depth_event(111, 120, 110), received_at=NOW)

    assert cache.depth_snapshot_due("BTCUSDT", MONOTONIC)
    cache.note_depth_snapshot_attempt("BTCUSDT", MONOTONIC)
    assert not cache.depth_snapshot_due("BTCUSDT", MONOTONIC + 1.0)
    assert cache.depth_snapshot_due("BTCUSDT", MONOTONIC + 30.0)


def test_disconnect_drops_every_local_book() -> None:
    cache = _live_cache()
    _synchronize(cache, levels=10)
    cache.mark_disconnected()
    assert cache.local_book_census("BTCUSDT") is None


def test_pre_sync_depth_buffer_is_bounded() -> None:
    book = LocalOrderBook()
    for index in range(1, MAX_BUFFERED_DEPTH_EVENTS + 500):
        book.buffer(_depth_event(index * 10, index * 10 + 9, index * 10 - 1))
    assert book.state is BookSyncState.BUFFERING
    assert book.buffered_events == MAX_BUFFERED_DEPTH_EVENTS


def test_local_book_covers_the_census_band_where_a_500_level_get_truncates() -> None:
    """The defect this slice removes: a level COUNT cannot buy a price DISTANCE on a fine tick."""
    truncated = _snapshot(last_update_id=1, levels=OBI_DEPTH_LIMIT)
    rest_fact = build_orderbook_imbalance(
        "BTCUSDT", truncated, as_of=NOW, requested_limit=OBI_DEPTH_LIMIT
    )
    assert rest_fact.usable is False
    assert rest_fact.reason == REASON_BAND_TRUNCATED

    cache = _live_cache()
    # the diff stream keeps adding levels far from the touch, so the local book outgrows the tier
    _synchronize(cache, levels=1_500)
    census = cache.local_book_census("BTCUSDT")
    assert census is not None
    local_fact = build_orderbook_imbalance(
        "BTCUSDT", census, as_of=NOW, requested_limit=OBI_DEPTH_LIMIT
    )
    assert local_fact.usable is True
    assert local_fact.reason == REASON_OBSERVED
    assert local_fact.bid_band_covered and local_fact.ask_band_covered
    assert local_fact.window_bps == rest_fact.window_bps  # band definition unchanged


# ── (d) policy: public streams only, one validated assembly site ────────────────────────────────


def test_collector_url_carries_only_allowlisted_public_streams() -> None:
    collector = MarketStreamCollector(
        ("BTCUSDT", "ETHUSDT"), cache=MarketStreamCache(), clock=lambda: (NOW, MONOTONIC)
    )
    url = collector.url

    assert url.startswith("wss://fstream.binance.com/stream?streams=")
    for symbol in ("btcusdt", "ethusdt"):
        assert f"{symbol}@markPrice@1s" in url
        assert f"{symbol}@bookTicker" in url
        assert f"{symbol}@depth@100ms" in url
        for stream in KLINE_STREAMS.values():
            assert f"{symbol}@{stream}" in url
    lowered = url.lower()
    for forbidden in (
        "listenkey",
        "signature",
        "apikey",
        "api_key",
        "/order",
        "/account",
        "userdata",
    ):
        assert forbidden not in lowered


def test_collector_refuses_a_non_public_stream_host() -> None:
    with pytest.raises(ValueError):
        MarketStreamCollector(
            ("BTCUSDT",),
            cache=MarketStreamCache(),
            clock=lambda: (NOW, MONOTONIC),
            websocket_base_url="wss://stream.binancefuture.com",
        )


def test_combined_stream_builder_rejects_unlisted_streams_and_duplicates() -> None:
    builder = PublicMarketDataRequestBuilder.binance_usdm()
    with pytest.raises(ValueError):
        builder.combined_websocket((("BTCUSDT", "userData"),))
    with pytest.raises(ValueError):
        builder.combined_websocket((("BTCUSDT", "bookTicker"), ("BTCUSDT", "bookTicker")))
    with pytest.raises(ValueError):
        builder.combined_websocket(())
    request = builder.combined_websocket(
        (("BTCUSDT", "bookTicker"), ("ETHUSDT", "depth@100ms"))
    )
    assert request.stream_name == "btcusdt@bookTicker/ethusdt@depth@100ms"


def test_foreign_symbol_frames_are_ignored() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    frame = json.loads(_mark_frame())
    frame["data"]["s"] = "DOGEUSDT"
    collector._ingest(json.dumps(frame))
    assert cache.read_mark(
        "DOGEUSDT", monotonic_now=MONOTONIC, max_age_seconds=MARK_PREFER_MAX_AGE_SECONDS
    ) is None


def test_malformed_frames_never_raise() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    for message in ("not json", "{}", json.dumps({"data": {"e": "kline"}})):
        collector._ingest(message)
    assert cache.health().mark_symbols == 0


def test_health_reports_liveness_and_book_state() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(_mark_frame())
    _synchronize(cache, levels=10)

    health = cache.health()
    assert health.connected is True
    assert health.mark_symbols == 1
    assert health.synced_books == ("BTCUSDT",)
    assert health.unsynced_books == ()


def test_confirmed_bar_carries_the_six_core_fields_only() -> None:
    """Stage 1 keeps the streamed bar minimal on purpose — it only ever cross-checks REST."""
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(
        _kline_frame(closed=True, open_time=NOW - timedelta(minutes=1))
    )
    bar: CandleBar = cache.closed_bars("BTCUSDT", Timeframe.M1)[0].bar
    assert bar.quote_volume is None
    assert bar.trade_count is None
    assert bar.taker_buy_volume is None
    assert bar.taker_buy_quote_volume is None
