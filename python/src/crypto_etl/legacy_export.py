"""Arm A SQLite → archive staging export (PLAN I20-d C10-01 · C10-16, ARCHITECTURE.md §3-0 DP-1 · §3-6 · §3-9).

One table of a SQLite file is read through a read-only connection (the source is never written) and
staged as Arrow IPC streams ``<out_dir>/<job_id>/part-<seq>.arrows`` (every file closed with its
end-of-stream marker) plus ``export_manifest.json``. Python stops at staging; the Parquet archive
copy is made only by ``crypto-runtime archive seal`` (crypto-store retention).

**Type rule** (per column, from the storage classes present in the exported rows): INTEGER → Int64,
REAL → Float64, TEXT → Utf8, BLOB → Binary, only NULL (or no rows) → Null. A column holding two or
more classes is exported as Utf8 whose cell is the canonical JSON of the archive row value of the
cell's own class (``crypto.v3.legacy_export.mixed_cell.v1``): INTEGER ``5`` → ``5``, TEXT → ``"5"``,
REAL → ``{"f64b":"…"}``, BLOB → ``{"hex":"…"}``; NULL stays null. Such columns are listed in the
manifest ``mixed_columns``. Every field is nullable.

**Logical hash** = ``crypto.v3.archive.rows.v2`` (rust/crypto-store/src/retention/rows.rs):
SHA-256(tag ‖ 0x00 ‖ u64 BE len(S) ‖ S ‖ Σ rows (u64 BE len ‖ canonical row)) with
S = canonical ``{column: {"nullable": bool, "type": label}}``. The export computes it from the SQLite
rows (type rule above) and again from the written Arrow files, and publishes only when both agree.

**Order** = primary key ascending (rowid when the table has none), read without a temporary sort
when an access path allows it. **Window** = one column and [t0, t1) with an explicit unit: ``s`` /
``ms`` / ``us`` (INTEGER or REAL epoch values; bounds must be whole units) or ``iso`` (TEXT
``YYYY-MM-DDTHH:MM:SS[.ffffff]+00:00`` = Python ``isoformat()`` of a UTC datetime, compared as text,
which is chronological for exactly that pattern). A row whose window value is NULL or outside the
unit's class/pattern is in no window; such rows are counted as ``unplaced_rows``. Without a window
the export is the full table at the snapshot, with a recorded ``window_reason`` (default
``state table without time column``).

**Read snapshot** (:func:`evaluate_wal_state`): no WAL bytes → ``file:<path>?mode=ro&immutable=1``;
WAL bytes → ``file:<path>?mode=ro`` (SQLite reads database file + WAL and uses the ``-shm`` for its
read lock). Every query of one plan or export runs inside one read transaction, so it sees one
consistent committed state; checkpoint-on-close is disabled; a rollback journal refuses the source.
Inside that snapshot the table must be consistent (table b-tree rows = entries of every non-partial
index, ``integrity_check(table)`` = ok). The database and WAL sizes and mtimes must be the same before
and after the export (``-shm`` excluded, its size only recorded); db and WAL sha256 are recorded.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import logging
import os
import platform
import re
import shutil
import sqlite3
import struct
import sys
import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

import pyarrow as pa

from crypto_contracts.canon import (
    ARCHIVE_ROW_ENCODING_VERSION,
    TaggedHasher,
    bytes_value,
    encode_canonical,
    f64_bits_value,
    i128_value,
    tagged_hash,
)

logger = logging.getLogger(__name__)

LOGICAL_ROWS_HASH_TAG = "crypto.v3.archive.rows.v2"  # = rows.rs LOGICAL_ROWS_HASH_TAG
MIXED_CELL_ENCODING = "crypto.v3.legacy_export.mixed_cell.v1"
EXPORT_SCHEMA_VERSION = "crypto.v3.legacy_export.schema.v1"  # type rule + mixed_cell.v1 (module docs); archive seal --schema-version
EXPORT_MANIFEST_FORMAT = "crypto.v3.legacy_export.manifest.v1"
EXPORT_JOB_ID_TAG = "crypto.v3.legacy_export.job.v1"
EXPORT_MANIFEST_FILE = "export_manifest.json"
WINDOW_UNITS = ("s", "ms", "us", "iso")
STORAGE_CLASSES = ("integer", "real", "text", "blob")
FULL_TABLE_REASON = "state table without time column"

DEFAULT_BATCH_ROWS = 65_536  # unverified initial
DEFAULT_BATCH_BYTES = 64 << 20  # unverified initial: value bytes buffered before a record batch is written
DEFAULT_PART_BYTES = 1 << 30  # unverified initial: a part file is closed once it reaches this size
PLAN_SAMPLE_ROWS = 1_000  # unverified initial: rows `plan` samples for its byte estimate
_IPC_MESSAGE_OVERHEAD = 512  # unverified initial: estimate of one IPC message header
_IPC_COLUMN_OVERHEAD = 64  # unverified initial: estimate of per-column metadata and buffer padding

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_UNIT_MICROS = {"s": 1_000_000, "ms": 1_000, "us": 1}
_INSTANT = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(Z|[+-]\d{2}:\d{2})")
_D = "[0-9]"
_ISO_GLOBS = (
    f"{_D * 4}-{_D * 2}-{_D * 2}T{_D * 2}:{_D * 2}:{_D * 2}+00:00",
    f"{_D * 4}-{_D * 2}-{_D * 2}T{_D * 2}:{_D * 2}:{_D * 2}.{_D * 6}+00:00",
)
_PURE_LABELS = {"integer": "int64", "real": "float64", "text": "utf8", "blob": "binary"}
_EXPORT_TYPES = {"null": pa.null(), "int64": pa.int64(), "float64": pa.float64(), "utf8": pa.string(), "binary": pa.binary()}
_INT_LABELS = {pa.int8(): "int8", pa.int16(): "int16", pa.int32(): "int32", pa.int64(): "int64"}
_ROWID_ALIASES = ("rowid", "_rowid_", "oid")
_IPC_END_OF_STREAM = b"\xff\xff\xff\xff\x00\x00\x00\x00"
_SQLITE_MAGIC = b"SQLite format 3\x00"
_WAL_MAGICS = (0x377F0682, 0x377F0683)
_WAL_VERSION = 3_007_000
_WAL_HEADER = 32
_WAL_FRAME_HEADER = 24
_SHM_EXPECTED_BYTES = 32_768


class LegacyExportError(Exception):
    """The plan or export cannot be carried out; no job directory is published."""


class InsufficientSpaceError(LegacyExportError):
    """StorageBudget preflight refusal (ARCHITECTURE.md §3-6 ③); nothing was written."""


class SourceNotQuiescentError(LegacyExportError):
    """A rollback journal is present, or the database/WAL changed during the plan or export."""


class InconsistentSourceError(LegacyExportError):
    """Inside the read snapshot the table disagrees with an index or fails ``integrity_check``."""


# ---------------------------------------------------------------- time window


def parse_utc_instant_us(text: str) -> int:
    """``YYYY-MM-DDTHH:MM[:SS[.ffffff]]`` with ``Z`` or ``±HH:MM`` → exact microseconds since the epoch."""
    match = _INSTANT.fullmatch(text.strip())
    if match is None:
        raise LegacyExportError(f"instant {text!r} is not YYYY-MM-DDTHH:MM[:SS[.ffffff]] with Z or ±HH:MM")
    year, month, day, hour, minute = (int(match.group(index)) for index in range(1, 6))
    second, micros, zone = int(match.group(6) or 0), int((match.group(7) or "").ljust(6, "0")), match.group(8)
    try:
        offset = timedelta(0) if zone == "Z" else (1 if zone[0] == "+" else -1) * timedelta(hours=int(zone[1:3]), minutes=int(zone[4:6]))
        instant = datetime(year, month, day, hour, minute, second, micros, tzinfo=timezone(offset))
    except ValueError as error:
        raise LegacyExportError(f"instant {text!r}: {error}") from error
    return (instant - _EPOCH) // timedelta(microseconds=1)


def format_isoformat_utc(micros: int) -> str:
    """Python ``datetime.isoformat()`` of the UTC instant (fraction only when non-zero, ``+00:00``)."""
    return (_EPOCH + timedelta(microseconds=micros)).isoformat()


@dataclass(frozen=True)
class TimeWindow:
    """Rows whose ``column`` value lies in [t0, t1) under ``unit`` (module docs)."""

    column: str
    unit: str
    t0_us: int
    t1_us: int

    def build_bounds(self) -> tuple[int | str, int | str]:
        if self.unit == "iso":
            return format_isoformat_utc(self.t0_us), format_isoformat_utc(self.t1_us)
        scale = _UNIT_MICROS[self.unit]
        return self.t0_us // scale, self.t1_us // scale

    def build_placeable_sql(self) -> tuple[str, list[Any]]:
        """Never-NULL predicate: the value has the unit's storage class (and, for ``iso``, its pattern)."""
        column = _quote(self.column)
        if self.unit == "iso":
            return f"(typeof({column}) = 'text' AND ({column} GLOB ? OR {column} GLOB ?))", list(_ISO_GLOBS)
        return f"(typeof({column}) IN ('integer', 'real'))", []

    def build_predicate_sql(self) -> tuple[str, list[Any]]:
        placeable, params = self.build_placeable_sql()
        column = _quote(self.column)
        return f"({placeable} AND {column} >= ? AND {column} < ?)", [*params, *self.build_bounds()]

    def build_json(self) -> dict[str, Any]:
        low, high = self.build_bounds()
        return {
            "column": self.column,
            "unit": self.unit,
            "interval": "[t0,t1)",
            "t0": format_isoformat_utc(self.t0_us),
            "t1": format_isoformat_utc(self.t1_us),
            "t0_value": low,
            "t1_value": high,
        }


