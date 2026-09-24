"""Kraken OHLCVT archive: core-pair 1m staging sources and the cross-validation report (PLAN I21 C20-06).

``research/lab/Kraken_OHLCVT.zip`` (7.9GB) belongs to another session: it is opened read-only through
``zipfile`` and members are streamed; nothing is extracted, moved, modified or deleted. Core pairs (spot
USD, confirmed on the archive listing 2026-09-24, folder ``master_q4/``): XBTUSD (BTC), ETHUSD, SOLUSD,
XRPUSD, BNBUSD; 1m = ``<PAIR>_1.csv``, native 1h = ``<PAIR>_60.csv``; columns ``timestamp(s), open, high,
low, close, volume, trades``, no header. ``__MACOSX/`` entries are ignored.

**Staging** (``crypto_etl lake stage --venue kraken``): the whole 1m member of a symbol is one source of
one ``kraken`` ``bars_1m`` job (all years; FINAL_LOCK cells are staged and stay locked — the lake reader
guards them, nothing here analyses them). ``source_revision`` = the archive sha256. ``EXCLUDED_SYMBOLS``
(lead decision 2026-09-24): BNBUSD is not staged and not cross-validated — ``excluded: source defect``.

**Cross-validation report** (``crypto_etl kraken-report``, never a decision input): per (symbol, UTC year)
(1) Kraken 1m close vs Binance ``bars_1m`` close at matching open_time — median and p99 of
``|k − b| / b × 1e4`` (float statistics), matched minutes and overlap coverage; (2) Kraken native 1h vs
1h re-aggregated from Kraken 1m (open = first, high = max, low = min, close = last, volume and trades
summed; exact integer comparison) — equal / ohlc / volume / trades mismatches, native-only and
aggregate-only hours. Both are computed only outside every FINAL_LOCK window of the symbol (ledger rows
with venue ``*`` cover both venues): a Kraken row inside a locked window is skipped after its timestamp
is read, before any price field is parsed; a lake file wholly inside a locked window is never opened;
an hour is compared only when the whole hour lies outside the locks. Locked rows are counted, never
valued.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import io
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Sequence

import numpy as np

import pyarrow as pa

from crypto_contracts.timeutil import DAY_US, HOUR_US, MINUTE_US, civil_from_days, days_from_civil
from crypto_etl import holdout
from crypto_etl.lake_locks import LockMask, is_span_inside, load_lock_windows, merge_windows, select_windows
from crypto_etl.lake_read import STAGING_DIR, LakeReadError, SeriesFile, collect_series_files, find_staging_jobs, read_columns, write_json_report
from crypto_etl.lake_rows import RowContext, RowRuleError, parse_kraken_ohlcvt, read_kraken_open_time
from crypto_etl.lake_staging import StagingSource

ARCHIVE_PATH = Path("research/lab/Kraken_OHLCVT.zip")
CORE_PAIRS = {"BTC": "XBTUSD", "ETH": "ETHUSD", "SOL": "SOLUSD", "XRP": "XRPUSD", "BNB": "BNBUSD"}
REPORT_SCHEMA = "crypto.v3.etl.kraken_crosscheck.v1"
EXCLUDED_STATUS = "excluded: source defect"
#: symbol → reason; staging refuses these and the reports list them instead of computing anything.
EXCLUDED_SYMBOLS = {
    "BNB": (
        f"{EXCLUDED_STATUS}: master_q4/BNBUSD_1.csv goes back in time (2026-01-24T03:39Z -> 2025-04-22T14:01Z, measured 2026-09-24); "
        "BNB is in no Kraken FINAL cell and its H1 source is Binance USDⓈ-M (lead decision 2026-09-24)"
    ),
}
P99 = 99.0
_CHUNK = 8 << 20


class KrakenError(Exception):
    """The archive, a member or the ledger cannot be used; nothing is produced."""


def _archive_path(root: Path, archive: Path) -> Path:
    return archive if archive.is_absolute() else root / archive


def find_member(names: Sequence[str], pair: str, minutes: int) -> str:
    """The single ``…/<PAIR>_<minutes>.csv`` member outside ``__MACOSX/``."""
    wanted = f"{pair}_{minutes}.csv"
    hits = [name for name in names if not name.startswith("__MACOSX/") and name.rsplit("/", 1)[-1] == wanted]
    if len(hits) != 1:
        raise KrakenError(f"{wanted}: {len(hits)} members in the archive (need exactly 1): {hits}")
    return hits[0]


def compute_archive_sha256(path: Path) -> str:
    """Streamed SHA-256 of the archive file bytes (read-only)."""
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def build_kraken_source(root: Path, archive: Path, symbol: str) -> StagingSource:
    """The 1m member of ``symbol`` as a staging source (uri ``<archive>!<member>``, revision = archive sha256)."""
    if symbol in EXCLUDED_SYMBOLS:
        raise KrakenError(f"kraken {symbol}: {EXCLUDED_SYMBOLS[symbol]}")
    path = _archive_path(root, archive)
    try:
        with zipfile.ZipFile(path) as opened:
            member = find_member(opened.namelist(), CORE_PAIRS[symbol], 1)
        archive_sha256 = compute_archive_sha256(path)
    except (OSError, zipfile.BadZipFile) as error:
        raise KrakenError(f"{path}: {error}") from error
    relative = path.resolve().relative_to(root.resolve()).as_posix() if path.resolve().is_relative_to(root.resolve()) else path.as_posix()
    return StagingSource(uri=f"{relative}!{member}", path=path, csv_format="kraken_ohlcvt", source_revision=f"archive sha256 {archive_sha256}", member=member)


# ---------------------------------------------------------------- locked-row filter


class _LockCursor:
    """Scalar lock test for non-decreasing instants over merged windows (O(1) amortised)."""

    def __init__(self, merged: Sequence[tuple[int, int | None]]) -> None:
        self._windows, self._index = list(merged), 0

    def is_locked(self, instant_us: int) -> bool:
        while self._index < len(self._windows) and self._windows[self._index][1] is not None and self._windows[self._index][1] <= instant_us:
            self._index += 1
        if self._index == len(self._windows):
            return False
        t0, t1 = self._windows[self._index]
        return instant_us >= t0 and (t1 is None or instant_us < t1)


@dataclass
class _YearRows:
    """Unlocked, rule-valid rows of one UTC year (columns as int lists) plus value-free counters."""

    year: int
    columns: list[array.array] = field(default_factory=lambda: [array.array("q") for _ in range(7)])
    locked_rows: int = 0
    invalid_rows: int = 0
    invalid_times: array.array = field(default_factory=lambda: array.array("q"))

    def compute_invalid_hours(self) -> np.ndarray:
        """Hour opens of the rows the lake parser refused (their hours are left out of the 1h comparison)."""
        times = np.frombuffer(self.invalid_times, dtype=np.int64) if len(self.invalid_times) else np.zeros(0, dtype=np.int64)
        return np.unique(times - times % HOUR_US)

    def to_arrays(self) -> dict[str, np.ndarray]:
        names = ("open_time", "open", "high", "low", "close", "volume", "trades")
        return {name: np.frombuffer(values, dtype=np.int64) if len(values) else np.zeros(0, dtype=np.int64) for name, values in zip(names, self.columns)}


def _year_of(instant_us: int) -> int:
    return civil_from_days(instant_us // DAY_US)[0]


def _year_bounds(year: int) -> tuple[int, int]:
    return days_from_civil(year, 1, 1) * DAY_US, days_from_civil(year + 1, 1, 1) * DAY_US


def iter_member_years(archive: zipfile.ZipFile, member: str, interval_us: int, merged: Sequence[tuple[int, int | None]], digest: Any) -> Iterator[_YearRows]:
    """Rows of a Kraken member grouped by UTC year; rows inside a locked window (the whole bar for 1h) are counted and skipped unparsed."""
    cursor, current, previous = _LockCursor(merged), None, None
    context = RowContext(interval_us, 0, None, None)
    with archive.open(member) as raw:
        reader = _DigestReader(raw, digest)
        for number, line in enumerate(io.TextIOWrapper(io.BufferedReader(reader, 1 << 20), encoding="ascii", newline=""), start=1):
            fields = line.rstrip("\r\n").split(",")
            try:
                open_time_us = read_kraken_open_time(fields)
            except RowRuleError as error:
                raise KrakenError(f"{member}:{number}: {error.rule}") from None
            if previous is not None and open_time_us <= previous:
                raise KrakenError(f"{member}:{number}: timestamps are not strictly increasing")
            previous = open_time_us
            year = _year_of(open_time_us)
            if current is None or current.year != year:
                if current is not None:
                    yield current
                current = _YearRows(year)
            if cursor.is_locked(open_time_us) or cursor.is_locked(open_time_us + interval_us - 1):
                current.locked_rows += 1
                continue
            _append_row(current, fields, context, open_time_us)
    if current is not None:
        yield current


def _append_row(rows: _YearRows, fields: list[str], context: RowContext, open_time_us: int) -> None:
    try:
        _, _, _, open_e8, high_e8, low_e8, close_e8, volume, _, trades, _, _ = parse_kraken_ohlcvt(fields, context)
    except RowRuleError:
        rows.invalid_rows += 1
        rows.invalid_times.append(open_time_us)
        return
    for column, value in zip(rows.columns, (open_time_us, open_e8, high_e8, low_e8, close_e8, volume, trades)):
        column.append(value)


class _DigestReader(io.RawIOBase):
    def __init__(self, raw: Any, digest: Any) -> None:
        super().__init__()
        self._raw, self._digest = raw, digest

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        data = self._raw.read(len(buffer))
        self._digest.update(data)
        buffer[: len(data)] = data
        return len(data)


# ---------------------------------------------------------------- statistics (outside locks only)


def compute_close_agreement(kraken: dict[str, np.ndarray], binance_times: np.ndarray, binance_close: np.ndarray) -> dict[str, Any]:
    """Matched minutes and |bps| difference of the closes (inputs already exclude locked minutes)."""
    common, kraken_index, binance_index = np.intersect1d(kraken["open_time"], binance_times, assume_unique=True, return_indices=True)
    result: dict[str, Any] = {
        "kraken_minutes": int(kraken["open_time"].size),
        "binance_minutes": int(binance_times.size),
        "matched_minutes": int(common.size),
        "coverage_of_binance": None if binance_times.size == 0 else round(common.size / binance_times.size, 6),
        "coverage_of_kraken": None if kraken["open_time"].size == 0 else round(common.size / kraken["open_time"].size, 6),
        "median_abs_bps": None,
        "p99_abs_bps": None,
    }
    if common.size:
        reference = binance_close[binance_index].astype(np.float64)
        bps = np.abs(kraken["close"][kraken_index] - binance_close[binance_index]).astype(np.float64) / reference * 1e4
        result["median_abs_bps"] = round(float(np.median(bps)), 4)
        result["p99_abs_bps"] = round(float(np.percentile(bps, P99)), 4)
    return result


def compute_hourly_agreement(minute: dict[str, np.ndarray], native: dict[str, np.ndarray], mask: LockMask, skipped_hours: np.ndarray) -> dict[str, int]:
    """Native 1h vs 1h re-aggregated from 1m (exact integer comparison) over hours wholly outside the locks and
    outside ``skipped_hours`` (hours holding a row the lake parser refused, on either side)."""
    hours = minute["open_time"] - minute["open_time"] % HOUR_US
    keep = ~(mask.compute_locked(hours) | mask.compute_locked(hours + HOUR_US - 1) | np.isin(hours, skipped_hours))
    hours = hours[keep]
    columns = {name: values[keep] for name, values in minute.items()}
    native = {name: values[~np.isin(native["open_time"], skipped_hours)] for name, values in native.items()}
    unique_hours, first = np.unique(hours, return_index=True)
    counts = {"native_hours": int(native["open_time"].size), "aggregated_hours": int(unique_hours.size), "hours_skipped_invalid_rows": int(skipped_hours.size)}
    if unique_hours.size:
        last = np.r_[first[1:] - 1, hours.size - 1]
        aggregate = {
            "open": columns["open"][first], "close": columns["close"][last], "high": np.maximum.reduceat(columns["high"], first),
            "low": np.minimum.reduceat(columns["low"], first), "volume": np.add.reduceat(columns["volume"], first),
            "trades": np.add.reduceat(columns["trades"], first),
        }
    else:
        aggregate = {name: np.zeros(0, dtype=np.int64) for name in ("open", "close", "high", "low", "volume", "trades")}
    common, aggregate_index, native_index = np.intersect1d(unique_hours, native["open_time"], assume_unique=True, return_indices=True)
    ohlc = np.ones(common.size, dtype=bool)
    for name in ("open", "high", "low", "close"):
        ohlc &= aggregate[name][aggregate_index] == native[name][native_index]
    volume = aggregate["volume"][aggregate_index] == native["volume"][native_index]
    trades = aggregate["trades"][aggregate_index] == native["trades"][native_index]
    counts.update(
        {
            "compared_hours": int(common.size),
            "equal": int(np.count_nonzero(ohlc & volume & trades)),
            "ohlc_mismatch": int(np.count_nonzero(~ohlc)),
            "volume_mismatch": int(np.count_nonzero(ohlc & ~volume)),
            "trades_mismatch": int(np.count_nonzero(ohlc & volume & ~trades)),
            "native_only": int(native["open_time"].size - common.size),
            "aggregate_only": int(unique_hours.size - common.size),
        }
    )
    return counts


def read_binance_closes(files: Sequence[SeriesFile], bounds: tuple[int, int], merged: Sequence[tuple[int, int | None]]) -> tuple[np.ndarray, np.ndarray, int]:
    """(open_time, close_e8, files opened) of Binance bars_1m rows in ``bounds`` outside the locks; wholly locked files are not opened."""
    mask, times, closes, opened = LockMask(merged), [], [], 0
    for file in files:
        low, high = max(file.min_open_time_us, bounds[0]), min(file.max_open_time_us + MINUTE_US, bounds[1])
        if low >= high or is_span_inside(low, high, merged):
            continue
        table = read_columns(file, ["open_time", "close_e8"])
        opened += 1
        instants = table.column("open_time").cast(pa.int64()).to_numpy()
        keep = (instants >= bounds[0]) & (instants < bounds[1]) & ~mask.compute_locked(instants)
        times.append(instants[keep])
        closes.append(table.column("close_e8").to_numpy()[keep])
    if not times:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), opened
    all_times, all_closes = np.concatenate(times), np.concatenate(closes)
    unique, index = np.unique(all_times, return_index=True)
    return unique, all_closes[index], opened


# ---------------------------------------------------------------- report


def build_kraken_report(root: Path, archive: Path, binance_files: Sequence[SeriesFile], symbols: Sequence[str]) -> dict[str, Any]:
    """Cross-validation document (module docs); raises ``KrakenError`` / ``holdout.HoldoutError`` (fail closed)."""
    windows = load_lock_windows(root)
    path = _archive_path(root, archive)
    document: dict[str, Any] = {
        "schema": REPORT_SCHEMA, "decision_input": False, "archive": path.as_posix(), "members": {}, "member_errors": {}, "locks": {},
        "excluded": {symbol: EXCLUDED_SYMBOLS[symbol] for symbol in symbols if symbol in EXCLUDED_SYMBOLS},
        "binance_files": len(binance_files), "close_agreement": [], "native_1h_vs_1m": [],
    }
    try:
        with zipfile.ZipFile(path) as opened:
            names = opened.namelist()
            for symbol in (symbol for symbol in symbols if symbol not in EXCLUDED_SYMBOLS):
                _append_symbol_report(document, opened, names, symbol, windows, [file for file in binance_files if file.symbol == symbol])
    except (OSError, zipfile.BadZipFile, LakeReadError) as error:
        raise KrakenError(f"{path}: {error}") from error
    return document


def _append_symbol_report(document: dict[str, Any], opened: zipfile.ZipFile, names: list[str], symbol: str, windows: Any, files: list[SeriesFile]) -> None:
    merged = merge_windows(select_windows(windows, symbol, "kraken") + select_windows(windows, symbol, "binance_um"))
    mask = LockMask(merged)
    document["locks"][symbol] = [[t0, t1] for t0, t1 in merged]
    member_1m, member_1h = find_member(names, CORE_PAIRS[symbol], 1), find_member(names, CORE_PAIRS[symbol], 60)
    digest_1h, digest_1m, seen = hashlib.sha256(), hashlib.sha256(), set()
    part: dict[str, list[dict[str, Any]]] = {"close_agreement": [], "native_1h_vs_1m": []}
    try:
        native = {rows.year: rows for rows in iter_member_years(opened, member_1h, HOUR_US, merged, digest_1h)}
        for rows in iter_member_years(opened, member_1m, MINUTE_US, merged, digest_1m):
            seen.add(rows.year)
            _append_year(part, symbol, rows, native.get(rows.year, _YearRows(rows.year)), files, merged, mask)
    except KrakenError as error:
        document["member_errors"][symbol] = str(error)  # no partial rows of this symbol are published
        return
    for year in sorted(set(native) - seen):
        _append_year(part, symbol, _YearRows(year), native[year], files, merged, mask)
    for section, rows in part.items():
        document[section].extend(rows)
    document["members"][member_1m] = digest_1m.hexdigest()
    document["members"][member_1h] = digest_1h.hexdigest()


def _append_year(document: dict[str, Any], symbol: str, minute: _YearRows, native: _YearRows, files: list[SeriesFile], merged: Any, mask: LockMask) -> None:
    bounds = _year_bounds(minute.year)
    locked = is_span_inside(bounds[0], bounds[1], merged)
    key = {"symbol": symbol, "year": minute.year, "year_fully_locked": locked}
    minute_arrays, native_arrays = minute.to_arrays(), native.to_arrays()
    binance_times, binance_close, opened = read_binance_closes(files, bounds, merged)
    closes = compute_close_agreement(minute_arrays, binance_times, binance_close)
    document["close_agreement"].append({**key, **closes, "binance_files_opened": opened, "kraken_locked_rows": minute.locked_rows, "kraken_invalid_rows": minute.invalid_rows})
    hourly = compute_hourly_agreement(minute_arrays, native_arrays, mask, np.union1d(minute.compute_invalid_hours(), native.compute_invalid_hours()))
    document["native_1h_vs_1m"].append({**key, **hourly, "native_locked_hours": native.locked_rows, "native_invalid_rows": native.invalid_rows})


def render_markdown(document: dict[str, Any]) -> str:
    lines = [
        "# Kraken cross-validation (PLAN C20-06) — never a decision input",
        "",
        f"archive `{document['archive']}` · Binance bars_1m files given: {document['binance_files']} · FINAL_LOCK windows excluded (values inside them are neither computed nor printed)",
        "",
        f"member errors (symbol left out, no partial rows): {document['member_errors'] or 'none'}",
        "",
        f"excluded: {document['excluded'] or 'none'}",
        "",
        "## Kraken 1m close vs Binance bars_1m close",
        "",
        "| symbol | year | locked | kraken min | binance min | matched | cov(binance) | median abs bps | p99 abs bps | kraken locked rows |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in document["close_agreement"]:
        lines.append(
            f"| {row['symbol']} | {row['year']} | {row['year_fully_locked']} | {row['kraken_minutes']} | {row['binance_minutes']} | {row['matched_minutes']} | "
            f"{row['coverage_of_binance']} | {row['median_abs_bps']} | {row['p99_abs_bps']} | {row['kraken_locked_rows']} |"
        )
    lines += ["", "## Kraken native 1h vs 1h from Kraken 1m", "", "| symbol | year | locked | compared | equal | ohlc | volume | trades | native only | aggregate only | skipped (refused rows) |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in document["native_1h_vs_1m"]:
        lines.append(
            f"| {row['symbol']} | {row['year']} | {row['year_fully_locked']} | {row['compared_hours']} | {row['equal']} | {row['ohlc_mismatch']} | "
            f"{row['volume_mismatch']} | {row['trades_mismatch']} | {row['native_only']} | {row['aggregate_only']} | {row['hours_skipped_invalid_rows']} |"
        )
    return "\n".join(lines) + "\n"


def _execute_report(args: argparse.Namespace) -> int:
    try:
        staging_dirs = [job for job in find_staging_jobs(args.root / STAGING_DIR)] if args.staging else []
        files = [
            file
            for file in collect_series_files(args.root, args.binance_manifest, staging_dirs)
            if file.venue == "binance_um" and file.stream == "bars_1m"
        ]
        document = build_kraken_report(args.root, args.archive, files, args.symbols)
    except (KrakenError, holdout.HoldoutError, LakeReadError) as error:
        sys.stderr.write(f"kraken-report: {error}\n")
        return 2
    write_json_report(args.out / "kraken_crosscheck.json", document)
    (args.out / "kraken_crosscheck.md").write_text(render_markdown(document), encoding="utf-8", newline="\n")
    sys.stdout.write(f"kraken-report out={args.out} binance_files={len(files)} years={len(document['close_agreement'])} member_errors={document['member_errors']}\n")
    return 1 if document["member_errors"] else 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Adds ``kraken-report`` (C20-06 cross-validation, outside FINAL_LOCK windows only)."""
    parser = subparsers.add_parser("kraken-report", help="Kraken vs Binance 1m close agreement + Kraken native 1h vs 1m re-aggregation (never a decision input)")
    parser.add_argument("--out", type=Path, required=True, help="output directory (kraken_crosscheck.json + .md)")
    parser.add_argument("--archive", type=Path, default=ARCHIVE_PATH, help="Kraken OHLCVT zip, opened read-only")
    parser.add_argument("--binance-manifest", type=Path, action="append", default=[], help="lake manifest with Binance bars_1m (repeatable)")
    parser.add_argument("--staging", action="store_true", help="also read Binance bars_1m staging jobs under data/lake/_staging")
    parser.add_argument("--symbols", nargs="+", default=list(CORE_PAIRS), choices=list(CORE_PAIRS))
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root (default: current directory)")
    parser.set_defaults(func=_execute_report)
