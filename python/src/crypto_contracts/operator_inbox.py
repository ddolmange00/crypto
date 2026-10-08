"""Operator inbox — the ONE local writer (ARCHITECTURE.md §4-3, appendix S-11).

``operator_command(mode, reason, source)`` appends one row to the operator inbox SQLite file
(ARCHITECTURE.md §3-2 row e: SOR_PERMANENT, append-only, writer = this function only). The v3 runtime
reads it read-only and applies the rows in ``seq`` order as ``AuthorityChanged{inbox_seq}``. No other
code opens the file — ``python/tests/test_operator_inbox_single_writer.py`` scans the repository.

Callers = the §4-3 allowlist: Arm A ``storage.kill.trip_manual`` / ``clear_manual`` (each AFTER its own
Arm A store write), later the v3 surface Telegram (subprocess) and the P7 CLI. stdlib only, so Arm A
loads it from the frozen ``.venv-win`` (no install) and the v3 tools from ``python/.venv``.

A failed write raises; the callers turn it into CLI exit != 0 / a Telegram failure reply (§4-3 실패).
Schema registry = ``rust/crypto-domain/schemas/control/operator_command.v1.json``.
"""

from __future__ import annotations

import os
import json
import re
import shutil
import sqlite3
import stat
import time
import tomllib
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path

from crypto_contracts.canon import encode_canonical, tagged_hash

KILL_ENTRIES = "KILL_ENTRIES"
KILL_FLATTEN = "KILL_FLATTEN"
KILL_CLEAR = "KILL_CLEAR"
OPERATOR_COMMANDS = frozenset({KILL_ENTRIES, KILL_FLATTEN, KILL_CLEAR})

#: The §4-3 inbox table, verbatim. SQLite keeps ``CREATE TABLE <this>`` in ``sqlite_master``.
TABLE_DEFINITION = (
    "operator_command(seq INTEGER PRIMARY KEY AUTOINCREMENT, nonce TEXT UNIQUE, "
    "command TEXT CHECK(command IN ('KILL_ENTRIES','KILL_FLATTEN','KILL_CLEAR')), "
    "reason TEXT NOT NULL, requested_by TEXT, requested_at_us INTEGER)"
)

#: Inbox location below a data root. §3-2 row e = ``data/runtime_v3/control_inbox.sqlite3`` relative to
#: the repository root (``config/v3/storage_policy.toml`` [[store]] id "e" carries the same path).
INBOX_PATH_IN_DATA_ROOT = Path("runtime_v3", "control_inbox.sqlite3")
#: This repository's data root (this file = ``<repo>/python/src/crypto_contracts/operator_inbox.py``).
DEFAULT_DATA_ROOT = Path(__file__).resolve().parents[3] / "data"
#: Busy wait for a concurrent writer (a second operator command); mirrors the Arm A authority store's
#: connect timeout. # unverified initial
_BUSY_TIMEOUT_SECONDS = 10.0
_REPO_ROOT = Path(__file__).resolve().parents[3]
_STORAGE_POLICY = _REPO_ROOT / "config/v3/storage_policy.toml"
_ACTIVATION_SCHEMA = _REPO_ROOT / "rust/crypto-domain/schemas/control/package_activation.v1.json"
# Existing registry admission limits; transport is not a registry verdict or authority cursor.
MAX_ACTIVATION_REQUEST_BYTES = 64 << 10
MAX_ACTIVATION_ROWS = 4096
NATIVE_INBOX_MAX_FILE_BYTES = 50 << 20
NATIVE_ACTIVATION_CALLER = "native:scripts.ops.crypto_ctl.queue_native_activation"
NATIVE_PREPARATION_CALLER = "native:scripts.ops.crypto_ctl.prepare_native_inbox"
ACTIVATION_TABLE_DEFINITION = (
    "package_activation(seq INTEGER PRIMARY KEY AUTOINCREMENT, command_id TEXT NOT NULL UNIQUE, "
    "nonce TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL, request_body BLOB NOT NULL, "
    "requested_by TEXT NOT NULL, submitted_at_us INTEGER NOT NULL)"
)
# SQLite pager's built-in maximum sector size, not a trading/storage-policy threshold.
# cache_spill=OFF permits one rollback-journal header and one WAL frame per dirty page.
_SQLITE_MAX_SECTOR_BYTES = 65536
_WAL_INDEX_BLOCK_BYTES = 32768