def build_time_window(column: str, unit: str, t0: str, t1: str) -> TimeWindow:
    """Validated window: known unit, t0 < t1, both bounds whole ``s``/``ms`` for those units."""
    if unit not in WINDOW_UNITS:
        raise LegacyExportError(f"unit {unit!r} is not one of {', '.join(WINDOW_UNITS)}")
    if not column:
        raise LegacyExportError("window column is empty")
    t0_us, t1_us = parse_utc_instant_us(t0), parse_utc_instant_us(t1)
    if t0_us >= t1_us:
        raise LegacyExportError(f"window [{t0}, {t1}) is empty")
    scale = _UNIT_MICROS.get(unit, 1)
    for text, micros in ((t0, t0_us), (t1, t1_us)):
        if micros % scale:
            raise LegacyExportError(f"bound {text!r} is not a whole number of {unit}")
    return TimeWindow(column, unit, t0_us, t1_us)


# ---------------------------------------------------------------- logical hash (rows.v2)


class LogicalRowsHasher:
    """``crypto.v3.archive.rows.v2``: schema descriptor first, then length-prefixed canonical rows."""

    def __init__(self, descriptor: dict[str, dict[str, Any]]) -> None:
        schema = encode_canonical(descriptor)
        self._hasher = TaggedHasher(LOGICAL_ROWS_HASH_TAG)
        self._hasher.update(len(schema).to_bytes(8, "big"))
        self._hasher.update(schema)
        self._rows = 0

    def update_row(self, row: dict[str, Any]) -> None:
        """``row`` = {column: canonical archive value} (int, str, bool, None or an f64b/hex/i128 object)."""
        data = encode_canonical(row)
        self._hasher.update(len(data).to_bytes(8, "big"))
        self._hasher.update(data)
        self._rows += 1

    def finalize(self) -> tuple[int, str]:
        """(row count, hex logical hash)."""
        return self._rows, self._hasher.hexdigest()


def build_arrow_type_label(data_type: pa.DataType) -> str | None:
    """rows.rs ``build_type_label``; ``None`` = outside the archive allow-list."""
    types = pa.types
    if types.is_null(data_type):
        return "null"
    if types.is_boolean(data_type):
        return "bool"
    if data_type in _INT_LABELS:
        return _INT_LABELS[data_type]
    if types.is_string(data_type):
        return "utf8"
    if types.is_binary(data_type):
        return "binary"
    if types.is_fixed_size_binary(data_type):
        return f"fixed_size_binary({data_type.byte_width})"
    if types.is_decimal128(data_type):
        return f"decimal128({data_type.precision},{data_type.scale})"
    if types.is_float64(data_type):
        return "float64"
    if types.is_timestamp(data_type) and data_type.unit == "us" and data_type.tz == "UTC":
        return "timestamp(us,UTC)"
    return None


class ArrowLogicalHasher:
    """Python port of rows.rs ``LogicalHasher`` over Arrow record batches of one schema."""

    def __init__(self, schema: pa.Schema) -> None:
        descriptor: dict[str, dict[str, Any]] = {}
        for arrow_field in schema:
            label = build_arrow_type_label(arrow_field.type)
            if label is None:
                raise LegacyExportError(f"column {arrow_field.name!r}: Arrow type {arrow_field.type} is outside the archive allow-list")
            if arrow_field.name in descriptor:
                raise LegacyExportError(f"duplicate column name {arrow_field.name!r}")
            descriptor[arrow_field.name] = {"nullable": arrow_field.nullable, "type": label}
        self._names = list(descriptor)
        self._labels = [entry["type"] for entry in descriptor.values()]
        self._rows = LogicalRowsHasher(descriptor)

    def update_batch(self, batch: pa.RecordBatch) -> None:
        if batch.num_columns != len(self._names):
            raise LegacyExportError(f"record batch has {batch.num_columns} columns, schema has {len(self._names)}")
        if not self._names:
            for _ in range(batch.num_rows):
                self._rows.update_row({})
            return
        columns = [_build_arrow_hash_values(batch.column(index), label) for index, label in enumerate(self._labels)]
        for values in zip(*columns):
            self._rows.update_row(dict(zip(self._names, values)))

    def finalize(self) -> tuple[int, str]:
        return self._rows.finalize()


def _build_arrow_hash_values(array: pa.Array, label: str) -> list[Any]:
    if label == "null":
        return [None] * len(array)
    if label == "float64":
        return [None if value is None else f64_bits_value(value) for value in array.to_pylist()]
    if label == "binary" or label.startswith("fixed_size_binary"):
        return [None if value is None else bytes_value(value) for value in array.to_pylist()]
    if label == "timestamp(us,UTC)":
        return array.cast(pa.int64()).to_pylist()
    if label.startswith("decimal128"):
        data, base = memoryview(array.buffers()[1]), array.offset * 16
        return [
            i128_value(int.from_bytes(data[base + 16 * index : base + 16 * index + 16], "little", signed=True)) if valid else None
            for index, valid in enumerate(array.is_valid().to_pylist())
        ]
    return array.to_pylist()


class _EndOfFileProbe(io.RawIOBase):
    """Records whether the IPC reader hit the end of the file (= no end-of-stream marker, archive.rs rule)."""

    def __init__(self, raw: io.RawIOBase) -> None:
        super().__init__()
        self._raw = raw
        self.reached_end_of_file = False

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        count = self._raw.readinto(buffer)
        if count == 0 and len(buffer) > 0:
            self.reached_end_of_file = True
        return count


