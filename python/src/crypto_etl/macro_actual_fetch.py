"""Network half of the actual-value pipeline (``crypto_etl.macro_actual`` holds the pure contract).

**CPI · core PCE · NFP**: the calendar's release date is matched to its FRED observation through the same ALFRED
initial-release rows :mod:`crypto_etl.macro_daily` already reads for the daily artifact (``realtime_start ==
date_et`` — the calendar itself came from these releases, module docs of ``macro_calendar``, so every remaining
date matches except a release FRED does not carry under this series id, recorded as ``NO_FRED_FIRST_RELEASE_ON_DATE``
rather than assumed). The matched observation's month is the reference; the prior month is read at the *same*
vintage (:func:`fred.fetch_vintage_snapshot`) so both sides of the change are what a reader saw that morning.

**FOMC**: reuses :func:`crypto_etl.macro_expectation_fetch.find_event_ticker` to locate the Kalshi event, then
reads which :data:`crypto_etl.macro_expectation.FOMC_BP_TABLE` outcome market settled ``result == "yes"``.
"""

from __future__ import annotations

from typing import Any

from crypto_etl import macro_actual as actual
from crypto_etl import macro_daily
from crypto_etl import macro_expectation as expectation
from crypto_etl import macro_expectation_fetch as expectation_fetch
from crypto_etl.sources import fred, kalshi


def _month_start(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}-01"


def _load_first_releases(series_id: str, coverage_start: str) -> dict[str, str]:
    """``{release date (realtime_start): observation date}`` over :data:`macro_daily.REALTIME_WINDOWS`."""
    windows = [
        fred.fetch_initial_release(series_id, coverage_start, start, end) for start, end in macro_daily.REALTIME_WINDOWS
    ]
    merged = macro_daily.merge_first_releases(windows)
    return {row["realtime_start"]: row["date"] for row in merged}


def _cpi_pce_nfp_row(kind: str, date_et: str, release_at_us: int, first_releases: dict[str, str]) -> dict[str, Any]:
    series_id = actual.SERIES_FOR_KIND[kind]
    obs_date = first_releases.get(date_et)
    if obs_date is None:
        return actual.build_actual_row(kind, date_et, release_at_us, "", None, "FRED_FIRST_RELEASE",
                                        status="UNMEASURED", exclusion_reason="NO_FRED_FIRST_RELEASE_ON_DATE")
    year, month = int(obs_date[:4]), int(obs_date[5:7])
    prior_year, prior_month = (year - 1, 12) if month == 1 else (year, month - 1)
    prior_date = _month_start(prior_year, prior_month)
    rows = fred.fetch_vintage_snapshot(series_id, prior_date, obs_date, date_et)
    by_date = {row["date"]: row["value"] for row in rows if row["value"].strip() != "."}
    if prior_date not in by_date or obs_date not in by_date:
        return actual.build_actual_row(kind, date_et, release_at_us, obs_date[:7], None, "FRED_FIRST_RELEASE",
                                        status="UNMEASURED", exclusion_reason="NO_VINTAGE_SNAPSHOT_ROW")
    prior_e8, current_e8 = macro_daily.parse_e8(by_date[prior_date]), macro_daily.parse_e8(by_date[obs_date])
    value = actual.mom_percent_e8(prior_e8, current_e8) if kind != "NFP" else actual.level_change_e8(prior_e8, current_e8)
    return actual.build_actual_row(kind, date_et, release_at_us, obs_date[:7], value, "FRED_FIRST_RELEASE")


def _fomc_row(date_et: str, release_at_us: int, events_cache: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    series_ticker = expectation.SERIES_TICKER["FOMC"]
    events_cache.setdefault(series_ticker, kalshi.fetch_events(series_ticker))
    ticker, reference = expectation_fetch.find_event_ticker("FOMC", date_et, events_cache[series_ticker])
    if ticker is None:
        return actual.build_actual_row("FOMC", date_et, release_at_us, "", None, "KALSHI_SETTLEMENT",
                                        status="UNMEASURED", exclusion_reason="NO_KALSHI_EVENT")
    markets = kalshi.fetch_event_markets(ticker)
    settled = [m for m in markets if m.get("result") == "yes"]
    code = settled[0]["ticker"].rpartition("-")[2] if settled else None
    if code not in expectation.FOMC_BP_TABLE:
        return actual.build_actual_row("FOMC", date_et, release_at_us, reference, None, "KALSHI_SETTLEMENT",
                                        status="UNMEASURED", exclusion_reason="NO_SETTLED_OUTCOME")
    bp = expectation.FOMC_BP_TABLE[code]
    return actual.build_actual_row("FOMC", date_et, release_at_us, reference, bp * actual.E8, "KALSHI_SETTLEMENT")


def collect_actual(calendar_events: list[dict[str, Any]], coverage_start: str, *, today: str,
                   previous: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every calendar release's actual record whose release has already happened by ``today`` (module docs);
    future releases are skipped (no actual exists yet). ``previous`` rows (the caller passes MEASURED rows and settled
    old exclusions) are reused as they are (a first-release vintage never changes), so a refresh only asks FRED/Kalshi for releases still unmeasured."""
    reuse = {(r["kind"], r["release_at_us"]): r for r in (previous or [])}
    first_release_cache: dict[str, dict[str, str]] = {}
    fomc_events_cache: dict[str, list[dict[str, Any]]] = {}
    rows: list[dict[str, Any]] = []
    for release in calendar_events:
        kind, date_et, release_at_us = release["kind"], release["date_et"], release["release_at_us"]
        if date_et > today:
            continue
        if (kind, release_at_us) in reuse:
            rows.append(reuse[(kind, release_at_us)])
            continue
        if kind == "FOMC":
            rows.append(_fomc_row(date_et, release_at_us, fomc_events_cache))
            continue
        series_id = actual.SERIES_FOR_KIND[kind]
        first_release_cache.setdefault(series_id, _load_first_releases(series_id, coverage_start))
        rows.append(_cpi_pce_nfp_row(kind, date_et, release_at_us, first_release_cache[series_id]))
    return rows
