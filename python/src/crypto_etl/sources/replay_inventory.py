"""Inventory of the local Binance Vision replay datasets ``data/replay/datasets`` (PLAN I21 C20-01), read-only.

Layout per dataset (Arm A replay builder, ``source_base_url`` https://data.binance.vision):
``<dataset_id>/daily/{klines,markPriceKlines}/<PAIR>/<tf>/<PAIR>-<tf>-<YYYY-MM-DD>.zip`` ·
``daily/metrics/<PAIR>/<PAIR>-metrics-<YYYY-MM-DD>.zip`` · ``monthly/fundingRate/<PAIR>/<PAIR>-fundingRate-<YYYY-MM>.zip``
(and ``monthly/{klines,markPriceKlines}/…-<YYYY-MM>.zip`` when present) plus ``manifest.json`` /
``exchangeInfo.json``. Datasets share files through hard links, so one object appears under many
dataset directories: files are deduplicated by (path inside the dataset, sha256) and hashed once per
(volume, file id). The same path with two different sha256 values is a conflict (exit 1).

The walk streams one dataset at a time; a dataset's ``manifest.json`` (when present) is compared with
the hashes of that dataset (sha256 mismatches and files it lists as missing are reported).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from crypto_contracts.timeutil import DAY_US, civil_from_days, days_from_civil

REPLAY_DATASETS = Path("data/replay/datasets")
INVENTORY_SCHEMA = "crypto.v3.etl.replay_inventory.v1"
CORE_PAIRS = {"BTCUSDT": "BTC", "ETHUSDT": "ETH", "SOLUSDT": "SOL", "XRPUSDT": "XRP", "BNBUSDT": "BNB"}
SYMBOL_RANK = {"BTC": 0, "ETH": 1, "SOL": 2, "XRP": 3, "BNB": 4}
EXAMPLE_LIMIT = 20  # unverified initial: conflict / mismatch examples kept in the report
_DAY = r"\d{4}-\d{2}-\d{2}"
_MONTH = r"\d{4}-\d{2}"
_KLINE_STREAMS = ("klines", "markPriceKlines")


class InventoryError(Exception):
    """The dataset tree cannot be read as Binance Vision replay datasets."""


@dataclass(frozen=True)
class ReplayFile:
    """One classified file of a replay dataset (name level; no content read)."""

    dataset_id: str
    relative: str
    path: Path
    cadence: str  # daily | monthly
    stream: str  # klines | markPriceKlines | metrics | fundingRate
    symbol: str
    tf: str  # "1m" … for kline streams, "" for metrics / fundingRate
    period: str  # YYYY-MM-DD (daily) or YYYY-MM (monthly)


def classify_relative(relative: str) -> tuple[str, str, str, str, str] | None:
    """(cadence, stream, symbol, tf, period) of a dataset-relative POSIX path, or None when it is not a series file."""
    parts = relative.split("/")
    if len(parts) == 5 and parts[1] in _KLINE_STREAMS:
        cadence, stream, pair, tf, name = parts
        period = _DAY if cadence == "daily" else _MONTH
        match = re.fullmatch(rf"{re.escape(pair)}-{re.escape(tf)}-({period})\.zip", name) if cadence in ("daily", "monthly") else None
    elif len(parts) == 4 and (parts[0], parts[1]) in (("daily", "metrics"), ("monthly", "fundingRate")):
        cadence, stream, pair, name = parts
        tf = ""
        match = re.fullmatch(rf"{re.escape(pair)}-{stream}-({_DAY if cadence == 'daily' else _MONTH})\.zip", name)
    else:
        return None
    if match is None or pair not in CORE_PAIRS or not _is_valid_period(match.group(1)):
        return None
    return cadence, stream, CORE_PAIRS[pair], tf, match.group(1)


def _is_valid_period(period: str) -> bool:
    year, month, day = (int(part) for part in (period.split("-") + ["01"])[:3])
    try:
        days_from_civil(year, month, day)
    except ValueError:
        return False
    return True


def period_start_us(period: str) -> int:
    """µs of 00:00 UTC of ``YYYY-MM-DD`` or of the first day of ``YYYY-MM``."""
    year, month, day = (int(part) for part in (period.split("-") + ["01"])[:3])
    return days_from_civil(year, month, day) * DAY_US


def period_end_us(period: str) -> int:
    """Exclusive end of the day or month named by ``period``."""
    if len(period) == 10:
        return period_start_us(period) + DAY_US
    year, month = (int(part) for part in period.split("-"))
    return days_from_civil(year + (month == 12), 1 if month == 12 else month + 1, 1) * DAY_US


def format_day(day_index: int) -> str:
    year, month, day = civil_from_days(day_index)
    return f"{year:04d}-{month:02d}-{day:02d}"


def list_replay_files(root: Path, symbol: str, stream: str, tf: str = "1m") -> list[ReplayFile]:
    """Every dataset file of one (symbol, kline stream, tf), daily and monthly, by name only (no hashing)."""
    pairs = [pair for pair, code in CORE_PAIRS.items() if code == symbol]
    if not pairs:
        raise InventoryError(f"{symbol!r} is not a core symbol")
    pair = pairs[0]
    files = []
    base = root / REPLAY_DATASETS
    for dataset in sorted(entry for entry in base.iterdir() if entry.is_dir()) if base.is_dir() else ():
        for cadence in ("daily", "monthly"):
            directory = dataset / cadence / stream / pair / tf
            if not directory.is_dir():
                continue
            for entry in sorted(os.scandir(directory), key=lambda item: item.name):
                relative = f"{cadence}/{stream}/{pair}/{tf}/{entry.name}"
                parsed = classify_relative(relative) if entry.is_file(follow_symlinks=False) else None
                if parsed is None:
                    raise InventoryError(f"{entry.path}: not a {cadence} {stream} {pair} {tf} archive file")
                files.append(ReplayFile(dataset.name, relative, Path(entry.path), *parsed))
    return files


def load_dataset_manifest(dataset_dir: Path) -> dict[str, Any] | None:
    """``manifest.json`` of a dataset (None when the dataset has none)."""
    path = dataset_dir / "manifest.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise InventoryError(f"{path}: {error}") from error


def _iter_tree(dataset_dir: Path) -> Iterator[tuple[os.DirEntry[str], str]]:
    stack = [(dataset_dir, "")]
    while stack:
        directory, prefix = stack.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                relative = f"{prefix}{entry.name}"
                if entry.is_symlink() or entry.is_junction():
                    raise InventoryError(f"{entry.path}: links and junctions are not followed")
                if entry.is_dir(follow_symlinks=False):
                    stack.append((Path(entry.path), relative + "/"))
                else:
                    yield entry, relative


@dataclass
class _Walk:
    """Walk state: per dataset-relative path, the distinct file objects (volume, file id) → [occurrences, bytes, path]."""

    files: int = 0
    bytes: int = 0
    other: dict[str, int] = field(default_factory=dict)
    names: dict[str, dict[tuple[int, int], list[Any]]] = field(default_factory=dict)
    hashes: dict[tuple[int, int], str] = field(default_factory=dict)

    def compute_sha256(self, file_id: tuple[int, int], path: str) -> str:
        if file_id not in self.hashes:
            with open(path, "rb") as source:
                self.hashes[file_id] = hashlib.file_digest(source, "sha256").hexdigest()
        return self.hashes[file_id]


def build_replay_inventory(root: Path, created_at_us: int, *, verify_sha256: bool = False) -> dict[str, Any]:
    """Inventory document of every dataset under ``root``/REPLAY_DATASETS (module docs).

    Content is hashed only where one dataset path has two or more distinct file objects (hard links of one
    object share its bytes) and, with ``verify_sha256``, for every file a dataset manifest lists (about 17 ms
    per file open on this host, so the full check of ~95k objects takes tens of minutes); without it the
    manifest check compares sizes.
    """
    base = root / REPLAY_DATASETS
    if not base.is_dir():
        raise InventoryError(f"{base}: no replay dataset directory")
    walk, datasets, mismatches = _Walk(), [], []
    for dataset in sorted(entry for entry in base.iterdir() if entry.is_dir()):
        local = _stat_dataset(dataset, walk)
        datasets.append(_compare_dataset_manifest(dataset, local, mismatches, walk if verify_sha256 else None))
    series, conflicts, objects = _build_series(walk)
    return {
        "schema": INVENTORY_SCHEMA,
        "root": REPLAY_DATASETS.as_posix(),
        "created_at_us": created_at_us,
        "sha256_verified": verify_sha256,
        "totals": {
            "files": walk.files,
            "bytes": walk.bytes,
            "hashed_objects": len(walk.hashes),
            "series_objects": len(objects),
            "series_object_bytes": sum(size for size, _ in objects),
            "duplicates": sum(count - 1 for _, count in objects),
            "conflicts": len(conflicts),
            "manifest_mismatches": len(mismatches),
            "other_files": dict(sorted(walk.other.items())),
        },
        "datasets": datasets,
        "series": series,
        "conflicts": conflicts[:EXAMPLE_LIMIT],
        "manifest_mismatches": mismatches[:EXAMPLE_LIMIT],
    }


def _stat_dataset(dataset: Path, walk: _Walk) -> dict[str, tuple[tuple[int, int], int, str]]:
    local: dict[str, tuple[tuple[int, int], int, str]] = {}
    for entry, relative in _iter_tree(dataset):
        stat = os.stat(entry.path)
        file_id = (stat.st_dev, stat.st_ino)
        local[relative] = (file_id, stat.st_size, entry.path)
        walk.files += 1
        walk.bytes += stat.st_size
        if classify_relative(relative) is None:
            label = relative if "/" not in relative else "unclassified"
            walk.other[label] = walk.other.get(label, 0) + 1
            continue
        slot = walk.names.setdefault(relative, {}).setdefault(file_id, [0, stat.st_size, entry.path])
        slot[0] += 1
    return local


def _compare_dataset_manifest(
    dataset: Path, local: dict[str, tuple[tuple[int, int], int, str]], mismatches: list[dict[str, Any]], walk: _Walk | None
) -> dict[str, Any]:
    manifest = load_dataset_manifest(dataset)
    record: dict[str, Any] = {"dataset_id": dataset.name, "files": len(local), "bytes": sum(size for _, size, _ in local.values()), "manifest": None}
    if manifest is None:
        return record
    listed = {item["relative_path"]: item for item in manifest.get("files", [])}
    wrong = 0
    for path, item in listed.items():
        if item.get("status") != "present":
            continue
        problem = _check_listed_file(local.get(path), item, walk)
        if problem is not None:
            wrong += 1
            mismatches.append({"dataset_id": dataset.name, "relative": path, "problem": problem})
    record["manifest"] = {
        "digest": manifest.get("digest"),
        "listed_present": sum(1 for item in listed.values() if item.get("status") == "present"),
        "listed_missing": sum(1 for item in listed.values() if item.get("status") == "missing"),
        "checked_by": "sha256" if walk is not None else "size",
        "mismatches": wrong,
        "unlisted_series_files": sum(1 for path in local if classify_relative(path) is not None and path not in listed),
    }
    return record


def _check_listed_file(found: tuple[tuple[int, int], int, str] | None, item: dict[str, Any], walk: _Walk | None) -> str | None:
    if found is None:
        return "listed present, not on disk"
    file_id, size, path = found
    if size != item.get("size_bytes"):
        return f"size {size} != listed {item.get('size_bytes')}"
    if walk is not None and walk.compute_sha256(file_id, path) != item.get("sha256"):
        return "sha256 differs from the listed value"
    return None


def _build_series(walk: _Walk) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[int, int]]]:
    """Series summaries, conflicts and the (bytes, occurrences) of every distinct (path, content) object."""
    groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    conflicts, objects = [], []
    for relative in sorted(walk.names):
        cadence, stream, symbol, tf, period = classify_relative(relative)
        by_content = _group_by_content(walk, walk.names[relative])
        group = groups.setdefault((symbol, stream, tf, cadence), {"periods": [], "bytes": 0, "duplicates": 0, "conflicts": 0})
        group["periods"].append(period)
        group["bytes"] += sum(size for size, _ in by_content.values())
        group["duplicates"] += sum(count - 1 for _, count in by_content.values())
        objects.extend(by_content.values())
        if len(by_content) > 1:
            group["conflicts"] += 1
            conflicts.append({"relative": relative, "sha256": sorted(by_content)})
    series = []
    for (symbol, stream, tf, cadence), group in sorted(groups.items(), key=lambda item: (SYMBOL_RANK[item[0][0]], item[0][1], item[0][2], item[0][3])):
        periods = sorted(set(group["periods"]))
        absent = compute_absent_periods(periods, cadence)
        series.append(
            {
                "symbol": symbol, "stream": stream, "tf": tf, "cadence": cadence, "first": periods[0], "last": periods[-1],
                "files": len(periods), "bytes": group["bytes"], "duplicates": group["duplicates"], "conflicts": group["conflicts"],
                "absent_periods": sum(count for _, _, count in absent), "absent_ranges": [[first, last] for first, last, _ in absent],
            }
        )
    return series, conflicts, objects


def _group_by_content(walk: _Walk, file_ids: dict[tuple[int, int], list[Any]]) -> dict[str, tuple[int, int]]:
    """{content key: (bytes, occurrences)} of one path: one file object needs no hash; several are hashed and grouped."""
    if len(file_ids) == 1:
        file_id, (count, size, _) = next(iter(file_ids.items()))
        return {f"file-id:{file_id[0]}:{file_id[1]}": (size, count)}
    grouped: dict[str, tuple[int, int]] = {}
    for file_id, (count, size, path) in file_ids.items():
        sha256 = walk.compute_sha256(file_id, path)
        grouped[sha256] = (size, grouped.get(sha256, (size, 0))[1] + count)
    return grouped


def compute_absent_periods(periods: list[str], cadence: str) -> list[tuple[str, str, int]]:
    """Runs of days (``daily``) or months (``monthly``) between the first and last period that have no file: (first, last, count)."""
    indexes = sorted({_period_index(period, cadence) for period in periods})
    runs = []
    for previous, current in zip(indexes, indexes[1:]):
        if current - previous > 1:
            runs.append((_format_period(previous + 1, cadence), _format_period(current - 1, cadence), current - previous - 1))
    return runs


def _period_index(period: str, cadence: str) -> int:
    if cadence == "daily":
        return period_start_us(period) // DAY_US
    year, month = (int(part) for part in period.split("-"))
    return year * 12 + month - 1


def _format_period(index: int, cadence: str) -> str:
    if cadence == "daily":
        return format_day(index)
    return f"{index // 12:04d}-{index % 12 + 1:02d}"
