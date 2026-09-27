"""``crypto_etl macro calendar|daily`` (PLAN I38-c): builds the lake's macro artifacts under ``<lake-root>/macro/``.

- ``macro calendar --lake-root data/lake [--today YYYY-MM-DD]`` → ``macro_calendar.v1.json`` (``crypto_etl.macro_calendar``)
- ``macro daily --lake-root data/lake [--from 2016-09-01]`` → ``us_macro_daily.v1.json`` (``crypto_etl.macro_daily``);
  SP500 on FRED starts 2016-09-26, so the 200-observation average is readable from mid-2017, before the D-35 FINAL
  window (2018-01-01).

``FRED_API_KEY`` is read from the environment only and never printed (``crypto_etl.sources.fred``). No raw download is
kept: responses are parsed in memory and only the artifact is written. The stdout line reports counts, ranges and the
artifact sha256 (the runtime pins it in the run fingerprint). Exit codes: 0 ok · 2 refused or failed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

from crypto_etl import macro_calendar, macro_calendar_fetch, macro_daily
from crypto_etl.sources import fred, us_calendars

def _print(document: Any) -> None:
    sys.stdout.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _today(value: str | None) -> str:
    return value or dt.datetime.now(dt.timezone.utc).date().isoformat()


def run_calendar(args: argparse.Namespace) -> int:
    today = _today(args.today)
    try:
        collected = macro_calendar_fetch.collect_calendar(today)
        document = macro_calendar.build_calendar_document(collected["events"], collected["excluded"], collected["sources"])
    except (fred.FredError, us_calendars.CalendarError, macro_calendar.CalendarBuildError) as error:
        sys.stderr.write(f"macro calendar: {error}\n")
        return 2
    path, sha = macro_calendar.write_artifact(Path(args.lake_root), document)
    counts: dict[str, list[Any]] = {}
    for row in document["events"]:
        entry = counts.setdefault(row["kind"], [0, row["date_et"], row["date_et"]])
        entry[0] += 1
        entry[2] = row["date_et"]
    times = sorted({(row["kind"], row["time_et"], row["time_source"]) for row in document["events"]})
    _print({
        "artifact": str(path), "sha256": sha, "coverage": document["coverage"],
        "events": {kind: {"count": n, "first": first, "last": last} for kind, (n, first, last) in counts.items()},
        "times": [list(item) for item in times], "excluded": document["excluded"],
        "unverified_pce_times": collected["unverified_pce_times"],
    })
    return 0


def run_daily(args: argparse.Namespace) -> int:
    rows: dict[str, list[list[Any]]] = {}
    try:
        for series_id, (vintage_source, _) in macro_daily.SERIES.items():
            if vintage_source == "ALFRED_INITIAL_RELEASE":
                raw = macro_daily.merge_first_releases([
                    fred.fetch_initial_release(series_id, args.observation_start, start, end)
                    for start, end in macro_daily.REALTIME_WINDOWS
                ])
            else:
                raw = fred.fetch_current(series_id, args.observation_start)
            rows[series_id] = macro_daily.build_series_rows(series_id, raw)
    except (fred.FredError, macro_daily.DailyBuildError) as error:
        sys.stderr.write(f"macro daily: {error}\n")
        return 2
    document = macro_daily.build_daily_document(rows, _today(None))
    path, sha = macro_calendar.write_canonical_json(Path(args.lake_root) / "macro" / macro_daily.ARTIFACT_NAME, document)
    summary = {}
    for item in document["series"]:
        lags = [row[2] - macro_daily.end_of_day_et_us(row[0]) for row in item["observations"]]
        summary[item["id"]] = {
            "count": item["count"], "first": item["first"], "last": item["last"],
            "lag_days_after_obs_day_end": {"min": min(lags) / 86_400_000_000, "max": max(lags) / 86_400_000_000} if lags else None,
        }
    _print({"artifact": str(path), "sha256": sha, "series": summary})
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("macro", help="US macro calendar and daily series artifacts (PLAN I38-c)")
    commands = parser.add_subparsers(dest="macro_command", required=True, metavar="MACRO_COMMAND")
    calendar = commands.add_parser("calendar", help="scheduled CPI/NFP/PCE/FOMC releases -> macro/macro_calendar.v1.json")
    calendar.add_argument("--lake-root", required=True)
    calendar.add_argument("--today", help="UTC day that separates past from announced dates (default: today)")
    calendar.set_defaults(func=run_calendar)
    daily = commands.add_parser("daily", help="SP500/VIXCLS/DGS10/DTWEXBGS/DTWEXB first releases -> macro/us_macro_daily.v1.json")
    daily.add_argument("--lake-root", required=True)
    daily.add_argument("--from", dest="observation_start", default="2016-09-01")
    daily.set_defaults(func=run_daily)
