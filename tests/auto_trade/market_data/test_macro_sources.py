"""Macro parse-layer sources (Finnhub quote/earnings, FRED series) — O6 Stage 1."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse
from auto_trade.market_data.sources.macro_sources import (
    FinnhubEarningsSource,
    FinnhubNewsSource,
    FinnhubQuoteSource,
    FredSeriesSource,
    MacroFetchError,
)
from auto_trade.market_data.sources.macro_transport import MacroRestRequest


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


# --- Finnhub crypto news (display-only lane, 2026-07-22) -------------------------------


_NEWS_BODY = (
    '[{"id":8249524,"datetime":1784646000,"headline":"Russia passes crypto law",'
    '"source":"CoinDesk","url":"https://x/1","summary":"s1"},'
    '{"id":8249525,"datetime":1784642000,"headline":"Augustus raises $180m",'
    '"source":"Cointelegraph","url":"https://x/2","summary":"s2"}]'
)


def test_parses_finnhub_crypto_news() -> None:
    transport = _FakeTransport(_resp(_NEWS_BODY))
    articles = FinnhubNewsSource(transport).fetch(limit=10)

    assert [a.headline for a in articles] == ["Russia passes crypto law", "Augustus raises $180m"]
    assert articles[0].source == "CoinDesk"
    assert articles[0].article_id == "8249524"
    assert articles[0].published_at == datetime.fromtimestamp(1784646000, tz=timezone.utc)
    # 허용목록 경로/카테고리를 그대로 요청한다(전송 계층 가드와 정합).
    assert transport.requests[0].path == "/api/v1/news"
    assert transport.requests[0].params["category"] == "crypto"


def test_news_skips_malformed_rows_instead_of_failing_the_feed() -> None:
    """한 행이 깨져도 나머지는 살린다 — 패널이 통째로 비는 것보다 몇 건이라도 정직하게 보여준다."""
    body = (
        '[{"id":1,"datetime":1784646000,"headline":"good","source":"S","url":"https://x/1"},'
        '{"id":2,"datetime":0,"headline":"zero ts","source":"S","url":"https://x/2"},'
        '{"id":3,"datetime":1784646000,"headline":"","source":"S","url":"https://x/3"},'
        '{"id":4,"datetime":1784646000,"headline":"no url","source":"S","url":""},'
        '"not-an-object"]'
    )
    articles = FinnhubNewsSource(_FakeTransport(_resp(body))).fetch()
    assert [a.headline for a in articles] == ["good"]


def test_news_respects_limit() -> None:
    articles = FinnhubNewsSource(_FakeTransport(_resp(_NEWS_BODY))).fetch(limit=1)
    assert len(articles) == 1


def test_news_network_failure_raises_macro_fetch_error() -> None:
    with pytest.raises(MacroFetchError, match="finnhub news: network failure"):
        FinnhubNewsSource(_FakeTransport(raise_network=True)).fetch()


def test_news_non_200_and_non_array_raise() -> None:
    with pytest.raises(MacroFetchError):
        FinnhubNewsSource(_FakeTransport(_resp("[]", status=429))).fetch()
    with pytest.raises(MacroFetchError, match="payload is not an array"):
        FinnhubNewsSource(_FakeTransport(_resp('{"ok":1}'))).fetch()