@dataclass(frozen=True)
class OperatorCommandRecord:
    """One inbox row (``operator_command.v1``)."""

    seq: int
    nonce: str
    command: str
    reason: str
    requested_by: str
    requested_at_us: int


@dataclass(frozen=True)
class InboxWriteAdmission:
    """Measured existing bytes versus conservative reserved peak, not actual growth or a Z5 lease."""

    measured_existing_bytes: int
    reserved_peak_bytes: int
    reserved_write_bytes: int
    cap_bytes: int
    zone_measured_bytes: int
    zone_cap_bytes: int
    free_bytes: int
    required_free_bytes: int
    journal_mode: str


@dataclass(frozen=True)
class PackageActivationRecord:
    """Local transport acknowledgment. ``seq`` is NOT Kernel.last_inbox_seq."""

    seq: int
    command_id: str
    nonce: str
    request_hash: str
    request_body: bytes
    requested_by: str
    submitted_at_us: int
    storage: InboxWriteAdmission | None = field(default=None, compare=False)


def inbox_path(data_root: str | os.PathLike[str] = DEFAULT_DATA_ROOT) -> Path:
    """The inbox file under ``data_root`` (default = this repository's ``data/``)."""
    return Path(data_root) / INBOX_PATH_IN_DATA_ROOT


def initialize_operator_inbox(
    source: str,
    *,
    data_root: str | os.PathLike[str] = DEFAULT_DATA_ROOT,
    storage_policy: str | os.PathLike[str] = _STORAGE_POLICY,
) -> InboxWriteAdmission:
    """Explicit empty transport bootstrap; never synthesize a command or repair an existing DB.

    Runtime still verifies its original durable cursor. Creating an empty transport cannot prove
    that consumed history is present and never changes kill authority or registry generation.
    """
    if source != NATIVE_PREPARATION_CALLER:
        raise ValueError("inbox preparation caller is not the fixed native CLI wrapper")
    path = inbox_path(data_root)
    if path.exists() or path.is_symlink():
        raise FileExistsError("operator inbox already exists; initialization cannot replace history")
    with _write_connection(data_root, storage_policy) as (connection, admission):
        if connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            raise FileExistsError("operator inbox appeared during initialization; original is preserved")
        connection.execute(f"CREATE TABLE {TABLE_DEFINITION}")
        connection.execute(f"CREATE TABLE {ACTIVATION_TABLE_DEFINITION}")
        _validate_operator_table(connection)
        _validate_activation_table(connection)
    return admission


