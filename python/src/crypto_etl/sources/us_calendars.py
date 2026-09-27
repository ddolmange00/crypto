"""Official US release calendars read from the publishers' public pages (PLAN I38-c C90-18).

- **FOMC** — ``https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm`` ("Meeting calendars, statements, and
  minutes"): one panel per year, one row per meeting (``fomc-meeting__month`` / ``fomc-meeting__date``). The stored
  date is the meeting's last (decision) day, the day of the 14:00 ET statement. A row without a scheduled statement
  (``notation vote``, ``unscheduled``, ``cancelled``) is not a release event and is returned as skipped.
- **FOMC before 2021** — the Fed's historical year pages ``fomchistorical<yyyy>.htm``: one ``<h5>`` heading per meeting
  (``"July 25-26 Meeting - 2017"``, ``"Oct/Nov 31-1 Meeting - 2017"``, ``"October 4 (unscheduled) - 2019"``), same
  decision-day and skip rules (unscheduled meetings such as 2019-10-04 and 2020-03-03/15 are not scheduled releases,
  D-30).
- **BEA schedule** — ``https://www.bea.gov/news/schedule``: the announced future "Personal Income and Outlays" releases
  with their time of day (FRED's announced future dates of release 54 disagree with BEA's schedule, checked
  2026-09-27, so forward PCE dates come from BEA).
- **BEA embargo line** — each BEA news release page states ``EMBARGOED UNTIL RELEASE AT hh:mm a.m./p.m. E[S|D]T,
  <Weekday>, <Month> <d>, <yyyy>`` (2021 pages: ``EMBARGOED FOR RELEASE: …``); it verifies the time of day of a past release (the 2025-12-05 and 2026-01-22 PCE
  releases were at 10:00 ET, not the standard 08:30).

All pages are US government publications (public domain); requests are plain GETs with a descriptive User-Agent.
"""

from __future__ import annotations

import html
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

FOMC_CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
FOMC_HISTORICAL_URL = "https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm"
BEA_SCHEDULE_URL = "https://www.bea.gov/news/schedule"
BEA_NEWS_URL = "https://www.bea.gov/news/{year}/{slug}"
USER_AGENT = "Mozilla/5.0 (compatible; crypto-etl/0.1; research, read-only)"
REQUEST_SPACING_S = 1.0

MONTHS = {name: index for index, name in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
     "december"], start=1)}
_ABBREVIATED = {name[:3]: index for name, index in MONTHS.items()}


class CalendarError(RuntimeError):
    """A page that could not be fetched or parsed."""


