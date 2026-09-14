"""Replay dataset의 종결 kline을 라이브 candle history 스키마에 일회 적재한다.

기본 동작은 읽기 전용 dry-run이다. 실제 쓰기는 ``--apply``를 명시해야 한다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import sqlite3
import sys
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional, Sequence


REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = REPO_ROOT / "00_auto_trade" / "src"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from auto_trade.storage.candle_history import (  # noqa: E402
    CandleHistoryConfig,
    SqliteCandleHistoryStore,
    backfill_target_seconds,
    prune_horizon_seconds,
    retention_seconds,
)
from auto_trade.storage.config import CORE_SYMBOLS  # noqa: E402
from auto_trade.market_data.models import CandleBar, Timeframe, timeframe_seconds  # noqa: E402
from auto_trade.research.replay.dataset import (  # noqa: E402
    DatasetFile,
    DatasetIntegrityError,
    DatasetManifest,
    FileStatus,
    KLINES,
    MANIFEST_FILENAME,
)


DEFAULT_DATASET_ROOT = REPO_ROOT / "data" / "replay" / "datasets"
DEFAULT_STORE_DIR = REPO_ROOT / "data" / "auto_trade_runtime"
SOURCE_LABEL = "replay_dataset_seed"
_US_PER_SECOND = 1_000_000


@dataclass(frozen=True)
class PairSeedResult:
    symbol: str
    timeframe: Timeframe
    since: datetime
    stored: int
    skipped: int
    revised: int
    gaps: int
    before_stored_bars: int
    after_stored_bars: int


@dataclass(frozen=True)
class SeedReport:
    apply: bool
    as_of: datetime
    rows: tuple[PairSeedResult, ...]
    missing_symbols: tuple[str, ...]

    @property
    def before_stored_bars(self) -> int:
        return sum(row.before_stored_bars for row in self.rows)

    @property
    def after_stored_bars(self) -> int:
        return sum(row.after_stored_bars for row in self.rows)


def _aware_utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _parse_iso(value: str) -> datetime:
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    parsed = datetime.fromisoformat(normalized)
    return _aware_utc(parsed, "--since")


def _to_ms(value: datetime) -> int:
    return int(round(_aware_utc(value, "datetime").timestamp() * 1000.0))


def _to_us(value: datetime) -> int:
    return int(round(_aware_utc(value, "datetime").timestamp() * _US_PER_SECOND))


def _from_ms(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)


def _align_down(value: datetime, timeframe: Timeframe) -> datetime:
    step_ms = timeframe_seconds(timeframe) * 1000
    return _from_ms((_to_ms(value) // step_ms) * step_ms)


def policy_since(as_of: datetime, timeframe: Timeframe) -> datetime:
    """``prune``와 같은 보관 하한을 계산한다."""
    config = CandleHistoryConfig()
    keep_seconds = max(
        retention_seconds(timeframe)
        + prune_horizon_seconds(
            timeframe, role=config.prune_margin_horizon_role
        ),
        backfill_target_seconds(timeframe),
    )
    return _align_down(_aware_utc(as_of, "as_of") - timedelta(seconds=keep_seconds), timeframe)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_archive_path(dataset_dir: Path, entry: DatasetFile) -> Path:
    root = dataset_dir.resolve()
    archive = (root / entry.relative_path).resolve()
    try:
        archive.relative_to(root)
    except ValueError as exc:
        raise DatasetIntegrityError(
            f"manifest path escapes dataset root: {entry.relative_path}"
        ) from exc
    return archive


def _partition_overlaps(
    partition: str, *, since: datetime, as_of: datetime
) -> bool:
    partition_date = date.fromisoformat(partition)
    start = datetime.combine(partition_date, time.min, tzinfo=timezone.utc)
    return start < as_of and start + timedelta(days=1) > since


def _read_kline_archive(
    archive: Path,
    *,
    entry: DatasetFile,
    timeframe: Timeframe,
    since: datetime,
    as_of: datetime,
) -> tuple[CandleBar, ...]:
    if not archive.is_file():
        raise DatasetIntegrityError(f"manifest file is missing: {archive}")
    if archive.stat().st_size != entry.size_bytes:
        raise DatasetIntegrityError(f"manifest size mismatch: {archive}")
    actual_sha256 = _sha256(archive)
    if actual_sha256 != entry.sha256:
        raise DatasetIntegrityError(
            f"manifest sha256 mismatch: {archive} expected={entry.sha256} actual={actual_sha256}"
        )

    tf_ms = timeframe_seconds(timeframe) * 1000
    bars: list[CandleBar] = []
    try:
        with zipfile.ZipFile(archive) as bundle:
            members = [member for member in bundle.infolist() if not member.is_dir()]
            if len(members) != 1:
                raise DatasetIntegrityError(
                    f"kline archive must contain exactly one file: {archive}"
                )
            with bundle.open(members[0]) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                for line_number, row in enumerate(reader, start=1):
                    if line_number == 1 and row and not row[0].strip().isdigit():
                        continue
                    if len(row) < 11:
                        raise DatasetIntegrityError(
                            f"short kline row: {archive}:{line_number} columns={len(row)}"
                        )
                    try:
                        open_ms = int(row[0])
                        close_ms_inclusive = int(row[6])
                        if close_ms_inclusive + 1 != open_ms + tf_ms:
                            raise ValueError("close boundary does not match timeframe")
                        open_time = _from_ms(open_ms)
                        close_time = _from_ms(close_ms_inclusive + 1)
                        if open_time < since or close_time > as_of:
                            continue
                        bars.append(
                            CandleBar(
                                open_time=open_time,
                                close_time=close_time,
                                open=float(row[1]),
                                high=float(row[2]),
                                low=float(row[3]),
                                close=float(row[4]),
                                volume=float(row[5]),
                                quote_volume=float(row[7]),
                                trade_count=int(row[8]),
                                taker_buy_volume=float(row[9]),
                                taker_buy_quote_volume=float(row[10]),
                            )
                        )
                    except (TypeError, ValueError) as exc:
                        raise DatasetIntegrityError(
                            f"invalid kline row: {archive}:{line_number}"
                        ) from exc
    except zipfile.BadZipFile as exc:
        raise DatasetIntegrityError(f"invalid kline zip: {archive}") from exc
    return tuple(bars)


def _load_dataset_bars(
    dataset_root: Path,
    *,
    symbols: tuple[str, ...],
    since: Optional[datetime],
    as_of: datetime,
) -> tuple[
    dict[tuple[str, Timeframe], dict[int, CandleBar]],
    dict[tuple[str, Timeframe], datetime],
    tuple[str, ...],
]:
    manifests: list[tuple[Path, DatasetManifest]] = []
    for manifest_path in sorted(dataset_root.glob(f"*/{MANIFEST_FILENAME}")):
        manifest = DatasetManifest.read(manifest_path)
        if manifest.symbol in symbols:
            manifests.append((manifest_path.parent, manifest))

    found_symbols = {manifest.symbol for _, manifest in manifests}
    missing_symbols = tuple(symbol for symbol in symbols if symbol not in found_symbols)
    bars_by_pair: dict[tuple[str, Timeframe], dict[int, CandleBar]] = {}
    since_by_pair: dict[tuple[str, Timeframe], datetime] = {}

    for dataset_dir, manifest in manifests:
        for entry in sorted(manifest.files, key=lambda item: item.relative_path):
            if (
                entry.series != KLINES.name
                or entry.status is not FileStatus.PRESENT
                or entry.interval not in manifest.intervals
            ):
                continue
            timeframe = Timeframe(entry.interval)
            pair = (manifest.symbol, timeframe)
            effective_since = since or policy_since(as_of, timeframe)
            since_by_pair[pair] = effective_since
            bars_by_pair.setdefault(pair, {})
            if not _partition_overlaps(
                entry.partition, since=effective_since, as_of=as_of
            ):
                continue
            archive = _safe_archive_path(dataset_dir, entry)
            for bar in _read_kline_archive(
                archive,
                entry=entry,
                timeframe=timeframe,
                since=effective_since,
                as_of=as_of,
            ):
                open_ms = _to_ms(bar.open_time)
                prior = bars_by_pair[pair].get(open_ms)
                if prior is not None and prior != bar:
                    raise DatasetIntegrityError(
                        f"conflicting duplicate kline: {manifest.symbol} {timeframe.value} {open_ms}"
                    )
                bars_by_pair[pair][open_ms] = bar

    return bars_by_pair, since_by_pair, missing_symbols


def _connect_store(path: Path, *, apply: bool, as_of: datetime) -> sqlite3.Connection:
    if apply:
        path.parent.mkdir(parents=True, exist_ok=True)
        initializer = SqliteCandleHistoryStore(path, knowledge_clock=lambda: as_of)
        initializer.close()
        connection = sqlite3.connect(str(path), timeout=30.0)
    else:
        if not path.is_file():
            raise FileNotFoundError(f"dry-run store does not exist: {path}")
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)
    connection.row_factory = sqlite3.Row
    required = {"candle_history_v1", "candle_gaps_v1", "candle_sync_state_v1"}
    present = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    missing = sorted(required - present)
    if missing:
        connection.close()
        raise RuntimeError(f"candle history schema is missing tables: {missing}")
    return connection


def discover_live_store(store_dir: Path = DEFAULT_STORE_DIR) -> Path:
    """candle history 스키마를 가진 유일한 live SQLite를 읽기 전용으로 찾는다."""
    matches: list[Path] = []
    for candidate in sorted(store_dir.glob("*.sqlite3")):
        connection: Optional[sqlite3.Connection] = None
        try:
            connection = sqlite3.connect(
                f"{candidate.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0
            )
            row = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candle_history_v1'"
            ).fetchone()
            if row is not None:
                matches.append(candidate)
        except sqlite3.Error:
            continue
        finally:
            if connection is not None:
                connection.close()
    if len(matches) != 1:
        raise RuntimeError(
            f"expected exactly one candle history store under {store_dir}, found {len(matches)}; "
            "pass --store explicitly"
        )
    return matches[0]


def _bar_payload(bar: CandleBar) -> tuple[object, ...]:
    return (
        _to_ms(bar.close_time),
        float(bar.open),
        float(bar.high),
        float(bar.low),
        float(bar.close),
        float(bar.volume),
        None if bar.quote_volume is None else float(bar.quote_volume),
        None if bar.trade_count is None else int(bar.trade_count),
        None if bar.taker_buy_volume is None else float(bar.taker_buy_volume),
        None
        if bar.taker_buy_quote_volume is None
        else float(bar.taker_buy_quote_volume),
    )


def _stored_payload(row: sqlite3.Row) -> tuple[object, ...]:
    return (
        int(row["close_time_ms"]),
        float(row["open"]),
        float(row["high"]),
        float(row["low"]),
        float(row["close"]),
        float(row["volume"]),
        None if row["quote_volume"] is None else float(row["quote_volume"]),
        None if row["trade_count"] is None else int(row["trade_count"]),
        None if row["taker_buy_volume"] is None else float(row["taker_buy_volume"]),
        None
        if row["taker_buy_quote_volume"] is None
        else float(row["taker_buy_quote_volume"]),
    )


def _count_stored(connection: sqlite3.Connection, symbol: str, timeframe: Timeframe) -> int:
    row = connection.execute(
        "SELECT COUNT(*) FROM candle_history_v1 WHERE symbol=? AND tf=?",
        (symbol, timeframe.value),
    ).fetchone()
    return int(row[0])


def _gap_ranges(bars: Sequence[CandleBar], timeframe: Timeframe) -> tuple[tuple[int, int], ...]:
    step_ms = timeframe_seconds(timeframe) * 1000
    opens = sorted(_to_ms(bar.open_time) for bar in bars)
    return tuple(
        (left + step_ms, right)
        for left, right in zip(opens, opens[1:])
        if right != left + step_ms
    )


def seed_candle_history(
    *,
    dataset_root: Path,
    store_path: Path,
    symbols: Sequence[str],
    since: Optional[datetime] = None,
    as_of: Optional[datetime] = None,
    apply: bool = False,
) -> SeedReport:
    effective_as_of = _aware_utc(as_of or datetime.now(timezone.utc), "as_of")
    effective_since = None if since is None else _aware_utc(since, "since")
    normalized_symbols = tuple(dict.fromkeys(str(value).strip().upper() for value in symbols))
    unknown = tuple(symbol for symbol in normalized_symbols if symbol not in CORE_SYMBOLS)
    if unknown:
        raise ValueError(f"symbols outside CORE_SYMBOLS: {unknown}")

    bars_by_pair, since_by_pair, missing_symbols = _load_dataset_bars(
        Path(dataset_root),
        symbols=normalized_symbols,
        since=effective_since,
        as_of=effective_as_of,
    )
    connection = _connect_store(Path(store_path), apply=apply, as_of=effective_as_of)
    rows: list[PairSeedResult] = []
    received_us = _to_us(effective_as_of)
    try:
        if apply:
            connection.execute("BEGIN IMMEDIATE")
        for symbol, timeframe in sorted(
            bars_by_pair, key=lambda pair: (pair[0], pair[1].value)
        ):
            bars = tuple(
                bars_by_pair[(symbol, timeframe)][open_ms]
                for open_ms in sorted(bars_by_pair[(symbol, timeframe)])
            )
            before = _count_stored(connection, symbol, timeframe)
            stored = skipped = revised = 0
            for bar in bars:
                open_ms = _to_ms(bar.open_time)
                payload = _bar_payload(bar)
                existing = connection.execute(
                    """
                    SELECT close_time_ms, open, high, low, close, volume, quote_volume,
                           trade_count, taker_buy_volume, taker_buy_quote_volume
                    FROM candle_history_v1 WHERE symbol=? AND tf=? AND open_time_ms=?
                    """,
                    (symbol, timeframe.value, open_ms),
                ).fetchone()
                if existing is None:
                    stored += 1
                    if apply:
                        connection.execute(
                            """
                            INSERT INTO candle_history_v1 (
                                symbol, tf, open_time_ms, close_time_ms, open, high, low, close,
                                volume, quote_volume, trade_count, taker_buy_volume,
                                taker_buy_quote_volume, received_at_us, available_at_us,
                                revision, source
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                            """,
                            (
                                symbol,
                                timeframe.value,
                                open_ms,
                                *payload,
                                received_us,
                                received_us,
                                SOURCE_LABEL,
                            ),
                        )
                    continue
                if _stored_payload(existing) == payload:
                    skipped += 1
                    continue
                revised += 1
                if apply:
                    connection.execute(
                        """
                        UPDATE candle_history_v1 SET
                            close_time_ms=?, open=?, high=?, low=?, close=?, volume=?,
                            quote_volume=?, trade_count=?, taker_buy_volume=?,
                            taker_buy_quote_volume=?, received_at_us=?, available_at_us=?,
                            revision=revision+1, source=?
                        WHERE symbol=? AND tf=? AND open_time_ms=?
                        """,
                        (
                            *payload,
                            received_us,
                            received_us,
                            SOURCE_LABEL,
                            symbol,
                            timeframe.value,
                            open_ms,
                        ),
                    )

            gaps = _gap_ranges(bars, timeframe)
            if apply:
                step_ms = timeframe_seconds(timeframe) * 1000
                for gap_start, gap_end in gaps:
                    connection.execute(
                        """
                        INSERT INTO candle_gaps_v1
                            (symbol, tf, gap_start_open_ms, gap_end_open_ms,
                             bars_missing, kind, detected_at_us)
                        VALUES (?, ?, ?, ?, ?, 'venue', ?)
                        ON CONFLICT(symbol, tf, gap_start_open_ms, gap_end_open_ms) DO NOTHING
                        """,
                        (
                            symbol,
                            timeframe.value,
                            gap_start,
                            gap_end,
                            (gap_end - gap_start) // step_ms,
                            received_us,
                        ),
                    )

                if bars:
                    state = connection.execute(
                        """
                        SELECT last_closed_open_ms, backfill_floor_open_ms,
                               backfill_complete, last_received_at_us
                        FROM candle_sync_state_v1 WHERE symbol=? AND tf=?
                        """,
                        (symbol, timeframe.value),
                    ).fetchone()
                    last_closed = None if state is None else state["last_closed_open_ms"]
                    old_floor = None if state is None else state["backfill_floor_open_ms"]
                    old_complete = False if state is None else bool(state["backfill_complete"])
                    last_received = None if state is None else state["last_received_at_us"]
                    oldest = _to_ms(bars[0].open_time)
                    floor = oldest if old_floor is None else min(int(old_floor), oldest)
                    target_floor = _to_ms(policy_since(effective_as_of, timeframe))
                    complete = old_complete or floor <= target_floor
                    connection.execute(
                        """
                        INSERT INTO candle_sync_state_v1
                            (symbol, tf, last_closed_open_ms, backfill_floor_open_ms,
                             backfill_complete, last_received_at_us, updated_at_us)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(symbol, tf) DO UPDATE SET
                            last_closed_open_ms=excluded.last_closed_open_ms,
                            backfill_floor_open_ms=excluded.backfill_floor_open_ms,
                            backfill_complete=excluded.backfill_complete,
                            last_received_at_us=excluded.last_received_at_us,
                            updated_at_us=excluded.updated_at_us
                        """,
                        (
                            symbol,
                            timeframe.value,
                            last_closed,
                            floor,
                            1 if complete else 0,
                            last_received,
                            received_us,
                        ),
                    )

            after = before + stored if apply else before
            rows.append(
                PairSeedResult(
                    symbol=symbol,
                    timeframe=timeframe,
                    since=since_by_pair[(symbol, timeframe)],
                    stored=stored,
                    skipped=skipped,
                    revised=revised,
                    gaps=len(gaps),
                    before_stored_bars=before,
                    after_stored_bars=after,
                )
            )
        if apply:
            connection.commit()
    except BaseException:
        if apply:
            connection.rollback()
        raise
    finally:
        connection.close()

    return SeedReport(
        apply=apply,
        as_of=effective_as_of,
        rows=tuple(rows),
        missing_symbols=missing_symbols,
    )


def format_report(report: SeedReport) -> str:
    lines = [
        f"mode={'apply' if report.apply else 'dry-run'} as_of={report.as_of.isoformat()}",
        "symbol | tf | since | stored | skipped | revised | gaps | stored_bars(before->after)",
        "--- | --- | --- | ---: | ---: | ---: | ---: | ---:",
    ]
    for row in report.rows:
        lines.append(
            f"{row.symbol} | {row.timeframe.value} | {row.since.isoformat()} | "
            f"{row.stored} | {row.skipped} | {row.revised} | {row.gaps} | "
            f"{row.before_stored_bars}->{row.after_stored_bars}"
        )
    lines.append(
        f"stored_bars total: {report.before_stored_bars}->{report.after_stored_bars}"
    )
    if report.missing_symbols:
        lines.append(f"datasets missing: {','.join(report.missing_symbols)}")
    if not report.apply:
        lines.append("dry-run writes: 0")
    return "\n".join(lines)


def _symbols(values: Iterable[str]) -> tuple[str, ...]:
    expanded: list[str] = []
    for value in values:
        expanded.extend(part.strip().upper() for part in value.split(","))
    return tuple(value for value in expanded if value)


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", dest="apply", action="store_true", help="실제 SQLite 쓰기")
    mode.add_argument("--dry-run", dest="apply", action="store_false", help="읽기 전용 미리보기")
    parser.set_defaults(apply=False)
    parser.add_argument("--symbols", nargs="+", default=list(CORE_SYMBOLS))
    parser.add_argument("--since", type=_parse_iso)
    parser.add_argument(
        "--store",
        type=Path,
        help="candle history SQLite (생략 시 live 디렉터리에서 스키마로 유일 경로 탐색)",
    )
    parser.add_argument("--dataset-root", type=Path, default=DEFAULT_DATASET_ROOT)
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    store_path = args.store or discover_live_store()
    report = seed_candle_history(
        dataset_root=args.dataset_root,
        store_path=store_path,
        symbols=_symbols(args.symbols),
        since=args.since,
        apply=args.apply,
    )
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