def operator_command(
    mode: str,
    reason: str,
    source: str,
    *,
    data_root: str | os.PathLike[str] = DEFAULT_DATA_ROOT,
    nonce: str | None = None,
    storage_policy: str | os.PathLike[str] = _STORAGE_POLICY,
) -> OperatorCommandRecord:
    """Append one operator command to the inbox (created if absent) and return its row.

    ``mode`` must be one of :data:`OPERATOR_COMMANDS`; ``reason`` (operator note) and ``source`` (the
    allowlisted caller, stored as ``requested_by``) must be non-blank text. All of it is validated
    BEFORE the disk is touched. ``data_root`` must already exist — only the inbox directory and file
    are created, so a mistyped root never grows a second, unread inbox.

    ``nonce`` (default = a fresh uuid4 hex) is the idempotency key: the same nonce with the same
    command, reason and source returns the ORIGINAL row (one row in total); the same nonce with a
    different payload raises ``ValueError``. Any SQLite or OS failure propagates — never a silent
    success.
    """
    command = _require_command(mode)
    note = _require_text(reason, "reason")
    requested_by = _require_text(source, "source")
    key = uuid.uuid4().hex if nonce is None else _require_text(nonce, "nonce")
    with _write_connection(data_root, storage_policy) as (connection, _admission):
        connection.execute(f"CREATE TABLE IF NOT EXISTS {TABLE_DEFINITION}")
        _validate_operator_table(connection)
        row = connection.execute(
            "SELECT seq, nonce, command, reason, requested_by, requested_at_us "
            "FROM operator_command WHERE nonce = ?",
            (key,),
        ).fetchone()
        if row is None:
            requested_at_us = time.time_ns() // 1_000
            seq = connection.execute(
                "INSERT INTO operator_command "
                "(nonce, command, reason, requested_by, requested_at_us) "
                "VALUES (?, ?, ?, ?, ?)",
                (key, command, note, requested_by, requested_at_us),
            ).lastrowid
            record = OperatorCommandRecord(
                seq, key, command, note, requested_by, requested_at_us
            )
        else:
            record = OperatorCommandRecord(*row)
            if (record.command, record.reason, record.requested_by) != (
                command, note, requested_by,
            ):
                raise ValueError(
                    f"nonce {key!r} is already recorded as a different command "
                    f"(seq {record.seq})"
                )
    return record


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate activation JSON key {key!r}")
        result[key] = value
    return result


def _validate_schema(value: object, schema: dict, root: dict, at: str = "$") -> None:
    """Validate the existing activation wire schema, never registry/risk/authority policy."""
    if "$ref" in schema:
        schema = root["$defs"][schema["$ref"].removeprefix("#/$defs/")]
    kind = schema.get("type")
    expected = {"object": dict, "array": list, "string": str, "integer": int}.get(kind)
    if expected is not None and type(value) is not expected:
        raise ValueError(f"activation {at}: expected {kind}")
    if "const" in schema and value != schema["const"]:
        raise ValueError(f"activation {at}: schema constant mismatch")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"activation {at}: unsupported enum value")
    if kind == "object":
        properties = schema["properties"]
        if any(key not in value for key in schema["required"]) or any(key not in properties for key in value):
            raise ValueError(f"activation {at}: missing or unknown field")
        for key, item in value.items():
            _validate_schema(item, properties[key], root, f"{at}.{key}")
    elif kind == "array":
        if len(value) < schema.get("minItems", 0):
            raise ValueError(f"activation {at}: too few items")
        if schema.get("uniqueItems") and len({encode_canonical(item) for item in value}) != len(value):
            raise ValueError(f"activation {at}: duplicate set item")
        for index, item in enumerate(value):
            _validate_schema(item, schema["items"], root, f"{at}[{index}]")
    elif kind == "string" and "pattern" in schema and re.search(schema["pattern"], value) is None:
        raise ValueError(f"activation {at}: invalid text")
    elif kind == "integer" and not schema.get("minimum", value) <= value <= schema.get("maximum", value):
        raise ValueError(f"activation {at}: integer outside schema bounds")


def read_activation_request(raw: bytes) -> tuple[dict, bytes, str]:
    """Bounded original typed body and native canonical hash; no time/nonce is synthesized."""
    if type(raw) is not bytes or len(raw) > MAX_ACTIVATION_REQUEST_BYTES:
        raise ValueError("activation max_request_bytes exceeded")
    try:
        request = json.loads(raw, object_pairs_hook=_unique_object)
    except RecursionError as error:
        raise ValueError("activation JSON nesting exceeds parser bounds") from error
    schema = json.loads(_ACTIVATION_SCHEMA.read_bytes())
    _validate_schema(request, schema, schema)
    # These are the native BTreeSet declaration orders (Symbol::CORE_SYMBOLS, Tf::{H1,H4}).
    # The original active Vec order and every original scalar remain unchanged.
    definition = schema["$defs"]["active_package"]["properties"]
    for package in request["active"]:
        for field in ("symbols", "scenario_tfs"):
            order = definition[field]["items"]["enum"]
            package[field].sort(key=order.index)
    body = encode_canonical(request)
    if len(body) > MAX_ACTIVATION_REQUEST_BYTES:
        raise ValueError("activation max_request_bytes exceeded")
    return request, body, tagged_hash("crypto.v3.PackageActivation.v1", body).hex()


