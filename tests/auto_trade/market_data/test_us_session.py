"""US session calendar + macro-freshness state machine (O6 Stage 1)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from auto_trade.market_data.us_session import (
    MacroFreshness,
    MacroFreshnessPolicy,
    UsSessionState,
    grade_daily_freshness,
    grade_freshness,
    is_trading_day,
    last_regular_close,
    nyse_early_close_days,
    nyse_full_holidays,
    session_state,
    kst_calendar_day,
    kst_day_bounds,
    regular_session_window,
)


def _utc(y, m, d, hh, mm=0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc)


# --- session_state (EDT = UTC-4 in July; EST = UTC-5 in Jan/Nov) -----------------------


def test_regular_session_weekday() -> None:
    # 2026-07-22 (Wed) 09:30 ET == 13:30 UTC
    assert session_state(_utc(2026, 7, 22, 13, 30)) is UsSessionState.REGULAR


def test_pre_market() -> None:
    # 08:00 ET == 12:00 UTC
    assert session_state(_utc(2026, 7, 22, 12, 0)) is UsSessionState.PRE_MARKET


def test_after_hours() -> None:
    # 17:00 ET == 21:00 UTC
    assert session_state(_utc(2026, 7, 22, 21, 0)) is UsSessionState.AFTER_HOURS


def test_overnight_weekday() -> None:
    # 03:00 ET == 07:00 UTC (before 04:00 pre-open)
    assert session_state(_utc(2026, 7, 22, 7, 0)) is UsSessionState.CLOSED_OVERNIGHT
    # 22:00 ET == 02:00 UTC next day (Thu) — after 20:00 close
    assert session_state(_utc(2026, 7, 23, 2, 0)) is UsSessionState.CLOSED_OVERNIGHT


def test_weekend() -> None:
    assert session_state(_utc(2026, 7, 25, 15, 0)) is UsSessionState.CLOSED_WEEKEND  # Sat
    assert session_state(_utc(2026, 7, 26, 15, 0)) is UsSessionState.CLOSED_WEEKEND  # Sun


def test_holiday_new_year() -> None:
    # 2026-01-01 (Thu) is a full-close holiday even at what would be a session time.
    assert session_state(_utc(2026, 1, 1, 15, 0)) is UsSessionState.CLOSED_HOLIDAY


def test_early_close_black_friday() -> None:
    # 2026-11-27 early close 13:00 ET (EST = UTC-5).
    assert date(2026, 11, 27) in nyse_early_close_days(2026)
    assert session_state(_utc(2026, 11, 27, 17, 0)) is UsSessionState.REGULAR  # 12:00 ET
    assert session_state(_utc(2026, 11, 27, 19, 0)) is UsSessionState.AFTER_HOURS  # 14:00 ET
    assert session_state(_utc(2026, 11, 27, 23, 0)) is UsSessionState.CLOSED_OVERNIGHT  # 18:00 ET


# --- holiday calendar rules ------------------------------------------------------------


def test_known_2026_holidays() -> None:
    holidays = nyse_full_holidays(2026)
    assert date(2026, 1, 1) in holidays  # New Year
    assert date(2026, 1, 19) in holidays  # MLK (3rd Mon Jan)
    assert date(2026, 4, 3) in holidays  # Good Friday 2026
    assert date(2026, 5, 25) in holidays  # Memorial (last Mon May)
    assert date(2026, 7, 3) in holidays  # Jul 4 (Sat) observed Fri Jul 3
    assert date(2026, 11, 26) in holidays  # Thanksgiving (4th Thu Nov)
    assert date(2026, 12, 25) in holidays  # Christmas


def test_new_year_saturday_not_observed_no_prior_dec31_phantom() -> None:
    # Jan 1 2022 = Saturday: NYSE does NOT close Dec 31 2021; no phantom in either year's set.
    assert date(2022, 1, 1) not in nyse_full_holidays(2022)
    assert date(2021, 12, 31) not in nyse_full_holidays(2022)
    assert date(2021, 12, 31) not in nyse_full_holidays(2021)
    assert is_trading_day(date(2021, 12, 31))


def test_new_year_sunday_observed_monday() -> None:
    # Jan 1 2023 = Sunday -> observed Monday Jan 2 2023.
    assert date(2023, 1, 2) in nyse_full_holidays(2023)
    assert date(2023, 1, 1) not in nyse_full_holidays(2023)


def test_is_trading_day() -> None:
    assert is_trading_day(date(2026, 7, 22))  # Wed
    assert not is_trading_day(date(2026, 7, 25))  # Sat
    assert not is_trading_day(date(2026, 1, 1))  # holiday


# --- last_regular_close ----------------------------------------------------------------


def test_last_close_monday_morning_is_prior_friday() -> None:
    # Monday 2026-07-27 09:00 ET (13:00 UTC, pre-open) -> prior Fri 16:00 ET = 20:00 UTC.
    assert last_regular_close(_utc(2026, 7, 27, 13, 0)) == _utc(2026, 7, 24, 20, 0)


def test_last_close_skips_holiday() -> None:
    # 2026-01-01 (holiday) morning -> prior trading day Dec 31 2025 close 16:00 EST = 21:00 UTC.
    assert last_regular_close(_utc(2026, 1, 1, 15, 0)) == _utc(2025, 12, 31, 21, 0)


# --- grade_freshness (intraday) --------------------------------------------------------

_POLICY = MacroFreshnessPolicy()


def test_fresh_when_open_and_recent() -> None:
    now = _utc(2026, 7, 22, 15, 0)  # regular
    assert grade_freshness(
        event_time=now - timedelta(seconds=60), now=now, policy=_POLICY
    ) is MacroFreshness.FRESH


def test_degraded_when_open_and_lagging() -> None:
    now = _utc(2026, 7, 22, 15, 0)
    assert grade_freshness(
        event_time=now - timedelta(seconds=600), now=now, policy=_POLICY
    ) is MacroFreshness.DEGRADED


def test_dead_when_open_and_very_stale() -> None:
    now = _utc(2026, 7, 22, 15, 0)
    assert grade_freshness(
        event_time=now - timedelta(hours=8), now=now, policy=_POLICY
    ) is MacroFreshness.DEAD


def test_session_closed_when_closed_and_holding_last_close() -> None:
    now = _utc(2026, 7, 25, 15, 0)  # Saturday
    reference = last_regular_close(now)  # Fri 20:00 UTC
    assert grade_freshness(
        event_time=reference, now=now, policy=_POLICY
    ) is MacroFreshness.SESSION_CLOSED


def test_dead_when_closed_but_missing_last_close() -> None:
    now = _utc(2026, 7, 25, 15, 0)  # Saturday
    reference = last_regular_close(now)
    # A quote 3 days older than the last close: the feed was down through the close = DEAD.
    assert grade_freshness(
        event_time=reference - timedelta(days=3), now=now, policy=_POLICY
    ) is MacroFreshness.DEAD


def test_holiday_holds_last_close_as_session_closed_not_dead() -> None:
    # Completion criterion: a holiday must be SESSION_CLOSED (normal), never DEAD.
    now = _utc(2026, 1, 1, 15, 0)  # New Year holiday
    reference = last_regular_close(now)  # Dec 31 close
    assert session_state(now) is UsSessionState.CLOSED_HOLIDAY
    assert grade_freshness(event_time=reference, now=now, policy=_POLICY) is MacroFreshness.SESSION_CLOSED


def test_after_hours_holding_todays_close_is_session_closed_not_degraded() -> None:
    # Live-probe finding: just after the 16:00 close, the ETF quote's event_time IS the
    # close print. Extended hours have thin liquidity, so holding it is NORMAL, not a lag.
    now = _utc(2026, 7, 22, 21, 0)  # 17:00 ET Wed = AFTER_HOURS
    assert session_state(now) is UsSessionState.AFTER_HOURS
    close = last_regular_close(now)  # today 16:00 ET = 20:00 UTC
    assert grade_freshness(event_time=close, now=now, policy=_POLICY) is MacroFreshness.SESSION_CLOSED


def test_after_hours_with_fresh_extended_print_is_fresh() -> None:
    now = _utc(2026, 7, 22, 21, 0)  # AFTER_HOURS
    assert grade_freshness(
        event_time=now - timedelta(seconds=60), now=now, policy=_POLICY
    ) is MacroFreshness.FRESH


def test_none_event_time_is_dead_in_any_state() -> None:
    for now in (_utc(2026, 7, 22, 15, 0), _utc(2026, 7, 25, 15, 0)):
        assert grade_freshness(event_time=None, now=now, policy=_POLICY) is MacroFreshness.DEAD


def test_future_event_time_is_dead_not_fresh() -> None:
    # A future-dated quote (clock/feed anomaly) must never read as FRESH (age<0).
    now = _utc(2026, 7, 22, 15, 0)  # regular
    assert grade_freshness(
        event_time=now + timedelta(minutes=10), now=now, policy=_POLICY
    ) is MacroFreshness.DEAD
    # But a tiny skew inside tolerance is fine.
    assert grade_freshness(
        event_time=now + timedelta(seconds=30), now=now, policy=_POLICY
    ) is MacroFreshness.FRESH


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValueError):
        grade_freshness(event_time=None, now=datetime(2026, 7, 22, 15, 0), policy=_POLICY)


# --- grade_daily_freshness (FRED) ------------------------------------------------------


def test_daily_fresh_degraded_dead() -> None:
    now = _utc(2026, 7, 22, 15, 0)
    assert grade_daily_freshness(event_time=now - timedelta(days=2), now=now) is MacroFreshness.FRESH
    assert grade_daily_freshness(event_time=now - timedelta(days=8), now=now) is MacroFreshness.DEGRADED
    assert grade_daily_freshness(event_time=now - timedelta(days=20), now=now) is MacroFreshness.DEAD


def test_daily_none_is_dead() -> None:
    # The V2 FRED NXDOMAIN case: no value ever arrives -> DEAD, never silent None.
    assert grade_daily_freshness(event_time=None, now=_utc(2026, 7, 22, 15, 0)) is MacroFreshness.DEAD


def test_kst_operational_day_uses_the_15_utc_boundary() -> None:
    assert kst_calendar_day(_utc(2026, 9, 7, 14, 59)) == date(2026, 9, 7)
    assert kst_calendar_day(_utc(2026, 9, 7, 15, 0)) == date(2026, 9, 8)
    assert kst_day_bounds(date(2026, 9, 8)) == (
        _utc(2026, 9, 7, 15, 0),
        _utc(2026, 9, 8, 15, 0),
    )


def test_regular_session_window_tracks_new_york_dst() -> None:
    assert regular_session_window(date(2026, 7, 6)) == (
        _utc(2026, 7, 6, 13, 30),
        _utc(2026, 7, 6, 20, 0),
    )
    assert regular_session_window(date(2026, 1, 5)) == (
        _utc(2026, 1, 5, 14, 30),
        _utc(2026, 1, 5, 21, 0),
    )