def compute_ipc_logical_hash(paths: Sequence[str | os.PathLike[str]], expected_schema: pa.Schema | None = None) -> dict[str, Any]:
    """Arrow IPC stream files in the given order → rows, logical hash and per-file rows/bytes/sha256.

    Same acceptance as crypto-store ``compute_seal``: one schema for every file, and each stream ends
    with its end-of-stream marker exactly at the end of the file (missing marker or trailing bytes =
    error, never hashed).
    """
    if not paths:
        raise LegacyExportError("no IPC files")
    hasher: ArrowLogicalHasher | None = None
    schema: pa.Schema | None = None
    files = []
    for item in paths:
        path = Path(item)
        rows = 0
        try:
            with open(path, "rb", buffering=0) as raw:
                probe = _EndOfFileProbe(raw)
                reader = pa.ipc.open_stream(probe)
                if schema is None:
                    schema, hasher = reader.schema, ArrowLogicalHasher(reader.schema)
                elif not reader.schema.equals(schema, check_metadata=True):
                    raise LegacyExportError(f"{path}: schema differs from the first file")
                for batch in reader:
                    hasher.update_batch(batch)
                    rows += batch.num_rows
                position = raw.tell()
        except (pa.ArrowException, OSError) as error:
            raise LegacyExportError(f"{path}: unreadable Arrow IPC stream: {error}") from error
        size = path.stat().st_size
        if probe.reached_end_of_file:
            raise LegacyExportError(f"{path}: the stream ends without its end-of-stream marker")
        if position != size:
            raise LegacyExportError(f"{path}: {size - position} byte(s) after the end-of-stream marker")
        files.append({"file": path.name, "rows": rows, "bytes": size, "sha256": compute_file_sha256(path)})
    if expected_schema is not None and not schema.equals(expected_schema, check_metadata=True):
        raise LegacyExportError(f"IPC schema {schema} differs from the planned schema {expected_schema}")
    row_count, logical_hash = hasher.finalize()
    return {"rows": row_count, "logical_hash": logical_hash, "files": files}


# ---------------------------------------------------------------- source files


