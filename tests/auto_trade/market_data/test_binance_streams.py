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

from auto_trade.storage.market_data import (
    PublicMarketDataRequestBuilder,
    PublicRestRequest,
)
from auto_trade.market_data.models import (
    BookLevel,
    CandleBar,
    OrderBookSnapshot,
    Timeframe,
)
from auto_trade.market_data.orderbook import (
    MAX_BUFFERED_DEPTH_EVENTS,
    BookSyncState,
    DepthEvent,
    LocalOrderBook,
)
from auto_trade.market_data.orderbook_imbalance import (
    OBI_DEPTH_LIMIT,
    REASON_BAND_TRUNCATED,
    REASON_OBSERVED,
    build_orderbook_imbalance,
)
from auto_trade.market_data.quality import FieldQuality, ReceptionStatus
from auto_trade.market_data.source_fields import INDEX_PRICE_FIELD, PRODUCER_MARK_FIELD
from auto_trade.market_data.sources.base import CooldownRequired, TransportResponse
from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource
from auto_trade.market_data.sources.binance_streams import (
    BOOK_TICKER_PREFER_MAX_AGE_SECONDS,
    BOOK_TICKER_STREAM,
    DEPTH_STREAM,
    KLINE_STREAMS,
    LIVE_MID_PREFER_MAX_AGE_SECONDS,
    MARK_PREFER_MAX_AGE_SECONDS,
    MARK_STREAM,
    QUOTE_MID_BASIS,
    SILENT_STREAM_OBSERVATION_FLOOR_SECONDS,
    SNAPSHOT_MARK_BASIS,
    STREAM_SOURCE_NAME,
    SUBSCRIBED_STREAMS,
    LiveQuoteMid,
    MarketStreamCache,
    MarketStreamCollector,
    StreamBackedPublicSource,
    silence_window_seconds,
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


def _depth_frame() -> str:
    return json.dumps(
        {
            "stream": "btcusdt@depth@100ms",
            "data": {
                "e": "depthUpdate",
                "E": _ms(EVENT_AT),
                "s": "BTCUSDT",
                "U": 100,
                "u": 110,
                "pu": 99,
                "b": [["110000.0", "1.0"]],
                "a": [["110000.1", "1.0"]],
            },
        }
    )


def _collector(cache: MarketStreamCache) -> MarketStreamCollector:
    return MarketStreamCollector(
        ("BTCUSDT",), cache=cache, clock=lambda: (NOW, MONOTONIC)
    )


def _connected_collector(cache: MarketStreamCache) -> MarketStreamCollector:
    """A collector in the state ``_loop`` leaves it in right after a successful connect.

    ``_connected_monotonic`` / ``_subscribed`` are the two facts the silence judgment reads; the
    socket itself is never opened in a unit test.
    """
    collector = _collector(cache)
    collector._connected_monotonic = MONOTONIC
    collector._subscribed = SUBSCRIBED_STREAMS
    return collector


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


def test_stream_mark_is_crosscheck_only_and_rest_remains_authoritative() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(_mark_frame())
    source, _transport = _source(
        cache, monotonic=MONOTONIC + MARK_PREFER_MAX_AGE_SECONDS / 2.0
    )

    fields = source.premium_index_fields("BTCUSDT")

    assert fields[PRODUCER_MARK_FIELD].value == REST_MARK
    assert fields[PRODUCER_MARK_FIELD].meta.source != STREAM_SOURCE_NAME
    assert fields[PRODUCER_MARK_FIELD].meta.quality is FieldQuality.VALID
    assert fields[INDEX_PRICE_FIELD].value == REST_INDEX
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
    assert streamed.live_quote_mid("BTCUSDT") is None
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


def test_a_venue_cooldown_parks_every_resnapshot_until_retry_after_has_elapsed(
    monkeypatch,
) -> None:
    """429/418 on the weight-20 snapshot GET must back the WHOLE loop off (safety REFUTE S2-6),
    not be swallowed and re-fired on the 5s cadence per symbol."""
    import asyncio

    import auto_trade.market_data.sources.binance_streams as streams

    monkeypatch.setattr(streams, "_WATCH_INTERVAL_SECONDS", 0.0)
    cache = _live_cache()
    clock = {"monotonic": MONOTONIC}
    fetches: list[str] = []

    def fetcher(symbol: str, limit: int):
        fetches.append(symbol)
        raise CooldownRequired(
            status_code=429,
            retry_after_seconds=30.0,
            path="/fapi/v1/depth",
            received_time=NOW,
        )

    collector = MarketStreamCollector(
        ("BTCUSDT", "ETHUSDT"),
        cache=cache,
        clock=lambda: (NOW, clock["monotonic"]),
        depth_snapshot_fetcher=fetcher,
    )
    for symbol in ("BTCUSDT", "ETHUSDT"):
        cache.record_depth_event(symbol, _depth_event(100, 110, 99), received_at=NOW)
        cache.record_depth_event(symbol, _depth_event(111, 120, 110), received_at=NOW)
    assert cache.depth_snapshot_due("BTCUSDT", MONOTONIC)
    assert cache.depth_snapshot_due("ETHUSDT", MONOTONIC)

    async def drive() -> None:
        task = asyncio.ensure_future(collector._resync_loop())
        await asyncio.sleep(0.05)
        # One fetch hit the cooldown; the second symbol was NOT tried and nothing re-fires while
        # the venue's wait is running, however many loop passes elapse.
        assert fetches == ["BTCUSDT"]
        clock["monotonic"] = MONOTONIC + 31.0  # Retry-After (30s) elapsed
        await asyncio.sleep(0.05)
        assert len(fetches) >= 2  # resumed on its own once the wait was over
        collector.request_stop()
        await asyncio.wait_for(task, timeout=1.0)

    asyncio.run(drive())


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
    # ... and it is not delivery evidence either: the census counts OUR subscriptions only.
    assert cache.stream_deliveries() == {}


# ── (e) subscribed != delivered: silent-stream isolation (WS 2차, 2026-09-05) ────────────────────


def test_silence_window_is_derived_from_each_streams_own_cadence() -> None:
    """The property that stops a healthy 15m lane being unsubscribed on its way to the dead one."""
    assert silence_window_seconds(MARK_STREAM) == SILENT_STREAM_OBSERVATION_FLOOR_SECONDS
    assert silence_window_seconds(DEPTH_STREAM) == SILENT_STREAM_OBSERVATION_FLOOR_SECONDS
    # a 15m bar cannot be published more often than every 900s, so 300s of quiet proves nothing
    assert silence_window_seconds(KLINE_STREAMS[Timeframe.M15]) == 1800.0
    # an unrecognised name is never judged FASTER than a known event-driven one
    assert silence_window_seconds("someFutureStream") >= 300.0


def test_a_stream_that_delivers_nothing_is_judged_silent_after_its_own_window() -> None:
    cache = _live_cache()
    collector = _connected_collector(cache)
    # the measured shape on this host: the quote/depth lanes answer, mark/kline never do
    collector._ingest(_book_ticker_frame())
    collector._ingest(_depth_frame())
    cache.record_stream_delivery(
        BOOK_TICKER_STREAM,
        symbol="BTCUSDT",
        received_at=NOW,
        received_monotonic=MONOTONIC + 299.0,
    )
    cache.record_stream_delivery(
        DEPTH_STREAM,
        symbol="BTCUSDT",
        received_at=NOW,
        received_monotonic=MONOTONIC + 299.0,
    )

    assert collector.evaluate_silence(MONOTONIC + 1.0) == ()  # no window has elapsed yet

    newly = collector.evaluate_silence(
        MONOTONIC + silence_window_seconds(MARK_STREAM)
    )

    assert MARK_STREAM in newly
    assert KLINE_STREAMS[Timeframe.M1] in newly
    assert BOOK_TICKER_STREAM not in newly  # it delivered
    assert DEPTH_STREAM not in newly  # it delivered
    assert KLINE_STREAMS[Timeframe.M15] not in newly  # its own window is 30 minutes
    # one report per kind per run — the WARN must not repeat every census tick
    assert collector.evaluate_silence(MONOTONIC + 301.0) == ()


def test_a_slow_lane_is_judged_only_after_its_own_longer_window() -> None:
    cache = _live_cache()
    collector = _connected_collector(cache)

    ten_minutes = collector.evaluate_silence(MONOTONIC + 600.0)
    assert MARK_STREAM in ten_minutes
    assert KLINE_STREAMS[Timeframe.M15] not in ten_minutes

    assert KLINE_STREAMS[Timeframe.M15] in collector.evaluate_silence(MONOTONIC + 1800.0)


def test_the_next_connection_drops_the_silent_streams_from_the_url() -> None:
    cache = _live_cache()
    collector = _connected_collector(cache)
    collector._ingest(_book_ticker_frame())
    collector._ingest(_depth_frame())
    cache.record_stream_delivery(
        BOOK_TICKER_STREAM,
        symbol="BTCUSDT",
        received_at=NOW,
        received_monotonic=MONOTONIC + 1799.0,
    )
    cache.record_stream_delivery(
        DEPTH_STREAM,
        symbol="BTCUSDT",
        received_at=NOW,
        received_monotonic=MONOTONIC + 1799.0,
    )
    collector.evaluate_silence(MONOTONIC + 1800.0)

    active = collector._active_streams()
    assert BOOK_TICKER_STREAM in active and DEPTH_STREAM in active
    assert MARK_STREAM not in active
    assert KLINE_STREAMS[Timeframe.M1] not in active

    url = collector._build_url(active)
    assert "@bookTicker" in url and "@depth@100ms" in url
    assert "@markPrice@1s" not in url and "@kline_1m" not in url and "@kline_15m" not in url


def test_silence_can_never_empty_the_subscription() -> None:
    """A host that answers NOTHING is not helped by asking for nothing — re-ask for the full set."""
    cache = _live_cache()
    collector = _connected_collector(cache)
    collector.evaluate_silence(MONOTONIC + 1800.0)
    assert set(collector.silent_streams) == set(SUBSCRIBED_STREAMS)

    active = collector._active_streams()

    assert active == SUBSCRIBED_STREAMS
    assert collector.silent_streams == ()  # the judgment is dropped with the re-ask
    assert collector._build_url(active) == collector.url


def test_restarting_the_collector_re_asks_for_every_stream(monkeypatch) -> None:
    """The exclusion is a run-local judgment about a host/link, never a durable disable."""
    cache = _live_cache()
    collector = _connected_collector(cache)
    collector._ingest(_book_ticker_frame())
    collector.evaluate_silence(MONOTONIC + 600.0)
    assert MARK_STREAM in collector.silent_streams

    monkeypatch.setattr(collector, "_run", lambda: None)  # never open a socket in a unit test
    collector.start()
    collector.stop()

    assert collector.silent_streams == ()
    assert collector._active_streams() == SUBSCRIBED_STREAMS


def test_a_forming_kline_still_proves_its_subscription_is_alive() -> None:
    """Delivery is counted at INGEST: a frame refused by an admission rule still answered the ask."""
    cache = _live_cache()
    collector = _connected_collector(cache)

    collector._ingest(_kline_frame(closed=False, open_time=NOW - timedelta(minutes=1)))

    assert cache.closed_bars("BTCUSDT", Timeframe.M1) == ()  # refused by the closed-bar contract
    assert cache.stream_deliveries()[KLINE_STREAMS[Timeframe.M1]] == 1  # yet the lane is alive
    assert KLINE_STREAMS[Timeframe.M1] not in collector.evaluate_silence(MONOTONIC + 1.0)
    assert KLINE_STREAMS[Timeframe.M1] in collector.evaluate_silence(MONOTONIC + 1800.0)


def test_capability_census_distinguishes_connected_delivered_and_no_delivery() -> None:
    cache = _live_cache()
    collector = _connected_collector(cache)
    collector._ingest(_book_ticker_frame())

    initial = {(row.symbol, row.stream): row for row in collector.capability_census(
        available_at=NOW, monotonic_now=MONOTONIC + 1.0
    )}
    book = initial[("BTCUSDT", BOOK_TICKER_STREAM)]
    assert book.reception_status is ReceptionStatus.DELIVERED
    assert book.field_name == "book_ticker"
    assert book.market == "usdm_futures"
    assert book.transport == "websocket"
    assert book.available_at == NOW
    assert initial[("BTCUSDT", MARK_STREAM)].reception_status is ReceptionStatus.CONNECTED

    collector.evaluate_silence(MONOTONIC + silence_window_seconds(MARK_STREAM))
    final = {(row.symbol, row.stream): row for row in collector.capability_census(
        available_at=NOW + timedelta(minutes=5),
        monotonic_now=MONOTONIC + silence_window_seconds(MARK_STREAM),
    )}
    mark = final[("BTCUSDT", MARK_STREAM)]
    assert mark.reception_status is ReceptionStatus.NO_DELIVERY
    assert mark.isolated is True
    assert mark.authority == "crosscheck_only"


def test_one_symbols_delivery_keeps_the_stream_kind_subscribed_for_all_symbols() -> None:
    cache = _live_cache()
    collector = MarketStreamCollector(
        ("BTCUSDT", "ETHUSDT"), cache=cache, clock=lambda: (NOW, MONOTONIC)
    )
    collector._connected_monotonic = MONOTONIC
    collector._subscribed = SUBSCRIBED_STREAMS
    collector._ingest(_book_ticker_frame())
    cache.record_stream_delivery(
        BOOK_TICKER_STREAM,
        symbol="BTCUSDT",
        received_at=NOW,
        received_monotonic=MONOTONIC + 299.0,
    )

    newly = collector.evaluate_silence(MONOTONIC + 300.0)
    census = {
        (row.symbol, row.stream): row
        for row in collector.capability_census(
            available_at=NOW + timedelta(minutes=5),
            monotonic_now=MONOTONIC + 300.0,
        )
    }

    assert BOOK_TICKER_STREAM not in newly
    assert BOOK_TICKER_STREAM in collector._active_streams()
    assert census[("BTCUSDT", BOOK_TICKER_STREAM)].reception_status is ReceptionStatus.DELIVERED
    assert census[("ETHUSDT", BOOK_TICKER_STREAM)].reception_status is ReceptionStatus.NO_DELIVERY
    assert census[("ETHUSDT", BOOK_TICKER_STREAM)].isolated is False
    assert census[("ETHUSDT", BOOK_TICKER_STREAM)].deliveries == 0
    assert census[("ETHUSDT", BOOK_TICKER_STREAM)].last_received_at is None


def test_periodic_census_log_includes_every_symbol_stream_status(caplog) -> None:
    cache = _live_cache()
    collector = MarketStreamCollector(
        ("BTCUSDT", "ETHUSDT"), cache=cache, clock=lambda: (NOW, MONOTONIC)
    )
    collector._connected_monotonic = MONOTONIC
    collector._subscribed = SUBSCRIBED_STREAMS
    collector._ingest(_book_ticker_frame())
    cache.record_stream_delivery(
        BOOK_TICKER_STREAM,
        symbol="BTCUSDT",
        received_at=NOW,
        received_monotonic=MONOTONIC + 299.0,
    )

    with caplog.at_level("INFO", logger="auto_trade.market_data.sources.binance_streams"):
        collector._log_census(
            available_at=NOW + timedelta(minutes=5),
            monotonic_now=MONOTONIC + 300.0,
        )

    message = caplog.records[-1].message
    assert "capabilities=" in message
    assert "BTCUSDT:bookTicker=delivered" in message
    assert "ETHUSDT:bookTicker=no_delivery" in message


def test_a_reconnect_restarts_the_delivery_census() -> None:
    cache = _live_cache()
    collector = _connected_collector(cache)
    collector._ingest(_book_ticker_frame())
    assert cache.stream_deliveries() == {BOOK_TICKER_STREAM: 1}

    cache.mark_disconnected()
    cache.mark_connected(NOW)

    # one lucky earlier link must not make a permanently silent stream look alive forever
    assert cache.stream_deliveries() == {}
    collector._connected_monotonic = MONOTONIC + 10.0
    census = {
        (row.symbol, row.stream): row
        for row in collector.capability_census(
            available_at=NOW + timedelta(seconds=10),
            monotonic_now=MONOTONIC + 11.0,
        )
    }
    assert census[("BTCUSDT", BOOK_TICKER_STREAM)].reception_status is ReceptionStatus.CONNECTED
    assert census[("BTCUSDT", BOOK_TICKER_STREAM)].last_received_at is None


# ── (f) live quote mid: a sub-second TRADEABLE price, labelled, with no REST fallback ────────────


def test_live_quote_mid_serves_the_fresh_streamed_touch_without_spending_a_get() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(_book_ticker_frame())
    source, transport = _source(
        cache, monotonic=MONOTONIC + LIVE_MID_PREFER_MAX_AGE_SECONDS / 2.0
    )

    reading = source.live_quote_mid("BTCUSDT")

    assert reading is not None
    assert reading.mid == pytest.approx((110001.0 + 110001.1) / 2.0)
    assert reading.basis == QUOTE_MID_BASIS != SNAPSHOT_MARK_BASIS
    assert reading.received_time == NOW  # the honest availability instant of this knowledge
    assert reading.age_seconds == pytest.approx(LIVE_MID_PREFER_MAX_AGE_SECONDS / 2.0)
    assert transport.paths == []


def test_live_quote_mid_is_none_past_the_ceiling_and_never_falls_back_to_rest() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(_book_ticker_frame())
    source, transport = _source(
        cache, monotonic=MONOTONIC + LIVE_MID_PREFER_MAX_AGE_SECONDS + 1.0
    )

    assert source.live_quote_mid("BTCUSDT") is None
    # ``None`` means "nothing fresher than what you already hold", never "go fetch": a REST fallback
    # here would cost one GET per position per manage tick for a number the caller already has.
    assert transport.paths == []


def test_live_quote_mid_is_blind_on_a_disconnected_plane() -> None:
    cache = _live_cache()
    collector = _collector(cache)
    collector._ingest(_book_ticker_frame())
    cache.mark_disconnected()
    source, _transport = _source(cache)

    assert source.live_quote_mid("BTCUSDT") is None


def test_a_live_quote_mid_cannot_be_built_without_its_definition_label() -> None:
    """The label is the type's reason to exist — a mark-labelled mid would be the silent swap."""
    with pytest.raises(ValueError):
        LiveQuoteMid(
            symbol="BTCUSDT",
            mid=110_000.0,
            basis=SNAPSHOT_MARK_BASIS,
            event_time=EVENT_AT,
            received_time=NOW,
            age_seconds=0.1,
        )
    with pytest.raises(ValueError):
        LiveQuoteMid(
            symbol="BTCUSDT",
            mid=0.0,
            basis=QUOTE_MID_BASIS,
            event_time=EVENT_AT,
            received_time=NOW,
            age_seconds=0.1,
        )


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
