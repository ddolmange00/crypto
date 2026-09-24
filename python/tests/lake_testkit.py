"""Synthetic H1 lake roots for the crypto_etl lake tests.

Everything is built under the test's tmp_path; the repository is only read for the contract files it
copies (``rust/crypto-domain/schemas/lake/*.json``, ``config/v3/storage_policy.toml``,
``config/v3/lake_source_defects.toml``). Manifest ``jobs[]`` entries carry ``window`` / ``staged_digest`` exactly
when the copied manifest schema declares them.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any, Sequence

import pyarrow as pa
import pyarrow.parquet as pq

from crypto_etl import holdout
from crypto_etl.holdout import Entry, Window
from crypto_etl.lake_schema import MANIFEST_FILE, SCHEMA_DIR, load_json_schema, load_lake_table
from crypto_etl.lake_source_defects import DEFECTS_PATH, DEFECTS_SCHEMA
from crypto_etl.lake_staging import build_decimal_array

REPO = Path(__file__).resolve().parents[2]
SCHEMA_FILES = ("bar_ohlcv.v1.json", "mark_ohlc.v1.json", "staging_job.v1.json", "manifest.v1.json")
POLICY = Path("config/v3/storage_policy.toml")
MINUTE_US = 60_000_000
PLENTY = 1 << 50


def plenty(_path: Path) -> int:
    return PLENTY


def build_lake_root(tmp_path: Path, entries: Sequence[Entry] | None = None) -> Path:
    """A repository-shaped root: lake contracts, storage policy and (optionally) a holdout ledger of ``entries``."""
    root = tmp_path / "repo"
    (root / SCHEMA_DIR).mkdir(parents=True)
    for name in SCHEMA_FILES:
        shutil.copyfile(REPO / SCHEMA_DIR / name, root / SCHEMA_DIR / name)
    (root / POLICY).parent.mkdir(parents=True)
    shutil.copyfile(REPO / POLICY, root / POLICY)
    shutil.copyfile(REPO / DEFECTS_PATH, root / DEFECTS_PATH)
    if entries is not None:
        write_ledger(root, entries)
    return root


def write_ledger(root: Path, entries: Sequence[Entry]) -> None:
    path = root / holdout.LEDGER_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(holdout.encode_ledger(entries, holdout.utc_us(2026, 9, 24)))


def write_defects(root: Path, defects: Sequence[dict[str, Any]]) -> Path:
    """Replaces the copied defect registry with ``defects`` (each: venue, symbol, stream, open_time_us, rule)."""
    lines = [f'schema = "{DEFECTS_SCHEMA}"']
    for item in defects:
        lines += [
            "", "[[defect]]", f'venue = "{item["venue"]}"', f'symbol = "{item["symbol"]}"', f'stream = "{item["stream"]}"',
            f'open_time = "{holdout.format_utc(item["open_time_us"])}"', f'open_time_us = {item["open_time_us"]}', f'rule = "{item["rule"]}"',
            'observed = "test"', 'evidence = "test"', f'action = "{item.get("action", "EXCLUDE_ROW")}"', 'recorded = "2026-09-24"',
        ]
    path = root / DEFECTS_PATH
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path


def final_lock(row_id: str, symbols: tuple[str, ...], t0_us: int, t1_us: int) -> Entry:
    return Entry(holdout.KIND_FINAL_LOCK, row_id, symbols, Window(t0_us, t1_us), "test lock", "test", unit="HF1")


def burned(row_id: str, symbols: tuple[str, ...], t0_us: int, t1_us: int, end_open: bool = False) -> Entry:
    return Entry(holdout.KIND_BURNED, row_id, symbols, Window(t0_us, t1_us, end_open), "test burn", "test")


def write_zip(path: Path, member: str, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(member, text)
    return path


def binance_line(open_ms: int, prices: Sequence[str] = ("100.5", "101.0", "100.0", "100.75"), volume: str = "2.5", quote: str = "251.25", count: int = 7, taker: str = "1.25", taker_quote: str = "125.5") -> str:
    return ",".join([str(open_ms), *prices, volume, str(open_ms + 59_999), quote, str(count), taker, taker_quote, "0"])


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- synthetic lake files and manifests


def bar_columns(open_times: Sequence[int], closes: Sequence[int] | None = None) -> dict[str, list[Any]]:
    closes = list(closes) if closes is not None else [100_000_000 + index for index in range(len(open_times))]
    return {
        "open_time": list(open_times),
        "revision": [0] * len(open_times),
        "available_at": [value + MINUTE_US for value in open_times],
        "open_e8": list(closes),
        "high_e8": [value + 10 for value in closes],
        "low_e8": [value - 10 for value in closes],
        "close_e8": list(closes),
        "volume_e8": [100] * len(open_times),
        "quote_volume_e8": [None] * len(open_times),
        "trade_count": [1] * len(open_times),
        "taker_buy_volume_e8": [None] * len(open_times),
        "taker_buy_quote_volume_e8": [None] * len(open_times),
    }


def mark_columns(open_times: Sequence[int]) -> dict[str, list[Any]]:
    base = [100_000_000 + index for index in range(len(open_times))]
    return {
        "open_time": list(open_times), "revision": [0] * len(open_times), "available_at": [value + MINUTE_US for value in open_times],
        "open_e8": base, "high_e8": [value + 5 for value in base], "low_e8": [value - 5 for value in base], "close_e8": base,
        "mark_source": ["MARK_OFFICIAL"] * len(open_times),
    }


def write_lake_file(root: Path, venue: str, symbol: str, stream: str, columns: dict[str, list[Any]], seq: int = 0) -> dict[str, Any]:
    """One Parquet lake file at the manifest path shape; returns its manifest ``files`` item."""
    table = load_lake_table(root, stream)
    arrays = []
    for column in table.columns:
        values = columns[column.name]
        arrays.append(build_decimal_array(values) if column.arrow == "decimal128_38_8" else pa.array(values, type=table.build_arrow_schema().field(column.name).type))
    data = pa.Table.from_arrays(arrays, schema=table.build_arrow_schema())
    first = columns["open_time"][0]
    year, month = holdout.format_utc(first)[:4], holdout.format_utc(first)[5:7]
    relative = f"{venue}/{symbol}/{stream}/year={year}/month={month}/part-000001-{seq:04d}.parquet"
    path = root / "data/lake" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(data, path, compression="zstd")
    return {
        "path": relative, "partition": f"year={year}/month={month}", "rows": data.num_rows, "bytes": path.stat().st_size, "sha256": sha256_of(path),
        "content_hash": "c" * 64, "min_open_time_us": min(columns["open_time"]), "max_open_time_us": max(columns["open_time"]),
        "min_revision": 0, "max_revision": 0, "generation": 1,
    }


def build_job_entry(root: Path, window: tuple[int, int]) -> dict[str, Any]:
    """One ``jobs[]`` item; ``window`` / ``staged_digest`` only when the manifest schema declares them."""
    declared = load_json_schema(root, MANIFEST_FILE)["properties"]["series"]["items"]["properties"]["jobs"]["items"]["properties"]
    entry: dict[str, Any] = {"job_id": "job", "generation": 1, "rows_added": 1, "rows_already_present": 0}
    if "window" in declared:
        entry["window"] = {"t0_us": window[0], "t1_us": window[1]}
    if "staged_digest" in declared:
        entry["staged_digest"] = "f" * 64
    return entry


def build_series_entry(
    root: Path, symbol: str, stream: str, files: list[dict[str, Any]], sources: list[dict[str, Any]] | None = None, semantics: str = "GAP", window: tuple[int, int] | None = None
) -> dict[str, Any]:
    table = load_lake_table(root, stream)
    covered = window or (min(item["min_open_time_us"] for item in files), max(item["max_open_time_us"] for item in files) + MINUTE_US)
    return {
        "symbol": symbol, "stream": stream, "registry_stream": table.registry_stream, "lake_schema": table.schema_name, "lake_schema_sha256": table.sha256,
        "empty_interval_semantics": semantics, "publish_lag_us": 0, "publish_lag_evidence": "test", "files": files,
        "rows": sum(item["rows"] for item in files), "min_open_time_us": min(item["min_open_time_us"] for item in files),
        "max_open_time_us": max(item["max_open_time_us"] for item in files), "day_count": 1, "content_root": "d" * 64,
        "sources": sources or [], "jobs": [build_job_entry(root, covered)],
    }


def write_manifest(root: Path, venue: str, series: list[dict[str, Any]]) -> Path:
    path = root / "data/lake/_manifests" / f"{venue}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema": "crypto.v3.lake.manifest.v1", "venue": venue, "generation": 1, "previous_sha256": None, "written_at_us": 1,
        "writer": "crypto-runtime lake ingest test", "series": series, "seal": {"algorithm": "crypto.v3.lake.seal.v1", "content_hash": "e" * 64},
    }
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")
    return path
