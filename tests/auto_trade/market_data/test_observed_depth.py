"""Passive depth reuse preserves actual receipts without adding a request surface."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import json
import threading

import pytest

from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource, DEPTH_PATH
from auto_trade.market_data.sources.binance_streams import MarketStreamCache
from tests.auto_trade.market_data.test_binance_rest import RecordingTransport, _response, RECEIVED_AT
from tests.auto_trade.market_data.test_binance_streams import (
    NOW, _depth_event, _live_cache, _source, _synchronize,
)


def _wire(update_id=7):
    return json.dumps({"lastUpdateId": update_id, "bids": [["100", "5"]],
                       "asks": [["101", "5"]]})


def test_observed_depth_retains_only_valid_returns_per_symbol_without_fetching():
    transport = RecordingTransport({DEPTH_PATH: _response(_wire())})
    source = BinancePublicRestSource(transport)
    assert source.observed_depth("BTCUSDT") is None
    assert not transport.requests
    first = source.depth("BTCUSDT", 5)
    for _ in range(3):
        assert source.observed_depth("BTCUSDT") is first
        assert source.observed_depth("ETHUSDT") is None
    assert len(transport.requests) == 1
    later = RECEIVED_AT + timedelta(seconds=10)
    transport.responses[DEPTH_PATH] = replace(_response(_wire(8)), received_time=later)
    second = source.depth("BTCUSDT", 5)
    assert second.received_at == later and source.observed_depth("BTCUSDT") is second
    assert first.received_at == RECEIVED_AT
    assert len(transport.requests) == 2  # execution depth still always fetches
    transport.responses[DEPTH_PATH] = replace(_response('{}'), received_time=later + timedelta(seconds=5))
    with pytest.raises(ValueError):
        source.depth("BTCUSDT", 5)
    assert source.observed_depth("BTCUSDT") is second  # failed reads cannot freshen evidence
    with pytest.raises(ValueError):
        source.observed_depth("btcusdt")
    assert len(transport.requests) == 3


def test_late_thread_completion_does_not_rewind_the_retained_receipt():
    entered, release = threading.Event(), threading.Event()
    old = _response(_wire(7))
    new = replace(_response(_wire(8)), received_time=RECEIVED_AT + timedelta(seconds=1))

    class Transport:
        def fetch(self, request):
            if not entered.is_set():
                entered.set()
                assert release.wait(5), "test did not release the older response"
                return old
            return new

    source = BinancePublicRestSource(Transport())
    with ThreadPoolExecutor(max_workers=2) as pool:
        older = pool.submit(source.depth, "BTCUSDT", 5)
        try:
            assert entered.wait(5)
            newer = pool.submit(source.depth, "BTCUSDT", 5).result(timeout=5)
            assert source.observed_depth("BTCUSDT") is newer
        finally:
            release.set()
        assert older.result(timeout=5).received_at == old.received_time
    assert source.observed_depth("BTCUSDT") is newer


@pytest.mark.parametrize("rest_seconds", [-1, 0, 1])
def test_stream_accessor_chooses_latest_receipt_without_changing_d6(rest_seconds, monkeypatch):
    cache = _live_cache()
    source, transport = _source(cache)
    transport._bodies[DEPTH_PATH] = _wire()
    fetch = transport.fetch
    monkeypatch.setattr(transport, "fetch", lambda request: replace(
        fetch(request), received_time=NOW + timedelta(seconds=rest_seconds)))
    assert source.observed_depth("BTCUSDT") is None
    rest = source.rest_depth("BTCUSDT", 5)
    assert source.local_book_census("BTCUSDT") is None  # no REST-to-D6 promotion
    assert source.observed_depth("BTCUSDT") is rest
    _synchronize(cache, levels=10)
    census = source.local_book_census("BTCUSDT")
    chosen = source.observed_depth("BTCUSDT")
    assert chosen == (rest if rest_seconds > 0 else census)
    assert source.local_book_census("BTCUSDT") == census
    # A sequence gap invalidates stream evidence; the original REST receipt remains independent.
    cache.record_depth_event("BTCUSDT", _depth_event(200, 210, 999), received_at=NOW)
    assert source.local_book_census("BTCUSDT") is None
    assert source.observed_depth("BTCUSDT") is rest
    assert source.observed_depth("ETHUSDT") is None
    assert transport.paths == [DEPTH_PATH]


def test_empty_stream_accessor_does_not_fetch_or_create_a_book():
    source, transport = _source(MarketStreamCache())
    assert source.observed_depth("BTCUSDT") is None
    assert source.local_book_census("BTCUSDT") is None
    assert transport.paths == []