def compute_file_sha256(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(8 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_source_stat(db_path: str | os.PathLike[str]) -> dict[str, list[int] | None]:
    """[size, mtime_ns] of the database file and of its ``-wal`` / ``-journal`` (None = absent)."""
    path = Path(db_path)
    return {name: _read_stat(target) for name, target in (("db", path), ("wal", _sibling(path, "-wal")), ("journal", _sibling(path, "-journal")))}


@dataclass(frozen=True)
class SourceIdentity:
    """db/WAL stat and sha256, WAL state and ``-shm`` size of one source, read once; valid for every
    export of that source while :func:`read_source_stat` still returns ``stat``."""

    path: Path
    stat: dict[str, list[int] | None]
    files: dict[str, dict[str, Any] | None]
    wal_state: dict[str, Any]
    shm: dict[str, Any] | None


def read_source_identity(db_path: str | os.PathLike[str]) -> SourceIdentity:
    source = Path(db_path).resolve()
    stat = read_source_stat(source)
    wal_state = _validate_wal_state(source)
    shm = _read_shm_record(source)
    files = _build_source_files(source, stat)
    if read_source_stat(source) != stat:
        raise SourceNotQuiescentError(f"{source} (or its -wal/-journal) changed while it was hashed")
    return SourceIdentity(source, stat, files, wal_state, shm)


def evaluate_wal_state(db_path: str | os.PathLike[str]) -> dict[str, Any]:
    """How the committed state is read (file reads only; the ``-shm`` is not read).

    - rollback journal bytes → ``read_mode`` None: refused (a read-only connection cannot roll a hot
      journal back, and ``immutable=1`` would read a half-written file);
    - no WAL bytes → ``immutable``: ``file:…?mode=ro&immutable=1``, the database file is the committed state;
    - WAL bytes → ``wal_snapshot``: ``file:…?mode=ro`` in one read transaction (database file + WAL).

    ``pages_only_in_wal`` (information): committed pages of the current WAL generation (salts equal
    to the header, up to the last commit frame) whose last committed image differs from the database
    file page, i.e. what a database-file-only read would miss. Frame checksums are not verified.
    """
    path = Path(db_path)
    wal_path = _sibling(path, "-wal")
    report: dict[str, Any] = {
        "read_mode": None,
        "wal_bytes": _read_size(wal_path),
        "journal_bytes": _read_size(_sibling(path, "-journal")),
        "committed_frames": 0,
        "committed_pages": 0,
        "pages_only_in_wal": 0,
        "db_pages_at_last_commit": None,
        "reason": "",
    }
    if report["journal_bytes"]:
        report["reason"] = "rollback journal present: refused (a read-only connection cannot roll it back)"
        return report
    if not report["wal_bytes"]:
        report.update(read_mode="immutable", reason="no WAL content: immutable=1 read of the database file")
        return report
    report["read_mode"] = "wal_snapshot"
    page_size = _read_db_page_size(path)
    with open(wal_path, "rb") as wal:
        header = wal.read(_WAL_HEADER)
        fields = struct.unpack(">6I", header[:24]) if len(header) == _WAL_HEADER else None
        if fields is None or fields[0] not in _WAL_MAGICS or fields[1] != _WAL_VERSION or fields[2] != page_size:
            report["reason"] = "WAL snapshot read (mode=ro); the WAL header was not parsed by this pre-check"
            return report
        committed, db_pages, report["committed_frames"] = _read_committed_wal_frames(wal, report["wal_bytes"], page_size, fields[4:6])
        with open(path, "rb") as database:
            only_in_wal = sum(
                _read_page(wal, offset, page_size) != _read_page(database, (number - 1) * page_size, page_size)
                for number, offset in committed.items()
                if number <= (db_pages or 0)
            )
    report.update(committed_pages=len(committed), pages_only_in_wal=only_in_wal, db_pages_at_last_commit=db_pages)
    report["reason"] = f"WAL snapshot read (mode=ro): {only_in_wal} committed page(s) only in the WAL"
    return report


def _read_committed_wal_frames(wal: io.BufferedReader, wal_bytes: int, page_size: int, salts: tuple[int, int]) -> tuple[dict[int, int], int | None, int]:
    """({page number: WAL offset of its last committed image}, pages at the last commit, frames up to it)."""
    committed: dict[int, int] = {}
    pending: dict[int, int] = {}
    db_pages, committed_frames, frames = None, 0, 0
    offset, frame_bytes = _WAL_HEADER, _WAL_FRAME_HEADER + page_size
    while offset + frame_bytes <= wal_bytes:
        wal.seek(offset)
        page_number, commit_pages, salt1, salt2 = struct.unpack(">4I", wal.read(16))
        if page_number == 0 or (salt1, salt2) != salts:
            break
        frames += 1
        pending[page_number] = offset + _WAL_FRAME_HEADER
        if commit_pages:
            committed.update(pending)
            pending.clear()
            db_pages, committed_frames = commit_pages, frames
        offset += frame_bytes
    return committed, db_pages, committed_frames


def _read_page(source: io.BufferedReader, offset: int, page_size: int) -> bytes:
    source.seek(offset)
    return source.read(page_size)


def _read_db_page_size(path: Path) -> int:
    with open(path, "rb") as database:
        header = database.read(100)
    if len(header) < 100 or not header.startswith(_SQLITE_MAGIC):
        raise LegacyExportError(f"{path} is not a SQLite database file")
    (size,) = struct.unpack(">H", header[16:18])
    return 65_536 if size == 1 else size


def _sibling(path: Path, suffix: str) -> Path:
    return path.with_name(path.name + suffix)


def _read_stat(path: Path) -> list[int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return [stat.st_size, stat.st_mtime_ns]


def _read_size(path: Path) -> int | None:
    stat = _read_stat(path)
    return None if stat is None else stat[0]


@contextlib.contextmanager
def _open_read_snapshot(path: Path, read_mode: str) -> Iterator[sqlite3.Connection]:
    """One read transaction over the committed state (``read_mode`` from :func:`evaluate_wal_state`)."""
    if not path.is_file():
        raise LegacyExportError(f"{path} does not exist")
    try:
        connection = sqlite3.connect(_build_open_uri(path, read_mode), uri=True, isolation_level=None)
    except sqlite3.Error as error:
        raise LegacyExportError(f"{path}: cannot open read-only: {error}") from error
    try:
        try:
            connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
            connection.execute("PRAGMA query_only = 1")
            connection.execute("BEGIN")
            connection.execute("SELECT count(*) FROM sqlite_master").fetchone()  # takes the read snapshot now
        except sqlite3.Error as error:
            raise LegacyExportError(f"{path}: cannot start a read snapshot: {error}") from error
        yield connection
        connection.execute("ROLLBACK")
    finally:
        connection.close()


def _build_open_uri(path: Path, read_mode: str) -> str:
    return f"{path.as_uri()}?mode=ro&immutable=1" if read_mode == "immutable" else f"{path.as_uri()}?mode=ro"


def _read_shm_record(path: Path) -> dict[str, Any] | None:
    """``-shm`` size only: SQLite's lock/index file, used by a WAL snapshot read and never compared."""
    size = _read_size(_sibling(path, "-shm"))
    return None if size is None else {"bytes": size, "bytes_is_32768": size == _SHM_EXPECTED_BYTES}


def _build_source_files(path: Path, stat: dict[str, list[int] | None]) -> dict[str, dict[str, Any] | None]:
    """Size, mtime and sha256 of the database file and of its WAL (None = absent)."""
    records: dict[str, dict[str, Any] | None] = {}
    for name, target in (("db", path), ("wal", _sibling(path, "-wal"))):
        entry = stat[name]
        records[name] = None if entry is None else {
            "bytes": entry[0],
            "mtime_ns": entry[1],
            "mtime": format_isoformat_utc(entry[1] // 1000),
            "sha256": compute_file_sha256(target),
        }
    return records


def _read_database_info(connection: sqlite3.Connection) -> dict[str, Any]:
    return {name: connection.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_size", "page_count", "freelist_count", "encoding")}


# ---------------------------------------------------------------- table layout · survey


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    declared_type: str
    not_null: bool
    pk: int  # 1-based position in the primary key, 0 = not a key column
    generated: bool


@dataclass(frozen=True)
class TableLayout:
    table: str
    columns: tuple[ColumnInfo, ...]
    key_kind: str  # "primary_key" | "rowid"
    key_columns: tuple[str, ...]  # key columns in key order, or the rowid alias
    key_positions: tuple[int, ...]  # positions of the key values in a build_select_list() record
    pk_indexes: tuple[str, ...]

    def build_select_list(self) -> list[str]:
        """Rowid alias first for a rowid-ordered table, then every column."""
        names = [_quote(column.name) for column in self.columns]
        return [self.key_columns[0], *names] if self.key_kind == "rowid" else names

    def build_order_sql(self, descending: bool = False) -> str:
        suffix = " DESC" if descending else ""
        if self.key_kind == "rowid":
            return self.key_columns[0] + suffix
        return ", ".join(_quote(name) + suffix for name in self.key_columns)

    def read_key(self, record: Sequence[Any]) -> tuple[Any, ...]:
        return tuple(record[position] for position in self.key_positions)


@dataclass(frozen=True)
class ColumnPlan:
    info: ColumnInfo
    counts: tuple[int, int, int, int, int]  # integer, real, text, blob, null
    text_bytes: int
    blob_bytes: int

    @property
    def classes(self) -> tuple[str, ...]:
        return tuple(name for name, count in zip(STORAGE_CLASSES, self.counts) if count)

    @property
    def mixed(self) -> bool:
        return len(self.classes) > 1

    @property
    def label(self) -> str:
        classes = self.classes
        if not classes:
            return "null"
        return "utf8" if len(classes) > 1 else _PURE_LABELS[classes[0]]


def read_table_layout(connection: sqlite3.Connection, table: str) -> TableLayout:
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is None:
        raise LegacyExportError(f"table {table!r} does not exist")
    columns = tuple(
        ColumnInfo(name, declared or "", bool(not_null), int(pk), hidden in (2, 3))
        for _cid, name, declared, not_null, _default, pk, hidden in connection.execute("SELECT * FROM pragma_table_xinfo(?)", (table,))
        if hidden != 1
    )
    pk_indexes = tuple(name for name, origin in connection.execute("SELECT name, origin FROM pragma_index_list(?)", (table,)) if origin == "pk")
    key = sorted((column for column in columns if column.pk), key=lambda column: column.pk)
    if key:
        positions = tuple(columns.index(column) for column in key)
        return TableLayout(table, columns, "primary_key", tuple(column.name for column in key), positions, pk_indexes)
    taken = {column.name.lower() for column in columns}
    alias = next((name for name in _ROWID_ALIASES if name not in taken), None)
    if alias is None:
        raise LegacyExportError(f"table {table!r} has no primary key and shadows every rowid alias")
    return TableLayout(table, columns, "rowid", (alias,), (0,), pk_indexes)


def survey_columns(connection: sqlite3.Connection, layout: TableLayout, window: TimeWindow | None) -> tuple[int, list[ColumnPlan]]:
    """Row count and per-column storage-class counts/bytes of the selected rows (one aggregate scan)."""
    if 6 * len(layout.columns) + 1 >= 2_000:
        raise LegacyExportError(f"table {layout.table!r} has too many columns for one survey query")
    expressions = ["count(*)"]
    for column in layout.columns:
        name = _quote(column.name)
        expressions += [f"ifnull(sum(typeof({name}) = '{storage}'), 0)" for storage in STORAGE_CLASSES]
        expressions.append(f"ifnull(sum(CASE WHEN typeof({name}) = 'text' THEN length(CAST({name} AS BLOB)) END), 0)")
        expressions.append(f"ifnull(sum(CASE WHEN typeof({name}) = 'blob' THEN length({name}) END), 0)")
    where, params = _build_where(window)
    values = connection.execute(f"SELECT {', '.join(expressions)} FROM {_quote(layout.table)}{where}", params).fetchone()
    rows = values[0]
    plans = []
    for index, column in enumerate(layout.columns):
        integer, real, text, blob, text_bytes, blob_bytes = values[1 + 6 * index : 7 + 6 * index]
        plans.append(ColumnPlan(column, (integer, real, text, blob, rows - integer - real - text - blob), text_bytes, blob_bytes))
    return rows, plans


def evaluate_table_consistency(connection: sqlite3.Connection, table: str) -> dict[str, Any]:
    """Inside the read snapshot: table b-tree rows = entries of every non-partial index, and
    ``integrity_check(table)`` = ok (partial indexes are checked by ``integrity_check`` only)."""
    table_sql = _quote(table)
    table_rows = connection.execute(f"SELECT count(*) FROM {table_sql} NOT INDEXED").fetchone()[0]
    index_rows: dict[str, int | None] = {}
    for name, partial in connection.execute("SELECT name, partial FROM pragma_index_list(?) ORDER BY name", (table,)).fetchall():
        # `WHERE 1` stops SQLite's simple-count shortcut, which ignores INDEXED BY and would count another b-tree.
        index_rows[name] = None if partial else connection.execute(f"SELECT count(*) FROM {table_sql} INDEXED BY {_quote(name)} WHERE 1").fetchone()[0]
    integrity = [row[0] for row in connection.execute("SELECT * FROM pragma_integrity_check(?)", (table,))]
    counts_agree = all(rows in (None, table_rows) for rows in index_rows.values())
    return {"ok": counts_agree and integrity == ["ok"], "table_rows": table_rows, "index_rows": index_rows, "integrity_check": integrity[:20]}


def estimate_ipc_bytes(plans: Sequence[ColumnPlan], rows: int, batch_rows: int = DEFAULT_BATCH_ROWS, batch_bytes: int = DEFAULT_BATCH_BYTES) -> int:
    """Planned write of the IPC parts from the survey (buffers + validity + message framing)."""
    body = 0
    for plan in plans:
        integer, real, text, blob, _null = plan.counts
        if plan.label == "null":
            continue
        body += (rows + 7) // 8
        if plan.mixed:
            body += 20 * integer + 27 * real + 2 * plan.text_bytes + 2 * text + 2 * plan.blob_bytes + 10 * blob + 4 * rows
        elif plan.label in ("int64", "float64"):
            body += 8 * rows
        else:
            body += plan.text_bytes + plan.blob_bytes + 4 * rows
    framing = _IPC_MESSAGE_OVERHEAD + _IPC_COLUMN_OVERHEAD * len(plans)
    batches = max(1, -(-rows // batch_rows), -(-body // batch_bytes))
    return body + (batches + 1) * framing + len(_IPC_END_OF_STREAM)


def build_arrow_schema(plans: Sequence[ColumnPlan]) -> pa.Schema:
    return pa.schema([pa.field(plan.info.name, _EXPORT_TYPES[plan.label], nullable=True) for plan in plans])


def _build_where(window: TimeWindow | None) -> tuple[str, list[Any]]:
    if window is None:
        return "", []
    predicate, params = window.build_predicate_sql()
    return f" WHERE {predicate}", params


def _validate_window_column(layout: TableLayout, window: TimeWindow | None) -> None:
    if window is not None and window.column not in {column.name for column in layout.columns}:
        raise LegacyExportError(f"table {layout.table!r} has no column {window.column!r}")


def _count_unplaced_rows(connection: sqlite3.Connection, layout: TableLayout, window: TimeWindow) -> int:
    placeable, params = window.build_placeable_sql()
    return connection.execute(f"SELECT count(*) FROM {_quote(layout.table)} WHERE NOT {placeable}", params).fetchone()[0]


def _read_query_plan(connection: sqlite3.Connection, sql: str, params: Sequence[Any]) -> list[str]:
    return [str(row[-1]) for row in connection.execute(f"EXPLAIN QUERY PLAN {sql}", params)]


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


# ---------------------------------------------------------------- StorageBudget preflight


@dataclass(frozen=True)
class Preflight:
    """Storage policy ``[preflight]``: free ≥ max(min_free, ⌈write_multiplier × planned write⌉)."""

    min_free_bytes: int
    write_multiplier_milli: int


def load_preflight(policy_path: str | os.PathLike[str]) -> Preflight:
    """``[preflight]`` of the storage policy TOML (``config/v3/storage_policy.toml``), crypto-store unit grammar."""
    try:
        with open(policy_path, "rb") as policy:
            section = tomllib.load(policy)["preflight"]
        return Preflight(_parse_byte_size(section["min_free"]), _parse_decimal_milli(section["write_multiplier"]))
    except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError) as error:
        raise LegacyExportError(f"storage policy {policy_path}: no usable [preflight]: {error!r}") from error


def compute_required_free_bytes(preflight: Preflight, planned_write_bytes: int) -> int:
    """budget.rs ``compute_required_free_bytes``."""
    return max(preflight.min_free_bytes, -(-planned_write_bytes * preflight.write_multiplier_milli // 1000))


def read_available_bytes(path: str | os.PathLike[str]) -> int:
    """Free bytes of the volume holding ``path`` (its nearest existing ancestor)."""
    probe = Path(path)
    while not probe.exists():
        if probe.parent == probe:
            raise LegacyExportError(f"no existing directory above {path}")
        probe = probe.parent
    return shutil.disk_usage(probe).free


def validate_storage_budget(out_dir: Path, preflight: Preflight, planned_write_bytes: int, free_space: Callable[[Path], int]) -> dict[str, int]:
    required = compute_required_free_bytes(preflight, planned_write_bytes)
    available = int(free_space(out_dir))
    if available < required:
        raise InsufficientSpaceError(
            f"{out_dir}: {available} B free < {required} B required = max({preflight.min_free_bytes}, "
            f"ceil({preflight.write_multiplier_milli}/1000 × {planned_write_bytes}))"
        )
    return {
        "planned_write_bytes": planned_write_bytes,
        "min_free_bytes": preflight.min_free_bytes,
        "write_multiplier_milli": preflight.write_multiplier_milli,
        "required_free_bytes": required,
        "available_bytes": available,
    }


def _parse_byte_size(text: str) -> int:
    match = re.fullmatch(r"(\d{1,18})(?:\.(\d{1,18}))?(B|KB|MB|GB|TB)", text)
    if match is None:
        raise LegacyExportError(f"byte size {text!r} is not <digits>[.<digits>](B|KB|MB|GB|TB)")
    fraction = match.group(2) or ""
    scaled = int(match.group(1) + fraction) * (1 << (10 * ("B", "KB", "MB", "GB", "TB").index(match.group(3))))
    if scaled % 10 ** len(fraction):
        raise LegacyExportError(f"byte size {text!r} is not a whole number of bytes")
    return scaled // 10 ** len(fraction)


def _parse_decimal_milli(text: str) -> int:
    match = re.fullmatch(r"(\d{1,18})(?:\.(\d{1,18}))?", text)
    if match is None:
        raise LegacyExportError(f"decimal {text!r} is malformed")
    fraction = match.group(2) or ""
    milli = int(match.group(1) + fraction) * 1000
    if milli % 10 ** len(fraction):
        raise LegacyExportError(f"decimal {text!r} has more than 3 fraction digits")
    return milli // 10 ** len(fraction)


# ---------------------------------------------------------------- plan (read-only)


def estimate_legacy_export(
    db_path: str | os.PathLike[str],
    tables: Sequence[str] | None = None,
    window: TimeWindow | None = None,
    sample_rows: int = PLAN_SAMPLE_ROWS,
    table_windows: Mapping[str, TimeWindow | None] | None = None,
) -> dict[str, Any]:
    """Read-only plan inside one read snapshot: read mode, per table consistency and rows (total ·
    window · unplaced), key range, byte estimate; db/WAL size and mtime before and after (``unchanged``).
    ``table_windows`` gives a table its own window (None = full table) instead of ``window``."""
    source = Path(db_path).resolve()
    stat_before = read_source_stat(source)
    wal_state = _validate_wal_state(source)
    shm = _read_shm_record(source)
    with _open_read_snapshot(source, wal_state["read_mode"]) as connection:
        info = _read_database_info(connection)
        info["tables_in_source"] = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        names = list(tables) if tables else [name for name in info["tables_in_source"] if not name.startswith("sqlite_")]
        entries = []
        for name in names:
            table_window = table_windows[name] if table_windows is not None and name in table_windows else window
            try:
                entries.append(_estimate_table(connection, name, table_window, sample_rows))
            except (LegacyExportError, sqlite3.Error) as error:
                entries.append({"table": name, "error": str(error)})
    stat_after = read_source_stat(source)
    return {
        "source": {
            "path": str(source),
            "read_mode": wal_state["read_mode"],
            "open_uri": _build_open_uri(source, wal_state["read_mode"]),
            **info,
            "wal_state": wal_state,
            "shm": shm,
            "stat_before": stat_before,
            "stat_after": stat_after,
            "unchanged": stat_before == stat_after,
        },
        "window": None if window is None else window.build_json(),
        "tables": entries,
    }


def _validate_wal_state(source: Path) -> dict[str, Any]:
    wal_state = evaluate_wal_state(source)
    if wal_state["read_mode"] is None:
        raise SourceNotQuiescentError(f"{source}: {wal_state['reason']}")
    return wal_state


def _estimate_table(connection: sqlite3.Connection, table: str, window: TimeWindow | None, sample_rows: int) -> dict[str, Any]:
    layout = read_table_layout(connection, table)
    _validate_window_column(layout, window)
    table_sql = _quote(table)
    where, params = _build_where(window)
    consistency = evaluate_table_consistency(connection, table)
    entry: dict[str, Any] = {
        "table": table,
        "columns": [{"name": c.name, "declared_type": c.declared_type, "not_null": c.not_null, "pk": c.pk, "generated": c.generated} for c in layout.columns],
        "order_key": {"kind": layout.key_kind, "columns": list(layout.key_columns)},
        "row_count": consistency["table_rows"],
        "consistency": consistency,
        "window": None if window is None else window.build_json(),
    }
    selected = entry["row_count"]
    if window is not None:
        count_sql = f"SELECT count(*) FROM {table_sql}{where}"
        selected = entry["window_row_count"] = connection.execute(count_sql, params).fetchone()[0]
        entry["window_query_plan"] = _read_query_plan(connection, count_sql, params)
        entry["unplaced_rows"] = _count_unplaced_rows(connection, layout, window)
    select_list = ", ".join(layout.build_select_list())
    for bound, descending in (("key_min", False), ("key_max", True)):
        record = connection.execute(f"SELECT {select_list} FROM {table_sql}{where} ORDER BY {layout.build_order_sql(descending)} LIMIT 1", params).fetchone()
        entry[bound] = None if record is None else _build_key_json(layout.read_key(record))
    sizes = " + ".join(
        f"CASE typeof({name}) WHEN 'integer' THEN 8 WHEN 'real' THEN 8 WHEN 'text' THEN 4 + length(CAST({name} AS BLOB)) "
        f"WHEN 'blob' THEN 4 + length({name}) ELSE 0 END"
        for name in (_quote(column.name) for column in layout.columns)
    )
    sample_sql = f"SELECT count(*), ifnull(sum({sizes}), 0) FROM (SELECT * FROM {table_sql}{where} LIMIT {int(sample_rows)})"
    sampled, sampled_bytes = connection.execute(sample_sql, params).fetchone()
    entry["estimated_bytes"] = -(-selected * sampled_bytes // sampled) if sampled else 0
    entry["estimate_sample_rows"] = sampled
    return entry


# ---------------------------------------------------------------- export


@dataclass(frozen=True)
class ExportResult:
    job_dir: Path
    manifest: dict[str, Any]
    reused: bool


def compute_export_job_id(db_sha256: str, wal_sha256: str | None, table: str, window: TimeWindow | None) -> str:
    """First 32 hex of ``tagged_hash(EXPORT_JOB_ID_TAG, canonical {format, db_sha256, wal_sha256, table, window})``
    (``wal_sha256`` = None when the WAL is absent or empty)."""
    identity = {
        "format": EXPORT_MANIFEST_FORMAT,
        "db_sha256": db_sha256,
        "wal_sha256": wal_sha256,
        "table": table,
        "window": None if window is None else {"column": window.column, "unit": window.unit, "t0_us": window.t0_us, "t1_us": window.t1_us},
    }
    return tagged_hash(EXPORT_JOB_ID_TAG, encode_canonical(identity)).hex()[:32]


def create_legacy_export(
    db_path: str | os.PathLike[str],
    table: str,
    out_dir: str | os.PathLike[str],
    *,
    preflight: Preflight,
    window: TimeWindow | None = None,
    full_table_reason: str = FULL_TABLE_REASON,
    free_space: Callable[[Path], int] = read_available_bytes,
    batch_rows: int = DEFAULT_BATCH_ROWS,
    batch_bytes: int = DEFAULT_BATCH_BYTES,
    part_bytes: int = DEFAULT_PART_BYTES,
    source_identity: SourceIdentity | None = None,
) -> ExportResult:
    """Stages ``table`` as ``<out_dir>/<job_id>/part-<seq>.arrows`` + ``export_manifest.json``.

    Without ``window`` the whole table at the snapshot is staged and ``full_table_reason`` is recorded.
    ``source_identity`` (:func:`read_source_identity`) spares re-hashing the source for each table;
    it must still match the source stat. The job directory appears only complete (written as
    ``<job_id>.partial``, verified, renamed); an existing job directory of the same job id (same
    db/WAL bytes, table and window) is returned as is.
    """
    if min(batch_rows, batch_bytes, part_bytes) <= 0:
        raise LegacyExportError("batch_rows, batch_bytes and part_bytes must be positive")
    source, out_root = Path(db_path).resolve(), Path(out_dir).resolve()
    identity = read_source_identity(source) if source_identity is None else source_identity
    if identity.path != source:
        raise LegacyExportError(f"source identity of {identity.path} given for {source}")
    stat_before, wal_state, shm, files = identity.stat, identity.wal_state, identity.shm, identity.files
    if read_source_stat(source) != stat_before:
        raise SourceNotQuiescentError(f"{source} (or its -wal/-journal) changed since its identity was read")
    wal_sha256 = files["wal"]["sha256"] if files["wal"] and files["wal"]["bytes"] else None
    job_id = compute_export_job_id(files["db"]["sha256"], wal_sha256, table, window)
    job_dir = out_root / job_id
    if job_dir.exists():
        return _load_existing_export(job_dir, job_id)
    with _open_read_snapshot(source, wal_state["read_mode"]) as connection:
        layout = read_table_layout(connection, table)
        _validate_window_column(layout, window)
        consistency = evaluate_table_consistency(connection, table)
        if not consistency["ok"]:
            raise InconsistentSourceError(f"{source} table {table!r} is inconsistent inside the read snapshot: {consistency}")
        rows, plans = survey_columns(connection, layout, window)
        budget = validate_storage_budget(out_root, preflight, estimate_ipc_bytes(plans, rows, batch_rows, batch_bytes), free_space)
        selection = {
            "window": None if window is None else {**window.build_json(), "unplaced_rows": _count_unplaced_rows(connection, layout, window)},
            "window_reason": full_table_reason if window is None else None,
            "consistency": consistency,
        }
        source_record = {**_build_source_record(source, wal_state, files, shm), **_read_database_info(connection)}
        partial = _create_partial_dir(out_root, job_id)
        logger.info("legacy export %s %s: %d rows → %s", source.name, table, rows, partial)
        try:
            written = _write_export_parts(connection, layout, plans, window, partial, batch_rows, batch_bytes, part_bytes)
            verified = compute_ipc_logical_hash(written["parts"], expected_schema=build_arrow_schema(plans))
            _validate_written_export(rows, written, verified)
            if read_source_stat(source) != stat_before:
                raise SourceNotQuiescentError(f"{source} (or its -wal/-journal) changed during the export")
            manifest = _build_export_manifest(job_id, source_record, layout, selection, plans, written, verified, budget)
            _write_manifest(partial / EXPORT_MANIFEST_FILE, manifest)
            os.rename(partial, job_dir)
        except BaseException:
            shutil.rmtree(partial)
            raise
    logger.info("legacy export %s %s: job %s rows=%d logical_hash=%s", source.name, table, job_id, rows, manifest["logical_hash"])
    return ExportResult(job_dir, manifest, reused=False)


def _build_source_record(source: Path, wal_state: dict[str, Any], files: dict[str, Any], shm: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "path": str(source),
        "open_uri": _build_open_uri(source, wal_state["read_mode"]),
        "read_mode": wal_state["read_mode"],
        **files,
        "shm": shm,
        "wal_state": wal_state,
    }


def _validate_written_export(rows: int, written: dict[str, Any], verified: dict[str, Any]) -> None:
    if not rows == written["rows"] == verified["rows"]:
        raise LegacyExportError(f"row counts differ: survey {rows}, written {written['rows']}, re-read {verified['rows']}")
    if written["logical_hash"] != verified["logical_hash"]:
        raise LegacyExportError(f"logical hash of the SQLite rows {written['logical_hash']} != Arrow parts {verified['logical_hash']}")


def _create_partial_dir(out_root: Path, job_id: str) -> Path:
    out_root.mkdir(parents=True, exist_ok=True)
    partial = out_root / f"{job_id}.partial"
    try:
        partial.mkdir()
    except FileExistsError as error:
        raise LegacyExportError(f"{partial} exists: an export of this job is running or crashed — inspect it before retrying") from error
    return partial


def _build_export_manifest(
    job_id: str,
    source_record: dict[str, Any],
    layout: TableLayout,
    selection: dict[str, Any],
    plans: Sequence[ColumnPlan],
    written: dict[str, Any],
    verified: dict[str, Any],
    budget: dict[str, int],
) -> dict[str, Any]:
    """``selection`` = {window, window_reason, consistency} of this export."""
    return {
        "format": EXPORT_MANIFEST_FORMAT,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "job_id": job_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "tool": {"module": __name__, "python": platform.python_version(), "pyarrow": pa.__version__, "sqlite": sqlite3.sqlite_version},
        "source": source_record,
        "table": layout.table,
        "order_key": {"kind": layout.key_kind, "columns": list(layout.key_columns), "access": written["access"]},
        **selection,
        "row_count": verified["rows"],
        "key_min": _build_key_json(written["first_key"]),
        "key_max": _build_key_json(written["last_key"]),
        "logical_hash": verified["logical_hash"],
        "logical_hash_tag": LOGICAL_ROWS_HASH_TAG,
        "row_encoding": ARCHIVE_ROW_ENCODING_VERSION,
        "logical_hash_sources": {"sqlite_rows": written["logical_hash"], "arrow_parts": verified["logical_hash"]},
        "schema": [_build_schema_entry(plan) for plan in plans],
        "mixed_columns": [plan.info.name for plan in plans if plan.mixed],
        "mixed_cell_encoding": MIXED_CELL_ENCODING,
        "parts": verified["files"],
        "written_bytes": sum(part["bytes"] for part in verified["files"]),
        "preflight": budget,
    }


def _load_existing_export(job_dir: Path, job_id: str) -> ExportResult:
    try:
        manifest = json.loads((job_dir / EXPORT_MANIFEST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise LegacyExportError(f"{job_dir} exists without a readable {EXPORT_MANIFEST_FILE}: {error}") from error
    if manifest.get("format") != EXPORT_MANIFEST_FORMAT or manifest.get("job_id") != job_id:
        raise LegacyExportError(f"{job_dir}/{EXPORT_MANIFEST_FILE} is not the manifest of job {job_id}")
    return ExportResult(job_dir, manifest, reused=True)


def _write_export_parts(
    connection: sqlite3.Connection,
    layout: TableLayout,
    plans: Sequence[ColumnPlan],
    window: TimeWindow | None,
    directory: Path,
    batch_rows: int,
    batch_bytes: int,
    part_bytes: int,
) -> dict[str, Any]:
    """One ordered pass: Arrow batches into rotating parts + the logical hash of the SQLite rows."""
    schema = build_arrow_schema(plans)
    hasher = LogicalRowsHasher({plan.info.name: {"nullable": True, "type": plan.label} for plan in plans})
    encoders = [_build_cell_encoder(plan) for plan in plans]
    names = [plan.info.name for plan in plans]
    offset = 1 if layout.key_kind == "rowid" else 0
    sql, params, access = _build_export_query(connection, layout, window)
    writer = _PartWriter(directory, schema, part_bytes)
    columns: list[list[Any]] = [[] for _ in plans]
    buffered_rows = buffered_bytes = total_rows = 0
    first_key = last_key = None
    try:
        for record in connection.execute(sql, params):  # one row at a time: memory = the open batch
            last_key = layout.read_key(record)
            first_key = last_key if first_key is None else first_key
            row = {}
            for name, encode, column, value in zip(names, encoders, columns, record[offset:]):
                arrow_value, hash_value, size = encode(value)
                column.append(arrow_value)
                row[name] = hash_value
                buffered_bytes += size
            hasher.update_row(row)
            buffered_rows += 1
            total_rows += 1
            if buffered_rows >= batch_rows or buffered_bytes >= batch_bytes:
                writer.write_batch(_build_record_batch(schema, plans, columns))
                columns = [[] for _ in plans]
                buffered_rows = buffered_bytes = 0
        if buffered_rows:
            writer.write_batch(_build_record_batch(schema, plans, columns))
        writer.close()
    except sqlite3.Error as error:
        writer.abort()
        raise LegacyExportError(f"reading table {layout.table!r} failed: {error}") from error
    except BaseException:
        writer.abort()
        raise
    row_count, logical_hash = hasher.finalize()
    if row_count != total_rows:
        raise LegacyExportError(f"hashed {row_count} rows, read {total_rows}")
    return {"rows": total_rows, "logical_hash": logical_hash, "first_key": first_key, "last_key": last_key, "parts": writer.parts, "access": access}


def _build_export_query(connection: sqlite3.Connection, layout: TableLayout, window: TimeWindow | None) -> tuple[str, list[Any], str]:
    """Key-ordered SELECT, preferring an access path that needs no temporary sort."""
    where, params = _build_where(window)
    head = f"SELECT {', '.join(layout.build_select_list())} FROM {_quote(layout.table)}"
    tail = f"{where} ORDER BY {layout.build_order_sql()}"
    for access in ("NOT INDEXED", *(f"INDEXED BY {_quote(index)}" for index in layout.pk_indexes), ""):
        sql = f"{head} {access}{tail}" if access else head + tail
        try:
            steps = _read_query_plan(connection, sql, params)
        except sqlite3.Error:
            continue
        if not any("TEMP B-TREE" in step for step in steps):
            return sql, params, access or "planner"
    logger.warning("legacy export %s: key order needs a temporary sort", layout.table)
    return head + tail, params, "planner+temp_sort"


def _build_cell_encoder(plan: ColumnPlan) -> Callable[[Any], tuple[Any, Any, int]]:
    """value → (Arrow cell, archive row value for the hash, buffered bytes) under the type rule."""
    name, label = plan.info.name, plan.label
    if plan.mixed:

        def encode_mixed(value: Any) -> tuple[Any, Any, int]:
            if value is None:
                return None, None, 0
            text = encode_canonical(_build_archive_value(name, value)).decode("utf-8")
            return text, text, len(text)

        return encode_mixed
    expected = {"int64": int, "float64": float, "utf8": str, "binary": bytes}.get(label)
    to_hash = {"float64": f64_bits_value, "binary": bytes_value}.get(label)
    fixed = label in ("int64", "float64")

    def encode_pure(value: Any) -> tuple[Any, Any, int]:
        if value is None:
            return None, None, 0
        if type(value) is not expected:
            raise LegacyExportError(f"column {name!r}: {type(value).__name__} value in a {label} column (source changed after the survey)")
        return value, value if to_hash is None else to_hash(value), 8 if fixed else len(value)

    return encode_pure


def _build_archive_value(column: str, value: Any) -> Any:
    """Archive row value of one SQLite value under its own storage class (mixed cell rule)."""
    if type(value) in (int, str):
        return value
    if type(value) is float:
        return f64_bits_value(value)
    if type(value) is bytes:
        return bytes_value(value)
    raise LegacyExportError(f"column {column!r}: unexpected SQLite value type {type(value).__name__}")


def _build_key_json(key: tuple[Any, ...] | None) -> list[Any] | None:
    if key is None:
        return None
    return [value if value is None or type(value) in (int, str) else _build_archive_value("key", value) for value in key]


def _build_record_batch(schema: pa.Schema, plans: Sequence[ColumnPlan], columns: Sequence[list[Any]]) -> pa.RecordBatch:
    arrays = [pa.nulls(len(values)) if plan.label == "null" else pa.array(values, type=_EXPORT_TYPES[plan.label]) for plan, values in zip(plans, columns)]
    return pa.RecordBatch.from_arrays(arrays, schema=schema)


def _build_schema_entry(plan: ColumnPlan) -> dict[str, Any]:
    info = plan.info
    return {
        "name": info.name,
        "type": plan.label,
        "nullable": True,
        "mixed": plan.mixed,
        "declared_type": info.declared_type,
        "not_null": info.not_null,
        "pk": info.pk,
        "generated": info.generated,
        "storage_classes": dict(zip((*STORAGE_CLASSES, "null"), plan.counts)),
    }


class _PartWriter:
    """Arrow IPC stream parts ``part-<seq>.arrows``; each closed with the end-of-stream marker."""

    def __init__(self, directory: Path, schema: pa.Schema, part_bytes: int) -> None:
        self._directory, self._schema, self._part_bytes = directory, schema, part_bytes
        self._sink: pa.NativeFile | None = None
        self._writer: pa.ipc.RecordBatchStreamWriter | None = None
        self.parts: list[Path] = []

    def write_batch(self, batch: pa.RecordBatch) -> None:
        if self._writer is None:
            self._open_part()
        self._writer.write_batch(batch)
        if self._sink.tell() >= self._part_bytes:
            self._close_part()

    def close(self) -> None:
        """Closes the open part; a job without rows still gets one schema-only part."""
        if self._writer is None and not self.parts:
            self._open_part()
        if self._writer is not None:
            self._close_part()

    def abort(self) -> None:
        if self._sink is not None:
            self._sink.close()
            self._sink = self._writer = None

    def _open_part(self) -> None:
        path = self._directory / f"part-{len(self.parts):05d}.arrows"
        self._sink = pa.OSFile(str(path), "wb")
        self._writer = pa.ipc.new_stream(self._sink, self._schema)
        self.parts.append(path)

    def _close_part(self) -> None:
        self._writer.close()  # writes the end-of-stream marker
        self._sink.close()
        self._sink = self._writer = None
        _fsync_file(self.parts[-1])


def _fsync_file(path: Path) -> None:
    with open(path, "r+b") as target:
        os.fsync(target.fileno())


def _write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    text = json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as target:
        target.write(text)
        target.flush()
        os.fsync(target.fileno())


# ---------------------------------------------------------------- CLI


def register(subparsers: argparse._SubParsersAction) -> None:
    """``crypto_etl legacy-export {plan,export}`` (handler = ``args.func(args) -> int``)."""
    parser = subparsers.add_parser("legacy-export", help="Arm A SQLite table → archive staging Arrow IPC (read-only source)")
    commands = parser.add_subparsers(dest="legacy_export_command", required=True)
    source_help = "SQLite file (read-only: immutable=1 without WAL content, mode=ro read snapshot with WAL content)"
    plan = commands.add_parser("plan", help="read-only: read mode, consistency, row counts, key range, byte estimate")
    plan.add_argument("--db", required=True, help=source_help)
    plan.add_argument("--table", action="append", help="table to plan (repeatable; default = every user table)")
    _add_window_arguments(plan)
    plan.set_defaults(func=_execute_plan_command)
    export = commands.add_parser("export", help="stage one table as <out-dir>/<job_id>/part-<seq>.arrows + export_manifest.json")
    export.add_argument("--db", required=True, help=source_help)
    export.add_argument("--table", required=True)
    export.add_argument("--out-dir", required=True, help="staging root, e.g. data/archive/_legacy_staging/evidence")
    export.add_argument("--policy", default="config/v3/storage_policy.toml", help="storage policy with the [preflight] table")
    export.add_argument("--full-table-reason", default=FULL_TABLE_REASON, help="recorded as window_reason when no window is given")
    export.add_argument("--batch-rows", type=int, default=DEFAULT_BATCH_ROWS)
    export.add_argument("--part-bytes", type=int, default=DEFAULT_PART_BYTES)
    _add_window_arguments(export)
    export.set_defaults(func=_execute_export_command)


def _add_window_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--window-column", help="time column; with --unit/--t0/--t1 selects rows in [t0, t1)")
    parser.add_argument("--unit", choices=WINDOW_UNITS, help="s|ms|us = INTEGER/REAL epoch, iso = TEXT isoformat +00:00")
    parser.add_argument("--t0", help="inclusive bound, e.g. 2026-09-18T08:07Z")
    parser.add_argument("--t1", help="exclusive bound, e.g. 2026-09-22T22:40:29Z")


def _read_window_arguments(args: argparse.Namespace) -> TimeWindow | None:
    values = (args.window_column, args.unit, args.t0, args.t1)
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        raise LegacyExportError("--window-column, --unit, --t0 and --t1 go together")
    return build_time_window(*values)


def _execute_plan_command(args: argparse.Namespace) -> int:
    try:
        plan = estimate_legacy_export(args.db, args.table, _read_window_arguments(args))
    except LegacyExportError as error:
        sys.stderr.write(f"legacy-export plan: {error}\n")
        return 1
    sys.stdout.write(json.dumps(plan, indent=2, sort_keys=True) + "\n")
    failed = any("error" in entry or not entry["consistency"]["ok"] for entry in plan["tables"])
    return 1 if failed or not plan["source"]["unchanged"] else 0


def _execute_export_command(args: argparse.Namespace) -> int:
    try:
        result = create_legacy_export(
            args.db,
            args.table,
            args.out_dir,
            preflight=load_preflight(args.policy),
            window=_read_window_arguments(args),
            full_table_reason=args.full_table_reason,
            batch_rows=args.batch_rows,
            part_bytes=args.part_bytes,
        )
    except LegacyExportError as error:
        sys.stderr.write(f"legacy-export export: {error}\n")
        return 1
    manifest = result.manifest
    summary = {
        "job_id": manifest["job_id"],
        "job_dir": str(result.job_dir),
        "reused": result.reused,
        "read_mode": manifest["source"]["read_mode"],
        "row_count": manifest["row_count"],
        "logical_hash": manifest["logical_hash"],
        "db_sha256": manifest["source"]["db"]["sha256"],
        "wal_sha256": None if manifest["source"]["wal"] is None else manifest["source"]["wal"]["sha256"],
        "window_reason": manifest["window_reason"],
        "consistency_ok": manifest["consistency"]["ok"],
        "parts": [part["file"] for part in manifest["parts"]],
        "mixed_columns": manifest["mixed_columns"],
    }
    sys.stdout.write(json.dumps(summary, sort_keys=True) + "\n")
    return 0
