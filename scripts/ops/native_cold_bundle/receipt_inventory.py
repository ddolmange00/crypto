"""Caller-bounded file inventory, native OS leases and last-sealed cold receipts."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
import hashlib
import json
import os
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
import re
import shutil
import sys
import tomllib

# Existing native parser/reader bounds, not new admission thresholds:
# resident/config.rs MAX_CONFIG_BYTES; start.rs RESIDENT_SEALED_TAPE_LIMITS;
# ledger/schema.rs ROW_PAYLOAD_LIMIT_BYTES; ledger/policy.rs default external bound.
CONFIG_BYTES = 128 << 10
CATALOG_BYTES = 16 << 20
CATALOG_ENTRIES = 366 * 24
CERTIFICATE_SOURCES = 256
CERTIFICATE_ROWS = 1_000_000
SEGMENT_BYTES = 64 << 20
PARQUET_BYTES = 128 << 20
LEDGER_ROW_BYTES = 16 << 10
EXTERNAL_PAYLOAD_BYTES = 8 << 20
# Existing checkpoint.rs identity, distinct from a receipt's plain file SHA256.
SNAPSHOT_ARTIFACT_TAG = "crypto.v3.KernelStateArtifact.v1"
APPROVED_DURATION_US = 2 * 60 * 60 * 1_000_000
COPY_BUFFER_BYTES = 1 << 20  # Streaming buffer; never an admission ceiling.
RESOURCE_KEYS = (
    "max_pending_events", "max_pending_bytes", "retained_minutes",
    "max_checkpoint_file_bytes", "max_checkpoint_tokens", "max_snapshot_entries",
    "margin_source_limit", "max_snapshot_text_bytes",
)
STREAM_KEYS = ("max_bars_per_tf", "max_zones", "max_revisions", "max_live_members")
JOB_DIGEST_KEYS = (
    "job_id", "part_gen", "partition", "class", "source_role", "policy_id",
    "schema_version", "sources", "input_gen", "row_count", "logical_hash",
    "dst_path", "dst_bytes", "dst_sha256",
)
LEDGER_TRIGGERS = (
    "ledger_append_only_update", "ledger_append_only_delete",
    "ledger_meta_append_only_update", "ledger_meta_append_only_delete",
)


class PublicationError(ValueError):
    """Refusal leaves staged output unsealed; there is no cleanup or fallback."""


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise PublicationError(reason)


def digest(value: object) -> str:
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None,
            "expected plain lowercase SHA256/digest")
    return value


def integer(value: object, name: str, minimum: int = 0) -> int:
    require(type(value) is int and minimum <= value <= (1 << 63) - 1,
            f"invalid bounded integer: {name}")
    return value


def canonical(value: object) -> bytes:
    def validate(item: object) -> None:
        if item is None or type(item) in (str, bool):
            return
        if type(item) is int:
            require(-(1 << 63) <= item < (1 << 63), "canonical integer outside i64")
        elif isinstance(item, list):
            for child in item:
                validate(child)
        elif isinstance(item, dict) and all(type(key) is str for key in item):
            for child in item.values():
                validate(child)
        else:
            raise PublicationError("non-native canonical value")
    validate(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def tagged_digest(tag: str, value: object) -> str:
    return hashlib.sha256(tag.encode("utf-8") + b"\0" + canonical(value)).hexdigest()


def read_bounded_metadata(path: Path, maximum: int, expected_sha256: str | None = None) -> bytes:
    with path.open("rb") as reader:
        raw = reader.read(maximum + 1)
    require(len(raw) <= maximum, f"bounded metadata file exceeded: {path.name}")
    if expected_sha256 is not None:
        require(hashlib.sha256(raw).hexdigest() == digest(expected_sha256),
                "independently pinned metadata SHA differs")
    return raw


def read_json(path: Path, maximum: int, expected_sha256: str | None = None) -> dict:
    def unique(pairs: list[tuple[str, object]]) -> dict:
        out = {}
        for key, value in pairs:
            require(key not in out, "duplicate JSON key")
            out[key] = value
        return out
    raw = read_bounded_metadata(path, maximum, expected_sha256)
    out = json.loads(raw, object_pairs_hook=unique,
                     parse_constant=lambda _: (_ for _ in ()).throw(PublicationError("JSON constant")))
    require(isinstance(out, dict), "JSON metadata must be an object")
    return out


def compute_file_sha256(path: Path, maximum: int) -> tuple[str, int]:
    hasher, count = hashlib.sha256(), 0
    with path.open("rb") as reader:
        for chunk in iter(lambda: reader.read(COPY_BUFFER_BYTES), b""):
            count += len(chunk)
            require(count <= maximum, f"file exceeded byte ceiling: {path.name}")
            hasher.update(chunk)
    return hasher.hexdigest(), count


def compute_checkpoint_fingerprints(path: Path, maximum: int) -> tuple[str, str, int]:
    plain = hashlib.sha256()
    native = hashlib.sha256(SNAPSHOT_ARTIFACT_TAG.encode("utf-8") + b"\0")
    count = 0
    with path.open("rb") as reader:
        for chunk in iter(lambda: reader.read(COPY_BUFFER_BYTES), b""):
            count += len(chunk)
            require(count <= maximum, "native checkpoint file byte bound")
            plain.update(chunk)
            native.update(chunk)
    return plain.hexdigest(), native.hexdigest(), count


def normal_relative(text: object) -> str:
    require(isinstance(text, str) and bool(text) and not re.search(r"[\\:\x00-\x1f]", text),
            "normal relative UTF-8 path required")
    path = PurePosixPath(text)
    require(not path.is_absolute() and str(path) == text
            and all(part not in ("", ".", "..") for part in text.split("/")),
            "normal relative UTF-8 path required")
    return text


def read_native_relative(text: object) -> str:
    # The SHA-pinned native report serializes PathBuf with Windows separators. Receipt
    # child paths use the existing slash-only wire, while origin_root remains byte-exact.
    require(isinstance(text, str)
            and not any(part in (".", "..", "") for part in re.split(r"[/\\]", text)),
            "native pin path has non-normal components")
    return normal_relative(text.replace("\\", "/") if os.name == "nt" else text)


def origin_path(text: str) -> PurePath:
    require(isinstance(text, str) and bool(text)
            and not any(part in (".", "..") for part in re.split(r"[/\\]", text)),
            "original namespace has dot components")
    path = PureWindowsPath(text) if os.name == "nt" else PurePosixPath(text)
    require(path.is_absolute(), "original namespace must be absolute")
    return path


def origin_relative(root: str, text: str, *, root_allowed: bool = False) -> str:
    # The original string is never canonicalized or rewritten in any copied DTO.
    require(not any(part == ".." for part in re.split(r"[/\\]", text)), "origin parent escape")
    supplied = PureWindowsPath(text) if os.name == "nt" else PurePosixPath(text)
    if supplied.is_absolute():
        try:
            text = supplied.relative_to(origin_path(root)).as_posix()
        except ValueError as error:
            raise PublicationError("original path outside repository") from error
    else:
        text = supplied.as_posix()
    if text == "." and root_allowed:
        return ""
    return normal_relative(text)


def read_canonical_physical(path: Path) -> Path:
    # Physical locators may drop Windows verbatim syntax. Immutable origin DTOs never do.
    text = str(path.resolve(strict=True))
    if os.name == "nt" and text.startswith("\\\\?\\UNC\\"):
        text = "\\\\" + text[8:]
    elif os.name == "nt" and text.startswith("\\\\?\\"):
        text = text[4:]
    return Path(text)


def validate_physical(path: Path, root: Path, *, file: bool = True) -> Path:
    require(path.is_relative_to(root), "physical path escapes owner")
    root_metadata = root.lstat()
    require(not root.is_symlink() and not getattr(root_metadata, "st_file_attributes", 0) & 0x400,
            "physical owner is a link/reparse point")
    current = root
    for part in path.relative_to(root).parts:
        current /= part
        metadata = current.lstat()
        require(not current.is_symlink()
                and not getattr(metadata, "st_file_attributes", 0) & 0x400,
                "link/reparse point in physical namespace")
    require(read_canonical_physical(path).is_relative_to(root), "physical namespace escape")
    require(path.is_file() if file else path.is_dir(), "required physical file/directory absent")
    return path


def read_toml(path: Path, maximum: int = CONFIG_BYTES, expected_sha256: str | None = None) -> dict:
    raw = read_bounded_metadata(path, maximum, expected_sha256)
    return tomllib.loads(raw.decode("utf-8"))


def byte_size(text: str) -> int:
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(B|KB|MB|GB|TB)", text)
    require(match is not None, "invalid native byte-size string")
    value = Decimal(match[1]) * (1024 ** ("B", "KB", "MB", "GB", "TB").index(match[2]))
    require(value == value.to_integral_value() and 0 < value < (1 << 63), "invalid native byte size")
    return int(value)


@contextmanager
def read_shared_writer_lease(path: Path):
    """Same OS primitive/range as Rust File::try_lock_shared; never create/write lockfiles."""
    with path.open("rb") as reader:
        if os.name == "nt":
            import msvcrt  # Handle conversion only. msvcrt.locking is NOT the native contract.
            from ctypes import wintypes
            class Overlapped(ctypes.Structure):
                _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                            ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
                            ("hEvent", wintypes.HANDLE)]
            api = ctypes.WinDLL("kernel32", use_last_error=True)
            api.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                       wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped)]
            api.LockFileEx.restype = wintypes.BOOL
            overlapped = Overlapped()
            handle = msvcrt.get_osfhandle(reader.fileno())
            require(bool(api.LockFileEx(handle, 1, 0, 0xffffffff, 0xffffffff,
                                       ctypes.byref(overlapped))),
                    "native writer lease busy or inaccessible")
            # Closing this only-held shared lock releases it, exactly as native RAII.
        elif sys.platform.startswith("linux") or sys.platform == "darwin":
            import fcntl
            try:
                fcntl.flock(reader.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError as error:
                raise PublicationError("native writer lease busy or inaccessible") from error
        else:
            raise PublicationError("native OS writer lock primitive unsupported")
        yield


@dataclass(frozen=True)
class Bounds:
    entries: int
    text: int
    file: int
    total: int
    zones: dict[str, int]
    stores: dict[str, dict]
    min_free: int
    multiplier: Decimal


def read_authority(args) -> tuple[dict, dict, Bounds]:
    root = read_canonical_physical(Path(args.policy_root))
    paths = [validate_physical(root / normal_relative(name), root)
             for name in (args.policy, args.arch, args.budget_config)]
    resources = read_toml(paths[2], CONFIG_BYTES, args.budget_config_sha256)
    text = integer(resources["max_snapshot_text_bytes"], "caller text", 1)
    policy = read_toml(paths[0], text, args.policy_sha256)
    require(policy["schema_version"] == "crypto.v3.storage_policy.v1", "storage policy schema")
    zones = {row["id"]: byte_size(row["cap"]) for row in policy["zone"]}
    stores = {row["id"]: row for row in policy["store"]}
    require(len(zones) == len(policy["zone"]) and len(stores) == len(policy["store"]),
            "duplicate storage owner")
    total = byte_size(policy["budget_total"])
    require(sum(zones.values()) == total, "storage total differs from original zone sum")
    for owner in ("a", "b", "d", "e", "f", "h", "i", "s"):
        require(owner in stores and stores[owner].get("writer")
                and stores[owner].get("readers"), "storage closure owner missing")
    require(stores["h"].get("zone") == stores["i"].get("zone") == "Z2"
            and stores["h"]["class"] == stores["i"]["class"] == "RAW_ROLLING",
            "native Tape Z2/class contract differs")
    tier = byte_size(stores["s"]["cap"]["bytes"])
    file = max(integer(resources["max_checkpoint_file_bytes"], "caller CP bytes", 1),
               zones["Z5"], zones["Z2"], tier)
    bounds = Bounds(integer(resources["max_snapshot_entries"], "caller entries", 1), text,
                    file, total + tier, zones, stores,
                    byte_size(policy["preflight"]["min_free"]),
                    Decimal(policy["preflight"]["write_multiplier"]))
    require(re.fullmatch(r"[0-9]+(?:\.[0-9]{1,3})?", policy["preflight"]["write_multiplier"])
            is not None and bounds.multiplier > 0, "invalid original preflight multiplier")
    # Native ColdCLI reuses the full policy/ARCH validator; no Python authority replaces it.
    require(compute_file_sha256(paths[1], text)[0] == digest(args.arch_sha256), "ARCH text bound/SHA")
    return resources, policy, bounds


@dataclass(frozen=True)
class SourceFile:
    relative: str
    role: str
    sha256: str
    bytes: int
    sqlite: bool = False


class Closure:
    """Bounded file identities only; retains no trading DTO or raw row collection."""
    def __init__(self, root: Path, origin: str, bounds: Bounds):
        self.root, self.origin, self.bounds = root, origin, bounds
        self.files: dict[str, SourceFile] = {}
        self.total_bytes = 0
        self.text_bytes = len(origin.encode("utf-8")) + len(b"crypto.v3.cold_replica.v1kernel")
        self.config: dict = {}
        self.pins: dict = {}
        self.sqlite_sources: dict = {}  # Bounded source-only WAL identities; never copied as sidecars.

    def read_file(self, relative: str) -> Path:
        return validate_physical(self.root / normal_relative(relative), self.root)

    def add(self, relative: str, role: str, *, expected: dict | None = None,
            sqlite: bool = False, maximum: int | None = None, artifact: bool = False) -> Path:
        path = self.read_file(relative)
        limit = min(self.bounds.file, maximum or self.bounds.file)
        if artifact:
            require(expected is not None and path.name == digest(expected["sha256"]) + ".cpipc",
                    "native artifact filename differs from original digest")
            integer(expected["bytes"], "native artifact bytes", 1)
            sha, identity, size = compute_checkpoint_fingerprints(path, limit)
        else:
            sha, size = compute_file_sha256(path, limit)
            identity = sha
        if expected is not None:
            require(identity == digest(expected["sha256"]) and size == integer(expected["bytes"], "pointer bytes"),
                    f"original file SHA/bytes differs: {relative}")
        entry = SourceFile(relative, role, sha, size, sqlite)
        if relative in self.files:
            require(self.files[relative] == entry, "closure aliases owners/pointers")
        else:
            require(len(self.files) < self.bounds.entries, "closure file-count bound")
            self.files[relative] = entry
            self.total_bytes += entry.bytes
            self.text_bytes += len(relative.encode("utf-8")) + len(sha)
        require(self.total_bytes + sum(row.extra_bytes for row in self.sqlite_sources.values())
                <= self.bounds.total, "closure global inventory bound")
        require(self.text_bytes <= self.bounds.text, "closure caller text bound")
        return path

    def recheck(self) -> None:
        for entry in self.files.values():
            require(compute_file_sha256(self.read_file(entry.relative), self.bounds.file)
                    == (entry.sha256, entry.bytes), "original changed during publication")
        for source in self.sqlite_sources.values():
            source.recheck(self)

    def validate_owner_bytes(self, physical_sizes: dict[str, int] | None = None) -> dict[str, int]:
        zones, owners = {}, {}
        for entry in self.files.values():
            size = physical_sizes[entry.relative] if physical_sizes is not None else entry.bytes
            if physical_sizes is None and entry.relative in self.sqlite_sources:
                size += self.sqlite_sources[entry.relative].extra_bytes
            owners[entry.role] = owners.get(entry.role, 0) + size
            if entry.role == "metadata":
                continue
            row = self.bounds.stores[entry.role]
            if row.get("zone"):
                zone = row["zone"]
                zones[zone] = zones.get(zone, 0) + size
        for role, size in owners.items():
            if role == "metadata":
                require(size <= self.bounds.text, "caller control metadata byte bound")
                continue
            row = self.bounds.stores[role]
            if row["cap"].get("bytes"):
                require(size <= byte_size(row["cap"]["bytes"]), "closure original store cap exceeded")
        for zone, size in zones.items():
            require(size <= self.bounds.zones[zone], "closure original zone cap exceeded")
        return owners


def preflight_destination(args, closure: Closure) -> Path:
    destination = Path(args.destination).absolute()
    require(not destination.exists(), "destination already exists; no overwrite/resume")
    parent = read_canonical_physical(destination.parent)
    require(parent.is_dir() and not parent.is_relative_to(closure.root)
            and not closure.root.is_relative_to(parent / destination.name), "destination overlaps original source")
    policy_root = read_canonical_physical(Path(args.policy_root))
    require(not (parent / destination.name).is_relative_to(policy_root), "destination lies under trusted control root")
    validate_physical(parent, parent, file=False)
    planned = sum(closure.sqlite_sources[file.relative].copy_ceiling
                  if file.relative in closure.sqlite_sources else file.bytes
                  for file in closure.files.values())
    # SQLite backup is into a new empty DB; reserve one extra source-sized copy for its journal.
    planned += sum(closure.sqlite_sources[file.relative].copy_ceiling
                   if file.relative in closure.sqlite_sources else file.bytes
                   for file in closure.files.values() if file.sqlite)
    planned += closure.bounds.text  # Maximum sealed receipt; actual report stays outside replica.
    required = max(closure.bounds.min_free, int((Decimal(planned) * closure.bounds.multiplier)
                                              .to_integral_value(rounding=ROUND_CEILING)))
    require(shutil.disk_usage(parent).free >= required, "original StorageBudget destination preflight refused")
    report = Path(args.report_output).absolute()
    report_parent = read_canonical_physical(report.parent)
    report = report_parent / report.name
    require(not report.exists() and report_parent != destination
            and not report.is_relative_to(destination) and not report.is_relative_to(closure.root),
            "independent report must be new and outside replica/original")
    return parent / destination.name


def copy_original_file(source: Path, destination: Path, entry: SourceFile) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    count, hasher = 0, hashlib.sha256()
    with source.open("rb") as reader, destination.open("xb") as writer:
        for chunk in iter(lambda: reader.read(COPY_BUFFER_BYTES), b""):
            count += len(chunk)
            require(count <= entry.bytes, "original grew during copy")
            hasher.update(chunk); writer.write(chunk)
        writer.flush(); os.fsync(writer.fileno())
    require((hasher.hexdigest(), count) == (entry.sha256, entry.bytes), "original changed during copy")


def write_new_json(path: Path, value: dict, maximum: int) -> tuple[str, int]:
    raw = canonical(value)
    require(len(raw) <= maximum, "bounded output JSON exceeded")
    with path.open("xb") as writer:
        writer.write(raw); writer.flush(); os.fsync(writer.fileno())
    if os.name != "nt":
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return hashlib.sha256(raw).hexdigest(), len(raw)


def validate_output_inventory(root: Path, files: list[dict]) -> None:
    expected = {root / "kernel" / row["path"]: row for row in files}
    directories = set()
    for path in expected:
        parent = path.parent
        while parent != root:
            directories.add(parent)
            parent = parent.parent
    pending, seen = [root], set()
    while pending:
        for path in pending.pop().iterdir():
            validate_physical(path, root, file=not path.is_dir())
            if path in directories and path.is_dir():
                pending.append(path)
            else:
                require(path in expected and path.is_file() and path not in seen,
                        "replica has unexpected/aliased file or directory before receipt seal")
                row = expected[path]
                require(compute_file_sha256(path, row["bytes"])
                        == (row["sha256"], row["bytes"]), "replica readback SHA/bytes differs")
                seen.add(path)
    require(seen == set(expected), "replica required file missing before receipt seal")
