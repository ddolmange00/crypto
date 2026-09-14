"""Durable owner leases with monotonic fencing tokens."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


class OwnershipConflict(RuntimeError):
    pass


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class OwnerLease:
    aggregate_key: str
    owner_id: str
    fencing_token: int
    expires_at: datetime


class SqliteOwnershipStore:
    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS ownership_leases (
                    aggregate_key TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    fencing_token INTEGER NOT NULL CHECK (fencing_token > 0),
                    expires_at TEXT NOT NULL
                )
                """
            )

    def acquire(
        self,
        aggregate_key: str,
        owner_id: str,
        now: datetime,
        ttl: timedelta,
    ) -> OwnerLease:
        key = aggregate_key.strip()
        owner = owner_id.strip()
        if not key or not owner:
            raise ValueError("aggregate key and owner id must be non-empty")
        _aware(now, "now")
        if ttl.total_seconds() <= 0:
            raise ValueError("lease ttl must be positive")
        expires_at = now + ttl

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM ownership_leases WHERE aggregate_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                token = 1
                connection.execute(
                    "INSERT INTO ownership_leases VALUES (?, ?, ?, ?)",
                    (key, owner, token, expires_at.isoformat()),
                )
            else:
                current_expiry = datetime.fromisoformat(row["expires_at"])
                if row["owner_id"] != owner and current_expiry > now:
                    raise OwnershipConflict(
                        f"aggregate {key} is currently owned by {row['owner_id']}"
                    )
                token = int(row["fencing_token"]) + 1
                connection.execute(
                    """
                    UPDATE ownership_leases
                    SET owner_id = ?, fencing_token = ?, expires_at = ?
                    WHERE aggregate_key = ?
                    """,
                    (owner, token, expires_at.isoformat(), key),
                )
            connection.execute("COMMIT")
            return OwnerLease(key, owner, token, expires_at)
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def assert_fence(self, lease: OwnerLease, now: datetime) -> None:
        _aware(now, "now")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM ownership_leases WHERE aggregate_key = ?",
                (lease.aggregate_key,),
            ).fetchone()
        if (
            row is None
            or row["owner_id"] != lease.owner_id
            or int(row["fencing_token"]) != lease.fencing_token
            or datetime.fromisoformat(row["expires_at"]) < now
        ):
            raise OwnershipConflict("stale fencing token")

    def release(self, lease: OwnerLease) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                """
                UPDATE ownership_leases
                SET owner_id = '', expires_at = ?
                WHERE aggregate_key = ? AND owner_id = ? AND fencing_token = ?
                """,
                (
                    datetime(1970, 1, 1, tzinfo=timezone.utc).isoformat(),
                    lease.aggregate_key,
                    lease.owner_id,
                    lease.fencing_token,
                ),
            ).rowcount
            if updated != 1:
                raise OwnershipConflict("stale fencing token")
            connection.execute("COMMIT")
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
