"""Network half of the Kalshi expectation pipeline (``crypto_etl.macro_expectation`` holds the pure contract):
matches each ``macro_calendar.v1.json`` release to its Kalshi event, reads its ladder (or FOMC outcome) tickers and
their pre-release snapshot candle.

**Matching** (module docs of ``macro_expectation``): Kalshi's ``sub_title`` gives the reference period directly —
``"In <Mon> <yyyy>"`` (CPI · NFP · PCE, the month the print measures) or ``"On <Mon> <d>, <yyyy>"`` (FOMC, the
decision day, when the newer naming states it) — so the calendar's release date only has to be turned into the
*expected* reference (release month − 1 for CPI/NFP/PCE, module docs ``previous_month``; the release's own month
for FOMC) to look it up; a release whose true reference differs from this rule (a rare BLS/BEA catch-up month) then
simply finds no match and is excluded (``NO_KALSHI_EVENT``), never a silent mismatch. A found event is still
checked against its own markets' ``close_time`` (within :data:`CLOSE_TOLERANCE_DAYS` of the release date) before
its ladder is read, so a wrong guess cannot pass silently either (``KALSHI_EVENT_MISMATCH``).
"""

from __future__ import annotations

import re
from typing import Any

from crypto_contracts.timeutil import DAY_US
from crypto_etl import macro_expectation as expectation
from crypto_etl.macro_calendar import MONTH_NAMES
from crypto_etl.sources import kalshi

#: Both spellings map to the month number (probed 2026-09-28: older events spell the full name, e.g.
#: ``"In June 2022"``; newer ones abbreviate, e.g. ``"In Dec 2026"``).
ABBREV_MONTH = {
    label: index + 1
    for index, name in enumerate(MONTH_NAMES)
    for label in (name.title(), name[:3].title())
}
_MONTH_YEAR = re.compile(r"In ([A-Za-z]+) (\d{4})")
_FOMC_DAY = re.compile(r"On ([A-Za-z]+) (\d{1,2}), (\d{4})")
#: A matched Kalshi event's markets must close within this many days of the calendar release (module docs).
CLOSE_TOLERANCE_DAYS = 5
#: Candlestick lookback before a release (some ladders open months ahead). # unverified initial
CANDLE_LOOKBACK_US = 150 * DAY_US


