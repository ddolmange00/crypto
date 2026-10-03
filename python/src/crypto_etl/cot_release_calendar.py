"""CFTC TFF publication calendar, checked 2026-10-03 (public GETs only).

Official evidence:
- https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm
  Friday 15:30 ET, normally Tuesday data; the displayed annual table is 2026.
- https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalSpecialAnnouncements/index.htm
  Actual ION catch-up announcements (2023-02-24 through 2023-03-21), Juneteenth
  2021, Christmas 2020, Carter mourning 2025, and 2025 shutdown schedules.
- https://www.cftc.gov/PressRoom/PressReleases/7864-19
  2018 shutdown catch-up plan, NOT proof that all planned dates were realized.
- https://www.cftc.gov/files/dea/cotarchives/2018/futures/financial_lf122418.htm
  Footer confirms "Updated February 1, 2019" for the Monday 2018-12-24 data.
- https://www.cftc.gov/files/dea/cotarchives/2019/futures/financial_lf031219.htm
  Footer confirms Updated March 15, 2019: normal timing after excluded catch-up.
- https://www.cftc.gov/PressRoom/PressReleases/9147-25
  REVISED 2025 catch-up table supersedes 9138-25; restored normal schedule Dec 29.
- https://www.cftc.gov/files/dea/cotarchives/2025/futures/financial_lf093025.htm
  Footer confirms "Updated November 19, 2025" for the first catch-up report.
- https://www.cftc.gov/files/dea/cotarchives/2025/futures/financial_lf<MMDDYY>.htm
  All 13 affected reports' Updated footers checked. December 23 data says
  Updated December 31 (NOT the planned December 29); use the later date. A
  footer may reflect a revision, so it conservatively dates this source version.
  That date-only revision is gated at next ET midnight plus the 30-minute buffer,
  since its intraday update time cannot be verified.
- https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/
  Historical observed holidays: suspect publication weeks are excluded if their
  CFTC release date could not be verified. No historical holiday date is guessed.
- https://www.nist.gov/pml/time-and-frequency-division/popular-links/daylight-saving-time-dst
  ET's post-2007 DST rule: second Sunday March / first Sunday November, 02:00.

The 30-minute buffer and seven-day observation window are the I47 B2 contract.
Windows need not install tzdata: ZoneInfo reads a small TZif v2 with the verified
post-2007 POSIX rule. This deliberately covers ONLY the calendar's 2017-2026 era.
Unknown shutdown/catch-up dates and unverified historical holiday weeks fail
closed. Future years require renewed official schedule verification.
"""

from __future__ import annotations

import datetime as dt
import io
import struct
from zoneinfo import ZoneInfo

from crypto_contracts.timeutil import DAY_US, MINUTE_US

VERIFIED_ON = "2026-10-03"
RELEASE_BUFFER_US = 30 * MINUTE_US
OBSERVATION_WINDOW_US = 7 * DAY_US
COVERAGE_START = dt.date(2017, 1, 1)
COVERAGE_END = dt.date(2027, 1, 1)
DATE_ONLY_UPDATE_AS_OFS = frozenset(("2025-12-23",))

