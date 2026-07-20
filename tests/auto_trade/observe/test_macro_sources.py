"""Macro parse-layer sources (Finnhub quote/earnings, FRED series) — O6 Stage 1."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from auto_trade.observe.sources.base import TransportNetworkError, TransportResponse
from auto_trade.observe.sources.macro_sources import (
    FinnhubEarningsSource,
    FinnhubQuoteSource,
    FredSeriesSource,
    MacroFetchError,
)
from auto_trade.observe.sources.macro_transport import MacroRestRequest


class _FakeTransport:
    def __init__(self, response=None, *, raise_network=False) -> None:
        self._response = response
        self._raise = raise_network
        self.requests: list = []

    def fetch(self, request: MacroRestRequest) -> TransportResponse:
        self.requests.append(request)
        if self._raise:
            raise TransportNetworkError("https://finnhub.io/api/v1/quote?token=***", reason="dns")
        return self._response


def _resp(body: str, status: int = 200) -> TransportResponse:
    return TransportResponse(
        status_code=status,
        body=body,
        headers=(),
        received_time=datetime(2026, 7, 22, 15, 0, tzinfo=timezone.utc),
        received_monotonic=100.0,
    )


# --- Finnhub quote ---------------------------------------------------------------------


def test_parses_finnhub_quote() -> None:
    body = '{"c":743.06,"d":-0.2,"dp":-0.03,"h":744.0,"l":740.0,"o":742.0,"pc":743.26,"t":1784319146}'
    source = FinnhubQuoteSource(_FakeTransport(_resp(body)))
    quote = source.fetch("spy")
    assert quote.symbol == "SPY"
    assert quote.price == 743.06
    assert quote.change_pct == -0.03
    assert quote.prev_close == 743.26
    assert quote.event_time == datetime.fromtimestamp(1784319146, tz=timezone.utc)


def test_finnhub_vendor_error_is_fetch_error() -> None:
    body = '{"error":"Market data subscription required for CFD indices."}'
    source = FinnhubQuoteSource(_FakeTransport(_resp(body)))
    with pytest.raises(MacroFetchError):
        source.fetch("^GSPC")


def test_finnhub_zero_timestamp_is_fetch_error() -> None:
    source = FinnhubQuoteSource(_FakeTransport(_resp('{"c":0,"dp":0,"pc":0,"t":0}')))
    with pytest.raises(MacroFetchError):
        source.fetch("HALTED")


def test_finnhub_out_of_range_timestamp_is_fetch_error_not_crash() -> None:
    # A skewed/huge epoch must be a MacroFetchError (⇒ DEAD), never an unhandled exception.
    source = FinnhubQuoteSource(_FakeTransport(_resp('{"c":1,"dp":0,"pc":1,"t":1e30}')))
    with pytest.raises(MacroFetchError):
        source.fetch("SPY")


def test_finnhub_non_200_is_fetch_error() -> None:
    source = FinnhubQuoteSource(_FakeTransport(_resp("{}", status=429)))
    with pytest.raises(MacroFetchError):
        source.fetch("SPY")


def test_finnhub_network_failure_is_fetch_error_not_leak() -> None:
    source = FinnhubQuoteSource(_FakeTransport(raise_network=True))
    with pytest.raises(MacroFetchError) as exc_info:
        source.fetch("SPY")
    assert "***" in str(exc_info.value) or "network failure" in str(exc_info.value)


def test_finnhub_request_is_allowlisted() -> None:
    transport = _FakeTransport(_resp('{"c":1,"dp":0,"pc":1,"t":1784319146}'))
    FinnhubQuoteSource(transport).fetch("SPY")
    (req,) = transport.requests
    assert req.host_key == "finnhub"
    assert req.path == "/api/v1/quote"
    assert req.params == {"symbol": "SPY"}


# --- FRED series -----------------------------------------------------------------------


def test_parses_fred_latest_observation() -> None:
    body = '{"observations":[{"date":"2026-07-16","value":"4.57"}]}'
    source = FredSeriesSource(_FakeTransport(_resp(body)))
    obs = source.fetch_latest("dgs10")
    assert obs.series_id == "DGS10"
    assert obs.value == 4.57
    assert obs.event_time == datetime(2026, 7, 16, 0, 0, tzinfo=timezone.utc)


def test_fred_missing_value_dot_is_fetch_error() -> None:
    body = '{"observations":[{"date":"2026-07-16","value":"."}]}'
    source = FredSeriesSource(_FakeTransport(_resp(body)))
    with pytest.raises(MacroFetchError):
        source.fetch_latest("DGS10")


def test_fred_empty_observations_is_fetch_error() -> None:
    source = FredSeriesSource(_FakeTransport(_resp('{"observations":[]}')))
    with pytest.raises(MacroFetchError):
        source.fetch_latest("DGS10")


def test_fred_request_is_allowlisted_desc_limit1() -> None:
    transport = _FakeTransport(_resp('{"observations":[{"date":"2026-07-16","value":"4.57"}]}'))
    FredSeriesSource(transport).fetch_latest("DGS10")
    (req,) = transport.requests
    assert req.host_key == "fred"
    assert req.path == "/fred/series/observations"
    assert req.params["sort_order"] == "desc"
    assert req.params["limit"] == 5
    assert req.params["file_type"] == "json"


def test_fred_skips_dot_newest_row_for_prior_real_value() -> None:
    # A "." on the newest row (e.g. a market holiday) must not false-DEAD the field when a
    # valid prior observation exists.
    body = (
        '{"observations":['
        '{"date":"2026-07-17","value":"."},'
        '{"date":"2026-07-16","value":"4.57"}]}'
    )
    source = FredSeriesSource(_FakeTransport(_resp(body)))
    obs = source.fetch_latest("DGS10")
    assert obs.value == 4.57
    assert obs.event_time == datetime(2026, 7, 16, 0, 0, tzinfo=timezone.utc)


# --- Finnhub earnings ------------------------------------------------------------------


def test_parses_finnhub_earnings() -> None:
    body = '{"earningsCalendar":[{"date":"2026-07-30","symbol":"MSTR","hour":"amc"}]}'
    source = FinnhubEarningsSource(_FakeTransport(_resp(body)))
    events = source.fetch("MSTR", from_date=date(2026, 7, 1), to_date=date(2026, 8, 1))
    assert len(events) == 1
    assert events[0].ticker == "MSTR"
    assert events[0].event_date == date(2026, 7, 30)
    assert events[0].hour == "amc"
