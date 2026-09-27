"""Macro calendar and daily series contracts (PLAN I38-c, ``crypto_etl.macro_calendar`` · ``macro_daily`` ·
``sources.us_calendars``): ET → UTC on known release days across the US daylight-time switches, the FRED date
selection, the official-page parsers and the PIT rules of the daily series. Pure (no network)."""

from __future__ import annotations

import pytest

from crypto_etl import macro_calendar as mc
from crypto_etl import macro_daily as md
from crypto_etl.sources import us_calendars as uc

HOUR_US = 3_600_000_000


def _utc(date: str, clock: str) -> int:
    year, month, day = (int(p) for p in date.split("-"))
    hour, minute = (int(p) for p in clock.split(":"))
    return mc.civil_days(year, month, day) * 86_400_000_000 + (hour * 60 + minute) * 60_000_000


@pytest.mark.parametrize(
    ("date", "clock", "utc"),
    [
        ("2024-03-08", "08:30", "13:30"),  # NFP, last Friday of EST (DST starts Sunday 2024-03-10)
        ("2024-03-12", "08:30", "12:30"),  # CPI, first week of EDT
        ("2024-03-20", "14:00", "18:00"),  # FOMC in EDT
        ("2024-11-01", "08:30", "12:30"),  # NFP, last Friday of EDT (DST ends Sunday 2024-11-03)
        ("2024-11-07", "14:00", "19:00"),  # FOMC, first week of EST
        ("2021-11-03", "14:00", "18:00"),  # FOMC, EDT until 2021-11-07
        ("2025-12-05", "10:00", "15:00"),  # PCE post-lapse release at 10:00 EST (BEA embargo line)
        ("2026-03-11", "08:30", "12:30"),  # CPI after the 2026-03-08 switch
    ],
)
def test_release_instants_follow_the_us_daylight_rule(date, clock, utc):
    assert mc.eastern_to_utc_us(date, clock) == _utc(date, utc)


def test_switch_days_resolve_by_wall_time_and_refuse_the_skipped_and_repeated_hours():
    assert mc.eastern_to_utc_us("2024-03-10", "00:00") == _utc("2024-03-10", "05:00")
    assert mc.eastern_to_utc_us("2024-03-10", "03:00") == _utc("2024-03-10", "07:00")
    assert mc.eastern_to_utc_us("2024-11-03", "00:30") == _utc("2024-11-03", "04:30")
    assert mc.eastern_to_utc_us("2024-11-03", "02:00") == _utc("2024-11-03", "07:00")
    with pytest.raises(mc.CalendarBuildError):
        mc.eastern_to_utc_us("2024-03-10", "02:30")
    with pytest.raises(mc.CalendarBuildError):
        mc.eastern_to_utc_us("2024-11-03", "01:30")


def test_event_available_at_is_the_notice_before_release():
    row = mc.CalendarEvent("CPI", "2026-08-12", "08:30", "FRED_RELEASE_DATES", "AGENCY_STANDARD").document()
    assert row["release_at_us"] == _utc("2026-08-12", "12:30")
    assert row["available_at_us"] == row["release_at_us"] - 24 * HOUR_US


def test_release_date_selection_drops_listed_revisions_and_refuses_unexplained_doubles():
    kept, excluded = mc.select_release_dates("CPI", ["2021-06-10", "2022-02-08", "2022-02-10"], "2021-07-01")
    assert kept == ["2022-02-10"]
    assert [row["date"] for row in excluded] == ["2022-02-08"]
    with pytest.raises(mc.CalendarBuildError):
        mc.select_release_dates("NFP", ["2023-03-03", "2023-03-10"], "2021-07-01")
    assert mc.select_release_dates("PCE", ["2021-10-01", "2021-10-29"], "2021-07-01")[0] == ["2021-10-01", "2021-10-29"]


def test_coverage_ends_the_day_after_the_earliest_last_event():
    events = [mc.CalendarEvent(kind, date, mc.STANDARD_TIME[kind], "x", "y") for kind, date in
              [("CPI", "2026-12-10"), ("NFP", "2026-12-04"), ("PCE", "2026-12-02"), ("FOMC", "2027-12-08")]]
    assert mc.compute_coverage_end(events) == "2026-12-03"


