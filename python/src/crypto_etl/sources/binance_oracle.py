"""C30-04 oracle klines: Binance USDⓈ-M native ``1d`` · ``1w`` · ``1mo`` bars of data.binance.vision (PLAN I23).

The independent reference of ``scripts/research/oracle_parity_bars.py`` for the ``crypto-runtime bars dump`` D1 · W1 ·
MO1 series: bars Binance aggregated itself, never the lake 1m. **Not lake data** — no registry row, no staging job,
never ingested. The objects are a download cache under ``data/lake/_staging/_download/binance_um`` recorded in the same
``download_manifest.json`` under the streams :data:`~crypto_etl.sources.binance_vision.ORACLE_STREAMS`, which staging
never reads (``bars_1m`` · ``mark_1m`` only); the maintenance GC removes them 3 days after download.

**Plan** (``python -m crypto_etl.sources.binance_oracle plan --out F``; download = ``crypto_etl lake download --plan F``
with the same CHECKSUM sha256 verification and records): per symbol the UTC days that the binance_um ``bars_1m`` lake
series covers (lake manifest file spans) through ``--through`` (default: yesterday UTC), without any day that touches
a FINAL_LOCK window of the symbol (ledger verified first) — a locked cell is not fetched at all.

- ``oracle_1d``: the 1m rule of :func:`binance_vision._choose_objects` (complete wholly wanted month → monthly file, the
  rest daily files, superseded monthlies; a wanted day without a listed object → ``unavailable_days``).
- ``oracle_1w`` · ``oracle_1mo``: monthly files only (a monthly file holds the bars that open in its month; the daily
  files repeat single bars) for months complete by ``--through`` whose bar span touches no lock; a wanted month
  without a listed file → ``unavailable_months`` (listing 2026-09-25: BTCUSDT 1w ends 2024-01, 1mo 2023-12, so later
  W1 · MO1 bars have no native oracle).

The StorageBudget (zone Z7 cap + free ≥ max(10GB, 1.5 × planned)) must pass, as for ``lake plan-download``.

**Read** (:func:`read_oracle_bars`): the recorded, unpruned objects of (symbol, stream), each re-hashed against its
record (a missing or altered file stops the reader), CSV rows with or without the header → e8 integers through stdlib
``Decimal`` (exact, independent of the lake row parser). ``final`` = the bar closed at or before the object's
``Last-Modified``: a monthly 1w file published before its last week closed holds a provisional week.
"""

from __future__ import annotations

import argparse
import csv
import email.utils
import io
import json
import re
import sys
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from crypto_contracts.timeutil import DAY_US, MINUTE_US
from crypto_etl import legacy_export
from crypto_etl.holdout import HoldoutError
from crypto_etl.lake_cli import _last_complete_utc_day
from crypto_etl.lake_locks import load_lock_windows, select_windows, subtract_windows
from crypto_etl.lake_read import MANIFEST_DIR, STAGING_DIR, LakeReadError, list_manifest_files, load_lake_manifest, write_json_report
from crypto_etl.lake_storage import StagingStorageError, validate_staging_storage
from crypto_etl.sources import binance_vision as bv
from crypto_etl.sources.replay_inventory import CORE_PAIRS, format_day, period_end_us, period_start_us

VENUE = "binance_um"
LAKE_STREAM = "bars_1m"
PLAN_SCHEMA = "crypto.v3.etl.binance_oracle_plan.v1"
MONTHLY_ONLY = frozenset({"oracle_1w", "oracle_1mo"})
KLINE_FIELDS = 12
_E8 = Decimal(10) ** 8
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class OracleBar:
    """One native kline row on the e8 grid; ``close_time_us`` is exclusive (Binance closeTime + 1 ms)."""

    open_time_us: int
    close_time_us: int
    open_e8: int
    high_e8: int
    low_e8: int
    close_e8: int
    volume_e8: int
    final: bool
    key: str


# ---------------------------------------------------------------- plan


