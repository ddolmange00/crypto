"""Network half of the macro calendar (``crypto_etl.macro_calendar`` holds the pure contract): FRED release dates, the
Fed FOMC calendar page, the BEA schedule page and the BEA embargo line of every past PCE release.

PCE time check: for each FRED PCE date the BEA news release of the reference month is looked up by its slug
(``personal-income-and-outlays-<month>-<year>``, the month one or two before the release month, and the combined
``<month>-and-<month>-<year>`` form of the post-lapse catch-up); the embargo line must name the same date, and its time
replaces the 08:30 standard. A FRED date no BEA release page confirms is reported (``unverified``) and kept at 08:30 —
the report says which, so a reviewer can resolve it.
"""

from __future__ import annotations

from typing import Any

from crypto_etl.macro_calendar import (
    COVERAGE_START,
    FRED_RELEASES,
    MONTH_NAMES,
    STANDARD_TIME,
    CalendarEvent,
    select_release_dates,
)
from crypto_etl.sources import fred, us_calendars


def _previous_months(date: str, back: int) -> tuple[int, int]:
    year, month = int(date[:4]), int(date[5:7])
    month -= back
    while month <= 0:
        month += 12
        year -= 1
    return year, month


def _pce_slugs(date: str) -> list[str]:
    slugs = []
    for back in (1, 2, 3):
        year, month = _previous_months(date, back)
        slugs.append(f"personal-income-and-outlays-{MONTH_NAMES[month - 1]}-{year}")
    first_year, first = _previous_months(date, 3)
    second_year, second = _previous_months(date, 2)
    if first_year == second_year:
        slugs.append(f"personal-income-and-outlays-{MONTH_NAMES[first - 1]}-and-{MONTH_NAMES[second - 1]}-{second_year}")
    return slugs


def verify_pce_time(date: str) -> tuple[str, str] | None:
    """``(time HH:MM, slug)`` from the BEA release page whose embargo line names ``date``; ``None`` if none does."""
    for slug in _pce_slugs(date):
        markup = us_calendars.fetch_page(us_calendars.BEA_NEWS_URL.format(year=date[:4], slug=slug))
        if markup is None:
            continue
        line = us_calendars.parse_embargo_line(markup)
        if line and line[0] == date:
            return line[1], slug
    return None


def collect_bls_events(today: str) -> tuple[list[CalendarEvent], list[dict[str, str]]]:
    """CPI and NFP: FRED past dates plus announced future dates (module docs of ``macro_calendar``)."""
    events, excluded = [], []
    for kind in ("CPI", "NFP"):
        past = fred.fetch_release_dates(FRED_RELEASES[kind], COVERAGE_START, include_no_data=False)
        announced = fred.fetch_release_dates(FRED_RELEASES[kind], COVERAGE_START, include_no_data=True)
        dates = sorted(set(past) | {date for date in announced if date > today})
        kept, dropped = select_release_dates(kind, dates, COVERAGE_START)
        excluded.extend(dropped)
        for date in kept:
            source = "FRED_RELEASE_DATES" if date in past else "FRED_ANNOUNCED_DATES"
            events.append(CalendarEvent(kind, date, STANDARD_TIME[kind], source, "AGENCY_STANDARD"))
    return events, excluded


def collect_pce_events(today: str) -> tuple[list[CalendarEvent], list[dict[str, str]], list[str]]:
    """PCE: FRED past dates (time checked on BEA pages) plus BEA's scheduled future releases; also the unverified
    past dates."""
    past = [date for date in fred.fetch_release_dates(FRED_RELEASES["PCE"], COVERAGE_START, include_no_data=False) if date <= today]
    kept, excluded = select_release_dates("PCE", past, COVERAGE_START)
    events, unverified = [], []
    for date in kept:
        found = verify_pce_time(date)
        if found:
            events.append(CalendarEvent("PCE", date, found[0], "FRED_RELEASE_DATES", "BEA_EMBARGO_LINE"))
        else:
            unverified.append(date)
            events.append(CalendarEvent("PCE", date, STANDARD_TIME["PCE"], "FRED_RELEASE_DATES", "AGENCY_STANDARD"))
    markup = us_calendars.fetch_page(us_calendars.BEA_SCHEDULE_URL) or ""
    for _reference, date, clock in us_calendars.parse_bea_pio_schedule(markup):
        if date > today:
            events.append(CalendarEvent("PCE", date, clock, "BEA_SCHEDULE", "BEA_SCHEDULE"))
    return events, excluded, unverified


#: Years on the Fed's historical pages (the current calendar page starts at 2021).
FOMC_HISTORICAL_YEARS = range(int(COVERAGE_START[:4]), 2021)


def collect_fomc_events() -> tuple[list[CalendarEvent], list[dict[str, str]]]:
    """Scheduled FOMC statements from the Fed historical pages and the calendar page (from the coverage start)."""
    markup = us_calendars.fetch_page(us_calendars.FOMC_CALENDAR_URL)
    if markup is None:
        raise us_calendars.CalendarError("FOMC calendar page: HTTP 404")
    rows = []
    for year in FOMC_HISTORICAL_YEARS:
        page = us_calendars.fetch_page(us_calendars.FOMC_HISTORICAL_URL.format(year=year))
        if page is None:
            raise us_calendars.CalendarError(f"FOMC historical page {year}: HTTP 404")
        rows.extend(us_calendars.parse_fomc_historical(page, year))
    rows.extend(row for row in us_calendars.parse_fomc_calendar(markup) if row.year >= 2021)
    events, skipped = [], []
    for row in rows:
        if row.skipped_reason:
            skipped.append({"kind": "FOMC", "date": f"{row.year} {row.month_text} {row.date_text}", "reason": row.skipped_reason})
        elif row.decision_day and row.decision_day >= COVERAGE_START:
            events.append(CalendarEvent("FOMC", row.decision_day, STANDARD_TIME["FOMC"], "FED_FOMC_CALENDAR", "AGENCY_STANDARD"))
    return events, skipped


def collect_calendar(today: str) -> dict[str, Any]:
    """Every event, exclusion and source note (the CLI builds the artifact from it)."""
    bls, bls_excluded = collect_bls_events(today)
    pce, pce_excluded, unverified = collect_pce_events(today)
    fomc, fomc_skipped = collect_fomc_events()
    sources = [
        {"kind": "CPI", "dates": "FRED release/dates release_id=10 (+ announced future dates)", "time": "BLS standard 08:30 ET", "retrieved_on": today},
        {"kind": "NFP", "dates": "FRED release/dates release_id=50 (+ announced future dates)", "time": "BLS standard 08:30 ET", "retrieved_on": today},
        {"kind": "PCE", "dates": "FRED release/dates release_id=54 (past) + bea.gov/news/schedule (future)", "time": "BEA embargo line per release page, else 08:30 ET", "retrieved_on": today},
        {"kind": "FOMC", "dates": f"{us_calendars.FOMC_HISTORICAL_URL} (2017-2020) + {us_calendars.FOMC_CALENDAR_URL} (2021-)", "time": "14:00 ET statement", "retrieved_on": today},
    ]
    return {
        "events": bls + pce + fomc,
        "excluded": bls_excluded + pce_excluded + fomc_skipped,
        "sources": sources,
        "unverified_pce_times": unverified,
    }