def package_activation(
    raw: bytes,
    source: str,
    *,
    data_root: str | os.PathLike[str] = DEFAULT_DATA_ROOT,
    storage_policy: str | os.PathLike[str] = _STORAGE_POLICY,
) -> PackageActivationRecord:
    """Append separate activation transport; registry/Tape alone can prove applied/refused."""
    if source != NATIVE_ACTIVATION_CALLER:
        raise ValueError("activation caller is not the fixed native CLI wrapper")
    request, body, request_hash = read_activation_request(raw)
    with _write_connection(data_root, storage_policy) as (connection, admission):
        # A first activation must leave the old read-only kill reader's exact table intact.
        connection.execute(f"CREATE TABLE IF NOT EXISTS {TABLE_DEFINITION}")
        _validate_operator_table(connection)
        connection.execute(f"CREATE TABLE IF NOT EXISTS {ACTIVATION_TABLE_DEFINITION}")
        _validate_activation_table(connection)
        rows = connection.execute(
            "SELECT seq, command_id, nonce, request_hash, request_body, requested_by, submitted_at_us "
            "FROM package_activation WHERE command_id = ? OR nonce = ?",
            (request["command_id"], request["nonce"]),
        ).fetchall()
        if rows:
            if len(rows) != 1:
                raise ValueError("activation command_id/nonce name different original rows")
            record = PackageActivationRecord(*rows[0])
            if (record.command_id, record.nonce, record.request_hash, record.request_body, record.requested_by) != (
                request["command_id"], request["nonce"], request_hash, body, source,
            ):
                raise ValueError("activation command_id/nonce already names a different original request")
        else:
            count = connection.execute("SELECT count(*) FROM package_activation").fetchone()[0]
            if count >= MAX_ACTIVATION_ROWS:
                raise ValueError("activation max_command_receipts transport bound reached")
            submitted_at_us = time.time_ns() // 1_000
            seq = connection.execute(
                "INSERT INTO package_activation "
                "(command_id, nonce, request_hash, request_body, requested_by, submitted_at_us) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (request["command_id"], request["nonce"], request_hash, body, source, submitted_at_us),
            ).lastrowid
            record = PackageActivationRecord(
                seq, request["command_id"], request["nonce"], request_hash, body, source, submitted_at_us,
            )
    return replace(record, storage=admission)


def _validate_activation_table(connection: sqlite3.Connection) -> None:
    stored = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'package_activation'").fetchone()
    if stored != (f"CREATE TABLE {ACTIVATION_TABLE_DEFINITION}",):
        raise ValueError("activation transport schema differs from the single writer definition")


def _validate_operator_table(connection: sqlite3.Connection) -> None:
    stored = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'operator_command'").fetchone()
    if stored != (f"CREATE TABLE {TABLE_DEFINITION}",):
        raise ValueError("operator inbox original table schema differs from its native reader definition")


def _byte_size(text: str) -> int:
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(B|KB|MB|GB|TB)", text)
    if match is None:
        raise ValueError("operator storage policy byte-size grammar")
    whole, _, fraction = match[1].partition(".")
    if len(whole) > 18 or len(fraction) > 18:
        raise ValueError("operator storage policy byte-size precision")
    denominator = 10 ** len(fraction)
    numerator = int(whole) * denominator + int(fraction or "0")
    result, remainder = divmod(numerator * (1 << (10 * ("B", "KB", "MB", "GB", "TB").index(match[2]))), denominator)
    if remainder or not 0 < result <= (1 << 64) - 1:
        raise ValueError("operator storage policy byte-size range")
    return result


