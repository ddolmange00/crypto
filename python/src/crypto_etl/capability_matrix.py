"""Coverage matrix of the H1 lake (PLAN I21 C20-03, ARCHITECTURE.md §3-10 capability tiers), read-only.

Rows (symbol × stream × UTC year × tier):

- ``H1_CORE_HISTORY``: lake series ``bars_1m`` and ``mark_1m`` (Binance USDⓈ-M) and Kraken ``bars_1m``, from
  lake manifests and/or staging jobs (so it works before any ingest). Only the ``open_time`` column is
  read — no price statistic is computed. Per cell: start/end of the rows, expected minutes (every minute
  of ``[max(year start, first row), min(year end, last row + 1m))``), present minutes (distinct
  open_time; revisions and repeated inputs count once), absent minutes, hours without any minute, the
  ids of the FINAL_LOCK / BURNED ledger rows that overlap the cell and the source-defect minutes of
  ``config/v3/lake_source_defects.toml`` in the cell (excluded at staging, so they are absent). Absent
  minutes are split by the collected windows (manifest ``jobs[].window``, staging ``window``): inside a
  window they mean the contract's ``empty_interval_semantics`` (Binance ``GAP`` = data missing, Kraken
  ``NO_TRADE`` = no trade in that minute); outside every window they were not collected. A manifest
  whose jobs carry no window gives ``null`` for the split (unknown, never 0).
- ``H2_DERIVATIVES_HISTORY``: funding (monthly files) and metrics (daily files) coverage from the replay
  inventory only (file level: expected, present, absent periods).
- ``excluded_series``: series excluded by decision (Kraken BNB: ``excluded: source defect``).

Per (venue, symbol) the span "공통 coverage 시작일 ~ 잠금 경계": the common coverage start (latest first
row over the venue's H1 streams: Binance bars_1m + mark_1m, Kraken bars_1m), the coverage end, the
first FINAL_LOCK/BURNED window boundary after that start and the ledger status of the segments
between them. The ledger and the defect registry are verified first; either failing stops the command.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from crypto_contracts.timeutil import DAY_US, HOUR_US, MINUTE_US, civil_from_days, days_from_civil
from crypto_etl import holdout
from crypto_etl.kraken_ohlcvt import EXCLUDED_STATUS, EXCLUDED_SYMBOLS
from crypto_etl.lake_locks import BURNED, FINAL_LOCK, LockMask, LockWindow, load_lock_windows, merge_windows, subtract_windows
from crypto_etl.lake_read import (
    STAGING_DIR, LakeReadError, SeriesFile, collect_series_files, find_staging_jobs, iter_series, load_series_windows, read_open_times, write_json_report,
)
from crypto_etl.lake_schema import LakeContractError, load_lake_table
from crypto_etl.lake_source_defects import SourceDefectError, load_source_defects
from crypto_etl.sources.replay_inventory import format_day, period_start_us

MATRIX_SCHEMA = "crypto.v3.etl.coverage_matrix.v1"
TIER_H1 = "H1_CORE_HISTORY"
TIER_H2 = "H2_DERIVATIVES_HISTORY"
H1_STREAMS = {"binance_um": ("bars_1m", "mark_1m"), "kraken": ("bars_1m",)}
H2_STREAMS = ("fundingRate", "metrics")
NOT_COLLECTED = "not collected (outside every staged/ingested job window)"


class CoverageError(Exception):
    """An input cannot be read; no matrix is written."""


@dataclass(frozen=True)
class SeriesInputs:
    """What one series' rows are judged against."""

    venue: str
    symbol: str
    stream: str
    meaning: str  # empty_interval_semantics of the venue
    ledger: Sequence[LockWindow]
    collected: list[tuple[int, int | None]] | None  # merged job windows; None = not recorded
    defects: tuple[int, ...]  # registry open_time_us of this series


def _year_bounds(year: int) -> tuple[int, int]:
    return days_from_civil(year, 1, 1) * DAY_US, days_from_civil(year + 1, 1, 1) * DAY_US


