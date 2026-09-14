"""U10-6: a FRED daily series is SESSION_CLOSED over a market closure, never DEAD.

DEAD is an alert that says "this feed is broken". A weekend or a US market holiday is not a broken
feed — the series had nowhere to publish. Conflating the two trains an operator to ignore the one
grade that means something.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import auto_trade.market_data.macro_collector as collector
from auto_trade.market_data.macro_collector import grade_fred_freshness
from auto_trade.market_data.us_session import MacroFreshness, grade_daily_freshness, is_trading_day


def utc(year, month, day, hour=17):
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


def test_a_failed_fetch_is_still_dead() -> None:
    """The anti silent-death rule is untouched: no event time = dead feed, never a closed session."""
    assert grade_fred_freshness(event_time=None, now=utc(2026, 9, 12)) is MacroFreshness.DEAD


def test_a_recent_value_is_still_fresh() -> None:
    friday = utc(2026, 9, 11)
    assert is_trading_day(friday.date())
    assert grade_fred_freshness(event_time=friday, now=utc(2026, 9, 12)) is MacroFreshness.FRESH


def test_a_closure_long_enough_to_trip_dead_reports_session_closed(monkeypatch) -> None:
    """Every day of the span is a non-trading day: the series is shut, not dead."""
    observation = utc(2026, 9, 11)  # Friday
    read_at = observation + timedelta(days=16)  # past the grader's dead_days=14
    assert grade_daily_freshness(event_time=observation, now=read_at) is MacroFreshness.DEAD

    closed = {(observation + timedelta(days=offset)).date() for offset in range(1, 17)}
    real_calendar = collector.is_trading_day
    monkeypatch.setattr(
        collector, "is_trading_day", lambda day: real_calendar(day) and day not in closed
    )
    assert grade_fred_freshness(
        event_time=observation, now=read_at
    ) is MacroFreshness.SESSION_CLOSED


def test_mutation_with_the_real_calendar_the_same_gap_is_dead(monkeypatch) -> None:
    """CONTROL for the test above: a span that DOES contain trading days keeps its DEAD grade.

    This is what stops the closure branch from becoming a way for a broken feed to look normal —
    an outage spans trading days by definition, so it can never reach that branch.
    """
    observation = utc(2026, 9, 11)
    read_at = observation + timedelta(days=16)
    assert any(
        is_trading_day((observation + timedelta(days=offset)).date()) for offset in range(1, 17)
    )
    assert grade_fred_freshness(event_time=observation, now=read_at) is MacroFreshness.DEAD


def test_a_weekend_read_of_a_friday_close_is_never_worse_than_session_closed(monkeypatch) -> None:
    """The ordinary weekend case: Friday's value read on Sunday is FRESH, and stays non-alerting
    even when the freshness threshold is tightened to the point where calendar age alone would
    have raised an alert."""
    friday = utc(2026, 9, 11)
    sunday = utc(2026, 9, 13)
    assert not is_trading_day(sunday.date())
    monkeypatch.setattr(
        collector, "grade_daily_freshness",
        lambda *, event_time, now: MacroFreshness.DEAD,  # force the pre-U10 verdict
    )
    assert grade_fred_freshness(
        event_time=friday, now=sunday
    ) is MacroFreshness.SESSION_CLOSED


def test_a_gap_containing_a_trading_day_keeps_its_calendar_grade() -> None:
    observation = utc(2026, 8, 14)
    read_at = utc(2026, 9, 11)  # ~4 weeks later; many trading days in between
    assert grade_daily_freshness(event_time=observation, now=read_at) is MacroFreshness.DEAD
    assert grade_fred_freshness(event_time=observation, now=read_at) is MacroFreshness.DEAD


def test_a_span_beyond_the_scan_horizon_is_not_walked_and_stays_dead() -> None:
    observation = utc(2025, 1, 2)
    read_at = utc(2026, 9, 11)
    assert grade_fred_freshness(event_time=observation, now=read_at) is MacroFreshness.DEAD