def _regular_bytes(path: Path) -> int:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return 0
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"operator storage link/reparse point refused: {path}")
    if not stat.S_ISREG(info.st_mode):
        raise sqlite3.OperationalError(f"operator storage is not a regular file: {path}")
    return info.st_size


def _tree_bytes(path: Path) -> int:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return 0
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"operator Z5 link/reparse point refused: {path}")
    if stat.S_ISREG(info.st_mode):
        return info.st_size
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"operator Z5 unmeasured file type: {path}")
    with os.scandir(path) as entries:
        return sum(_tree_bytes(Path(entry.path)) for entry in entries)


def _validate_data_prefix(data_root: Path, path: Path) -> None:
    candidate = data_root
    for part in ("", *path.relative_to(data_root).parts):
        candidate = candidate / part
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"operator Z5 prefix link/reparse point refused: {candidate}")


def _zone_bytes(policy: dict, data_root: Path) -> int:
    """One CLI census of Z5 origins and their archive shares; not an atomic zone-wide lease."""
    origins = {store["id"] for store in policy["store"] if store.get("zone") == "Z5"}
    prefixes = set()
    for store in policy["store"]:
        if store["id"] not in origins:
            continue
        for location in store["path"].split(" · "):
            parts = []
            for part in Path(location).parts:
                if any(character in part for character in "<>*{}="):
                    break
                parts.append(part)
            if not parts or parts[0] != "data" or any(part in (".", "..") for part in parts):
                raise ValueError("operator Z5 policy has no confined data prefix")
            prefixes.add(data_root.joinpath(*parts[1:]))
    # A deeper prefix is already measured by its parent; the same SQLite sidecar is counted once.
    roots = [path for path in prefixes if not any(path != other and path.is_relative_to(other) for other in prefixes)]
    for path in roots:
        _validate_data_prefix(data_root, path)
    total = sum(_tree_bytes(path) for path in roots)
    archive = data_root / "archive"
    if archive.exists():
        if archive.is_symlink() or getattr(archive.lstat(), "st_file_attributes", 0) & 0x400:
            raise ValueError("operator archive root is a link/reparse point")
        with os.scandir(archive) as classes:
            for entry in classes:
                if entry.name in {store["class"] for store in policy["store"]}:
                    class_root = Path(entry.path)
                    if not class_root.is_dir() or class_root.is_symlink() or getattr(class_root.lstat(), "st_file_attributes", 0) & 0x400:
                        raise ValueError("operator archive class root is unmeasured")
                    total += sum(_tree_bytes(class_root / origin) for origin in origins)
    # Rollback journals are transient write peak, not permanent row-e paths.
    journal = Path(str(inbox_path(data_root)) + "-journal")
    if not any(journal == path or journal.is_relative_to(path) for path in roots):
        total += _regular_bytes(journal)
    return total