def _year_of(instant_us: int) -> int:
    return civil_from_days(instant_us // DAY_US)[0]


def _overlapping_rows(windows: Sequence[LockWindow], symbol: str, venue: str, kind: str, t0: int, t1: int) -> list[str]:
    return [
        window.row_id
        for window in windows
        if window.kind == kind and window.is_for(symbol, venue) and window.t0_us < t1 and (window.t1_us is None or t0 < window.t1_us)
    ]


def read_series_minutes(files: Sequence[SeriesFile]) -> np.ndarray:
    """Distinct open_time values (µs, ascending) of one series; only the open_time column is read."""
    arrays = [read_open_times(file) for file in files]
    return np.unique(np.concatenate(arrays)) if arrays else np.zeros(0, dtype=np.int64)


def compute_absent_split(inputs: SeriesInputs, t0: int, t1: int, inside: np.ndarray) -> dict[str, int | None]:
    """Absent minutes of ``[t0, t1)`` inside the collected windows (empty-interval meaning) and outside them (not collected)."""
    if inputs.collected is None:
        return {"collected_minutes": None, "absent_in_collected": None, "absent_not_collected": None}
    outside = subtract_windows(t0, t1, inputs.collected)
    collected = (t1 - t0 - sum(b - a for a, b in outside)) // MINUTE_US
    present_collected = int(np.count_nonzero(LockMask(inputs.collected).compute_locked(inside)))
    absent_in = collected - present_collected
    absent_total = (t1 - t0) // MINUTE_US - inside.size
    return {"collected_minutes": int(collected), "absent_in_collected": int(absent_in), "absent_not_collected": int(absent_total - absent_in)}


def build_h1_rows(inputs: SeriesInputs, minutes: np.ndarray) -> list[dict[str, Any]]:
    """One row per UTC year between the first and last minute of the series."""
    if minutes.size == 0:
        return []
    first, last_end = int(minutes[0]), int(minutes[-1]) + MINUTE_US
    rows = []
    for year in range(_year_of(first), _year_of(last_end - 1) + 1):
        year_t0, year_t1 = _year_bounds(year)
        t0, t1 = max(year_t0, first), min(year_t1, last_end)
        inside = minutes[(minutes >= t0) & (minutes < t1)]
        expected = (t1 - t0) // MINUTE_US
        hours_expected = (t1 - 1) // HOUR_US - t0 // HOUR_US + 1
        rows.append(
            {
                "venue": inputs.venue, "symbol": inputs.symbol, "stream": inputs.stream, "tier": TIER_H1, "year": year,
                "start_us": int(inside[0]) if inside.size else None, "end_us": int(inside[-1]) + MINUTE_US if inside.size else None,
                "start": holdout.format_utc(int(inside[0])) if inside.size else None,
                "end": holdout.format_utc(int(inside[-1]) + MINUTE_US) if inside.size else None,
                "expected_minutes": int(expected), "present_minutes": int(inside.size), "absent_minutes": int(expected - inside.size),
                "absent_rate": round((expected - inside.size) / expected, 6) if expected else None,
                "absent_meaning": inputs.meaning, **compute_absent_split(inputs, t0, t1, inside),
                "source_defect_minutes": [holdout.format_utc(instant) for instant in inputs.defects if t0 <= instant < t1],
                "expected_hours": int(hours_expected), "hours_without_minute": int(hours_expected - np.unique(inside // HOUR_US).size),
                "final_lock_rows": _overlapping_rows(inputs.ledger, inputs.symbol, inputs.venue, FINAL_LOCK, t0, t1),
                "burned_rows": _overlapping_rows(inputs.ledger, inputs.symbol, inputs.venue, BURNED, t0, t1),
            }
        )
    return rows


def build_span(venue: str, symbol: str, series_minutes: dict[str, np.ndarray], windows: Sequence[LockWindow]) -> dict[str, Any]:
    """Common coverage start → first FINAL_LOCK/BURNED boundary, with the ledger status of every segment to the coverage end."""
    streams = H1_STREAMS[venue]
    missing = [stream for stream in streams if series_minutes.get(stream) is None or series_minutes[stream].size == 0]
    span: dict[str, Any] = {"venue": venue, "symbol": symbol, "streams": list(streams), "missing_streams": missing}
    if missing:
        return {**span, "common_coverage_start": None, "coverage_end": None, "lock_boundary": None, "segments": []}
    start = max(int(series_minutes[stream][0]) for stream in streams)
    end = min(int(series_minutes[stream][-1]) + MINUTE_US for stream in streams)
    relevant = [window for window in windows if window.is_for(symbol, venue)]
    cuts = sorted({start, end} | {edge for window in relevant for edge in (window.t0_us, window.t1_us) if edge is not None and start < edge < end})
    segments = []
    for t0, t1 in zip(cuts, cuts[1:]):
        final = [window.row_id for window in relevant if window.kind == FINAL_LOCK and window.t0_us <= t0 and (window.t1_us is None or t1 <= window.t1_us)]
        burned = [window.row_id for window in relevant if window.kind == BURNED and window.t0_us <= t0 and (window.t1_us is None or t1 <= window.t1_us)]
        status = FINAL_LOCK if final else BURNED if burned else "UNTOUCHED"
        segments.append({"t0": holdout.format_utc(t0), "t1": holdout.format_utc(t1), "t0_us": t0, "t1_us": t1, "status": status, "final_lock_rows": final, "burned_rows": burned})
    boundary = segments[0]["t1_us"] if segments else None
    return {
        **span,
        "common_coverage_start": holdout.format_utc(start), "common_coverage_start_us": start,
        "coverage_end": holdout.format_utc(end), "coverage_end_us": end,
        "lock_boundary": None if boundary is None or boundary == end else holdout.format_utc(boundary),
        "first_segment_status": segments[0]["status"] if segments else None,
        "segments": segments,
    }


def build_h2_rows(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    """Funding / metrics file coverage per (symbol, stream, year) from a replay inventory document."""
    rows = []
    for series in inventory["series"]:
        if series["stream"] not in H2_STREAMS:
            continue
        absent = {period for first, last in series["absent_ranges"] for period in _expand_periods(first, last, series["cadence"])}
        first_year, last_year = int(series["first"][:4]), int(series["last"][:4])
        for year in range(first_year, last_year + 1):
            periods = [period for period in _expand_periods(series["first"], series["last"], series["cadence"]) if period.startswith(f"{year:04d}")]
            rows.append(
                {
                    "symbol": series["symbol"], "stream": series["stream"], "tier": TIER_H2, "cadence": series["cadence"], "year": year,
                    "first": periods[0], "last": periods[-1], "expected_files": len(periods),
                    "present_files": sum(1 for period in periods if period not in absent),
                    "absent_files": sum(1 for period in periods if period in absent), "absent_meaning": "GAP (archive file missing)",
                }
            )
    return rows


def _expand_periods(first: str, last: str, cadence: str) -> list[str]:
    if cadence == "daily":
        return [format_day(day) for day in range(period_start_us(first) // DAY_US, period_start_us(last) // DAY_US + 1)]
    start, end = int(first[:4]) * 12 + int(first[5:7]) - 1, int(last[:4]) * 12 + int(last[5:7]) - 1
    return [f"{index // 12:04d}-{index % 12 + 1:02d}" for index in range(start, end + 1)]


def build_excluded_series() -> list[dict[str, str]]:
    return [{"venue": "kraken", "symbol": symbol, "stream": "bars_1m", "status": EXCLUDED_STATUS, "reason": reason} for symbol, reason in EXCLUDED_SYMBOLS.items()]


def build_coverage_matrix(
    root: Path, files: Sequence[SeriesFile], collected: dict[tuple[str, str, str], list[tuple[int, int]] | None], inventory: dict[str, Any] | None, inputs: dict[str, Any]
) -> dict[str, Any]:
    ledger, defects = load_lock_windows(root), load_source_defects(root)
    h1, spans, by_symbol = [], [], {}
    for (venue, symbol, stream), group in iter_series(files):
        windows = collected.get((venue, symbol, stream))
        series = SeriesInputs(
            venue, symbol, stream, load_lake_table(root, stream).empty_interval_semantics[venue], ledger,
            None if windows is None else merge_windows(windows), tuple(sorted(defects.select(venue, symbol, stream))),
        )
        minutes = read_series_minutes(group)
        by_symbol.setdefault((venue, symbol), {})[stream] = minutes
        h1.extend(build_h1_rows(series, minutes))
    for (venue, symbol), series_minutes in by_symbol.items():
        spans.append(build_span(venue, symbol, series_minutes, ledger))
    return {
        "schema": MATRIX_SCHEMA, "inputs": {**inputs, "source_defects_sha256": defects.sha256}, "h1": h1,
        "h2": [] if inventory is None else build_h2_rows(inventory), "spans": spans, "excluded_series": build_excluded_series(),
    }


def render_markdown(matrix: dict[str, Any]) -> str:
    lines = ["# H1 lake coverage matrix (PLAN C20-03)", "", "## 공통 coverage 시작일 ~ 잠금 경계", "", "| venue | symbol | common start | lock boundary | first segment | coverage end | missing streams |", "|---|---|---|---|---|---|---|"]
    for span in matrix["spans"]:
        lines.append(f"| {span['venue']} | {span['symbol']} | {span['common_coverage_start']} | {span['lock_boundary']} | {span.get('first_segment_status')} | {span['coverage_end']} | {', '.join(span['missing_streams']) or '-'} |")
    lines += ["", "## Excluded series", "", "| venue | symbol | stream | status | reason |", "|---|---|---|---|---|"]
    lines += [f"| {item['venue']} | {item['symbol']} | {item['stream']} | {item['status']} | {item['reason']} |" for item in matrix["excluded_series"]]
    lines += [
        "", "## H1_CORE_HISTORY (minutes)", "", f"absent in collected = empty interval (meaning column); absent not collected = {NOT_COLLECTED}; null = job windows not recorded", "",
        "| venue | symbol | stream | year | start | end | expected | present | absent | in collected | not collected | meaning | source defects | hours w/o minute | FINAL_LOCK | BURNED |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in matrix["h1"]:
        lines.append(
            f"| {row['venue']} | {row['symbol']} | {row['stream']} | {row['year']} | {row['start']} | {row['end']} | {row['expected_minutes']} | {row['present_minutes']} | "
            f"{row['absent_minutes']} | {row['absent_in_collected']} | {row['absent_not_collected']} | {row['absent_meaning']} | {', '.join(row['source_defect_minutes']) or '-'} | "
            f"{row['hours_without_minute']} | {', '.join(row['final_lock_rows']) or '-'} | {', '.join(row['burned_rows']) or '-'} |"
        )
    lines += ["", "## H2_DERIVATIVES_HISTORY (archive files, from the replay inventory)", "", "| symbol | stream | year | first | last | expected | present | absent |", "|---|---|---|---|---|---|---|---|"]
    for row in matrix["h2"]:
        lines.append(f"| {row['symbol']} | {row['stream']} | {row['year']} | {row['first']} | {row['last']} | {row['expected_files']} | {row['present_files']} | {row['absent_files']} |")
    return "\n".join(lines) + "\n"


def _execute_coverage(args: argparse.Namespace) -> int:
    try:
        staging_dirs = find_staging_jobs(args.root / STAGING_DIR) if args.staging else []
        files = collect_series_files(args.root, args.manifest, staging_dirs)
        collected = load_series_windows(args.root, args.manifest, staging_dirs)
        inventory = None if args.inventory is None else json.loads(args.inventory.read_text(encoding="utf-8"))
        inputs = {"manifests": [path.as_posix() for path in args.manifest], "staging_jobs": [path.name for path in staging_dirs], "inventory": None if args.inventory is None else args.inventory.as_posix()}
        if not files and inventory is None:
            raise CoverageError("no input: pass --manifest, --staging or --inventory")
        matrix = build_coverage_matrix(args.root, files, collected, inventory, inputs)
    except (CoverageError, LakeReadError, LakeContractError, SourceDefectError, holdout.HoldoutError, OSError, json.JSONDecodeError, KeyError) as error:
        sys.stderr.write(f"coverage: {error}\n")
        return 2
    write_json_report(args.out / "coverage_matrix.json", matrix)
    (args.out / "coverage_matrix.md").write_text(render_markdown(matrix), encoding="utf-8", newline="\n")
    sys.stdout.write(f"coverage ok out={args.out} h1_rows={len(matrix['h1'])} h2_rows={len(matrix['h2'])} spans={len(matrix['spans'])} excluded={len(matrix['excluded_series'])}\n")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Adds ``coverage`` (C20-03)."""
    parser = subparsers.add_parser("coverage", help="coverage matrix symbol × stream × year × tier + common coverage start ~ lock boundary (read-only)")
    parser.add_argument("--out", type=Path, required=True, help="output directory (coverage_matrix.json + .md)")
    parser.add_argument("--manifest", type=Path, action="append", default=[], help="lake manifest (repeatable), e.g. data/lake/_manifests/binance_um.json")
    parser.add_argument("--staging", action="store_true", help="also read every staging job under data/lake/_staging (before ingest)")
    parser.add_argument("--inventory", type=Path, help="replay inventory JSON (lake inventory) for the H2 funding/metrics rows")
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root (default: current directory)")
    parser.set_defaults(func=_execute_coverage)
