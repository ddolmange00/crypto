"""Read-only access to lake manifests and staging jobs (PLAN I21 C20-03 · C20-05 · C20-06 · T124).

Nothing here writes lake, manifest or staging data (the only writer is :func:`write_json_report`, for the
reports of the read-only commands at a path the operator names). A lake manifest
(``data/lake/_manifests/<venue>.json``, ``manifest.v1.json``) is
validated against its schema and every file ``path`` must have the exact lake shape
``<venue>/<symbol>/<stream>/year=<yyyy>/month=<mm>/part-<gen:06>-<seq:04>.parquet`` of its series (no
``..``, no absolute or drive paths). A staging job (``data/lake/_staging/<job_id>/job.json``,
``staging_job.v1.json``) is validated the same way and its directory name must equal ``job_id``.

Readers project columns: Parquet reads only the requested columns; an Arrow IPC stream decodes whole
record batches (the format has no column projection) and keeps only the requested columns.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Sequence

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from crypto_etl.lake_schema import MANIFEST_FILE, STAGING_JOB_FILE, LakeContractError, load_json_file, load_json_schema, validate_document

LAKE_DIR = Path("data/lake")
MANIFEST_DIR = LAKE_DIR / "_manifests"
STAGING_DIR = LAKE_DIR / "_staging"
JOB_FILE = "job.json"
SYMBOL_ORDER = ("BTC", "ETH", "SOL", "XRP", "BNB")
_LAKE_PATH = re.compile(r"(?P<venue>[a-z0-9_]+)/(?P<symbol>[A-Z]{3,4})/(?P<stream>[a-z0-9_]+)/(?P<partition>year=[0-9]{4}/month=(0[1-9]|1[0-2]))/part-[0-9]{6}-[0-9]{4}\.parquet")


class LakeReadError(Exception):
    """A manifest, job or file does not satisfy its contract; the caller stops."""


@dataclass(frozen=True)
class SeriesFile:
    """One lake Parquet file or one staging Arrow IPC part of a (venue, symbol, stream)."""

    venue: str
    symbol: str
    stream: str
    path: Path
    name: str
    kind: str  # "parquet" | "arrows"
    rows: int
    bytes: int
    sha256: str
    min_open_time_us: int
    max_open_time_us: int
    content_hash: str | None = None


def load_lake_manifest(root: Path, manifest_path: Path) -> dict[str, Any]:
    """Validated manifest document (schema + exact file path shape per series)."""
    try:
        _, document = load_json_file(manifest_path)
        problems = validate_document(document, load_json_schema(root, MANIFEST_FILE))
    except LakeContractError as error:
        raise LakeReadError(str(error)) from error
    if problems:
        raise LakeReadError(f"{manifest_path}: not a manifest.v1 document: {problems[:5]}")
    for series in document["series"]:
        for item in series["files"]:
            match = _LAKE_PATH.fullmatch(item["path"])
            expected = (document["venue"], series["symbol"], series["stream"], item["partition"])
            if match is None or (match["venue"], match["symbol"], match["stream"], match["partition"]) != expected:
                raise LakeReadError(f"{manifest_path}: file path {item['path']!r} is not the lake shape of {expected}")
    return document


def list_manifest_files(root: Path, manifest: dict[str, Any], *, lake_root: Path | None = None) -> list[SeriesFile]:
    """Every listed file (existence and byte size checked, content not read)."""
    files = []
    for series in manifest["series"]:
        for item in series["files"]:
            path = (lake_root if lake_root is not None else root / LAKE_DIR) / item["path"]
            _validate_size(path, item["bytes"])
            files.append(
                SeriesFile(
                    manifest["venue"], series["symbol"], series["stream"], path, item["path"], "parquet", item["rows"], item["bytes"],
                    item["sha256"], item["min_open_time_us"], item["max_open_time_us"], item["content_hash"],
                )
            )
    return files


def load_staging_job(root: Path, job_dir: Path) -> dict[str, Any]:
    """Validated ``job.json`` of a staging directory (schema + directory name = job_id)."""
    try:
        _, document = load_json_file(job_dir / JOB_FILE)
        problems = validate_document(document, load_json_schema(root, STAGING_JOB_FILE))
    except LakeContractError as error:
        raise LakeReadError(str(error)) from error
    if problems:
        raise LakeReadError(f"{job_dir}: not a staging_job.v1 document: {problems[:5]}")
    if document["job_id"] != job_dir.name:
        raise LakeReadError(f"{job_dir}: directory name differs from job_id {document['job_id']}")
    return document


def list_staging_files(job_dir: Path, job: dict[str, Any]) -> list[SeriesFile]:
    files = []
    for item in job["files"]:
        path = job_dir / item["path"]
        _validate_size(path, item["bytes"])
        files.append(
            SeriesFile(
                job["venue"], job["symbol"], job["stream"], path, f"{job_dir.name}/{item['path']}", "arrows", item["rows"], item["bytes"],
                item["sha256"], item["min_open_time_us"], item["max_open_time_us"],
            )
        )
    return files


def find_staging_jobs(staging_root: Path) -> list[Path]:
    """Job directories (a ``job.json`` present) directly under the staging root, sorted by name."""
    if not staging_root.is_dir():
        return []
    return sorted(entry for entry in staging_root.iterdir() if entry.is_dir() and (entry / JOB_FILE).is_file())


def collect_series_files(root: Path, manifest_paths: Sequence[Path], staging_dirs: Sequence[Path]) -> list[SeriesFile]:
    """Files of the given manifests and staging job directories (each validated)."""
    files: list[SeriesFile] = []
    for manifest_path in manifest_paths:
        files.extend(list_manifest_files(root, load_lake_manifest(root, manifest_path)))
    for job_dir in staging_dirs:
        files.extend(list_staging_files(job_dir, load_staging_job(root, job_dir)))
    return files


def load_series_windows(root: Path, manifest_paths: Sequence[Path], staging_dirs: Sequence[Path]) -> dict[tuple[str, str, str], list[tuple[int, int]] | None]:
    """Collected windows per (venue, symbol, stream): manifest ``jobs[].window`` and staging ``window``.

    A manifest series whose jobs do not all carry ``window`` (written before the field existed) makes the
    series ``None`` = not recorded; callers report that as unknown, never as zero coverage.
    """
    windows: dict[tuple[str, str, str], list[tuple[int, int]] | None] = {}
    for manifest_path in manifest_paths:
        manifest = load_lake_manifest(root, manifest_path)
        for series in manifest["series"]:
            key = (manifest["venue"], series["symbol"], series["stream"])
            spans = [job.get("window") for job in series["jobs"]]
            if key in windows and windows[key] is None or any(span is None for span in spans):
                windows[key] = None
            else:
                windows.setdefault(key, []).extend((span["t0_us"], span["t1_us"]) for span in spans)
    for job_dir in staging_dirs:
        job = load_staging_job(root, job_dir)
        key = (job["venue"], job["symbol"], job["stream"])
        if key not in windows or windows[key] is not None:
            windows.setdefault(key, []).append((job["window"]["t0_us"], job["window"]["t1_us"]))
    return windows


def read_columns(file: SeriesFile, columns: Sequence[str]) -> pa.Table:
    """The requested columns of one file (Parquet: projected read; IPC stream: batches, then selection)."""
    try:
        if file.kind == "parquet":
            return pq.read_table(file.path, columns=list(columns))
        with pa.OSFile(str(file.path)) as source:
            table = pa.ipc.open_stream(source).read_all()
        return table.select(list(columns))
    except (pa.ArrowException, OSError, KeyError) as error:
        raise LakeReadError(f"{file.path}: {error}") from error


def read_open_times(file: SeriesFile) -> np.ndarray:
    """open_time of every row as int64 µs (the only column read; no price column is touched)."""
    column = read_columns(file, ["open_time"]).column("open_time")
    return column.cast(pa.int64()).to_numpy()


def iter_series(files: Sequence[SeriesFile]) -> Iterator[tuple[tuple[str, str, str], list[SeriesFile]]]:
    """Files grouped by (venue, symbol, stream) in (venue, symbol rank, stream) order, each group by min open_time."""
    groups: dict[tuple[str, str, str], list[SeriesFile]] = {}
    for file in files:
        groups.setdefault((file.venue, file.symbol, file.stream), []).append(file)
    for key in sorted(groups, key=lambda item: (item[0], SYMBOL_ORDER.index(item[1]), item[2])):
        yield key, sorted(groups[key], key=lambda file: (file.min_open_time_us, file.name))


def _validate_size(path: Path, expected: int) -> None:
    try:
        size = path.stat().st_size
    except OSError as error:
        raise LakeReadError(f"{path}: listed file is not readable: {error}") from error
    if size != expected:
        raise LakeReadError(f"{path}: {size} bytes on disk, {expected} listed")


def write_json_report(path: Path, document: Any) -> None:
    """Report writer for the read-only commands (UTF-8, sorted keys, LF, trailing newline)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as target:
        target.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
