"""Kalshi event matching (PLAN I38-f, ``crypto_etl.macro_expectation_fetch``): ``sub_title`` parsing across both
spellings Kalshi has used, the release → reference-month rule, and the close-time proximity check. Pure (no
network; the events/markets lists here are hand-built fixtures matching real probed shapes, module docs)."""

from __future__ import annotations

from crypto_etl import macro_expectation_fetch as fetch


def test_reference_month_parses_full_and_abbreviated_spellings():
    assert fetch.parse_reference_month("In June 2022") == (2022, 6)
    assert fetch.parse_reference_month("In Dec 2026") == (2026, 12)
    assert fetch.parse_reference_month("On Jan 26, 2028") is None  # FOMC's own format, not this parser


def test_fomc_day_parses_the_exact_meeting_date():
    assert fetch.parse_fomc_day("On Jan 26, 2028") == "2028-01-26"
    assert fetch.parse_fomc_day("On Dec 8, 2027") == "2027-12-08"
    assert fetch.parse_fomc_day("In Jun 2023") is None  # older FOMC events have no exact day


def test_find_event_ticker_matches_cpi_by_previous_month():
    events = [
        {"event_ticker": "CPI-22JUN", "sub_title": "In June 2022"},
        {"event_ticker": "KXCPI-22JUL", "sub_title": "In July 2022"},
    ]
    ticker, reference = fetch.find_event_ticker("CPI", "2022-07-13", events)
    assert (ticker, reference) == ("CPI-22JUN", "2022-06")


def test_find_event_ticker_fomc_prefers_the_exact_day_then_falls_back_to_month():
    events = [
        {"event_ticker": "KXFEDDECISION-27DEC", "sub_title": "On Dec 8, 2027"},
        {"event_ticker": "FEDDECISION-23JUN", "sub_title": "In Jun 2023"},
    ]
    assert fetch.find_event_ticker("FOMC", "2027-12-08", events) == ("KXFEDDECISION-27DEC", "2027-12-08")
    assert fetch.find_event_ticker("FOMC", "2023-06-14", events) == ("FEDDECISION-23JUN", "2023-06")


def test_find_event_ticker_reports_no_match_rather_than_guessing():
    assert fetch.find_event_ticker("CPI", "2022-07-13", []) == (None, "")


def test_markets_match_release_checks_close_time_within_tolerance():
    markets = [{"close_time": "2022-07-13T12:25:06Z"}]
    assert fetch.markets_match_release(markets, "2022-07-13")
    assert fetch.markets_match_release(markets, "2022-07-11")
    assert not fetch.markets_match_release(markets, "2022-08-01")
    assert not fetch.markets_match_release([], "2022-07-13")
