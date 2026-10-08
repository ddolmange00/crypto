"""Stopped-writer SQLite sources, including committed WAL; no checkpoint or original write.

The publisher holds the native ledger writer lease before observing/opening these sources.
WAL/SHM are source-only inputs: the replica contains a consistent standalone SQLite backup.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3

from .receipt_inventory import Closure, SourceFile, compute_file_sha256, require


def open_readonly_sqlite(path: Path, *, has_wal: bool):
    # immutable=1 ignores WAL. Use it only when a pinned source has no WAL at all.
    suffix = "?mode=ro" if has_wal else "?mode=ro&immutable=1"
    connection = sqlite3.connect(path.as_uri() + suffix, uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
    except Exception:
        connection.close()
        raise
    return connection


@dataclass(frozen=True)
class SqliteSource:
    main: SourceFile
    wal: SourceFile | None
    shm_bytes: int | None

    @property
    def extra_bytes(self) -> int:
        return (self.wal.bytes if self.wal else 0) + (self.shm_bytes or 0)

    @property
    def copy_ceiling(self) -> int:
        # Conservative page-growth ceiling; WAL includes frame headers and repeated pages.
        return self.main.bytes + (self.wal.bytes if self.wal else 0)

    def recheck(self, closure: Closure) -> None:
        require(read_sqlite_source(closure, self.main) == self,
                "original SQLite/WAL source changed during publication")

    def open_reader(self, closure: Closure):
        self.recheck(closure)
        return open_readonly_sqlite(closure.read_file(self.main.relative), has_wal=self.wal is not None)


def read_sqlite_source(closure: Closure, main: SourceFile) -> SqliteSource:
    """Observe stable main/WAL bytes; SHM is only a bounded, existing disposable index."""
    path = closure.read_file(main.relative)
    require(compute_file_sha256(path, closure.bounds.file) == (main.sha256, main.bytes),
            "original SQLite main file changed during publication")
    with path.open("rb") as reader:
        header = reader.read(20)
    require(header[:16] == b"SQLite format 3\0" and header[18:20] in (b"\1\1", b"\2\2"),
            "invalid original SQLite header")
    observed = {}
    for suffix in ("-wal", "-shm", "-journal"):
        relative = main.relative + suffix
        try:
            (closure.root / relative).lstat()
        except FileNotFoundError:
            continue
        sidecar = closure.read_file(relative)  # Same no-link/reparse confined path contract.
        require(suffix != "-journal", "original SQLite rollback journal is not a closed source")
        size = sidecar.stat().st_size
        require(size <= closure.bounds.file, "original SQLite sidecar byte bound")
        if suffix == "-wal":
            sha, size = compute_file_sha256(sidecar, closure.bounds.file)
            observed[suffix] = SourceFile(relative, main.role, sha, size)
        else:
            observed[suffix] = size  # Other readers may update SHM read marks; never pin them as evidence.
    wal = observed.get("-wal")
    shm_bytes = observed.get("-shm")
    require(wal is None or (header[18:20] == b"\2\2" and shm_bytes is not None),
            "original WAL requires WAL-mode DB and existing SHM; no repair/create")
    require(wal is None or wal.bytes == 0 or wal.bytes >= 32, "truncated original WAL header")
    return SqliteSource(main, wal, shm_bytes)


def add_sqlite_source(closure: Closure, relative: str, role: str, *, wal: bool,
                      maximum: int | None = None) -> SqliteSource:
    path = closure.add(relative, role, sqlite=True, maximum=maximum)
    with path.open("rb") as reader:
        header = reader.read(20)
    require(not wal or header[18:20] == b"\2\2", "native ledger is not WAL-mode SQLite")
    observation = read_sqlite_source(closure, closure.files[relative])
    prior = closure.sqlite_sources.get(relative)
    require(prior is None or prior == observation, "original SQLite source identity changed")
    closure.sqlite_sources[relative] = observation
    if prior is None:
        extra_text = len(observation.wal.relative.encode()) + 64 if observation.wal else 0
        closure.text_bytes += extra_text
        require(closure.text_bytes <= closure.bounds.text, "SQLite source pins text bound")
    require(sum(row.extra_bytes for row in closure.sqlite_sources.values()) + closure.total_bytes
            <= closure.bounds.total, "SQLite physical source global inventory bound")
    closure.validate_owner_bytes()
    return observation
