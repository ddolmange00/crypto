"""``klines_range`` production fetch path (2026-07-27 gap back-fill).

The exit lane's back-fill was stubbed at the port boundary in every lane test, so nothing
exercised the real paging/window/fail-closed mechanics — the safety-lens S2 this file closes.
A range-aware fake transport answers ``/fapi/v1/klines`` from a synthetic contiguous grid, so
paging, the ``endTime`` window filter, the bar-containing-``startTime`` drop, whole-response
failures, 429 cooldown, and the page cap are all pinned against the REAL source method.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlsplit

import pytest

from auto_trade.market_data.models import Timeframe, timeframe_seconds
from auto_trade.market_data.sources import binance_rest
from auto_trade.market_data.sources.base import CooldownRequired, TransportResponse
from auto_trade.market_data.sources.binance_rest import (
    KLINES_PATH,
    BinancePublicRestSource,
)

_BASE = datetime(2026, 7, 26, 0, 0, tzinfo=timezone.utc)
_M3 = timedelta(minutes=3)


def _row(open_time: datetime) -> list:
    open_ms = int(open_time.timestamp() * 1000)
    return [open_ms, "100.0", "101.0", "99.0", "100.5", "1.0"]


class _RangeTransport:
    """Serves a contiguous M3 grid from ``grid_start``; per-call behaviors are programmable.

    Mirrors the venue contract the source assumes: rows whose OPEN time lies in
    [startTime, endTime] (inclusive), capped at ``limit`` — including the row of the bar that
    merely CONTAINS ``startTime`` when startTime is mid-bar.
    """

    def __init__(
        self,
        *,
        grid_start: datetime,
        grid_bars: int,
        fail_on_call: int | None = None,
        cooldown_on_call: int | None = None,
        empty_on_call: int | None = None,
    ) -> None:
        self.grid = [grid_start + index * _M3 for index in range(grid_bars)]
        self.fail_on_call = fail_on_call
        self.cooldown_on_call = cooldown_on_call
        self.empty_on_call = empty_on_call
        self.calls: list[dict] = []

    def fetch(self, request) -> TransportResponse:
        split = urlsplit(request.url)
        assert split.path == KLINES_PATH
        query = dict(parse_qsl(split.query))
        self.calls.append(query)
        call_index = len(self.calls)
        received = self.grid[-1] + timedelta(hours=1)
        if self.fail_on_call == call_index:
            return TransportResponse(500, "", (), received, 1.0)
        if self.cooldown_on_call == call_index:
            return TransportResponse(429, "", (("Retry-After", "7"),), received, 1.0)
        if self.empty_on_call == call_index:
            return TransportResponse(200, "[]", (), received, 1.0)
        start_ms = int(query["startTime"])
        end_ms = int(query["endTime"])
        limit = int(query["limit"])
        interval_ms = timeframe_seconds(Timeframe(query["interval"])) * 1000
        rows = []
        for open_time in self.grid:
            open_ms = int(open_time.timestamp() * 1000)
            # Venue semantics assumed by the source: OPEN-time window, and the bar CONTAINING
            # startTime is returned too (its open precedes startTime but its span covers it).
            if open_ms + interval_ms > start_ms and open_ms <= end_ms:
                rows.append(_row(open_time))
            if len(rows) >= limit:
                break
        return TransportResponse(200, json.dumps(rows), (), received, 1.0)


def _source(transport) -> BinancePublicRestSource:
    return BinancePublicRestSource(transport=transport)


def test_range_returns_exactly_the_grid_slice_dropping_the_containing_bar() -> None:
    transport = _RangeTransport(grid_start=_BASE - 2 * _M3, grid_bars=40)
    # startTime mid-bar: the venue returns the bar CONTAINING it — the source must drop it and
    # start at the first bar opening at/after the requested start.
    start = _BASE + timedelta(seconds=30)
    end = _BASE + 5 * _M3
    bars = _source(transport).klines_range("BTCUSDT", Timeframe.M3, start, end)
    assert [bar.open_time for bar in bars] == [_BASE + index * _M3 for index in (1, 2, 3, 4)]
    assert all(bar.close_time == bar.open_time + _M3 for bar in bars)


def test_range_pages_stitch_contiguously(monkeypatch) -> None:
    monkeypatch.setattr(binance_rest, "_KLINES_RANGE_PAGE_LIMIT", 2)
    transport = _RangeTransport(grid_start=_BASE, grid_bars=40)
    end = _BASE + 5 * _M3
    bars = _source(transport).klines_range("BTCUSDT", Timeframe.M3, _BASE, end)
    assert [bar.open_time for bar in bars] == [_BASE + index * _M3 for index in range(5)]
    # 3 pages (2+2+1), each resuming exactly at the previous page's last close.
    assert len(transport.calls) == 3
    starts = [int(call["startTime"]) for call in transport.calls]
    assert starts == [
        int(_BASE.timestamp() * 1000),
        int((_BASE + 2 * _M3).timestamp() * 1000),
        int((_BASE + 4 * _M3).timestamp() * 1000),
    ]


def test_range_page_failure_raises_instead_of_partial(monkeypatch) -> None:
    monkeypatch.setattr(binance_rest, "_KLINES_RANGE_PAGE_LIMIT", 2)
    transport = _RangeTransport(grid_start=_BASE, grid_bars=40, fail_on_call=2)
    with pytest.raises(ValueError, match="klines range fetch failed"):
        _source(transport).klines_range("BTCUSDT", Timeframe.M3, _BASE, _BASE + 5 * _M3)


def test_range_cooldown_propagates_as_cooldown_required() -> None:
    transport = _RangeTransport(grid_start=_BASE, grid_bars=10, cooldown_on_call=1)
    with pytest.raises(CooldownRequired) as excinfo:
        _source(transport).klines_range("BTCUSDT", Timeframe.M3, _BASE, _BASE + 3 * _M3)
    assert excinfo.value.retry_after_seconds == 7.0


def test_range_empty_payload_fails_closed() -> None:
    # An empty array is a whole-response failure at the decode boundary (never a silent
    # zero-bar "success" the caller could mistake for a quiet market).
    transport = _RangeTransport(grid_start=_BASE, grid_bars=10, empty_on_call=1)
    with pytest.raises(ValueError, match="klines range fetch failed"):
        _source(transport).klines_range("BTCUSDT", Timeframe.M3, _BASE, _BASE + 3 * _M3)


def test_range_page_cap_raises_not_truncates(monkeypatch) -> None:
    monkeypatch.setattr(binance_rest, "_KLINES_RANGE_PAGE_LIMIT", 1)
    monkeypatch.setattr(binance_rest, "_KLINES_RANGE_MAX_PAGES", 2)
    transport = _RangeTransport(grid_start=_BASE, grid_bars=40)
    with pytest.raises(ValueError, match="exceeds"):
        _source(transport).klines_range("BTCUSDT", Timeframe.M3, _BASE, _BASE + 5 * _M3)


def test_range_rejects_naive_or_inverted_bounds() -> None:
    transport = _RangeTransport(grid_start=_BASE, grid_bars=10)
    source = _source(transport)
    with pytest.raises(ValueError, match="timezone-aware"):
        source.klines_range("BTCUSDT", Timeframe.M3, datetime(2026, 7, 26), _BASE + _M3)
    with pytest.raises(ValueError, match="end must follow"):
        source.klines_range("BTCUSDT", Timeframe.M3, _BASE + _M3, _BASE)