# As-of dates are taken literally; some official reports use Monday holiday data.
HOLIDAY_RELEASE_DATES = {
    "2020-12-21": "2020-12-28",
    "2021-06-15": "2021-06-21",
    "2025-01-07": "2025-01-13",
    # 2026 annual release table, including Wednesday/Thursday processing holidays.
    "2025-12-30": "2026-01-05",
    "2026-06-16": "2026-06-22",
    "2026-06-30": "2026-07-06",
    "2026-11-10": "2026-11-16",
    "2026-11-24": "2026-11-30",
    "2026-12-22": "2026-12-28",
}
DELAYED_RELEASE_DATES = {
    "2018-12-24": "2019-02-01",
    # Each date below has an actual "Today ... issuing" special announcement.
    "2023-01-31": "2023-02-24",
    "2023-02-07": "2023-03-03",
    "2023-02-14": "2023-03-08",
    "2023-02-21": "2023-03-10",
    "2023-02-28": "2023-03-14",
    "2023-03-07": "2023-03-16",
    "2023-03-14": "2023-03-21",
    "2025-09-30": "2025-11-19",
    "2025-10-07": "2025-11-21",
    "2025-10-14": "2025-11-25",
    "2025-10-21": "2025-12-02",
    "2025-10-28": "2025-12-05",
    "2025-11-04": "2025-12-09",
    "2025-11-10": "2025-12-10",
    "2025-11-18": "2025-12-12",
    "2025-11-25": "2025-12-15",
    "2025-12-02": "2025-12-17",
    "2025-12-09": "2025-12-19",
    "2025-12-16": "2025-12-23",
    "2025-12-23": "2025-12-31",  # Actual source Updated footer, later than the revised schedule.
}
# Add only individually verified dates, never extrapolate a catch-up schedule.
UNVERIFIED_DELAY_RANGES = (
    ("2018-12-04", "2018-12-04", "Bush mourning: actual COT publication unverified"),
    # Normal timing resumes by the next as-of (2019-03-12), verified in its footer;
    # intervening dates have no individually verified publication instant here.
    ("2018-12-24", "2019-03-05", "2018 shutdown/catch-up: actual publication unverified"),
    ("2023-01-31", "2023-03-14", "ION interruption: actual publication unverified"),
    ("2025-09-30", "2025-12-23", "2025 shutdown/catch-up: actual publication unverified"),
)
# Nominal Fridays whose weeks include OPM-observed Wed/Thu/Fri holidays. Their
# historical CFTC annual schedules were not retrieved, so exclusion is safer
# than projecting the 2026 Monday-release convention backwards.
# unverified initial: 2024 candidates follow statutory dates (OPM's current page
# omits its 2024 table); they only EXCLUDE rows, never establish availability.
UNVERIFIED_HOLIDAY_FRIDAYS = frozenset((
    "2017-01-20", "2017-11-10", "2017-11-24",
    "2018-07-06", "2018-11-23",
    "2019-07-05", "2019-11-29", "2019-12-27",
    "2020-01-03", "2020-07-03", "2020-11-13", "2020-11-27", "2020-12-25",
    "2021-01-01", "2021-01-22", "2021-06-18", "2021-11-12", "2021-11-26", "2021-12-24", "2021-12-31",
    "2022-11-11", "2022-11-25",
    "2023-11-10", "2023-11-24",
    "2024-06-21", "2024-07-05", "2024-11-29", "2024-12-27",
    "2025-01-03", "2025-01-10", "2025-06-20", "2025-07-04", "2025-11-28", "2025-12-26",
))


class UnverifiedReleaseError(ValueError):
    """Availability cannot be established conservatively from official evidence."""


def validate_day(value: str) -> dt.date:
    day = dt.date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("date must be YYYY-MM-DD")
    return day


def build_eastern_zone() -> ZoneInfo:
    """ZoneInfo's own DST engine, fed the verified post-2007 ET rule (docs)."""
    header = b"TZif2" + bytes(15) + struct.pack(">6I", 0, 0, 0, 0, 2, 8)
    types = struct.pack(">lBB", -18000, 0, 0) + struct.pack(">lBB", -14400, 1, 4) + b"EST\0EDT\0"
    # With no transition array, v2's POSIX footer supplies all transitions.
    data = header + types + header + types + b"\nEST5EDT,M3.2.0/2,M11.1.0/2\n"
    return ZoneInfo.from_file(io.BytesIO(data), key="America/New_York")


EASTERN = build_eastern_zone()


def calculate_release_at_us(as_of: str) -> int:
    """Verified release-day 15:30 ET + buffer; raise for uncertain dates."""
    day = validate_day(as_of)
    if day.weekday() not in (0, 1):
        raise UnverifiedReleaseError("as-of is neither Monday nor Tuesday")
    nominal = day + dt.timedelta(days=4 - day.weekday())
    if day < COVERAGE_START or nominal >= COVERAGE_END:
        raise UnverifiedReleaseError("outside verified 2017-2026 release-calendar coverage")
    release_day = DELAYED_RELEASE_DATES.get(as_of) or HOLIDAY_RELEASE_DATES.get(as_of)
    if release_day is None:
        for start, end, reason in UNVERIFIED_DELAY_RANGES:
            if start <= as_of <= end:
                raise UnverifiedReleaseError(reason)
        if nominal.isoformat() in UNVERIFIED_HOLIDAY_FRIDAYS:
            raise UnverifiedReleaseError("holiday-affected week: actual CFTC publication unverified")
        release_day = nominal.isoformat()
    if as_of in DATE_ONLY_UPDATE_AS_OFS:
        released = dt.datetime.combine(validate_day(release_day) + dt.timedelta(days=1), dt.time(), tzinfo=EASTERN)
    else:
        released = dt.datetime.combine(validate_day(release_day), dt.time(15, 30), tzinfo=EASTERN)
    epoch_delta = released.astimezone(dt.timezone.utc) - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
    return epoch_delta.days * DAY_US + epoch_delta.seconds * 1_000_000 + RELEASE_BUFFER_US