def read_lake_coverage(root: Path) -> dict[str, tuple[int, int]]:
    """[first open, last open + 1m) of every binance_um ``bars_1m`` lake series, from the manifest file spans."""
    manifest = load_lake_manifest(root, root / MANIFEST_DIR / f"{VENUE}.json")
    spans: dict[str, tuple[int, int]] = {}
    for file in list_manifest_files(root, manifest):
        if file.stream != LAKE_STREAM:
            continue
        start, end = file.min_open_time_us, file.max_open_time_us + MINUTE_US
        known = spans.get(file.symbol)
        spans[file.symbol] = (start, end) if known is None else (min(known[0], start), max(known[1], end))
    return spans


def _is_lock_free(start_us: int, end_us: int, locks: Sequence[tuple[int, int | None]]) -> bool:
    return subtract_windows(start_us, end_us, locks) == [(start_us, end_us)]


def compute_wanted_days(span: tuple[int, int], locks: Sequence[tuple[int, int | None]], through_day: str) -> tuple[list[int], int]:
    """Day indices of the lake span through ``through_day`` that touch no lock, and the number of locked days skipped."""
    last = min((span[1] - 1) // DAY_US, period_start_us(through_day) // DAY_US)
    days = range(span[0] // DAY_US, last + 1)
    wanted = [day for day in days if _is_lock_free(day * DAY_US, (day + 1) * DAY_US, locks)]
    return wanted, len(days) - len(wanted)


def _compute_bar_span(stream: str, month: str) -> tuple[int, int]:
    """µs span of the bars a monthly file of ``month`` can hold (1w: whole weeks around the month, a superset)."""
    start, end = period_start_us(month), period_end_us(month)
    if stream != "oracle_1w":
        return start, end
    first, last = start // DAY_US, end // DAY_US - 1
    return (first - (first + 3) % 7) * DAY_US, (last - (last + 3) % 7 + 7) * DAY_US  # 1970-01-01 was a Thursday


def _choose_monthly_objects(objects: dict[str, dict[str, Any]], wanted: Sequence[int], stream: str, locks: Sequence[tuple[int, int | None]], through_day: str) -> tuple[list[tuple[str, str, Any]], list[dict[str, str]]]:
    """(cadence, period, object) of every usable monthly file and the wanted months left without one (with the reason)."""
    chosen, unavailable = [], []
    for month in sorted({format_day(day)[:7] for day in wanted}):
        reason = None
        if period_end_us(month) > period_end_us(through_day):
            reason = "month not complete by --through"
        elif not _is_lock_free(*_compute_bar_span(stream, month), locks):
            reason = "its bars touch a FINAL_LOCK window"
        elif month not in objects["monthly"]:
            reason = "no listed monthly file"
        if reason is None:
            chosen.append(("monthly", month, objects["monthly"][month]))
        else:
            unavailable.append({"month": month, "reason": reason})
    return chosen, unavailable


def build_oracle_plan(root: Path, client: bv.ArchiveClient, through_day: str, *, symbols: Sequence[str] = tuple(CORE_PAIRS.values()), streams: Sequence[str] = tuple(bv.ORACLE_STREAMS)) -> dict[str, Any]:
    """Objects to fetch for symbols × oracle streams (module docs) with planned bytes; nothing is downloaded."""
    windows = load_lock_windows(root)  # verifies the ledger chain before any window is used
    coverage = read_lake_coverage(root)
    plan: dict[str, Any] = {"schema": PLAN_SCHEMA, "through_day": through_day, "symbols": list(symbols), "streams": list(streams), "coverage": {}, "objects": [], "unavailable_days": [], "unavailable_months": [], "monthly_superseded": []}
    for symbol in symbols:
        if symbol not in coverage:
            raise bv.ArchiveError(f"no {VENUE} {LAKE_STREAM} lake series for {symbol}: the oracle only serves lake-covered days")
        locks = select_windows(windows, symbol, VENUE)
        days, locked = compute_wanted_days(coverage[symbol], locks, through_day)
        plan["coverage"][symbol] = {"lake_span_us": list(coverage[symbol]), "wanted_days": len(days), "locked_days_skipped": locked, "first_day": format_day(days[0]) if days else None, "last_day": format_day(days[-1]) if days else None}
        if not days:
            continue
        for stream in streams:
            _record_stream_plan(plan, client, symbol, stream, days, locks, through_day)
    plan["planned_bytes"] = sum(item["size"] + item["checksum_size"] for item in plan["objects"])
    return plan


def _record_stream_plan(plan: dict[str, Any], client: bv.ArchiveClient, symbol: str, stream: str, days: list[int], locks: Sequence[tuple[int, int | None]], through_day: str) -> None:
    objects = bv.fetch_series_objects(client, symbol, stream, format_day(days[0]))
    if stream in MONTHLY_ONLY:
        chosen, missing = _choose_monthly_objects(objects, days, stream, locks, through_day)
        plan["unavailable_months"].extend({"symbol": symbol, "stream": stream, **entry} for entry in missing)
    else:
        chosen, missing, stale = bv._choose_objects(objects, days, through_day)
        plan["unavailable_days"].extend({"symbol": symbol, "stream": stream, **entry} for entry in missing)
        plan["monthly_superseded"].extend({"symbol": symbol, "stream": stream, **entry} for entry in stale)
    plan["objects"].extend(bv._build_plan_item(symbol, stream, cadence, period, item) for cadence, period, item in chosen)


# ---------------------------------------------------------------- read


def _parse_published_us(value: str | None) -> int | None:
    """µs of an HTTP ``Last-Modified`` date; None when absent or unparsable (finality unknown = not final)."""
    if not value:
        return None
    try:
        moment = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        return None
    return (moment - _EPOCH) // timedelta(microseconds=1)


def parse_kline_decimal_e8(text: str) -> int:
    """Exact e8 integer of a plain decimal kline field (stdlib ``Decimal``); a digit below 1e-8 is refused."""
    try:
        value = Decimal(text.strip())
    except InvalidOperation as error:
        raise bv.ArchiveError(f"kline field {text!r} is not a decimal") from error
    scaled = value * _E8
    if not value.is_finite() or scaled != scaled.to_integral_value():
        raise bv.ArchiveError(f"kline field {text!r} is not on the e8 grid")
    return int(scaled)


def _read_kline_rows(path: Path, key: str, published_us: int | None) -> list[OracleBar]:
    try:
        with zipfile.ZipFile(path) as archive:
            members = [name for name in archive.namelist() if name.endswith(".csv")]
            if len(members) != 1:
                raise bv.ArchiveError(f"{key}: expected one CSV member, found {members}")
            text = archive.read(members[0]).decode("utf-8")
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError) as error:
        raise bv.ArchiveError(f"{key}: {error}") from error
    bars = []
    for number, row in enumerate(csv.reader(io.StringIO(text)), start=1):
        if not row or (number == 1 and row[0] == "open_time"):
            continue
        if len(row) != KLINE_FIELDS or not row[0].isdigit() or not row[6].isdigit():
            raise bv.ArchiveError(f"{key} row {number}: not a {KLINE_FIELDS}-field kline row with integer open/close times")
        open_us, close_us = int(row[0]) * 1_000, (int(row[6]) + 1) * 1_000
        prices = [parse_kline_decimal_e8(field) for field in row[1:6]]
        bars.append(OracleBar(open_us, close_us, *prices, published_us is not None and close_us <= published_us, key))
    return bars


def read_oracle_bars(root: Path, symbol: str, stream: str) -> tuple[list[OracleBar], list[dict[str, Any]]]:
    """Rows of every recorded, unpruned oracle object of (symbol, stream) and each object's provenance."""
    if stream not in bv.ORACLE_STREAMS:
        raise bv.ArchiveError(f"{stream} is not an oracle stream {sorted(bv.ORACLE_STREAMS)}")
    records = [record for record in bv.load_download_manifest(root)["objects"] if record["symbol"] == symbol and record["stream"] == stream and record["pruned_at_us"] is None]
    bars, provenance = [], []
    for record in sorted(records, key=lambda item: item["key"]):
        path = root / bv.DOWNLOAD_DIR / record["local_path"]
        if not path.is_file():
            raise bv.ArchiveError(f"{record['local_path']}: recorded oracle download is gone (maintenance GC after 3 days?): plan and download again")
        if legacy_export.compute_file_sha256(path) != record["sha256"]:
            raise bv.ArchiveError(f"{record['local_path']}: sha256 differs from its download record")
        bars.extend(_read_kline_rows(path, record["key"], _parse_published_us(record.get("last_modified"))))
        provenance.append({name: record.get(name) for name in ("key", "url", "sha256", "bytes", "checksum_sha256", "last_modified", "retrieved_at_us")})
    return bars, provenance


# ---------------------------------------------------------------- command


def _build_plan_summary(plan: dict[str, Any], out: Path) -> dict[str, Any]:
    by_series: dict[str, int] = {}
    for item in plan["objects"]:
        key = f"{item['symbol']}/{item['stream']}/{item['cadence']}"
        by_series[key] = by_series.get(key, 0) + 1
    months: dict[str, int] = {}
    for entry in plan["unavailable_months"]:
        key = f"{entry['stream']}: {entry['reason']}"
        months[key] = months.get(key, 0) + 1
    days: dict[str, int] = {}
    for entry in plan["unavailable_days"]:
        days[entry["reason"]] = days.get(entry["reason"], 0) + 1
    return {
        "out": str(out), "objects": len(plan["objects"]), "by_series": by_series, "planned_bytes": plan["planned_bytes"], "unavailable_days": days,
        "unavailable_months": months, "coverage": plan["coverage"], "budget": plan["budget"], "next": f"crypto_etl lake download --plan {out.as_posix()}",
    }


def main(argv: Sequence[str] | None = None) -> int:
    """``plan``: exit 0 ok · 1 a wanted 1d day after the first listed daily file has no listed object · 2 refused."""
    parser = argparse.ArgumentParser(prog="python -m crypto_etl.sources.binance_oracle", description=__doc__.split("\n", 1)[0])
    actions = parser.add_subparsers(dest="action", required=True, metavar="ACTION")
    plan_parser = actions.add_parser("plan", help="public listing → oracle kline download plan + StorageBudget (no object download)")
    plan_parser.add_argument("--out", type=Path, required=True, help="plan JSON path (then: crypto_etl lake download --plan <it>)")
    plan_parser.add_argument("--through", help="last UTC day (default: yesterday UTC = last complete day)")
    plan_parser.add_argument("--symbols", nargs="+", default=list(CORE_PAIRS.values()), choices=list(CORE_PAIRS.values()))
    plan_parser.add_argument("--root", type=Path, default=Path("."), help="repository root (default: current directory)")
    args = parser.parse_args(argv)
    through = args.through or _last_complete_utc_day()
    if not _DAY.fullmatch(through):
        sys.stderr.write("binance_oracle plan: --through must be YYYY-MM-DD\n")
        return 2
    try:
        plan = build_oracle_plan(args.root, bv.ArchiveClient(), through, symbols=tuple(args.symbols))
        plan["budget"] = validate_staging_storage(args.root, args.root / STAGING_DIR, plan["planned_bytes"], legacy_export.read_available_bytes)
    except (bv.ArchiveError, HoldoutError, LakeReadError, StagingStorageError) as error:
        sys.stderr.write(f"binance_oracle plan: {error}\n")
        return 2
    write_json_report(args.out, plan)
    summary = _build_plan_summary(plan, args.out)
    sys.stdout.write(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    return 1 if any(entry["reason"] == "no listed object" for entry in plan["unavailable_days"]) else 0


if __name__ == "__main__":
    sys.exit(main())
