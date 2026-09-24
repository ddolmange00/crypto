"""DuckDB research catalog over the lake (PLAN I21 · T124, ARCHITECTURE.md §3-2 row r · §3-8), VIEWs only.

``crypto_etl catalog rebuild`` writes one DuckDB file holding only VIEWs (no table, no CTAS, no
``COPY TO``) over the Parquet files listed in ``data/lake/_manifests/*.json``: one VIEW per (venue,
stream) named ``<venue>_<stream>`` with a ``symbol`` column plus the lake contract columns, and
``catalog_info`` (generation, manifests). Every VIEW excludes the FINAL_LOCK windows of each symbol
(ledger predicate on ``epoch_us(open_time)``; ledger rows with venue ``*`` cover every venue), and a
file wholly inside a locked window is not referenced at all, so a locked row cannot be read through the
catalog. (Reading lake files directly with DuckDB/PyArrow bypasses the catalog; the crypto-store lake
reader's holdout guard is the enforcement, the catalog only never exposes locked rows.)

**Generations** (Windows): a DuckDB file that a reader holds open cannot be replaced (``os.replace`` →
WinError 5, measured 2026-09-24 in-process and cross-process), so the catalog is
``data/lake/_catalog/gen-<n:06>.duckdb`` + the pointer file ``data/lake/_catalog/CURRENT`` (one line, the
file name). A rebuild writes ``.building-<n>-<nonce>.duckdb``, checks it (VIEWs bind, zero tables, no
WAL left), renames it to ``gen-<n>.duckdb``, then atomically replaces ``CURRENT``; older generations are
deleted when no reader holds them and kept (reported) otherwise. A reader (:func:`connect_catalog`)
reads ``CURRENT`` and opens that generation with ``read_only=True``: it sees the old or the new
generation, never a mix, and every write or DDL through it fails.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

import duckdb

from crypto_etl import holdout
from crypto_etl.lake_locks import is_span_inside, load_lock_windows, select_windows
from crypto_etl.lake_read import LAKE_DIR, MANIFEST_DIR, SYMBOL_ORDER, LakeReadError, SeriesFile, list_manifest_files, load_lake_manifest
from crypto_etl.lake_schema import DUCKDB_TYPES, LakeContractError, LakeTable, load_lake_table

CATALOG_DIR = LAKE_DIR / "_catalog"
POINTER_FILE = "CURRENT"
_GENERATION = re.compile(r"gen-(\d{6})\.duckdb")
_POINTER_RETRIES = 5  # unverified initial: CURRENT replace attempts while a reader has it open
_POINTER_RETRY_S = 0.2  # unverified initial


class CatalogError(Exception):
    """The catalog cannot be built or opened; the previous generation stays current."""


def _sql_text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def build_lock_predicate(merged: Sequence[tuple[int, int | None]]) -> str:
    """SQL keeping rows outside every merged FINAL_LOCK window (``TRUE`` when there is none)."""
    terms = [
        f"NOT (epoch_us(open_time) >= {t0})" if t1 is None else f"NOT (epoch_us(open_time) >= {t0} AND epoch_us(open_time) < {t1})"
        for t0, t1 in merged
    ]
    return " AND ".join(terms) if terms else "TRUE"


def build_view_sql(view: str, table: LakeTable, groups: Sequence[tuple[str, Sequence[SeriesFile]]], locks: dict[str, list[tuple[int, int | None]]]) -> tuple[str, int]:
    """``CREATE VIEW`` over the readable files of each symbol, and the number of files it references."""
    columns = ", ".join(_quote(name) for name in table.column_names)
    selects, referenced = [], 0
    for symbol, files in groups:
        merged = locks[symbol]
        readable = [file for file in files if not is_span_inside(file.min_open_time_us, file.max_open_time_us + table.interval_us, merged)]
        if not readable:
            continue
        referenced += len(readable)
        paths = ", ".join(_sql_text(file.path.resolve().as_posix()) for file in readable)
        selects.append(
            f"SELECT {_sql_text(symbol)} AS symbol, {columns} FROM read_parquet([{paths}], hive_partitioning = false) WHERE {build_lock_predicate(merged)}"
        )
    if not selects:
        typed = ", ".join(f"CAST(NULL AS {DUCKDB_TYPES[column.arrow]}) AS {_quote(column.name)}" for column in table.columns)
        selects.append(f"SELECT CAST(NULL AS VARCHAR) AS symbol, {typed} WHERE FALSE")
    return f"CREATE VIEW {_quote(view)} AS " + " UNION ALL ".join(selects), referenced


def _read_generation(catalog_dir: Path) -> int:
    numbers = [int(match.group(1)) for entry in catalog_dir.iterdir() if (match := _GENERATION.fullmatch(entry.name))] if catalog_dir.is_dir() else []
    return max(numbers, default=0)


def build_catalog_statements(root: Path, generation: int) -> tuple[list[str], dict[str, Any]]:
    """Every statement of one generation (VIEWs only) and the build summary."""
    windows = load_lock_windows(root)
    manifest_paths = sorted((root / MANIFEST_DIR).glob("*.json"))
    if not manifest_paths:
        raise CatalogError(f"{root / MANIFEST_DIR}: no lake manifest")
    statements, views, manifests = [], {}, []
    series: dict[tuple[str, str], dict[str, list[SeriesFile]]] = {}
    for path in manifest_paths:
        manifest = load_lake_manifest(root, path)
        manifests.append({"file": path.name, "venue": manifest["venue"], "generation": manifest["generation"], "seal": manifest["seal"]["content_hash"]})
        for file in list_manifest_files(root, manifest):
            series.setdefault((file.venue, file.stream), {}).setdefault(file.symbol, []).append(file)
    for (venue, stream), by_symbol in sorted(series.items()):
        table = load_lake_table(root, stream)
        groups = [(symbol, sorted(by_symbol[symbol], key=lambda file: file.min_open_time_us)) for symbol in SYMBOL_ORDER if symbol in by_symbol]
        locks = {symbol: select_windows(windows, symbol, venue) for symbol, _ in groups}
        sql, referenced = build_view_sql(f"{venue}_{stream}", table, groups, locks)
        statements.append(sql)
        views[f"{venue}_{stream}"] = {"files_listed": sum(len(files) for _, files in groups), "files_referenced": referenced}
    info = json.dumps({"generation": generation, "manifests": manifests}, sort_keys=True)
    statements.append(f"CREATE VIEW catalog_info AS SELECT {generation} AS generation, {_sql_text(info)} AS info")
    return statements, {"generation": generation, "views": views, "manifests": manifests}


def rebuild_catalog(root: Path) -> dict[str, Any]:
    """Build the next generation and make it current (module docs)."""
    catalog_dir = root / CATALOG_DIR
    catalog_dir.mkdir(parents=True, exist_ok=True)
    generation = _read_generation(catalog_dir) + 1
    statements, summary = build_catalog_statements(root, generation)
    building = catalog_dir / f".building-{generation:06d}-{uuid.uuid4().hex[:8]}.duckdb"
    try:
        _materialize_views(building, statements, len(statements))
        final = catalog_dir / f"gen-{generation:06d}.duckdb"
        os.rename(building, final)
    except BaseException:
        for leftover in (building, building.with_name(building.name + ".wal")):
            leftover.unlink(missing_ok=True)
        raise
    _replace_pointer(catalog_dir, final.name)
    summary["current"] = (CATALOG_DIR / final.name).as_posix()
    summary["removed_generations"], summary["kept_generations_in_use"] = _remove_old_generations(catalog_dir, final.name)
    return summary


def _materialize_views(path: Path, statements: Sequence[str], expected_views: int) -> None:
    connection = duckdb.connect(str(path))
    try:
        for statement in statements:
            if not statement.startswith("CREATE VIEW "):
                raise CatalogError(f"refusing a non-VIEW statement: {statement[:60]}")
            connection.execute(statement)
        views = [row[0] for row in connection.execute("SELECT view_name FROM duckdb_views() WHERE NOT internal").fetchall()]
        tables = connection.execute("SELECT count(*) FROM duckdb_tables()").fetchone()[0]
        if len(views) != expected_views or tables:
            raise CatalogError(f"catalog holds {len(views)} views (expected {expected_views}) and {tables} tables (expected 0)")
        for view in views:
            connection.execute(f"SELECT * FROM {_quote(view)} LIMIT 0").fetchall()
        connection.execute("CHECKPOINT")
    except duckdb.Error as error:
        raise CatalogError(f"{path.name}: {error}") from error
    finally:
        connection.close()
    if path.with_name(path.name + ".wal").exists():
        raise CatalogError(f"{path.name}: a WAL file remains after CHECKPOINT")


def _replace_pointer(catalog_dir: Path, name: str) -> None:
    temporary = catalog_dir / f".{POINTER_FILE}.{uuid.uuid4().hex[:8]}"
    temporary.write_text(name + "\n", encoding="ascii", newline="\n")
    for attempt in range(_POINTER_RETRIES):
        try:
            os.replace(temporary, catalog_dir / POINTER_FILE)
            return
        except PermissionError:
            if attempt + 1 == _POINTER_RETRIES:
                temporary.unlink(missing_ok=True)
                raise
            time.sleep(_POINTER_RETRY_S)


def _remove_old_generations(catalog_dir: Path, current: str) -> tuple[list[str], list[str]]:
    removed, kept = [], []
    for entry in sorted(catalog_dir.iterdir()):
        if _GENERATION.fullmatch(entry.name) and entry.name != current:
            try:
                entry.unlink()
                removed.append(entry.name)
            except PermissionError:
                kept.append(entry.name)
    return removed, kept


def connect_catalog(root: Path) -> duckdb.DuckDBPyConnection:
    """Read-only connection to the current generation (one retry when a rebuild removed it between the two reads)."""
    catalog_dir = root / CATALOG_DIR
    for attempt in range(2):
        try:
            name = (catalog_dir / POINTER_FILE).read_text(encoding="ascii").strip()
        except OSError as error:
            raise CatalogError(f"{catalog_dir / POINTER_FILE}: {error}") from error
        if not _GENERATION.fullmatch(name):
            raise CatalogError(f"{catalog_dir / POINTER_FILE}: {name!r} is not gen-<n>.duckdb")
        try:
            return duckdb.connect(str(catalog_dir / name), read_only=True)
        except duckdb.Error as error:
            if attempt:
                raise CatalogError(f"{name}: {error}") from error
    raise CatalogError("unreachable")


def _execute_rebuild(args: argparse.Namespace) -> int:
    try:
        summary = rebuild_catalog(args.root)
    except (CatalogError, LakeReadError, LakeContractError, holdout.HoldoutError, OSError) as error:
        sys.stderr.write(f"catalog rebuild: {error}\n")
        return 2
    sys.stdout.write(json.dumps(summary, sort_keys=True) + "\n")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Adds ``catalog rebuild`` (T124)."""
    parser = subparsers.add_parser("catalog", help="DuckDB research catalog (VIEWs only, FINAL_LOCK windows excluded)")
    actions = parser.add_subparsers(dest="catalog_action", required=True, metavar="ACTION")
    rebuild = actions.add_parser("rebuild", help="write the next generation data/lake/_catalog/gen-<n>.duckdb and switch CURRENT")
    rebuild.add_argument("--root", type=Path, default=Path("."), help="repository root (default: current directory)")
    rebuild.set_defaults(func=_execute_rebuild)