def _peak_bytes(mode: str, pages: int, page_size: int, original_pages: int, files: dict[str, int]) -> int:
    main = max(files[""], pages * page_size)
    if mode == "wal":
        # FULL WAL sync can repeat the last frame to cross the native sector boundary.
        wal = files["-wal"] + 32 + pages * (page_size + 24) + _SQLITE_MAX_SECTOR_BYTES + page_size + 24
        # Conservative index bound: round WAL bytes up to 32KiB (index entries are smaller frames).
        shm = max(files["-shm"], ((wal + _WAL_INDEX_BLOCK_BYTES - 1) // _WAL_INDEX_BLOCK_BYTES) * _WAL_INDEX_BLOCK_BYTES)
        return main + wal + shm + files[".lock"] + files["-journal"]
    journal = max(files["-journal"], _SQLITE_MAX_SECTOR_BYTES + original_pages * (page_size + 8))
    return main + journal + files["-wal"] + files["-shm"] + files[".lock"]


def _reserve_write(connection: sqlite3.Connection, path: Path, policy: dict, data_root: Path,
                   zone_sample: int, initial_inbox_bytes: int) -> InboxWriteAdmission:
    row = next(store for store in policy["store"] if store["id"] == "e")
    cap = _byte_size(row["cap"]["bytes"])
    zone_cap = _byte_size(next(zone["cap"] for zone in policy["zone"] if zone["id"] == "Z5"))
    if row.get("zone") != "Z5" or row["cap"].get("zone") != "Z5":
        raise ValueError("operator inbox storage policy ownership differs from Z5")
    mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
    if mode not in ("delete", "truncate", "persist", "wal"):
        raise ValueError(f"operator inbox durability mode refused: {mode}")
    page_size = connection.execute("PRAGMA page_size").fetchone()[0]
    original_pages = connection.execute("PRAGMA page_count").fetchone()[0]
    files = {suffix: _regular_bytes(Path(str(path) + suffix)) for suffix in ("", "-wal", "-shm", "-journal", ".lock")}
    held = sum(files.values())
    # Keep the one policy census; update only this serialized inbox's observed bytes after BEGIN.
    # Other Z5 writers do not share this SQLite reservation (the same existing admission contract).
    zone_held = zone_sample - initial_inbox_bytes + held
    allowed = min(cap, held + zone_cap - zone_held)
    low, high = max(original_pages, 1), cap // page_size
    if held > cap or zone_held > zone_cap or _peak_bytes(mode, low, page_size, original_pages, files) > allowed:
        raise ValueError("operator inbox physical write peak/Z5 cap admission refused")
    # Reserve the largest hard page ceiling that fits both caps, including all old-page journal.
    while low < high:
        middle = (low + high + 1) // 2
        if _peak_bytes(mode, middle, page_size, original_pages, files) <= allowed:
            low = middle
        else:
            high = middle - 1
    ceiling = min(low, connection.execute("PRAGMA max_page_count").fetchone()[0])
    peak = _peak_bytes(mode, ceiling, page_size, original_pages, files)
    planned = peak - held
    free = shutil.disk_usage(data_root).free
    multiplier = Decimal(policy["preflight"]["write_multiplier"])
    required = max(_byte_size(policy["preflight"]["min_free"]), int((Decimal(planned) * multiplier).to_integral_value(rounding="ROUND_CEILING")))
    if free < required:
        raise ValueError(f"operator StorageBudget free {free} < required {required}")
    connection.execute(f"PRAGMA max_page_count={ceiling}")
    return InboxWriteAdmission(held, peak, planned, cap, zone_sample, zone_cap, free, required, mode)


@contextmanager
def _write_connection(data_root, storage_policy):
    """The only connection owner for both append tables; failures never return an acknowledgment."""
    root = Path(data_root)
    if not root.is_dir():
        raise FileNotFoundError(f"operator data root must already exist: {root}")
    path = inbox_path(root)
    for candidate in (root, path.parent):
        if candidate.exists() and (candidate.is_symlink() or getattr(candidate.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("operator data root/inbox directory is a link/reparse point")
    try:
        with Path(storage_policy).open("rb") as source:
            policy_bytes = source.read(MAX_ACTIVATION_REQUEST_BYTES + 1)
        if len(policy_bytes) > MAX_ACTIVATION_REQUEST_BYTES:
            raise ValueError("operator storage policy exceeds bounded config input")
        policy = tomllib.loads(policy_bytes.decode("utf-8"))
        row = next(store for store in policy["store"] if store["id"] == "e")
        cap = _byte_size(row["cap"]["bytes"])
        zone_cap = _byte_size(next(zone["cap"] for zone in policy["zone"] if zone["id"] == "Z5"))
        min_free = _byte_size(policy["preflight"]["min_free"])
        if (policy["schema_version"] != "crypto.v3.storage_policy.v1" or cap > NATIVE_INBOX_MAX_FILE_BYTES
                or re.fullmatch(r"[0-9]+(?:\.[0-9]{1,3})?", policy["preflight"]["write_multiplier"]) is None):
            raise ValueError("operator storage policy exceeds original native admission contract")
        owned_paths = {"data/" + INBOX_PATH_IN_DATA_ROOT.as_posix() + suffix
                       for suffix in ("", "-wal", "-shm", "-journal", ".lock")}
        if set(row["path"].split(" · ")) != owned_paths:
            raise ValueError("operator storage policy does not own the actual inbox and sidecars")
    except (KeyError, StopIteration, TypeError, tomllib.TOMLDecodeError) as error:
        raise ValueError("operator storage policy is malformed") from error
    files = {suffix: _regular_bytes(Path(str(path) + suffix)) for suffix in ("", "-wal", "-shm", "-journal", ".lock")}
    existing = sum(files.values())
    if existing > cap:
        raise ValueError("operator inbox existing physical bytes exceed cap")
    # Opening a hot rollback journal may recover pages before our transaction; never do it blindly.
    if files["-journal"]:
        with Path(str(path) + "-journal").open("rb") as journal:
            if any(journal.read(28)):
                raise ValueError("operator inbox original rollback journal requires native recovery before append")
    # First WAL access can allocate its index before BEGIN. Reserve that opening peak as well.
    opening = _WAL_INDEX_BLOCK_BYTES + ((files["-wal"] + _WAL_INDEX_BLOCK_BYTES - 1) // _WAL_INDEX_BLOCK_BYTES) * _WAL_INDEX_BLOCK_BYTES
    zone_sample = _zone_bytes(policy, root)
    if existing + opening > cap or zone_sample + opening > zone_cap:
        raise ValueError("operator inbox opening physical write peak/Z5 cap admission refused")
    if shutil.disk_usage(root).free < max(min_free, int((Decimal(opening) * Decimal(policy["preflight"]["write_multiplier"])).to_integral_value(rounding="ROUND_CEILING"))):
        raise ValueError("operator StorageBudget free admission refused before connection")
    path.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(path, timeout=_BUSY_TIMEOUT_SECONDS, isolation_level=None)) as connection:
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA temp_store=MEMORY")
        connection.execute("PRAGMA cache_spill=OFF")
        connection.execute("BEGIN IMMEDIATE")
        try:
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view') LIMIT 1").fetchone():
                raise ValueError("operator inbox unexpected trigger/view")
            admission = _reserve_write(connection, path, policy, root, zone_sample, existing)
            yield connection, admission
            peak = sum(_regular_bytes(Path(str(path) + suffix)) for suffix in ("", "-wal", "-shm", "-journal", ".lock"))
            if peak > admission.cap_bytes:
                raise ValueError("operator inbox physical peak exceeded before COMMIT")
            connection.execute("COMMIT")
            final = sum(_regular_bytes(Path(str(path) + suffix)) for suffix in ("", "-wal", "-shm", "-journal", ".lock"))
            if final > admission.cap_bytes:
                raise ValueError("operator inbox physical cap exceeded; commit is unacknowledged")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise


def _require_command(mode: object) -> str:
    if type(mode) is not str or mode not in OPERATOR_COMMANDS:
        raise ValueError(f"mode must be one of {sorted(OPERATOR_COMMANDS)}, got {mode!r}")
    return mode


def _require_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be non-empty text")
    return value.strip()


__all__ = [
    "DEFAULT_DATA_ROOT",
    "INBOX_PATH_IN_DATA_ROOT",
    "KILL_CLEAR",
    "KILL_ENTRIES",
    "KILL_FLATTEN",
    "OPERATOR_COMMANDS",
    "TABLE_DEFINITION",
    "OperatorCommandRecord",
    "inbox_path",
    "operator_command",
    "initialize_operator_inbox",
    "NATIVE_PREPARATION_CALLER",
    "ACTIVATION_TABLE_DEFINITION",
    "MAX_ACTIVATION_REQUEST_BYTES",
    "MAX_ACTIVATION_ROWS",
    "NATIVE_ACTIVATION_CALLER",
    "InboxWriteAdmission",
    "PackageActivationRecord",
    "package_activation",
    "read_activation_request",
]
