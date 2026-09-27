"""Staging writer: source CSV → Arrow IPC staging job for ``crypto-runtime lake ingest`` (PLAN I21 C20-02).

Layout (ARCHITECTURE.md §3-0 DP-1 · §3-2 row g, ``staging_job.v1.json``): ``data/lake/_staging/<job_id>/``
holds ``part-<6 digits>.arrows`` (Arrow IPC **stream** files, ZSTD body compression, one per UTC month of
open_time, rows sorted by ``(open_time, revision)``) and ``job.json``. One job = one (venue, symbol,
stream); ``job_id`` = ``<venue>-<symbol>-<stream>-<first 16 hex of SHA-256("\\n".join(sorted source
sha256))>``, so the same sources give the same job (an existing valid job directory is reused, never
overwritten). Python writes nothing else and never the lake.

Rows follow the lake contract read at run time (:mod:`crypto_etl.lake_schema`) and the ``row_rules``
(:mod:`crypto_etl.lake_rows`): revision 0 only, ``available_at = open_time + interval_us + publish_lag_us``.
A row listed in ``config/v3/lake_source_defects.toml`` (:mod:`crypto_etl.lake_source_defects`) is excluded
when it breaks exactly the listed condition (its minute becomes an empty interval); a listed row that does
not, or that is missing from the sources of a job whose window holds it, is a stale entry. A job with any
other violating row, or a stale entry, is refused as a whole with a value-free report (count per rule +
first examples); nothing else is repaired, dropped or published. ``producer`` names the registry sha256;
the command result reports the excluded rows and the Kraken volumes quantized under the contract exception.

Publication: parts and ``job.json`` are written under ``.partial-<job_id>-<nonce>`` in the staging root,
fsynced, checked (IPC end-of-stream marker, schema, rows, ``job.json`` against ``staging_job.v1.json``)
and renamed to ``<job_id>``: a directory named ``<job_id>`` always has its complete ``job.json``.

Storage: before writing, :func:`crypto_etl.lake_storage.validate_staging_storage` (zone Z7 cap + StorageBudget)
must pass for planned = uncompressed CSV bytes of the sources, an upper bound of the ZSTD Arrow output.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import io
import json
import os
import shutil
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, BinaryIO, Callable, Sequence

import pyarrow as pa
import pyarrow.compute as pc

from crypto_contracts.timeutil import bar_close, bar_open
from crypto_etl import holdout, legacy_export
from crypto_etl.lake_read import JOB_FILE, STAGING_DIR, LakeReadError, list_staging_files, load_staging_job
from crypto_etl.lake_context_rows import CONTEXT_AGGREGATORS, CONTEXT_PUBLISH_LAGS, FORMAT_COLUMNS, FORMAT_PARSERS, FORMAT_UNITS, is_format_header
from crypto_etl.lake_context_rows import CONTEXT_COUNTS
from crypto_etl.lake_rows import KRAKEN_VOLUME_QUANTIZED, RULE_SORT, STAGED_REVISION, RowContext, RowRuleError, RowRuleReport
from crypto_etl.lake_source_defects import DEFECTS_PATH, SourceDefect, SourceDefectError, SourceDefects, load_source_defects
from crypto_etl.lake_storage import StagingStorageError, validate_staging_storage
from crypto_etl.lake_schema import ARROW_TYPES, STAGING_JOB_FILE, LakeContractError, LakeTable, build_decimal_array, load_json_schema, load_lake_table, validate_document

STAGING_JOB_SCHEMA = "crypto.v3.lake.staging_job.v1"
PRODUCER = f"crypto_etl lake stage {importlib.metadata.version('crypto-python')}"
RULE_STALE_DEFECT = "stale_source_defect"
IPC_OPTIONS = pa.ipc.IpcWriteOptions(compression="zstd")
IPC_END_OF_STREAM = b"\xff\xff\xff\xff\x00\x00\x00\x00"
_BINANCE_KLINES_DOC = "https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Kline-Candlestick-Streams"
_BINANCE_MARK_DOC = "https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Mark-Price-Stream"
_KRAKEN_OHLC_DOC = "https://docs.kraken.com/api/docs/rest-api/get-ohlc-data"
_OWN_LOGS = "logs/v3_runtime.log: 24,438 'market stream census' lines, all mark=0 and max_bar_confirm_lag=n/a (kline/markPrice WS deliver no frames on this host)"
#: (venue, stream) → (publish_lag_us, evidence). A series keeps one value for the life of the lake (manifest rule).
PUBLISH_LAGS: dict[tuple[str, str], tuple[int, str]] = {
    ("binance_um", "bars_1m"): (
        250_000,
        f"{_BINANCE_KLINES_DOC} 'The Kline/Candlestick Stream push updates to the current klines/candlestick every 250 milliseconds', "
        "Update Speed: 250ms = the closing update of a bar is pushed at most one update period after the close; no REST publish "
        "latency is documented. Own data: "
        f"{_OWN_LOGS}; data/auto_trade_runtime/candle_history.sqlite3 rest_klines 1m received_at - close min 521,834 us over 27,182 rows "
        "(poll schedule, not venue latency)",
    ),
    ("binance_um", "mark_1m"): (
        1_000_000,
        f"{_BINANCE_MARK_DOC} 'Mark price and funding rate for all symbols pushed every 3 seconds or every second', Update Speed: "
        "3000ms or 1000ms = the mark at a minute's close is published at most one 1000ms period after it; no markPriceKlines publish "
        f"latency is documented. Own data: {_OWN_LOGS}",
    ),
    ("kraken", "bars_1m"): (
        0,
        f"no evidence found: Kraken OHLCVT is an archive with no live source in v3 (ARCHITECTURE.md §1-1 · §3-3 R1); {_KRAKEN_OHLC_DOC} "
        "states only 'The last entry in the OHLC array is for the current, not-yet-committed timeframe' (no latency figure); no own "
        "measurement exists, so 0 = visible at the bar close",
    ),
    **CONTEXT_PUBLISH_LAGS,  # trades_1m · funding_1m · positioning_1m (PLAN I38-a, evidence in lake_context_rows)
}
_CHUNK = 1 << 20
_ONE_US = timedelta(microseconds=1)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class StagingError(Exception):
    """The job cannot be staged (sources, storage, contract); nothing is published."""


class StagingRefused(StagingError):
    """Rows break the row rules; ``report`` = value-free counts and examples."""

    def __init__(self, report: dict[str, Any]) -> None:
        super().__init__(f"staging refused: {report['violations']}")
        self.report = report


@dataclass(frozen=True)
class StagingSource:
    """One source object: a Binance zip (its single CSV member) or one member of an archive zip."""

    uri: str
    path: Path
    csv_format: str
    source_revision: str
    member: str | None = None
    coverage: tuple[int, int] | None = None  # [t0, t1) the source covers by its name; None = derived from its rows
    retrieved_at_us: int | None = None  # None = staging time (local files)
    sha256: str | None = None  # expected value when known in advance (download manifest, inventory)


@dataclass(frozen=True)
class StagingResult:
    job_dir: Path
    job: dict[str, Any]
    reused: bool
    storage: dict[str, int | str] | None = None  # zone cap + StorageBudget numbers of a new job
    report: dict[str, Any] | None = None  # excluded source-defect rows and quantized Kraken volumes of a new job


def now_us() -> int:
    return (datetime.now(timezone.utc) - _EPOCH) // _ONE_US


def compute_job_id(venue: str, symbol: str, stream: str, source_sha256: Sequence[str]) -> str:
    digest = hashlib.sha256("\n".join(sorted(source_sha256)).encode("ascii")).hexdigest()
    return f"{venue}-{symbol}-{stream}-{digest[:16]}"


# ---------------------------------------------------------------- source bytes


class _HashingReader(io.RawIOBase):
    """Raw stream wrapper that feeds every byte it hands out into SHA-256."""

    def __init__(self, raw: BinaryIO) -> None:
        super().__init__()
        self._raw = raw
        self.digest = hashlib.sha256()

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        data = self._raw.read(len(buffer))
        self.digest.update(data)
        buffer[: len(data)] = data
        return len(data)


def _select_member(archive: zipfile.ZipFile, source: StagingSource) -> zipfile.ZipInfo:
    if source.member is not None:
        return archive.getinfo(source.member)
    members = [info for info in archive.infolist() if not info.is_dir()]
    if len(members) != 1 or not members[0].filename.endswith(".csv"):
        raise StagingError(f"{source.uri}: expected exactly one .csv member, found {[info.filename for info in members]}")
    return members[0]


def compute_source_identity(source: StagingSource) -> tuple[str, int, int]:
    """(sha256, bytes, uncompressed CSV bytes) of the source object (zip file, or the archive member bytes)."""
    try:
        with zipfile.ZipFile(source.path) as archive:
            info = _select_member(archive, source)
            if source.member is None:
                return legacy_export.compute_file_sha256(source.path), source.path.stat().st_size, info.file_size
            digest = hashlib.sha256()
            with archive.open(info) as member:
                for chunk in iter(lambda: member.read(_CHUNK), b""):
                    digest.update(chunk)
            return digest.hexdigest(), info.file_size, info.file_size
    except (OSError, zipfile.BadZipFile, KeyError) as error:
        raise StagingError(f"{source.uri}: unreadable source: {error}") from error


# ---------------------------------------------------------------- parts


class _MonthPartWriter:
    """Sorted rows → one ZSTD Arrow IPC stream part per UTC month of open_time."""

    def __init__(self, directory: Path, table: LakeTable) -> None:
        self._directory = directory
        self._schema = table.build_arrow_schema()
        self._labels = [column.arrow for column in table.columns]
        self._rows: list[tuple[Any, ...]] = []
        self._month: tuple[int, int] | None = None
        self.files: list[dict[str, Any]] = []

    def append(self, row: tuple[Any, ...]) -> None:
        open_time_us = row[0]
        if self._month is None or not self._month[0] <= open_time_us < self._month[1]:
            self.flush()
            start = bar_open("MO1", open_time_us)
            self._month = (start, bar_close("MO1", start))
        self._rows.append(row)

    def flush(self) -> None:
        if not self._rows:
            return
        path = self._directory / f"part-{len(self.files):06d}.arrows"
        columns = list(zip(*self._rows))
        arrays = [build_decimal_array(values) if label == "decimal128_38_8" else pa.array(values, ARROW_TYPES[label]) for values, label in zip(columns, self._labels)]
        batch = pa.RecordBatch.from_arrays(arrays, schema=self._schema)
        with pa.OSFile(str(path), "wb") as sink, pa.ipc.new_stream(sink, self._schema, options=IPC_OPTIONS) as writer:
            writer.write_batch(batch)
        _fsync_file(path)
        _validate_part(path, self._schema, len(self._rows))
        self.files.append(
            {
                "path": path.name,
                "rows": len(self._rows),
                "bytes": path.stat().st_size,
                "sha256": legacy_export.compute_file_sha256(path),
                "min_open_time_us": self._rows[0][0],
                "max_open_time_us": self._rows[-1][0],
            }
        )
        self._rows = []


def _validate_part(path: Path, schema: pa.Schema, rows: int) -> None:
    with open(path, "rb") as source:
        source.seek(-len(IPC_END_OF_STREAM), os.SEEK_END)
        marker = source.read()
    with pa.OSFile(str(path)) as source:
        table = pa.ipc.open_stream(source).read_all()
    non_nullable_nulls = [field.name for field in schema if not field.nullable and table.column(field.name).null_count]
    revisions = {pc.min(table.column("revision")).as_py(), pc.max(table.column("revision")).as_py()}
    if marker != IPC_END_OF_STREAM or not table.schema.equals(schema) or table.num_rows != rows or non_nullable_nulls or revisions != {STAGED_REVISION}:
        raise StagingError(f"{path}: written part fails its check (end marker, schema, {rows} rows, nulls in {non_nullable_nulls}, revisions {revisions})")


def _fsync_file(path: Path) -> None:
    with open(path, "r+b") as target:
        os.fsync(target.fileno())


# ---------------------------------------------------------------- scanning


@dataclass
class _Scan:
    """Running state of one job: violations, valid row count, first/last open_time."""

    report: RowRuleReport
    defects: dict[int, SourceDefect]
    excluded: list[dict[str, Any]]
    defects_seen: set[int] = field(default_factory=set)
    rows: int = 0
    first_us: int | None = None
    last_us: int | None = None


def _scan_source(source: StagingSource, context: RowContext, scan: _Scan, writer: _MonthPartWriter) -> str:
    """Parse every line of one source; rows go to ``writer`` until the first violation.

    Returns the sha256 of exactly the bytes parsed: a Binance zip is read once into memory (a few MB) and hashed
    from those bytes; an archive member is hashed while it streams. The caller compares it with the identity."""
    if source.csv_format in CONTEXT_AGGREGATORS:
        return _scan_folded_source(source, context, scan, writer)
    parse = FORMAT_PARSERS[source.csv_format]
    try:
        data = source.path.read_bytes() if source.member is None else None
        with zipfile.ZipFile(source.path if data is None else io.BytesIO(data)) as archive, archive.open(_select_member(archive, source)) as member:
            reader = _HashingReader(member)
            text = io.TextIOWrapper(io.BufferedReader(reader, _CHUNK), encoding="ascii", newline="")
            for number, line in enumerate(text, start=1):
                fields = line.rstrip("\r\n").split(",")
                if number == 1 and is_format_header(source.csv_format, fields):
                    continue
                _scan_line(parse, fields, context, (source.uri, number), scan, writer)
            return reader.digest.hexdigest() if data is None else hashlib.sha256(data).hexdigest()
    except (OSError, UnicodeDecodeError, zipfile.BadZipFile, KeyError) as error:
        raise StagingError(f"{source.uri}: unreadable source: {error}") from error


def _scan_folded_source(source: StagingSource, context: RowContext, scan: _Scan, writer: _MonthPartWriter) -> str:
    """A member folded whole (aggTrades → 1m rows): streamed, never read into memory; the zip is hashed on its own."""
    fold = CONTEXT_AGGREGATORS[source.csv_format]
    try:
        with zipfile.ZipFile(source.path) as archive, archive.open(_select_member(archive, source)) as member:
            try:
                for row in fold(member, context):
                    _scan_line(lambda fields, _: tuple(fields), list(row), context, (source.uri, None), scan, writer)
            except RowRuleError as error:
                scan.report.record(error, source.uri, None)
        return legacy_export.compute_file_sha256(source.path)
    except (OSError, zipfile.BadZipFile, KeyError) as error:
        raise StagingError(f"{source.uri}: unreadable source: {error}") from error


def _scan_line(
    parse: Callable[..., tuple[Any, ...]], fields: list[str], context: RowContext, where: tuple[str, int], scan: _Scan, writer: _MonthPartWriter
) -> None:
    try:
        row = parse(fields, context)
    except RowRuleError as error:
        defect = scan.defects.get(error.open_time_us) if error.open_time_us is not None else None
        if defect is not None:
            scan.defects_seen.add(defect.open_time_us)
        if defect is None:
            scan.report.record(error, *where)
        elif defect.rule == error.condition:
            scan.excluded.append({"open_time": holdout.format_utc(defect.open_time_us), "rule": defect.rule, "uri": where[0], "line": where[1]})
        else:
            scan.report.record(RowRuleError(RULE_STALE_DEFECT, error.fields, error.open_time_us, f"listed '{defect.rule}', breaks '{error.condition}'"), *where)
        return
    if row[0] in scan.defects:
        scan.defects_seen.add(row[0])
        scan.report.record(RowRuleError(RULE_STALE_DEFECT, ["open_time"], row[0], f"listed '{scan.defects[row[0]].rule}', row passes every rule"), *where)
        return
    if scan.last_us is not None and row[0] <= scan.last_us:
        scan.report.record(RowRuleError(RULE_SORT, ["open_time"], row[0]), *where)
        return
    scan.first_us = row[0] if scan.first_us is None else scan.first_us
    scan.last_us = row[0]
    scan.rows += 1
    if not scan.report.total:
        writer.append(row)


# ---------------------------------------------------------------- job


def create_staging_job(
    root: Path,
    venue: str,
    symbol: str,
    stream: str,
    sources: Sequence[StagingSource],
    *,
    created_at_us: int | None = None,
    free_space: Callable[[Path], int] = legacy_export.read_available_bytes,
) -> StagingResult:
    """Stage ``sources`` as one job under ``root``/data/lake/_staging (module docs); refusals raise, nothing is published."""
    table = _load_table_for(root, venue, symbol, stream, sources)
    ordered = _order_sources(sources)
    identities = [compute_source_identity(source) for source in ordered]
    for source, (sha256, _, _) in zip(ordered, identities):
        if source.sha256 is not None and source.sha256 != sha256:
            raise StagingError(f"{source.uri}: sha256 {sha256} differs from the recorded {source.sha256}")
    job_id = compute_job_id(venue, symbol, stream, [identity[0] for identity in identities])
    try:
        defects = load_source_defects(root)
        staging_root = root / STAGING_DIR
        if (staging_root / job_id).exists():
            return _load_existing_job(root, staging_root / job_id, table, f"{PRODUCER} source_defects_sha256={defects.sha256}")
        storage = validate_staging_storage(root, staging_root, sum(identity[2] for identity in identities), free_space)
    except (SourceDefectError, StagingStorageError) as error:
        raise StagingError(str(error)) from error
    partial = staging_root / f".partial-{job_id}-{uuid.uuid4().hex[:8]}"
    partial.mkdir(parents=True)
    try:
        job, report = _materialize_job(root, partial, table, (venue, symbol, job_id), list(zip(ordered, identities)), (defects, created_at_us))
        os.rename(partial, staging_root / job_id)
    except BaseException as error:
        _remove_partial(partial, error)
        raise
    return StagingResult(staging_root / job_id, job, reused=False, storage=storage, report=report)


def _load_table_for(root: Path, venue: str, symbol: str, stream: str, sources: Sequence[StagingSource]) -> LakeTable:
    try:
        table = load_lake_table(root, stream)
    except LakeContractError as error:
        raise StagingError(str(error)) from error
    formats = {source.csv_format for source in sources}
    if not sources or len(formats) != 1:
        raise StagingError(f"a job needs sources of one format, got {sorted(formats)}")
    csv_format = formats.pop()
    if venue not in table.venues or (venue, stream) not in PUBLISH_LAGS or symbol not in ("BTC", "ETH", "SOL", "XRP", "BNB"):
        raise StagingError(f"({venue}, {symbol}, {stream}) is not a lake series")
    if FORMAT_COLUMNS[csv_format] != table.column_names or venue != ("kraken" if csv_format == "kraken_ohlcvt" else "binance_um"):
        raise StagingError(f"format {csv_format} does not produce {table.schema_name} columns {table.column_names} for {venue}")
    return table


def _order_sources(sources: Sequence[StagingSource]) -> list[StagingSource]:
    if any(source.coverage is None for source in sources):
        if len(sources) != 1:
            raise StagingError("a source without a named coverage (archive member) must be the only source of its job")
        return list(sources)
    ordered = sorted(sources, key=lambda source: source.coverage)
    for previous, current in zip(ordered, ordered[1:]):
        if current.coverage[0] < previous.coverage[1]:
            raise StagingError(f"sources overlap: {previous.uri} and {current.uri}")
    return ordered


def _materialize_job(
    root: Path,
    partial: Path,
    table: LakeTable,
    key: tuple[str, str, str],
    sources: list[tuple[StagingSource, tuple[str, int, int]]],
    settings: tuple[SourceDefects, int | None],
) -> tuple[dict[str, Any], dict[str, Any]]:
    venue, symbol, job_id = key
    defects, created_at_us = settings
    lag_us, evidence = PUBLISH_LAGS[(venue, table.stream)]
    scan, writer, counts = _Scan(RowRuleReport(), defects.select(venue, symbol, table.stream), []), _MonthPartWriter(partial, table), {}
    for source, (sha256, _, _) in sources:
        t0, t1 = source.coverage if source.coverage is not None else (None, None)
        read_sha256 = _scan_source(source, RowContext(table.interval_us, lag_us, t0, t1, counts), scan, writer)
        if read_sha256 != sha256:
            raise StagingError(f"{source.uri}: the bytes parsed ({read_sha256}) differ from the identity {sha256}: source changed while staged")
    window = _compute_window([source for source, _ in sources], scan, table.interval_us)
    if window is not None:
        _record_missing_defects(scan, window)
    outcome = {"excluded_rows": scan.excluded, KRAKEN_VOLUME_QUANTIZED: counts.get(KRAKEN_VOLUME_QUANTIZED, 0), **{key: counts.get(key, 0) for key in CONTEXT_COUNTS}, "source_defects_sha256": defects.sha256}
    if scan.report.total:
        report = {"status": "REFUSED", "job_id": job_id, "venue": venue, "symbol": symbol, "stream": table.stream, "rows_valid": scan.rows, **outcome}
        raise StagingRefused({**report, "violations": dict(sorted(scan.report.counts.items())), "examples": scan.report.examples})
    writer.flush()
    if not scan.rows:
        raise StagingError(f"{job_id}: the sources hold no rows")
    created = now_us() if created_at_us is None else created_at_us
    job = {
        "schema": STAGING_JOB_SCHEMA, "job_id": job_id, "created_at_us": created, "producer": f"{PRODUCER} source_defects_sha256={defects.sha256}",
        "venue": venue, "symbol": symbol,
        "stream": table.stream, "lake_schema": table.schema_name, "lake_schema_sha256": table.sha256,
        "source_time_unit": FORMAT_UNITS[sources[0][0].csv_format], "label_semantics": table.label_semantics,
        "empty_interval_semantics": table.empty_interval_semantics[venue], "publish_lag_us": lag_us, "publish_lag_evidence": evidence,
        "window": window, "files": writer.files, "sources": _build_source_records(sources, created),
    }
    problems = validate_document(job, load_json_schema(root, STAGING_JOB_FILE))
    if problems:
        raise StagingError(f"{job_id}: job.json does not satisfy staging_job.v1: {problems[:5]}")
    _write_job_file(partial / JOB_FILE, job)
    return job, outcome


def _compute_window(sources: list[StagingSource], scan: _Scan, interval_us: int) -> dict[str, int] | None:
    """[t0, t1) the sources cover by their names; for a member source, first row → last row + interval (None without rows)."""
    covered = [source.coverage for source in sources if source.coverage is not None]
    if covered:
        return {"t0_us": covered[0][0], "t1_us": covered[-1][1]}
    if scan.first_us is None or scan.last_us is None:
        return None
    return {"t0_us": scan.first_us, "t1_us": scan.last_us + interval_us}


def _record_missing_defects(scan: _Scan, window: dict[str, int]) -> None:
    """A listed defect inside the job window whose minute no source row carried is a stale entry."""
    for open_time_us, defect in sorted(scan.defects.items()):
        if open_time_us not in scan.defects_seen and window["t0_us"] <= open_time_us < window["t1_us"]:
            error = RowRuleError(RULE_STALE_DEFECT, ["open_time"], open_time_us, f"listed '{defect.rule}', no source row at this minute")
            scan.report.record(error, DEFECTS_PATH.as_posix(), None)


def _build_source_records(sources: list[tuple[StagingSource, tuple[str, int, int]]], created_at_us: int) -> list[dict[str, Any]]:
    records = [
        {
            "uri": source.uri,
            "sha256": sha256,
            "bytes": size,
            "source_revision": source.source_revision,
            "retrieved_at_us": created_at_us if source.retrieved_at_us is None else source.retrieved_at_us,
        }
        for source, (sha256, size, _) in sources
    ]
    return sorted(records, key=lambda item: item["uri"])


def _write_job_file(path: Path, job: dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as target:
        target.write(json.dumps(job, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        target.flush()
        os.fsync(target.fileno())


def _load_existing_job(root: Path, job_dir: Path, table: LakeTable, producer: str) -> StagingResult:
    """Re-staging the same sources: the existing directory is reused when its files match its job.json and it was
    written against the current lake schema file by the current producer + defect registry."""
    try:
        job = load_staging_job(root, job_dir)
        files = list_staging_files(job_dir, job)
    except LakeReadError as error:
        raise StagingError(f"{job_dir} exists but is not a valid job ({error}); inspect it before staging again") from error
    if job["lake_schema_sha256"] != table.sha256 or job["producer"] != producer:
        raise StagingError(f"{job_dir} was staged with lake_schema_sha256 {job['lake_schema_sha256']} by '{job['producer']}'; now {table.sha256} by '{producer}': remove it to restage")
    for file in files:
        if legacy_export.compute_file_sha256(file.path) != file.sha256:
            raise StagingError(f"{file.path}: sha256 differs from {job_dir.name}/job.json; inspect it before staging again")
    return StagingResult(job_dir, job, reused=True)


def _remove_partial(partial: Path, error: BaseException) -> None:
    try:
        shutil.rmtree(partial)
    except OSError as cleanup_error:
        error.add_note(f"{partial} was not removed ({cleanup_error}); the marker-less staging GC removes it after 3 days (row g)")