def previous_month(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def parse_reference_month(sub_title: str) -> tuple[int, int] | None:
    match = _MONTH_YEAR.match(sub_title)
    if not match or match.group(1).title() not in ABBREV_MONTH:
        return None
    return int(match.group(2)), ABBREV_MONTH[match.group(1).title()]


def parse_fomc_day(sub_title: str) -> str | None:
    match = _FOMC_DAY.match(sub_title)
    if not match or match.group(1).title() not in ABBREV_MONTH:
        return None
    month = ABBREV_MONTH[match.group(1).title()]
    return f"{int(match.group(3)):04d}-{month:02d}-{int(match.group(2)):02d}"


def find_event_ticker(kind: str, date_et: str, events: list[dict[str, Any]]) -> tuple[str | None, str]:
    """``(event_ticker, reference)`` matched by ``sub_title`` (module docs); ``(None, "")`` without a match."""
    year, month = (int(part) for part in date_et.split("-")[:2])
    if kind == "FOMC":
        by_day = {parse_fomc_day(e.get("sub_title", "")): e["event_ticker"] for e in events}
        if date_et in by_day and by_day[date_et] is not None:
            return by_day[date_et], date_et
        by_month = {parse_reference_month(e.get("sub_title", "")): e["event_ticker"] for e in events}
        ticker = by_month.get((year, month))
        return (ticker, f"{year:04d}-{month:02d}") if ticker else (None, "")
    ref_year, ref_month = previous_month(year, month)
    by_month = {parse_reference_month(e.get("sub_title", "")): e["event_ticker"] for e in events}
    ticker = by_month.get((ref_year, ref_month))
    return (ticker, f"{ref_year:04d}-{ref_month:02d}") if ticker else (None, "")


def _close_dates(markets: list[dict[str, Any]]) -> list[str]:
    return sorted({m["close_time"][:10] for m in markets if m.get("close_time")})


def markets_match_release(markets: list[dict[str, Any]], date_et: str) -> bool:
    """`True` when some market of the event closes within :data:`CLOSE_TOLERANCE_DAYS` of ``date_et`` (module
    docs); string-date arithmetic via day count is exact for ISO dates so this compares Julian-like ordinals."""
    from crypto_etl.macro_calendar import civil_days

    target = civil_days(*map(int, date_et.split("-")))
    for close_date in _close_dates(markets):
        days = civil_days(*map(int, close_date.split("-")))
        if abs(days - target) <= CLOSE_TOLERANCE_DAYS:
            return True
    return False


def _candle_fetcher(series_ticker: str, ticker: str, release_at_us: int) -> list[dict[str, Any]]:
    start_s = (release_at_us - CANDLE_LOOKBACK_US) // 1_000_000
    end_s = release_at_us // 1_000_000
    return kalshi.fetch_candlesticks(series_ticker, ticker, start_s, end_s, period_interval=60)


def _ladder_thresholds(markets: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for market in markets:
        try:
            out[market["ticker"]] = expectation.parse_threshold_e8(market["ticker"])
        except expectation.ExpectationBuildError:
            continue
    return out


def _fomc_outcome_snapshot(series_ticker: str, markets: list[dict[str, Any]], release_at_us: int) -> tuple[dict[str, int], int]:
    mids: dict[str, int] = {}
    latest = 0
    for market in markets:
        ticker = market["ticker"]
        code = ticker.rpartition("-")[2]
        if code not in expectation.FOMC_BP_TABLE:
            continue
        candles = _candle_fetcher(series_ticker, ticker, release_at_us)
        candle = expectation.select_snapshot_candle(candles, release_at_us)
        if candle is None:
            continue
        mid = expectation.candle_mid_e8(candle)
        if mid is None:
            continue
        mids[code] = mid
        latest = max(latest, candle["end_period_ts"] * 1_000_000)
    return mids, latest


def collect_expectation(calendar_events: list[dict[str, Any]], previous: dict[str, Any] | None = None,
                        *, settled_before: str | None = None) -> dict[str, Any]:
    """Every calendar release's expectation record, or an exclusion row (module docs). With ``previous``, a
    MEASURED event is reused, and an exclusion for a release before ``settled_before`` is kept as it was (the
    pre-release snapshot of a settled market does not change); only the rest is fetched again. A release whose
    Kalshi history no longer answers becomes an exclusion row instead of failing the whole artifact."""
    reuse = {(e["kind"], e["release_at_us"]): expectation.upgrade_units(e)
             for e in (previous or {}).get("events", []) if e.get("status") == "MEASURED"}
    kept = {(x["kind"], x["date"]): x for x in (previous or {}).get("excluded", []) if settled_before and x["date"] < settled_before}
    events_cache: dict[str, list[dict[str, Any]]] = {}
    rows: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for release in calendar_events:
        kind, date_et, release_at_us = release["kind"], release["date_et"], release["release_at_us"]
        if (kind, release_at_us) in reuse:
            rows.append(reuse[(kind, release_at_us)])
            continue
        if (kind, date_et) in kept:
            excluded.append(kept[(kind, date_et)])
            continue
        try:
            one = _collect_one(kind, date_et, release_at_us, events_cache)
        except kalshi.KalshiError as error:
            excluded.append({"kind": kind, "date": date_et, "reason": f"KALSHI_FETCH_FAILED: {str(error)[:120]}"})
            continue
        (excluded if "reason" in one else rows).append(one)
    return {"events": rows, "excluded": excluded}


def _collect_one(kind: str, date_et: str, release_at_us: int, events_cache: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """One release: its expectation document, or ``{kind, date, reason}`` when it is excluded."""
    series_ticker = expectation.SERIES_TICKER[kind]
    events_cache.setdefault(series_ticker, kalshi.fetch_events(series_ticker))
    ticker, reference = find_event_ticker(kind, date_et, events_cache[series_ticker])
    if ticker is None:
        return {"kind": kind, "date": date_et, "reason": "NO_KALSHI_EVENT"}
    markets = kalshi.fetch_event_markets(ticker)
    if not markets:
        return {"kind": kind, "date": date_et, "reason": "NO_MARKETS"}
    if not markets_match_release(markets, date_et):
        return {"kind": kind, "date": date_et, "reason": "KALSHI_EVENT_MISMATCH"}
    if kind == "FOMC":
        mids, available_at = _fomc_outcome_snapshot(series_ticker, markets, release_at_us)
        return expectation.build_fomc_document(ticker, reference, release_at_us, mids, available_at)
    thresholds = _ladder_thresholds(markets)
    rungs, available_at = expectation.build_ladder_rungs(kind, series_ticker, thresholds, release_at_us, _candle_fetcher)
    return expectation.build_ladder_document(kind, ticker, reference, release_at_us, rungs, available_at)
