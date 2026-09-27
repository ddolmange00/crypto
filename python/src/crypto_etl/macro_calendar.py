"""US scheduled macro release calendar → ``data/lake/macro/macro_calendar.v1.json`` (PLAN I38-c C90-18; STRATEGY STATE-05
· D-30 · §18-0 · §21-1; ARCHITECTURE §10-2 "거시 달력·vintage = Python ``crypto_etl.macro`` → 레이크 macro", §3-3 R11).

**Events** = D-30's set only: CPI, NFP (BLS Employment Situation), PCE (BEA Personal Income and Outlays) and the FOMC
statement. GDP · ISM are not in the initial set (STATE-05).

**Dates** (the day the print hit the tape, not the reference month):
- CPI · NFP · PCE past = FRED ``release/dates`` (release 10 · 50 · 54, dates FRED actually published data). FRED also
  lists days without a headline release (BLS seasonal-factor revisions, a household-survey reissue); those are
  :data:`EXCLUDED_DATES`: from 2021-08 each checked against the BLS archives (Arm A backfill 2026-08-16,
  ``market_data/macro_calendar.py``); before 2021-08 the BLS archive is not reachable from this host (HTTP 403), so the
  February seasonal-factor days follow the same pattern and the kept date is the one the BLS release filename
  convention and the one-release-per-month rule give (unverified against the archive, documented). A month holding two remaining dates is refused unless listed in :data:`ALLOWED_DOUBLE_MONTHS`.
- CPI · NFP future = FRED's announced dates (``include_release_dates_with_no_data``; they equal BLS's schedule).
- PCE future = BEA's schedule page (FRED's future release-54 dates disagree with BEA, 2026-09-27).
- FOMC = the Federal Reserve calendar page (decision day of each scheduled meeting; notation votes skipped).

**Time of day** (STRATEGY §21-1): CPI · NFP · PCE 08:30 ET, FOMC 14:00 ET, the agencies' standing release times; a PCE
release whose BEA embargo line states another time (the post-lapse 10:00 ET releases) keeps the stated time
(``time_source = BEA_EMBARGO_LINE``). ET → UTC by the US rule (15 U.S.C. §260a as amended by the Energy Policy Act of
2005, in force since 2007: daylight time from the second Sunday of March 02:00 to the first Sunday of November 02:00),
computed with integer civil dates — no tz database, deterministic on every host.

**PIT** (``available_at``): a scheduled release is known in advance — BLS and BEA publish the next year's schedule in the
autumn, the Fed its meeting calendar more than a year ahead — but the publication day of each schedule is not recorded
here. Assumption: ``available_at = release_at − 24 h`` (:data:`NOTICE_US`), a lower bound on the notice of every release
in range, the 2025 appropriations-lapse reschedules included (announced days ahead). It claims less knowledge than the
truth, never more; D-30's widest lead (15 min) sits inside it.

**Coverage**: ``[COVERAGE_START, end)`` with ``end`` = the day after the earliest "last known event" among the four kinds
(after it some kind has no announced date; the runtime refuses a step outside coverage instead of reading "no event").
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from crypto_contracts.timeutil import DAY_US, HOUR_US, MINUTE_US

SCHEMA = "crypto.v3.macro_calendar.v1"
ARTIFACT_PATH = Path("macro") / "macro_calendar.v1.json"
COVERAGE_START = "2017-07-01"
NOTICE_US = 24 * HOUR_US  # # unverified initial (module docs "PIT")
FRED_RELEASES = {"CPI": 10, "NFP": 50, "PCE": 54}
STANDARD_TIME = {"CPI": "08:30", "NFP": "08:30", "PCE": "08:30", "FOMC": "14:00"}
MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
               "november", "december")

#: FRED release dates that are not a headline release (module docs).
EXCLUDED_DATES: dict[tuple[str, str], str] = {
    ("CPI", "2022-02-08"): "BLS seasonal-factor revision (not a CPI release; BLS CPI archive lists 2022-02-10)",
    ("CPI", "2023-02-10"): "BLS seasonal-factor revision (not a CPI release; BLS CPI archive lists 2023-02-14)",
    ("CPI", "2024-02-09"): "BLS seasonal-factor revision (not a CPI release; BLS CPI archive lists 2024-02-13)",
    ("NFP", "2024-01-10"): "FRED vintage without an Employment Situation release (BLS archive lists 2024-01-05 only)",
    ("CPI", "2019-02-11"): "BLS seasonal-factor revision (the January 2019 CPI release was 2019-02-13)",
    ("CPI", "2020-02-11"): "BLS seasonal-factor revision (the January 2020 CPI release was 2020-02-13)",
    ("CPI", "2021-02-08"): "BLS seasonal-factor revision (the January 2021 CPI release was 2021-02-10)",
    ("NFP", "2020-05-11"): "FRED vintage without an Employment Situation release (the April 2020 report was 2020-05-08)",
    ("PCE", "2025-12-23"): "BEA released GDP 3rd Quarter 2025 (Initial Estimate) that day, no Personal Income and Outlays "
                           "release (bea.gov news archive); GDP is not in the D-30 set",
}
#: Months with two genuine releases of one kind (early-month + late-month PCE, post-lapse catch-up).
ALLOWED_DOUBLE_MONTHS: set[tuple[str, str]] = {
    ("PCE", "2017-08"), ("PCE", "2018-03"), ("PCE", "2019-03"), ("PCE", "2020-10"),
    ("PCE", "2021-10"), ("PCE", "2022-12"), ("PCE", "2026-04"),
}


class CalendarBuildError(ValueError):
    """The sources disagree with the calendar contract."""


def civil_days(year: int, month: int, day: int) -> int:
    """Days since 1970-01-01 (proleptic Gregorian), H. Hinnant's integer algorithm (twin of
    ``crypto_domain::time::days_from_civil``)."""
    y = year - (1 if month <= 2 else 0)
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    mp = (month + 9) % 12
    doy = (153 * mp + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def weekday_of(days: int) -> int:
    """0 = Monday … 6 = Sunday (1970-01-01 was a Thursday)."""
    return (days + 3) % 7


def nth_sunday(year: int, month: int, n: int) -> int:
    first = civil_days(year, month, 1)
    offset = (6 - weekday_of(first)) % 7
    return first + offset + 7 * (n - 1)


def is_eastern_daylight(year: int, month: int, day: int, minute_of_day: int) -> bool:
    """US daylight time at local ET wall time (module docs); the skipped hour (02:00–03:00 on the March day) and the
    repeated hour (01:00–02:00 on the November day) are refused."""
    days = civil_days(year, month, day)
    start, end = nth_sunday(year, 3, 2), nth_sunday(year, 11, 1)
    if days == start and 120 <= minute_of_day < 180:
        raise CalendarBuildError(f"{year}-{month:02d}-{day:02d} {minute_of_day} min: nonexistent ET wall time")
    if days == end and 60 <= minute_of_day < 120:
        raise CalendarBuildError(f"{year}-{month:02d}-{day:02d} {minute_of_day} min: ambiguous ET wall time")
    if days == start:
        return minute_of_day >= 120
    if days == end:
        return minute_of_day < 60
    return start < days < end


def eastern_to_utc_us(date: str, clock: str) -> int:
    """Epoch µs of ET wall time ``date`` (``YYYY-MM-DD``) ``clock`` (``HH:MM``)."""
    year, month, day = (int(part) for part in date.split("-"))
    hour, minute = (int(part) for part in clock.split(":"))
    minute_of_day = hour * 60 + minute
    offset_hours = 4 if is_eastern_daylight(year, month, day, minute_of_day) else 5
    return civil_days(year, month, day) * DAY_US + minute_of_day * MINUTE_US + offset_hours * HOUR_US


@dataclass(frozen=True)
class CalendarEvent:
    kind: str
    date_et: str
    time_et: str
    date_source: str
    time_source: str

    def document(self) -> dict[str, Any]:
        release_at = eastern_to_utc_us(self.date_et, self.time_et)
        return {
            "kind": self.kind, "date_et": self.date_et, "time_et": self.time_et, "release_at_us": release_at,
            "available_at_us": release_at - NOTICE_US, "date_source": self.date_source, "time_source": self.time_source,
        }


def select_release_dates(kind: str, dates: list[str], start: str) -> tuple[list[str], list[dict[str, str]]]:
    """``(kept dates, excluded rows)`` of one FRED release from ``start`` (module docs); a month with two kept dates
    outside :data:`ALLOWED_DOUBLE_MONTHS` is refused."""
    kept, excluded = [], []
    for date in sorted(set(dates)):
        if date < start:
            continue
        reason = EXCLUDED_DATES.get((kind, date))
        if reason:
            excluded.append({"kind": kind, "date": date, "reason": reason})
        else:
            kept.append(date)
    months: dict[str, int] = {}
    for date in kept:
        months[date[:7]] = months.get(date[:7], 0) + 1
    doubles = sorted(month for month, count in months.items() if count > 1 and (kind, month) not in ALLOWED_DOUBLE_MONTHS)
    if doubles:
        raise CalendarBuildError(f"{kind}: months with two release dates not explained: {doubles}")
    return kept, excluded


def compute_coverage_end(events: list[CalendarEvent]) -> str:
    """The day after the earliest last event among the four kinds (module docs "Coverage")."""
    last = {}
    for event in events:
        last[event.kind] = max(last.get(event.kind, ""), event.date_et)
    missing = sorted(set(STANDARD_TIME) - set(last))
    if missing:
        raise CalendarBuildError(f"no events of {missing}")
    year, month, day = (int(part) for part in min(last.values()).split("-"))
    days = civil_days(year, month, day) + 1
    return format_days(days)


def format_days(days: int) -> str:
    z = days + 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    day = doy - (153 * mp + 2) // 5 + 1
    month = mp + 3 if mp < 10 else mp - 9
    year = yoe + era * 400 + (1 if month <= 2 else 0)
    return f"{year:04d}-{month:02d}-{day:02d}"


def build_calendar_document(events: list[CalendarEvent], excluded: list[dict[str, str]], sources: list[dict[str, str]]) -> dict[str, Any]:
    """The artifact document (events sorted by release instant, then kind)."""
    rows = sorted((event.document() for event in events), key=lambda row: (row["release_at_us"], row["kind"]))
    keys = [(row["kind"], row["date_et"]) for row in rows]
    if len(keys) != len(set(keys)):
        raise CalendarBuildError("duplicate (kind, date) events")
    end = compute_coverage_end(events)
    return {
        "schema": SCHEMA,
        "coverage": {
            "start": COVERAGE_START, "end": end,
            "start_us": civil_days(*map(int, COVERAGE_START.split("-"))) * DAY_US,
            "end_us": civil_days(*map(int, end.split("-"))) * DAY_US,
        },
        "rules": {
            "available_at": "release_at_us - 24h (assumption: schedules are published months ahead; module docs PIT)",
            "time_of_day": "ET wall time; US daylight time 2nd Sunday March 02:00 .. 1st Sunday November 02:00",
            "events": "CPI, NFP, PCE, FOMC statement (STRATEGY D-30); GDP and ISM excluded (STATE-05)",
        },
        "sources": sources,
        "excluded": sorted(excluded, key=lambda row: (row["date"], row["kind"])),
        "events": rows,
    }


def write_artifact(lake_root: Path, document: dict[str, Any]) -> tuple[Path, str]:
    """Writes the canonical JSON (sorted keys, LF) atomically; ``(path, sha256)``."""
    path = lake_root / ARTIFACT_PATH
    return write_canonical_json(path, document)


def write_canonical_json(path: Path, document: dict[str, Any]) -> tuple[Path, str]:
    """Canonical JSON bytes (sorted keys, ``,``/``:`` separators, one trailing LF) written via a temp file."""
    data = (json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes(data)
    temp.replace(path)
    return path, hashlib.sha256(data).hexdigest()