def fetch_page(url: str, *, timeout_s: float = 30.0) -> str | None:
    """The page text, ``None`` on HTTP 404."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise CalendarError(f"{url}: HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise CalendarError(f"{url}: {type(error).__name__}") from None
    finally:
        time.sleep(REQUEST_SPACING_S)


def page_text(markup: str) -> str:
    """Visible text of an HTML page, whitespace collapsed."""
    markup = re.sub(r"<(script|style)\b.*?</\1>", " ", markup, flags=re.S | re.I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", markup))).strip()


@dataclass(frozen=True)
class FomcRow:
    year: int
    month_text: str
    date_text: str
    decision_day: str | None
    skipped_reason: str | None


def _month_number(text: str) -> int:
    key = text.strip().lower()
    if key in MONTHS:
        return MONTHS[key]
    if key[:3] in _ABBREVIATED:
        return _ABBREVIATED[key[:3]]
    raise CalendarError(f"FOMC month {text!r}")


def _decision_day(year: int, month_text: str, date_text: str) -> str:
    months = [part for part in month_text.split("/") if part.strip()]
    days = re.findall(r"\d+", date_text)
    if not days:
        raise CalendarError(f"FOMC date {date_text!r}")
    month = _month_number(months[-1])
    return f"{year:04d}-{month:02d}-{int(days[-1]):02d}"


def parse_fomc_calendar(markup: str) -> list[FomcRow]:
    """Every meeting row of the FOMC calendar page (module docs)."""
    rows: list[FomcRow] = []
    panels = re.split(r'<div class="panel-heading"><h4><a id="\d+">', markup)
    for panel in panels[1:]:
        heading = re.match(r"(\d{4}) FOMC Meetings</a>", panel)
        if not heading:
            continue
        year = int(heading.group(1))
        pattern = r'fomc-meeting__month[^"]*"><strong>([^<]+)</strong></div>\s*<div class="fomc-meeting__date[^"]*">([^<]+)</div>'
        for month_text, date_text in re.findall(pattern, panel):
            lowered = date_text.lower()
            reason = next((word for word in ("notation vote", "unscheduled", "cancelled") if word in lowered), None)
            day = None if reason else _decision_day(year, month_text, date_text)
            rows.append(FomcRow(year, month_text.strip(), date_text.strip(), day, reason))
    if not rows:
        raise CalendarError("FOMC calendar page has no meeting rows")
    return rows


def parse_fomc_historical(markup: str, year: int) -> list[FomcRow]:
    """Every meeting heading of a Fed historical year page (module docs)."""
    rows = []
    for heading in re.findall(r"<h5[^>]*>([^<]+)</h5>", markup):
        match = re.fullmatch(r"\s*([A-Za-z]+(?:/[A-Za-z]+)?) ([0-9]+(?:-[0-9]+)?)(.*?)- (\d{4})\s*", html.unescape(heading))
        if not match or int(match.group(4)) != year:
            continue
        month_text, date_text, rest = match.group(1), match.group(2), match.group(3).lower()
        reason = next((word for word in ("notation vote", "unscheduled", "cancelled") if word in rest), None)
        day = None if reason else _decision_day(year, month_text, date_text)
        rows.append(FomcRow(year, month_text, f"{date_text}{match.group(3).rstrip()}", day, reason))
    if not rows:
        raise CalendarError(f"FOMC historical page {year} has no meeting headings")
    return rows


def parse_bea_pio_schedule(markup: str) -> list[tuple[str, str, str]]:
    """``(reference month text, release date YYYY-MM-DD, time HH:MM)`` of the scheduled Personal Income and Outlays
    releases on the BEA schedule page (rows "To Be Announced" are left out). The schedule year comes from the page
    heading ``Year <yyyy>`` or, failing that, the reference month's year."""
    text = page_text(markup)
    pattern = r"Personal Income and Outlays, ([A-Z][a-z]+(?: and [A-Z][a-z]+)? (\d{4})) ([A-Z][a-z]+) (\d{1,2}) (\d{1,2}):(\d{2}) (AM|PM)"
    out = []
    for reference, ref_year, month, day, hour, minute, half in re.findall(pattern, text):
        month_number = _month_number(month)
        year = int(ref_year) + (1 if month_number < _month_number(reference.split()[0]) else 0)
        hour_24 = int(hour) % 12 + (12 if half == "PM" else 0)
        out.append((reference, f"{year:04d}-{month_number:02d}-{int(day):02d}", f"{hour_24:02d}:{minute}"))
    return out


def parse_embargo_line(markup: str) -> tuple[str, str] | None:
    """``(release date YYYY-MM-DD, time HH:MM ET)`` of a BEA news release page, ``None`` without an embargo line."""
    text = page_text(markup)
    match = re.search(
        r"EMBARGOED (?:UNTIL RELEASE AT|FOR RELEASE:) (\d{1,2}):(\d{2}) ([ap])\.m\.,? E[SD]T,? [a-z]+,? ([a-z]+) (\d{1,2}),? (\d{4})",
        text,
        flags=re.I,
    )
    if not match:
        return None
    hour, minute, half, month, day, year = match.groups()
    hour_24 = int(hour) % 12 + (12 if half.lower() == "p" else 0)
    return f"{int(year):04d}-{_month_number(month):02d}-{int(day):02d}", f"{hour_24:02d}:{minute}"
