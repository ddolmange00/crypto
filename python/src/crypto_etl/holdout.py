"""Holdout ledger ``config/v3/holdout_ledger.jsonl`` (PLAN I21-a · C10-11, ARCHITECTURE.md §3-2 row d · §5-6).

**Row** = one canonical JSON object per line (``crypto_contracts.canon.encode_canonical``, the byte
rules of ``rust/crypto-domain/src/canonical.rs``), terminated by ``\\n`` (LF only, no CR anywhere):

``{"created_at_us", "id", "identity", "kind", "prev_sha256", "reason", "schema", "seq", "source",
"symbols", "unit", "venue", "window": {"end_open", "t0_us", "t1_us"}}``

- ``schema`` = ``crypto.v3.holdout_ledger.v1``; ``seq`` = 1-based line number.
- ``kind`` ∈ {``BURNED``, ``FINAL_LOCK``, ``RESEARCH``, ``VALIDATION``} (STRATEGY EVID-00 "분류 4값").
  BURNED = the (symbol, window) was seen and never serves as FINAL; FINAL_LOCK = untouched cell locked
  until its one opening; RESEARCH = pre-registered tuning window of v3 (R05 · R07-a · ladder ③~⑦);
  VALIDATION = pre-registered window where the selected config is compared with the baseline once
  (R07-a) — an *evaluation* lock: no outcome-producing run may evaluate inside it before its opening,
  while reading its bars as history (map warm-up, dumps) stays allowed because the data is already
  BURNED (PLAN I33, decision 2026-09-29 in ``pipeline/results/session_20260929_v3_i33/c90_02.md``).
  RESEARCH and VALIDATION rows lie inside BURNED windows (all Binance perp history is BURNED).
  ``unit`` names the opening unit of a FINAL_LOCK or VALIDATION row (every row of a unit opens together),
  null for BURNED and RESEARCH.
- ``symbols`` = core codes of ``rust/crypto-domain/src/symbol.rs`` in rank order (BTC ETH SOL XRP BNB).
- ``window`` = [t0_us, t1_us) in i64 µs since the UTC epoch (ARCHITECTURE.md §5-3). ``end_open`` = true
  only on BURNED rows whose end is not confirmed yet: every check reads such a window as [t0_us, +∞).
- ``venue`` = ``*``: a lock or burn covers the (symbol, window) on every venue.
- ``identity`` = digests of the evidence (null when none exists); ``source`` = evidence path(s).
- ``prev_sha256`` = plain SHA-256 of the previous line's bytes without its ``\\n``; 64 zeros on line 1
  (the rule of ``rust/crypto-store/src/retention/log.rs``). ``created_at_us`` never decreases.

**Seed** (``crypto_etl holdout seed``) writes the S-08 rows once and refuses an existing file; after it,
``crypto-runtime holdout`` is the single writer. Evidence is read only: SQLite through
``file:…?mode=ro&immutable=1`` with a first-row lookup (``MIN(rowid)``, query plans containing SCAN are
refused), logs by head/tail bytes. **Verify** (``crypto_etl holdout verify``) prints exactly
``chain=ok final_locked=<n> burned=<n>`` or exits 1: complete LF lines, canonical bytes, row schema,
chain, unique ids, window format, no FINAL_LOCK window overlapping any other row's window of a shared
symbol (T134), and no RESEARCH window overlapping a VALIDATION window of a shared symbol. The status
line gains `` research=<n> validation=<n>`` once either kind exists.

**Limit**: the chain is anchored inside the file only. An edited last line that stays valid, or a
truncation at a line boundary, still verifies; the anchor for the last line is the ``last_sha256``
printed by the seed and the git history of the file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from crypto_contracts.canon import CanonicalError, encode_canonical, tagged_hash

SCHEMA = "crypto.v3.holdout_ledger.v1"
LEDGER_PATH = Path("config/v3/holdout_ledger.jsonl")
GENESIS_PREV_SHA256 = "0" * 64
KIND_BURNED = "BURNED"
KIND_FINAL_LOCK = "FINAL_LOCK"
KIND_RESEARCH = "RESEARCH"
KIND_VALIDATION = "VALIDATION"
KINDS = (KIND_BURNED, KIND_FINAL_LOCK, KIND_RESEARCH, KIND_VALIDATION)
#: Kinds whose row names an opening unit (the others carry a null unit).
UNIT_KINDS = (KIND_FINAL_LOCK, KIND_VALIDATION)
VENUE_ANY = "*"
VENUES = (VENUE_ANY, "binance_um", "kraken")
CORE_SYMBOLS = ("BTC", "ETH", "SOL", "XRP", "BNB")
DATASET_TREE_TAG = "crypto.v3.holdout.dataset_tree.v1"

ROW_KEYS = frozenset(
    {"created_at_us", "id", "identity", "kind", "prev_sha256", "reason", "schema", "seq", "source", "symbols", "unit", "venue", "window"}
)
WINDOW_KEYS = frozenset({"end_open", "t0_us", "t1_us"})
_ID = re.compile(r"[A-Z0-9][A-Z0-9-]*")
_IDENTITY_KEY = re.compile(r"[a-z0-9_]+")
_HEX64 = re.compile(r"[0-9a-f]{64}")

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_ONE_US = timedelta(microseconds=1)
DAY_US = 86_400_000_000


class HoldoutError(Exception):
    """The ledger is invalid or the seed cannot be built; nothing is written."""


def utc_us(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0, microsecond: int = 0) -> int:
    """Exact µs since the UTC epoch of a UTC civil time."""
    return (datetime(year, month, day, hour, minute, second, microsecond, tzinfo=timezone.utc) - _EPOCH) // _ONE_US


def format_utc(value_us: int) -> str:
    """``YYYY-MM-DDTHH:MM:SS[.ffffff]Z`` (fraction only when non-zero, trailing zeros dropped)."""
    moment = _EPOCH + timedelta(microseconds=value_us)
    text = moment.strftime("%Y-%m-%dT%H:%M:%S")
    if moment.microsecond:
        text += f".{moment.microsecond:06d}".rstrip("0")
    return text + "Z"


def _aware_us(moment: datetime, where: str) -> int:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise HoldoutError(f"{where}: time {moment.isoformat()} has no UTC offset")
    return (moment - _EPOCH) // _ONE_US


def _iso_us(text: str, where: str) -> int:
    try:
        return _aware_us(datetime.fromisoformat(text), where)
    except ValueError as error:
        raise HoldoutError(f"{where}: {text!r} is not an ISO-8601 time with offset") from error


def _date_us(text: str, where: str) -> int:
    """``YYYY-MM-DD`` → µs at 00:00 UTC of that day."""
    try:
        return _aware_us(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc), where)
    except ValueError as error:
        raise HoldoutError(f"{where}: {text!r} is not YYYY-MM-DD") from error


TIME_MIN_US = utc_us(2009, 1, 1)
TIME_MAX_US = utc_us(2100, 1, 1)


# ---------------------------------------------------------------- rows and chain


@dataclass(frozen=True)
class Window:
    t0_us: int
    t1_us: int
    end_open: bool = False


@dataclass(frozen=True)
class Entry:
    """One ledger row before chaining (``encode_ledger`` adds seq, prev_sha256, created_at_us, schema)."""

    kind: str
    id: str
    symbols: tuple[str, ...]
    window: Window
    reason: str
    source: str
    identity: Mapping[str, str | Sequence[str]] | None = None
    unit: str | None = None
    venue: str = VENUE_ANY


def _row_value(entry: Entry, seq: int, prev_sha256: str, created_at_us: int) -> dict[str, Any]:
    identity = None if entry.identity is None else {key: value if isinstance(value, str) else list(value) for key, value in entry.identity.items()}
    return {
        "created_at_us": created_at_us,
        "id": entry.id,
        "identity": identity,
        "kind": entry.kind,
        "prev_sha256": prev_sha256,
        "reason": entry.reason,
        "schema": SCHEMA,
        "seq": seq,
        "source": entry.source,
        "symbols": list(entry.symbols),
        "unit": entry.unit,
        "venue": entry.venue,
        "window": {"end_open": entry.window.end_open, "t0_us": entry.window.t0_us, "t1_us": entry.window.t1_us},
    }


def encode_ledger(entries: Sequence[Entry], created_at_us: int) -> bytes:
    """Ledger bytes of ``entries`` in order: canonical lines, ``\\n`` each, ``prev_sha256`` chain."""
    prev_sha256 = GENESIS_PREV_SHA256
    out = bytearray()
    for seq, entry in enumerate(entries, start=1):
        line = encode_canonical(_row_value(entry, seq, prev_sha256, created_at_us))
        out += line + b"\n"
        prev_sha256 = hashlib.sha256(line).hexdigest()
    return bytes(out)


# ---------------------------------------------------------------- verify


@dataclass(frozen=True)
class LedgerSummary:
    rows: int
    final_locked: int
    burned: int
    last_sha256: str
    research: int = 0
    validation: int = 0

    def status_line(self) -> str:
        line = f"chain=ok final_locked={self.final_locked} burned={self.burned}"
        if self.research or self.validation:
            line += f" research={self.research} validation={self.validation}"
        return line


@dataclass(frozen=True)
class _Checked:
    number: int
    id: str
    kind: str
    symbols: tuple[str, ...]
    t0_us: int
    end_us: int | None  # None = open end (+∞)
    created_at_us: int


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _check_identity(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, dict) or not value:
        return "identity must be null or a non-empty object"
    for key, item in value.items():
        if not _IDENTITY_KEY.fullmatch(key):
            return f"identity key {key!r} is not [a-z0-9_]+"
        if isinstance(item, list):
            if not item or not all(_is_text(element) for element in item):
                return f"identity.{key} must be a non-empty list of non-empty strings"
        elif not _is_text(item):
            return f"identity.{key} must be a non-empty string or list"
    return None


def _check_symbols(value: Any) -> str | None:
    if not isinstance(value, list) or not value or not all(isinstance(symbol, str) for symbol in value):
        return "symbols must be a non-empty list of core codes"
    unknown = [symbol for symbol in value if symbol not in CORE_SYMBOLS]
    if unknown:
        return f"symbols {unknown} are not core codes {CORE_SYMBOLS}"
    ranks = [CORE_SYMBOLS.index(symbol) for symbol in value]
    if ranks != sorted(set(ranks)):
        return "symbols must be distinct and in rank order BTC ETH SOL XRP BNB"
    return None


def _check_window(value: Any) -> str | None:
    if not isinstance(value, dict) or set(value) != WINDOW_KEYS:
        return f"window must be an object with keys {sorted(WINDOW_KEYS)}"
    t0_us, t1_us, end_open = value["t0_us"], value["t1_us"], value["end_open"]
    if not _is_int(t0_us) or not _is_int(t1_us) or not isinstance(end_open, bool):
        return "window.t0_us/t1_us must be integers and window.end_open a bool"
    if not TIME_MIN_US <= t0_us < t1_us <= TIME_MAX_US:
        return f"window [{t0_us}, {t1_us}) is not a µs interval inside [2009-01-01, 2100-01-01)"
    return None


def _check_row(number: int, row: Any, expected_prev: str) -> _Checked:
    def fail(message: str) -> HoldoutError:
        return HoldoutError(f"line {number}: {message}")

    if not isinstance(row, dict):
        raise fail("row is not a JSON object")
    if set(row) != ROW_KEYS:
        raise fail(f"keys {sorted(set(row) ^ ROW_KEYS)} differ from the row schema")
    if row["schema"] != SCHEMA:
        raise fail(f"schema {row['schema']!r} is not {SCHEMA}")
    if not _is_int(row["seq"]) or row["seq"] != number:
        raise fail(f"seq {row['seq']!r} is not the line number {number}")
    kind = row["kind"]
    if kind not in KINDS:
        raise fail(f"kind {kind!r} is not one of {KINDS}")
    row_id = row["id"]
    if not isinstance(row_id, str) or not _ID.fullmatch(row_id):
        raise fail(f"id {row_id!r} is not [A-Z0-9][A-Z0-9-]*")
    for problem in (_check_symbols(row["symbols"]), _check_window(row["window"]), _check_identity(row["identity"])):
        if problem is not None:
            raise fail(problem)
    if row["venue"] not in VENUES:
        raise fail(f"venue {row['venue']!r} is not one of {VENUES}")
    if not _is_text(row["reason"]) or not _is_text(row["source"]):
        raise fail("reason and source must be non-empty strings")
    unit, end_open = row["unit"], row["window"]["end_open"]
    if kind in UNIT_KINDS and (not isinstance(unit, str) or not _ID.fullmatch(unit) or end_open):
        raise fail(f"a {kind} row needs a unit [A-Z0-9][A-Z0-9-]* and a closed window")
    if kind not in UNIT_KINDS and unit is not None:
        raise fail(f"a {kind} row has no unit")
    if kind == KIND_RESEARCH and end_open:
        raise fail("a RESEARCH row needs a closed window")
    prev_sha256 = row["prev_sha256"]
    if not isinstance(prev_sha256, str) or prev_sha256 != expected_prev:
        raise fail(f"prev_sha256 {prev_sha256!r} does not match the previous line {expected_prev}")
    created_at_us = row["created_at_us"]
    if not _is_int(created_at_us) or not TIME_MIN_US <= created_at_us < TIME_MAX_US:
        raise fail(f"created_at_us {created_at_us!r} is not a µs time inside [2009-01-01, 2100-01-01)")
    window = row["window"]
    return _Checked(number, row_id, kind, tuple(row["symbols"]), window["t0_us"], None if end_open else window["t1_us"], created_at_us)


def _parse_line(number: int, line: bytes) -> Any:
    try:
        value = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise HoldoutError(f"line {number}: not a JSON line ({error})") from error
    try:
        canonical = encode_canonical(value)
    except CanonicalError as error:
        raise HoldoutError(f"line {number}: {error}") from error
    if canonical != line:
        raise HoldoutError(f"line {number}: not canonical JSON (ARCHITECTURE.md §5-6)")
    return value


def _overlaps(a_t0: int, a_end: int | None, b_t0: int, b_end: int | None) -> bool:
    return (b_end is None or a_t0 < b_end) and (a_end is None or b_t0 < a_end)


def verify_ledger_bytes(data: bytes) -> LedgerSummary:
    """Full check of ledger bytes (module docs); raises ``HoldoutError`` naming the first bad line."""
    if not data:
        raise HoldoutError("ledger is empty (not seeded)")
    if b"\r" in data:
        raise HoldoutError("ledger contains CR bytes (a CRLF checkout? the file must stay LF: gitattributes -text)")
    if not data.endswith(b"\n"):
        torn_line = data.count(b"\n") + 1
        raise HoldoutError(f"line {torn_line}: no trailing newline (torn write)")
    prev_sha256 = GENESIS_PREV_SHA256
    rows: list[_Checked] = []
    seen: dict[str, int] = {}
    for number, line in enumerate(data[:-1].split(b"\n"), start=1):
        checked = _check_row(number, _parse_line(number, line), prev_sha256)
        if checked.id in seen:
            raise HoldoutError(f"line {number}: id {checked.id} repeats line {seen[checked.id]}")
        if rows and checked.created_at_us < rows[-1].created_at_us:
            raise HoldoutError(f"line {number}: created_at_us goes back in time")
        seen[checked.id] = number
        rows.append(checked)
        prev_sha256 = hashlib.sha256(line).hexdigest()
    finals = [row for row in rows if row.kind == KIND_FINAL_LOCK]
    _check_separation(finals, [row for row in rows if row.kind != KIND_FINAL_LOCK], "(T134)")
    _check_separation(
        [row for row in rows if row.kind == KIND_VALIDATION], [row for row in rows if row.kind == KIND_RESEARCH], "(EVID-00)"
    )
    count = {kind: sum(row.kind == kind for row in rows) for kind in KINDS}
    return LedgerSummary(
        len(rows), count[KIND_FINAL_LOCK], count[KIND_BURNED], prev_sha256, count[KIND_RESEARCH], count[KIND_VALIDATION]
    )


def _check_separation(locks: Sequence[_Checked], others: Sequence[_Checked], rule: str) -> None:
    """No ``locks`` window overlaps an ``others`` window of a shared symbol (first offending lock line named)."""
    for lock in locks:
        for row in others:
            shared = sorted(set(lock.symbols) & set(row.symbols), key=CORE_SYMBOLS.index)
            if shared and _overlaps(lock.t0_us, lock.end_us, row.t0_us, row.end_us):
                raise HoldoutError(
                    f"line {lock.number}: {lock.kind} {lock.id} overlaps {row.kind} {row.id} (line {row.number}) for {shared} {rule}"
                )


def verify_ledger(path: Path) -> LedgerSummary:
    return verify_ledger_bytes(path.read_bytes())


def seed_ledger(root: Path, *, entries: Sequence[Entry] | None = None, now_us: int | None = None) -> LedgerSummary:
    """Write the seed ledger at ``root/LEDGER_PATH`` once; an existing file is refused, invalid rows write nothing."""
    path = root / LEDGER_PATH
    if path.exists():
        raise HoldoutError(f"{path} already exists ({path.stat().st_size} bytes): the seed runs once, later rows belong to crypto-runtime holdout")
    if not path.parent.is_dir():
        raise HoldoutError(f"{path.parent} is missing: run from the repository root or pass --root")
    created_at_us = _aware_us(datetime.now(timezone.utc), "clock") if now_us is None else now_us
    rows = build_seed_entries(root, created_at_us) if entries is None else entries
    data = encode_ledger(rows, created_at_us)
    summary = verify_ledger_bytes(data)
    with path.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return summary


# ---------------------------------------------------------------- read-only evidence

ARM_A_STORE_DIR = Path("data/auto_trade_runtime")
RUNTIME_LOG = Path("logs/v3_runtime.log")
REPLAY_DATASETS = Path("data/replay/datasets")
FROZEN_MANIFEST = Path("research/lab/strategy_campaign_bt/data/frozen/manifest.json")
ZOO_DIR = Path("research/lab/strategy_campaign_bt/alpha/zoo")
KRAKEN_MANIFEST = Path("research/lab/strategy_campaign_bt/data/kraken/manifest.json")
CORE_BO50_OUT = Path("research/lab/results/CORE_BO50_REGIMEEXIT_4H_LONG_V5_1_BTCUSDT_2021-2026_ARCHIVE/source_record/v51_out.json")

_TIME_COLUMN = re.compile(r"(?:_at|_time|_ts|_us|_ms)$", re.IGNORECASE)
_START_MARKER = re.compile(rb"^===== crypto_ctl start (\S+) ::", re.MULTILINE)
_STOP_LINE = re.compile(rb"^(\S+) INFO auto_trade\.app\.boot: runtime phase -> stopping\r?$", re.MULTILINE)
LOG_HEAD_BYTES = 1 << 20
LOG_TAIL_BYTES = 8 << 20


def _connect_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _store_time_us(column: str, value: Any, where: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        return _iso_us(value, where)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise HoldoutError(f"{where}: {value!r} is not a time value")
    lowered = column.lower()
    if lowered.endswith("_us"):
        return math.floor(value)
    if lowered.endswith("_ms"):
        return math.floor(value * 1_000)
    return math.floor(value * 1_000_000)


def measure_store_first_row(store_dir: Path) -> tuple[int, str] | None:
    """Earliest time in the first row (``MIN(rowid)``) of every rowid table of every ``*.sqlite3`` in ``store_dir``.

    Time columns end in ``_at``/``_time``/``_ts`` (epoch seconds, or ISO-8601 text with offset), ``_us``
    or ``_ms``. WITHOUT ROWID and virtual tables are not probed. Returns (µs, ``file:table.column``) or
    None when every table is empty.
    """
    files = sorted(store_dir.glob("*.sqlite3"))
    if not files:
        raise HoldoutError(f"{store_dir}: no *.sqlite3 store files")
    earliest: tuple[int, str] | None = None
    for db_path in files:
        with closing(_connect_read_only(db_path)) as connection:
            tables = connection.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'").fetchall()
            for table, ddl in tables:
                upper = (ddl or "").upper()
                if "WITHOUT ROWID" in upper or upper.startswith("CREATE VIRTUAL"):
                    continue
                columns = [row[1] for row in connection.execute(f"PRAGMA table_info({_quote(table)})") if _TIME_COLUMN.search(row[1])]
                if not columns:
                    continue
                query = f"SELECT {', '.join(map(_quote, columns))} FROM {_quote(table)} WHERE rowid = (SELECT MIN(rowid) FROM {_quote(table)})"
                plan = [step[3] for step in connection.execute(f"EXPLAIN QUERY PLAN {query}")]
                if any(step.startswith("SCAN") for step in plan):
                    raise HoldoutError(f"{db_path.name}:{table}: the first-row query would scan ({plan})")
                for column, value in zip(columns, connection.execute(query).fetchone() or ()):
                    where = f"{db_path.name}:{table}.{column}"
                    moment = _store_time_us(column, value, where)
                    if moment is not None and (earliest is None or moment < earliest[0]):
                        earliest = (moment, where)
    if earliest is not None and earliest[0] < TIME_MIN_US:
        raise HoldoutError(f"{earliest[1]}: {earliest[0]} µs is before 2009 (unit error?)")
    return earliest


def read_first_start_us(log_path: Path) -> int:
    """Time of the first ``===== crypto_ctl start <iso> ::`` marker in the log head."""
    with log_path.open("rb") as handle:
        head = handle.read(LOG_HEAD_BYTES)
    match = _START_MARKER.search(head)
    if match is None:
        raise HoldoutError(f"{log_path}: no 'crypto_ctl start' marker in the first {LOG_HEAD_BYTES} bytes")
    return _iso_us(match.group(1).decode("ascii"), str(log_path))


def read_last_stop(log_path: Path) -> tuple[int | None, bool]:
    """(time of the last ``runtime phase -> stopping`` line in the log tail, whether a start marker follows it)."""
    size = log_path.stat().st_size
    with log_path.open("rb") as handle:
        handle.seek(max(0, size - LOG_TAIL_BYTES))
        tail = handle.read()
    stops = list(_STOP_LINE.finditer(tail))
    if not stops:
        return None, False
    last = stops[-1]
    return _iso_us(last.group(1).decode("ascii"), str(log_path)), _START_MARKER.search(tail, last.end()) is not None


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise HoldoutError(f"{path}: not JSON ({error})") from error


def _json_field(data: Any, path: Path, *keys: str) -> Any:
    value = data
    for key in keys:
        if not isinstance(value, dict) or key not in value:
            raise HoldoutError(f"{path}: missing {'.'.join(keys)}")
        value = value[key]
    return value


def _file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _walk_files(directory: Path) -> Iterator[Path]:
    stack = [directory]
    while stack:
        with os.scandir(stack.pop()) as entries:
            for entry in entries:
                if entry.is_symlink() or entry.is_junction():
                    raise HoldoutError(f"{entry.path}: links and junctions are not followed")
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    yield Path(entry.path)
                else:
                    raise HoldoutError(f"{entry.path}: not a regular file")


def compute_tree_sha256(directory: Path) -> str:
    """``tagged_hash(DATASET_TREE_TAG, canonical [{"bytes", "path", "sha256"}, …])`` over every regular file, sorted by POSIX relative path."""
    if directory.is_symlink() or os.path.isjunction(directory) or not directory.is_dir():
        raise HoldoutError(f"{directory}: not a plain directory")
    files = [
        {"bytes": path.stat().st_size, "path": path.relative_to(directory).as_posix(), "sha256": _file_sha256(path)}
        for path in _walk_files(directory)
    ]
    if not files:
        raise HoldoutError(f"{directory}: no files")
    files.sort(key=lambda item: item["path"])
    return tagged_hash(DATASET_TREE_TAG, encode_canonical(files)).hex()


# ---------------------------------------------------------------- seed rows (S-08, D-34, D-35)

SESSION_RECORD_FIRST_US = utc_us(2026, 5, 14, 15)  # KST 2026-05-15 00:00 — git show d63ba67a:docs/architecture/SYSTEM_ARCHITECTURE.md:1277 "2026-05-15 구조 감사"
PERP_START_US = utc_us(2019, 9, 8)  # first USDⓈ-M perp bar (BTCUSDT D1) — pipeline/results/session_20260821_atlas_desk_ui_redesign.md:183
PERP_FINAL_CAP_US = utc_us(2021, 6, 2)  # D-35 "2021-06-02 이전 ETH/SOL/XRP"
LAB_SYMBOLS = ("BTC", "ETH", "SOL", "XRP")
FINAL_UNIT = "HF1"
_PREREG = ZOO_DIR / "phase2_prereg_v1.md"

# (row id, data/replay/datasets directory, S-08 digest prefix; None = no manifest → tree sha256)
B03_DATASETS = (
    ("B03-01", "BTCUSDT_2021-06-02_2026-07-30_0cab132a439e", None),
    ("B03-02", "BTCUSDT_2021-08-01_2026-07-30_c2eb4576c7f9", "f490a1492feeaf3a"),
    ("B03-03", "ETHUSDT_2021-06-02_2026-07-30_a1a8ee8aadf8", None),
    ("B03-04", "ETHUSDT_2021-08-01_2026-07-30_98f293983955", "b3ac144e13a55380"),
    ("B03-05", "ETHUSDT_2021-12-01_2026-07-30_a3919cf14b5f", "a8d19119d0294c5a"),
    ("B03-06", "ETHUSDT_2026-08-02_2026-08-31_02afe139a22d", "8c8d5c585f9761a9"),
    ("B03-07", "ETHUSDT_2026-08-25_2026-08-31_da791360344c", "1b5adfc62a121a48"),
    ("B03-08", "ETHUSDT_2026-08-29_2026-09-04_93067e8d4da8", "59d9ce02acc3263a"),
    ("B03-09", "SOLUSDT_2021-06-02_2026-07-30_fc72f95d9b3e", None),
    ("B03-10", "SOLUSDT_2021-08-01_2026-07-30_c2a9e67ce374", "c1b6a5940fe5d739"),
    ("B03-11", "SOLUSDT_2021-12-01_2026-07-30_4626c952059b", "a619e86d77972f2c"),
    ("B03-12", "XRPUSDT_2021-06-02_2026-07-30_1713db415e28", None),
    ("B03-13", "XRPUSDT_2021-08-01_2026-07-30_6c73ac25eb32", "3086ab30de66b2c8"),
    ("B03-14", "XRPUSDT_2021-12-01_2026-07-30_d6b3a1829404", "bcb1d9bc32942078"),
)
_DATASET_NAME = re.compile(r"([A-Z]+)USDT_(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})_[0-9a-f]{12}")

_S12 = "data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab"
_A5 = "pipeline/results/session_20260916T134411Z_a5_strategy_test"


@dataclass(frozen=True)
class TrialImport:
    """Arm A trial-ledger lineage imported as one BURNED row (the ledgers hold no windows; the window is the cited evidence)."""

    id: str
    ledgers: tuple[str, ...]
    campaign_ids: tuple[str, ...]
    symbols: tuple[str, ...]
    window: Window
    reason: str
    source: str


TRIAL_IMPORTS = (
    TrialImport(
        "TR-01",
        tuple(f"{_S12}/{name}.sqlite3" for name in ("historical_trials_20260911", "captured_trials", "model_trials", "tail_trials", "tail_retry1_trials")),
        (
            "s12-core5-fixed-20260911",
            "s12-common-measurement-captured-36ticks",
            "s12-common-measurement-model-36ticks",
            "s12-common-measurement-tail-3036ticks",
            "s12-common-measurement-tail_retry1-3036ticks",
        ),
        CORE_SYMBOLS,
        Window(utc_us(2026, 3, 28, 16), utc_us(2026, 9, 12)),
        "Arm A 연구 trial 계보 s12(core5 고정 7 KST일 재생: 평가 UTC 2026-09-02T15:00Z~09-09T15:00Z, 봉 warmup KST 2026-07-25부터 · "
        "공통 측정 captured/model/tail: 캡처 창 2026-09-09T19:47:00Z~19:49:55Z, warmup 55906분). 원장에 창이 없어 bundle 입력의 최초 사실 "
        "= funding 이력 500행 2026-03-28T16:00Z부터 2026-09-11까지로 보수 처리. 같은 core5 캠페인 사본 7개 = "
        "data/replay_archive/session_20260911_desk_exposure_execution_bundle/s12/capture_*. holdout_access 0",
        "pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_funding_20260911_report.md:7 · "
        "pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/captured_experiment.json",
    ),
    TrialImport(
        "TR-02",
        (f"{_A5}/research_trials.sqlite3", f"{_A5}/attempt_02/research_trials.sqlite3"),
        ("session_20260916T134411Z_a5_strategy_test",),
        ("ETH",),
        Window(utc_us(2026, 8, 2), utc_us(2026, 9, 1)),
        "Arm A 연구 trial 계보 A5(ETH 시도: 데이터셋 ETHUSDT_2026-08-02_2026-08-31 전체, 평가 2026-08-25~31, 318스캔 중단). holdout_access 0",
        f"{_A5}/run_spec.json",
    ),
    TrialImport(
        "TR-03",
        (f"{_A5}/btc_day/research_trials.sqlite3",),
        ("session_20260916T134411Z_a5_strategy_test-btc-day",),
        ("BTC",),
        Window(utc_us(2021, 8, 1), utc_us(2026, 7, 31)),
        "Arm A 연구 trial 계보 A5(BTC 2026-07-30 시도: 데이터셋 BTCUSDT_2021-08-01_2026-07-30 5년 준비 중 memory guard 중단). holdout_access 0",
        f"{_A5}/btc_day/run_spec.json",
    ),
    TrialImport(
        "TR-04",
        (f"{_A5}/btc_qualified_day/research_trials.sqlite3",),
        ("session_20260916T134411Z_a5_strategy_test-compact-btc-day",),
        ("BTC",),
        Window(utc_us(2026, 5, 1), utc_us(2026, 7, 31)),
        "Arm A 연구 trial 계보 A5(BTC 평가 2026-07-29, 입력 = Binance BTC 2026-05-01~07-30 사본). holdout_access 0",
        f"{_A5}/btc_qualified_day/run_spec.json · {_A5}.md:7",
    ),
)

B02_ENTRY = Entry(
    KIND_BURNED,
    "B02",
    ("BTC", "ETH", "SOL"),
    Window(utc_us(2021, 5, 1), utc_us(2026, 6, 9)),
    "support_bounce 1h·1d 5년 연구(2026-06-08, scripts/research/support_bounce_study.py는 data/backtest_cache 전체를 날짜 필터 없이 읽음). "
    "캐시 시작일 미확인(캐시 삭제됨): V2 data_loader(years=5)는 시작 = 캐시 생성 시각 − 1825일, 5년 실행 최초 기록 = R1 2026-05-17 → "
    "시작 ≈ 2021-05-17. plan의 'B03에 포함' 가정은 확인 불가라 2021-05-01부터로 넓힘, 끝 = 연구일 2026-06-08(UTC 일 끝)",
    "pipeline/results/session_20260608_0334_conviction_verification.md:388 · pipeline/results/_archive/rounds/R1/review_backtest.md:18",
)
B06_ENTRY = Entry(
    KIND_BURNED,
    "B06",
    ("BTC",),
    Window(utc_us(2026, 9, 17, 15), utc_us(2026, 9, 20)),
    "fixture FX-0918-A/B — BTC 1H 2026-09-18~19(이 설계에 쓴 사건, CONTRACT_REGRESSION_FIXTURE). KST·UTC 일 경계 합집합으로 보수 처리, B05 안",
    "STRATEGY.md:1650 · STRATEGY.md:2180",
)
_FINAL_CONDITIONS = (
    "셀 조건(EVID-00): 셀 안 지도·체결 모의는 같은 venue 시리즈 · 4H = Kraken 1h native 결정적 리샘플 · 1H 결측률 > 5% (심볼, 연) = "
    "DATA_UNAVAILABLE · 1m 결측 봉 = 5m 폴백 태그 · 비용 = Binance 선물 fee · 펀딩 0.01%/8h 지불 · mark = last 1m(B_RECONSTRUCTED). "
    "선행 = LAB prereg v2(Phase-2 ERA-A → 2013-10-06~2017-12-31) 대표님 승인 2026-09-24(OWN-M). 잠금은 venue 무관, 개봉은 단위 HF1 1회"
)


def _b01(kraken_sha256: str) -> Entry:
    return Entry(
        KIND_BURNED,
        "B01",
        ("BTC",),
        Window(utc_us(2020, 1, 1), utc_us(2025, 1, 1)),
        "LAB C-E1/PB01 E0 롱 5년 실행 — Kraken XBTUSD 현물 15분봉 2020-01-01~2024-12-31 전체(결과 열람)",
        "pipeline/results/session_20260916T154512Z_lab_5y_actual.md:4",
        {"kraken_archive_sha256": kraken_sha256},
    )


def _b03(root: Path, row_id: str, name: str, digest_prefix: str | None) -> Entry:
    match = _DATASET_NAME.fullmatch(name)
    if match is None or match.group(1) not in CORE_SYMBOLS:
        raise HoldoutError(f"{name}: not <CORE>USDT_<start>_<end>_<12 hex>")
    symbol, start, end = match.groups()
    directory = root / REPLAY_DATASETS / name
    if digest_prefix is None:
        if (directory / "manifest.json").exists():
            raise HoldoutError(f"{directory}: declared without a manifest but manifest.json exists")
        identity = {"dataset_id": name, "tree_sha256": compute_tree_sha256(directory)}
        source, note = f"{(REPLAY_DATASETS / name).as_posix()}/", f"manifest 없음 → 디렉터리 트리 sha256({DATASET_TREE_TAG})"
    else:
        manifest_path = directory / "manifest.json"
        manifest = _read_json(manifest_path)
        digest = _json_field(manifest, manifest_path, "digest")
        declared = tuple(_json_field(manifest, manifest_path, key) for key in ("symbol", "start_date", "end_date"))
        if not isinstance(digest, str) or not digest.startswith(digest_prefix) or declared != (f"{symbol}USDT", start, end):
            raise HoldoutError(f"{manifest_path}: digest/symbol/dates differ from S-08 {row_id} ({digest_prefix}…, {name})")
        identity = {"dataset_id": name, "manifest_digest": digest}
        source, note = (REPLAY_DATASETS / name / "manifest.json").as_posix(), "manifest digest"
    t0_us = _date_us(start, name)
    return Entry(
        KIND_BURNED,
        row_id,
        (symbol,),
        Window(t0_us, _date_us(end, name) + DAY_US),
        f"Arm A replay 노출 데이터셋(S-08 {row_id}) {name} — {note}",
        source,
        identity,
    )


def _lab_entries(root: Path) -> tuple[Entry, Entry, Entry, Entry, Entry]:
    """B04 and ZOO-01 (LAB Phase-1 frozen window), B07 (CORE_BO50 TEST), B08-01/02 (D-34)."""
    frozen = root / FROZEN_MANIFEST
    manifest = _read_json(frozen)
    start_ms = _json_field(manifest, frozen, "window", "start_open_ms")
    end_ms = _json_field(manifest, frozen, "window", "end_open_ms")
    step_ms = _json_field(manifest, frozen, "step_ms")
    assets = _json_field(manifest, frozen, "assets")
    if not all(_is_int(value) for value in (start_ms, end_ms, step_ms)) or not isinstance(assets, dict) or sorted(assets) != sorted(f"{s}USDT" for s in LAB_SYMBOLS):
        raise HoldoutError(f"{frozen}: window/step/assets are not the 4-symbol 15m frozen set")
    frozen_window = Window(start_ms * 1_000, (end_ms + step_ms) * 1_000)
    zoo_ledger_path = root / ZOO_DIR / "ledger_zoo.json"
    zoo_ledger = _read_json(zoo_ledger_path)
    bo50 = root / CORE_BO50_OUT
    test_split = _json_field(_read_json(bo50), bo50, "splits", "TEST")
    if not isinstance(test_split, list) or len(test_split) != 2:
        raise HoldoutError(f"{bo50}: splits.TEST is not [start, end]")
    prereg = {"prereg_v1_sha256": _file_sha256(root / _PREREG)}
    prereg_source = _PREREG.as_posix()
    return (
        Entry(
            KIND_BURNED,
            "B04",
            LAB_SYMBOLS,
            frozen_window,
            "LAB Phase-1 frozen manifest — 15분봉 ×4(Arm A candle_history 사본), 창 = 첫 봉 시작 ~ 마지막 봉(04:30 시작)의 끝",
            FROZEN_MANIFEST.as_posix(),
            {"frozen_manifest_sha256": _file_sha256(frozen)},
        ),
        Entry(
            KIND_BURNED,
            "B07",
            ("BTC",),
            Window(_date_us(test_split[0], str(bo50)), _date_us(test_split[1], str(bo50)) + DAY_US),
            "CORE_BO50_REGIMEEXIT_4H_LONG_V5_1 TEST 창(Binance BTCUSDT 4h, 실행 뒤 노출). TRAIN·VAL(2021-09-03~2025-08-06)과 warmup 200봉도 "
            "실행·열람됐으나 B01·B03-01 안",
            CORE_BO50_OUT.as_posix(),
            {"v51_out_sha256": _file_sha256(bo50)},
        ),
        Entry(
            KIND_BURNED,
            "B08-01",
            LAB_SYMBOLS,
            Window(utc_us(2025, 4, 1), utc_us(2025, 10, 1)),
            "LAB Phase-2 FINAL OOS 2025-04-01~09-30 — LAB이 소비, v3 사용 금지(D-34)",
            f"{prereg_source}:27 · STRATEGY.md:53",
            prereg,
        ),
        Entry(
            KIND_BURNED,
            "B08-02",
            LAB_SYMBOLS,
            Window(utc_us(2025, 3, 27), utc_us(2025, 4, 1)),
            "LAB Phase-2 QUARANTINE 2025-03-27~31 — 양쪽 제외(D-34)",
            f"{prereg_source}:26 · STRATEGY.md:53",
            prereg,
        ),
        Entry(
            KIND_BURNED,
            "ZOO-01",
            LAB_SYMBOLS,
            frozen_window,
            "LAB alpha zoo Phase-1 EXPOSED — frozen 15분봉 ×4 TRAIN/VAL/TEST + exposed holdout tail(FREEZE.md 'Data separation map'), "
            "alpha/ledger.json도 같은 dataset",
            f"{(ZOO_DIR / 'FREEZE.md').as_posix()} · {(ZOO_DIR / 'ledger_zoo.json').as_posix()}",
            {
                "dataset_id": _json_field(zoo_ledger, zoo_ledger_path, "dataset_id"),
                "freeze_md_sha256": _file_sha256(root / ZOO_DIR / "FREEZE.md"),
                "prereg_hash": _json_field(zoo_ledger, zoo_ledger_path, "prereg_hash"),
            },
        ),
    )


def _b05(root: Path, now_us: int) -> Entry:
    store = measure_store_first_row(root / ARM_A_STORE_DIR)
    log_path = root / RUNTIME_LOG
    first_start_us = read_first_start_us(log_path)
    stop_us, restarted = read_last_stop(log_path)
    terms = [SESSION_RECORD_FIRST_US, first_start_us] + ([] if store is None else [store[0]])
    t0_us = min(terms)
    if stop_us is None or restarted:
        t1_us, end_note = now_us, "측정 시각(로그 끝에 stopping 뒤 start가 있거나 stopping 없음)"
    else:
        t1_us, end_note = stop_us, "마지막 'runtime phase -> stopping'"
    store_text = "행 없음" if store is None else f"{format_utc(store[0])}({store[1]})"
    return Entry(
        KIND_BURNED,
        "B05",
        CORE_SYMBOLS,
        Window(t0_us, t1_us, end_open=True),
        f"Arm A 노출 창(S-09). 시작 = min(저장소 첫 행 {store_text}, 로그 최초 start {format_utc(first_start_us)}, 세션 기록 최초일 KST 2026-05-15 "
        f"= {format_utc(SESSION_RECORD_FIRST_US)}) = {format_utc(t0_us)}. plan 표기 '세션 기록 최초일 2026-05-25'보다 이른 기록"
        f"(git d63ba67a docs/architecture/SYSTEM_ARCHITECTURE.md:1277 '2026-05-15 구조 감사')이 있어 보수 적용. 끝 = {end_note} {format_utc(t1_us)} = T_stop_final 후보. "
        "확정(ctl 미가동 실측 + 그 뒤 24h start 마커 0)은 seed가 판정하지 않음 → end_open(확정 전까지 현재까지로 읽음)",
        f"{RUNTIME_LOG.as_posix()} · git show d63ba67a:docs/architecture/SYSTEM_ARCHITECTURE.md:1277 · {ARM_A_STORE_DIR.as_posix()}/*.sqlite3",
    )


def _trial_entry(root: Path, spec: TrialImport) -> Entry:
    campaigns: set[str] = set()
    digests: set[str] = set()
    trials: set[str] = set()
    for relative in spec.ledgers:
        path = root / relative
        if not path.is_file():
            raise HoldoutError(f"{path}: trial ledger missing")
        with closing(_connect_read_only(path)) as connection:
            campaigns.update(row[0] for row in connection.execute("SELECT campaign_id FROM trial_campaigns"))
            for trial_id, digest, mode in connection.execute("SELECT trial_id, data_digest, mode FROM trial_records"):
                if mode != "research_replay":
                    raise HoldoutError(f"{path}: trial {trial_id} mode {mode!r} — a final-holdout trial needs its own ledger row")
                trials.add(trial_id)
                digests.add(digest)
            opened = connection.execute("SELECT COUNT(*) FROM holdout_access").fetchone()[0]
            if opened:
                raise HoldoutError(f"{path}: {opened} holdout access row(s) — an opened final holdout needs its own ledger row")
    if campaigns != set(spec.campaign_ids) or not trials:
        raise HoldoutError(f"{spec.id}: campaigns {sorted(campaigns)} differ from {sorted(spec.campaign_ids)} or no trials")
    return Entry(
        KIND_BURNED,
        spec.id,
        spec.symbols,
        spec.window,
        spec.reason,
        " · ".join((spec.source, *spec.ledgers)),
        {"campaign_ids": sorted(campaigns), "data_digests": sorted(digests), "trial_ids": sorted(trials)},
    )


def _final_entries(burned: Sequence[Entry], kraken_sha256: str) -> list[Entry]:
    """HF1-KRAKEN (D-35 a) + one perp cell per symbol = [PERP_START, first BURNED start of that symbol, capped at 2021-06-02 for ETH/SOL/XRP)."""
    finals = [
        Entry(
            KIND_FINAL_LOCK,
            "HF1-KRAKEN",
            ("BTC", "ETH", "XRP"),
            Window(utc_us(2018, 1, 1), utc_us(2020, 1, 1)),
            f"historical FINAL(D-35 (a)) — 평가 시리즈 = Kraken 현물 USD(XBTUSD·ETHUSD·XRPUSD) H1 tier. {_FINAL_CONDITIONS}",
            "STRATEGY.md:54 · STRATEGY.md:1658 · " + KRAKEN_MANIFEST.as_posix(),
            {"kraken_archive_sha256": kraken_sha256},
            FINAL_UNIT,
        )
    ]
    for symbol in ("ETH", "SOL", "XRP", "BNB"):
        limits = [
            (entry.window.t0_us, f"첫 BURNED 창 {entry.id} 시작")
            for entry in burned
            if symbol in entry.symbols and (entry.window.end_open or entry.window.t1_us > PERP_START_US)
        ]
        if symbol != "BNB":
            limits.append((PERP_FINAL_CAP_US, "D-35 상한 2021-06-02"))
        if not limits:
            raise HoldoutError(f"no BURNED window bounds the {symbol} perp cell")
        end_us, limit = min(limits)
        if end_us <= PERP_START_US:
            continue
        finals.append(
            Entry(
                KIND_FINAL_LOCK,
                f"HF1-PERP-{symbol}",
                (symbol,),
                Window(PERP_START_US, end_us),
                f"historical FINAL(D-35 (a)) 미노출 Binance USDⓈ-M perp 셀 — 평가 시리즈 binance_um {symbol}USDT(상장 전 구간은 데이터 없음 = "
                f"DATA_UNAVAILABLE). 시작 = USDⓈ-M 최초 상장일 2019-09-08, 끝 = {format_utc(end_us)}({limit}). 미노출 확인 범위 = 이 원장 BURNED 창의 "
                "여집합(data/replay/datasets 14개, pipeline/results/**·research/lab/** 기록 grep). 셀 조건·선행 = HF1-KRAKEN 행",
                "STRATEGY.md:54 · pipeline/results/session_20260821_atlas_desk_ui_redesign.md:183",
                None,
                FINAL_UNIT,
            )
        )
    return finals


def build_seed_entries(root: Path, now_us: int) -> list[Entry]:
    """The S-08 seed: BURNED B01~B08 · zoo · trials, then the D-35 (a) FINAL_LOCK unit HF1 (evidence read only)."""
    kraken = root / KRAKEN_MANIFEST
    kraken_sha256 = _json_field(_read_json(kraken), kraken, "acquisition", "archive_sha256")
    if not isinstance(kraken_sha256, str) or not _HEX64.fullmatch(kraken_sha256):
        raise HoldoutError(f"{kraken}: acquisition.archive_sha256 is not 64 hex")
    b04, b07, b08_01, b08_02, zoo = _lab_entries(root)
    burned = [
        _b01(kraken_sha256),
        B02_ENTRY,
        *(_b03(root, row_id, name, prefix) for row_id, name, prefix in B03_DATASETS),
        b04,
        _b05(root, now_us),
        B06_ENTRY,
        b07,
        b08_01,
        b08_02,
        zoo,
        *(_trial_entry(root, spec) for spec in TRIAL_IMPORTS),
    ]
    return [*burned, *_final_entries(burned, kraken_sha256)]


# ---------------------------------------------------------------- CLI (crypto_etl holdout …)


def _run_seed(args: argparse.Namespace) -> int:
    try:
        summary = seed_ledger(args.root)
    except (HoldoutError, OSError, sqlite3.Error) as error:
        sys.stderr.write(f"holdout seed: {error}\n")
        return 1
    sys.stdout.write(
        f"seed ok rows={summary.rows} final_locked={summary.final_locked} burned={summary.burned} last_sha256={summary.last_sha256}\n"
    )
    return 0


def _run_verify(args: argparse.Namespace) -> int:
    try:
        summary = verify_ledger(args.root / LEDGER_PATH)
    except (HoldoutError, OSError) as error:
        sys.stderr.write(f"holdout verify: {error}\n")
        return 1
    sys.stdout.write(summary.status_line() + "\n")
    return 0


def register(subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """Adds ``holdout seed|verify`` to the ``crypto_etl`` parser."""
    parser = subparsers.add_parser("holdout", help="holdout ledger config/v3/holdout_ledger.jsonl (PLAN I21-a)")
    actions = parser.add_subparsers(dest="holdout_action", required=True, metavar="ACTION")
    for name, handler, help_text in (
        ("seed", _run_seed, "write the S-08 seed rows once (an existing ledger is refused)"),
        ("verify", _run_verify, "check lines, chain, schema and FINAL/BURNED separation"),
    ):
        action = actions.add_parser(name, help=help_text)
        action.add_argument("--root", type=Path, default=Path("."), help="repository root (default: current directory)")
        action.set_defaults(func=handler)
