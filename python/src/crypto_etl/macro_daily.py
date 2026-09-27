"""US macro daily series → ``data/lake/macro/us_macro_daily.v1.json`` (PLAN I38-c C90-19; STRATEGY §18-0 8 · §21-2;
ARCHITECTURE §10-2 "거시 달력·vintage", §3-3 R14).

Series (FRED ids): ``SP500`` (S&P 500 close, S&P Dow Jones Indices; FRED keeps 10 years, first observation 2016-09-26),
``VIXCLS`` (Cboe VIX close), ``DGS10`` (10-year Treasury constant maturity, H.15, percent), ``DTWEXBGS`` (nominal broad
US dollar index, H.10; its ALFRED first releases before 2019-02 do not exist) and ``DTWEXB`` (the pre-2020 broad dollar
index, first releases 2017-01 … 2020-01; the runtime reads it before DTWEXBGS and never computes a change across the
two). Values are stored as
integers × 1e8 parsed from FRED's decimal strings (no float); FRED's ``.`` (no observation: holidays) is dropped.

**PIT** (``available_at_us``), never later knowledge than the day it could have been read on FRED:
- ``VIXCLS`` · ``DGS10`` · ``DTWEXBGS`` = ALFRED initial release (``output_type=4``): the value of the first vintage and
  its vintage date ``V``; ``available_at`` = end of ``V`` in ET (next day 00:00 ET, the intraday posting time is not
  recorded — conservative). STRATEGY §18-0 8: actual = first release, no later vintage.
- ``SP500`` is not kept by ALFRED (API: "does not exist in ALFRED"). FRED posts it the next business day; rule
  ``available_at`` = end of the second weekday after the observation (ET) — one weekday of margin for a US holiday.
  Index closes are not revised, so the current value is the first-release value. # unverified initial
- An ALFRED row whose first vintage precedes its own observation day (seen on US holidays, e.g. VIXCLS 2022-05-30 in
  the 2022-05-27 vintage) has no honest availability and is dropped.
- ``available_at`` is made non-decreasing along each series (a later observation is never readable before an earlier
  one; only ever delays, never advances).
"""

from __future__ import annotations

from typing import Any

from crypto_etl.macro_calendar import civil_days, eastern_to_utc_us, format_days, weekday_of

SCHEMA = "crypto.v3.us_macro_daily.v1"
ARTIFACT_NAME = "us_macro_daily.v1.json"
#: FRED id → (vintage source, human description).
SERIES = {
    "SP500": ("FRED_CURRENT_NEXT_BUSINESS_DAY", "S&P 500 close (S&P Dow Jones Indices via FRED)"),
    "VIXCLS": ("ALFRED_INITIAL_RELEASE", "Cboe VIX close (via FRED/ALFRED)"),
    "DGS10": ("ALFRED_INITIAL_RELEASE", "10-year Treasury constant maturity, percent (H.15 via FRED/ALFRED)"),
    "DTWEXBGS": ("ALFRED_INITIAL_RELEASE", "Nominal broad US dollar index (H.10 via FRED/ALFRED)"),
    "DTWEXB": ("ALFRED_INITIAL_RELEASE", "Nominal broad dollar index, pre-2020 H.10 definition (discontinued 2020-01; "
                                         "read before DTWEXBGS, never across the splice)"),
}
#: ALFRED vintage windows (each under ALFRED's 2000-vintage cap per request); an observation's first release is the
#: earliest ``realtime_start`` over the windows (a window starting after the true first vintage reports its own start).
REALTIME_WINDOWS = (("2016-12-01", "2021-06-30"), ("2021-07-01", "9999-12-31"))
SP500_LAG_WEEKDAYS = 2  # # unverified initial (module docs)


class DailyBuildError(ValueError):
    """A FRED row that does not fit the artifact contract."""


def parse_e8(text: str) -> int:
    """Decimal string → integer × 1e8, exact; a non-zero ninth fraction digit is refused."""
    text = text.strip()
    negative = text.startswith("-")
    whole, _, fraction = text.lstrip("+-").partition(".")
    if len(fraction) > 8 and set(fraction[8:]) == {"0"}:
        fraction = fraction[:8]
    if not whole.isdigit() or (fraction and not fraction.isdigit()) or len(fraction) > 8:
        raise DailyBuildError(f"value {text!r} is not a decimal with at most 8 fraction digits")
    value = int(whole) * 100_000_000 + int((fraction + "00000000")[:8])
    return -value if negative else value


def end_of_day_et_us(date: str) -> int:
    """00:00 ET of the day after ``date`` (the end of ``date`` in ET), epoch µs."""
    year, month, day = (int(part) for part in date.split("-"))
    return eastern_to_utc_us(format_days(civil_days(year, month, day) + 1), "00:00")


def add_weekdays(date: str, count: int) -> str:
    """``date`` plus ``count`` weekdays (Saturday and Sunday skipped)."""
    year, month, day = (int(part) for part in date.split("-"))
    days = civil_days(year, month, day)
    while count > 0:
        days += 1
        if weekday_of(days) < 5:
            count -= 1
    return format_days(days)


def build_series_rows(series_id: str, rows: list[dict[str, str]]) -> list[list[Any]]:
    """``[[date, value_e8, available_at_us, vintage_date | None], …]`` ascending by date (module docs "PIT")."""
    vintage_source = SERIES[series_id][0]
    out: list[list[Any]] = []
    floor = 0
    for row in sorted(rows, key=lambda item: item["date"]):
        if row["value"].strip() == ".":
            continue
        date = row["date"]
        if vintage_source == "ALFRED_INITIAL_RELEASE":
            vintage = row["realtime_start"]
            if vintage < date:
                continue  # a first vintage before its own day (a holiday placeholder): no PIT reading, dropped
            available = end_of_day_et_us(vintage)
        else:
            vintage = None
            available = end_of_day_et_us(add_weekdays(date, SP500_LAG_WEEKDAYS))
        floor = max(floor, available)
        out.append([date, parse_e8(row["value"]), floor, vintage])
    if len({row[0] for row in out}) != len(out):
        raise DailyBuildError(f"{series_id}: duplicate observation dates")
    return out


def merge_first_releases(windows: list[list[dict[str, str]]]) -> list[dict[str, str]]:
    """Per observation date the row with the earliest ``realtime_start`` over the ALFRED windows."""
    best: dict[str, dict[str, str]] = {}
    for rows in windows:
        for row in rows:
            kept = best.get(row["date"])
            if kept is None or row["realtime_start"] < kept["realtime_start"]:
                best[row["date"]] = row
    return [best[date] for date in sorted(best)]


def build_daily_document(series_rows: dict[str, list[list[Any]]], retrieved_on: str) -> dict[str, Any]:
    """The artifact document, series in :data:`SERIES` order."""
    series = []
    for series_id, (vintage_source, description) in SERIES.items():
        rows = series_rows[series_id]
        series.append({
            "id": series_id, "description": description, "vintage_source": vintage_source, "retrieved_on": retrieved_on,
            "first": rows[0][0] if rows else None, "last": rows[-1][0] if rows else None, "count": len(rows),
            "observations": rows,
        })
    return {
        "schema": SCHEMA,
        "rules": {
            "value": "integer x 1e8 of FRED's decimal string",
            "available_at": "ALFRED first-vintage day end (ET); SP500: end of the 2nd weekday after the observation (ET); non-decreasing",
        },
        "series": series,
    }