FOMC_SNIPPET = """
<div class="panel-heading"><h4><a id="1">2024 FOMC Meetings</a></h4></div>
<div class="fomc-meeting__month col-xs-5"><strong>Apr/May</strong></div>
            <div class="fomc-meeting__date col-xs-4">30-1</div>
<div class="fomc-meeting--shaded fomc-meeting__month col-xs-5"><strong>June</strong></div>
            <div class="fomc-meeting__date col-xs-4">11-12*</div>
<div class="panel-heading"><h4><a id="2">2025 FOMC Meetings</a></h4></div>
    <div class="fomc-meeting__month col-xs-5"><strong>August</strong></div>
    <div class="fomc-meeting__date col-xs-4 col-lg-2">22 (notation vote)</div>
"""


def test_fomc_rows_give_the_decision_day_and_skip_notation_votes():
    rows = uc.parse_fomc_calendar(FOMC_SNIPPET)
    assert [(r.decision_day, r.skipped_reason) for r in rows] == [
        ("2024-05-01", None), ("2024-06-12", None), (None, "notation vote")]


HISTORICAL_SNIPPET = """
<h5 class="panel-heading panel-heading--shaded">Oct/Nov 31-1 Meeting - 2017</h5>
<h5 class="panel-heading panel-heading--shaded">December 12-13 Meeting - 2017</h5>
<h5 class="panel-heading">October 4 (unscheduled) - 2017</h5>
<h5 class="panel-heading">March 17-18 (cancelled) Meeting - 2017</h5>
"""


def test_fomc_historical_headings_give_decision_days_and_skip_unscheduled():
    rows = uc.parse_fomc_historical(HISTORICAL_SNIPPET, 2017)
    assert [(r.decision_day, r.skipped_reason) for r in rows] == [
        ("2017-11-01", None), ("2017-12-13", None), (None, "unscheduled"), (None, "cancelled")]


def test_bea_pages_give_release_times():
    assert uc.parse_embargo_line("<p>EMBARGOED UNTIL RELEASE AT 10:00 a.m. EST, Friday, December 5, 2025 BEA</p>") == ("2025-12-05", "10:00")
    assert uc.parse_embargo_line("EMBARGOED UNTIL RELEASE AT 8:30 A.M. EDT, FRIDAY, OCTOBER 1, 2021") == ("2021-10-01", "08:30")
    assert uc.parse_embargo_line("EMBARGOED UNTIL RELEASE AT 8:30 A.M. EDT, Friday March 13, 2026") == ("2026-03-13", "08:30")
    assert uc.parse_embargo_line("EMBARGOED FOR RELEASE: 8:30 A.M. EDT, Friday, March 26, 2021 BEA 21-12") == ("2021-03-26", "08:30")
    schedule = "<td>Personal Income and Outlays, November 2026</td><td>December 23</td><td>8:30 AM</td>"
    assert uc.parse_bea_pio_schedule(schedule) == [("November 2026", "2026-12-23", "08:30")]
    rolled = "Personal Income and Outlays, December 2026 January 29 8:30 AM"
    assert uc.parse_bea_pio_schedule(rolled) == [("December 2026", "2027-01-29", "08:30")]


def test_daily_values_are_exact_integers():
    assert md.parse_e8("3055.73") == 305_573_000_000
    assert md.parse_e8("120.7739000000") == 12_077_390_000
    assert md.parse_e8("-0.05") == -5_000_000
    with pytest.raises(md.DailyBuildError):
        md.parse_e8("1.123456789")


def test_daily_pit_rules():
    friday = md.build_series_rows("SP500", [{"date": "2026-09-25", "value": "7743.41"}])
    assert friday[0][2] == md.end_of_day_et_us("2026-09-29")  # end of Tuesday = two weekdays later
    rows = md.build_series_rows("VIXCLS", [
        {"date": "2022-05-27", "value": "25.72", "realtime_start": "2022-05-27"},
        {"date": "2022-05-30", "value": "25.72", "realtime_start": "2022-05-27"},  # vintage before its day: dropped
        {"date": "2022-05-31", "value": "26.19", "realtime_start": "2022-06-02"},
        {"date": "2022-06-01", "value": "25.69", "realtime_start": "2022-06-01"},  # would read earlier: floored
    ])
    assert [row[0] for row in rows] == ["2022-05-27", "2022-05-31", "2022-06-01"]
    assert rows[0][2] == md.end_of_day_et_us("2022-05-27")
    assert rows[1][2] == rows[2][2] == md.end_of_day_et_us("2022-06-02")
    dollar = md.build_series_rows("DTWEXBGS", [
        {"date": "2026-09-14", "value": "118.6923", "realtime_start": "2026-09-21"},
        {"date": "2026-09-15", "value": "118.8822", "realtime_start": "2026-09-21"},
    ])
    assert dollar[0][2] == dollar[1][2] == md.end_of_day_et_us("2026-09-21")
