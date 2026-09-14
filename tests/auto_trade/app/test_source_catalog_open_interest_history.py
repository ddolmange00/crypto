"""U4: openInterestHist 가 소스 카탈로그의 1급 metric 으로 등록됐는가(창 전체 보존 포함).

Unlike the ``/futures/data`` RATIO endpoints — whose registered metric is deliberately the LATEST
returned point — the value of this endpoint over ``openInterest`` is precisely that it carries the
past, so the whole returned window is the metric. These tests lock that, the parameter allowlist,
and the fail-closed grading of a malformed window.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import socket
import sqlite3

import pytest

from auto_trade.app.source_catalog import BinanceSourceCatalog
from auto_trade.storage.source_availability import SourceAvailabilityStore
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.market_data.sources.binance_rest import GLOBAL_LSR_PATH, OPEN_INTEREST_HIST_PATH

NOW = datetime(2026, 9, 11, 12, tzinfo=timezone.utc)
MS = int(NOW.timestamp() * 1000)


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("source catalog fixture attempted network access")

    monkeypatch.setattr(socket, "create_connection", fail)
    monkeypatch.setattr(socket.socket, "connect", fail)


class Clock:
    def __init__(self, now=NOW):
        self.value = now

    def __call__(self):
        self.value += timedelta(milliseconds=1)
        return self.value


def wire(value=None, *, body=None, status=200):
    return TransportResponse(
        status, json.dumps(value) if body is None else body, (), NOW, 100.0
    )


def _hist(count: int = 3):
    return [
        {
            "symbol": "BTCUSDT",
            "sumOpenInterest": f"{1000.0 + index}",
            "sumOpenInterestValue": f"{64_000_000.0 + index}",
            "timestamp": MS - (count - 1 - index) * 300_000,
        }
        for index in range(count)
    ]


@pytest.fixture
def catalog(tmp_path):
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "source.sqlite3", clock=clock)
    return BinanceSourceCatalog(store, symbols=("BTCUSDT",), clock=clock)


def _reading(catalog, metric: str):
    for read in catalog.readings_for("BTCUSDT", decision_at=NOW + timedelta(seconds=5)):
        if read.availability is not None and read.availability.identity.metric == metric:
            return read
    return None


def test_the_whole_window_is_registered_not_only_its_newest_bucket(catalog) -> None:
    params = {"symbol": "BTCUSDT", "period": "5m", "limit": 288}
    catalog.capture_response(OPEN_INTEREST_HIST_PATH, params, wire(_hist(3)))
    read = _reading(catalog, "open_interest_history")
    assert read is not None and read.availability.status == "current"
    assert isinstance(read.value, list) and len(read.value) == 3
    assert [row["sum_open_interest"] for row in read.value] == [1000.0, 1001.0, 1002.0]
    # Both legs the venue reports: the base quantity AND its quote valuation.
    assert read.value[-1]["sum_open_interest_value"] == pytest.approx(64_000_002.0)


def test_the_ratio_endpoints_keep_their_latest_point_contract(catalog) -> None:
    """The control: registering a WINDOW metric must not silently change the ratio metrics."""
    params = {"symbol": "BTCUSDT", "period": "5m", "limit": 288}
    catalog.capture_response(
        GLOBAL_LSR_PATH,
        params,
        wire([{"symbol": "BTCUSDT", "longShortRatio": "1.5", "timestamp": MS - 300_000},
              {"symbol": "BTCUSDT", "longShortRatio": "1.6", "timestamp": MS}]),
    )
    read = _reading(catalog, "global_account_long_short_ratio")
    assert read.value == pytest.approx(1.6)
    assert read.availability.coverage_basis == "latest_returned_point"


def test_the_window_declares_a_window_coverage_basis_not_a_point(catalog) -> None:
    catalog.capture_response(
        OPEN_INTEREST_HIST_PATH, {"symbol": "BTCUSDT", "period": "5m", "limit": 288}, wire(_hist(2))
    )
    availability = _reading(catalog, "open_interest_history").availability
    # A WINDOW, not a point — the whole reason this endpoint is worth an extra GET beside the
    # ``openInterest`` snapshot the tick already takes.
    assert availability.coverage_basis == "returned_observations"
    # Freshness allows the venue's aggregation lag (a bucket is published after it closes), the
    # same argument the ratio windows make; a bound of exactly one period is unsatisfiable.
    assert availability.expires_at is not None
    assert (availability.expires_at - availability.measurement_end).total_seconds() > 300


def test_an_undeclared_parameter_is_refused(catalog) -> None:
    catalog.capture_response(
        OPEN_INTEREST_HIST_PATH,
        {"symbol": "BTCUSDT", "period": "5m", "limit": 288, "apiKey": "x"},
        wire(_hist(1)),
    )
    assert catalog.diagnostics()["counts"]["capture_failures"] == 1
    assert _reading(catalog, "open_interest_history") is None


def test_an_unsupported_period_grades_invalid_rather_than_being_accepted(catalog) -> None:
    catalog.capture_response(
        OPEN_INTEREST_HIST_PATH,
        {"symbol": "BTCUSDT", "period": "7m", "limit": 288},
        wire(_hist(1)),
    )
    read = _reading(catalog, "open_interest_history")
    assert read is not None and read.availability.status == "invalid"


def test_a_malformed_row_grades_invalid_and_keeps_the_raw_evidence(catalog) -> None:
    catalog.capture_response(
        OPEN_INTEREST_HIST_PATH,
        {"symbol": "BTCUSDT", "period": "5m", "limit": 288},
        wire([{"symbol": "BTCUSDT", "sumOpenInterest": "-1", "sumOpenInterestValue": "1",
               "timestamp": MS}]),
    )
    read = _reading(catalog, "open_interest_history")
    assert read is not None and read.availability.status == "invalid"
    # The exact text is still sealed as raw evidence even when the metric is unusable.
    assert catalog.diagnostics()["counts"]["raw_responses_sealed"] == 1
