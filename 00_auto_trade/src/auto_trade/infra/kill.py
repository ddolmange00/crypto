"""Durable entry-authority versions shared by risk and effect claim."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path


_SINGLETON_ID = 1
_UNAVAILABLE_VERSION = "unavailable"
_UNREADABLE_REASON = "authority_store_unreadable"
_UNINITIALIZED_REASON = "authority_uninitialized"


class AuthorityStoreUnavailable(RuntimeError):
    """The durable authority row could not be safely read or mutated."""


@dataclass(frozen=True)
class AuthorityVersionSnapshot:
    kill_entries: bool
    kill_epoch: int
    portfolio_version: int
    bracket_version: str
    health_version: str
    kill_reason: str


class AuthorityVersionStore:
    """Single-row SQLite authority store for entry claim CAS checks."""

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        try:
            with self._connect() as connection:
                connection.execute("PRAGMA journal_mode=WAL")
                self.initialize_schema(connection)
        except (OSError, sqlite3.Error):
            # Construction must remain usable so boot/read can return fail-closed state.
            return

    @staticmethod
    def initialize_schema(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS authority_versions (
                singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                kill_entries INTEGER NOT NULL CHECK (kill_entries IN (0, 1)),
                kill_epoch INTEGER NOT NULL CHECK (kill_epoch >= 0),
                portfolio_version INTEGER NOT NULL CHECK (portfolio_version >= 0),
                bracket_version TEXT NOT NULL CHECK (length(trim(bracket_version)) > 0),
                health_version TEXT NOT NULL CHECK (length(trim(health_version)) > 0),
                kill_reason TEXT NOT NULL
            )
            """
        )

    def initialize(
        self,
        *,
        kill_epoch: int,
        portfolio_version: int,
        bracket_version: str,
        health_version: str,
    ) -> AuthorityVersionSnapshot:
        """Create the first row killed; an explicit clear is required to allow entries."""

        epoch = self._version(kill_epoch, "kill_epoch")
        portfolio = self._version(portfolio_version, "portfolio_version")
        bracket = self._text(bracket_version, "bracket_version")
        health = self._text(health_version, "health_version")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            connection.execute(
                """
                INSERT OR IGNORE INTO authority_versions (
                    singleton_id, kill_entries, kill_epoch, portfolio_version,
                    bracket_version, health_version, kill_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _SINGLETON_ID,
                    1,
                    epoch,
                    portfolio,
                    bracket,
                    health,
                    _UNINITIALIZED_REASON,
                ),
            )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def publish_versions(
        self,
        *,
        portfolio_version: int,
        bracket_version: str,
        health_version: str,
    ) -> AuthorityVersionSnapshot:
        """Atomically publish non-kill authority versions without clearing kill."""

        portfolio = self._version(portfolio_version, "portfolio_version")
        bracket = self._text(bracket_version, "bracket_version")
        health = self._text(health_version, "health_version")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        0,
                        portfolio,
                        bracket,
                        health,
                        _UNINITIALIZED_REASON,
                    ),
                )
            else:
                current = self._snapshot(rows)
                if portfolio < current.portfolio_version:
                    raise ValueError("portfolio_version cannot decrease")
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET portfolio_version = ?, bracket_version = ?, health_version = ?
                    WHERE singleton_id = ?
                    """,
                    (portfolio, bracket, health, _SINGLETON_ID),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def trip(self, reason: str) -> AuthorityVersionSnapshot:
        """Block new entries and atomically advance the monotonic kill epoch."""

        normalized_reason = self._text(reason, "reason")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        normalized_reason,
                    ),
                )
            else:
                current = self._snapshot(rows)
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET kill_entries = 1, kill_epoch = ?, kill_reason = ?
                    WHERE singleton_id = ?
                    """,
                    (current.kill_epoch + 1, normalized_reason, _SINGLETON_ID),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def clear(self) -> AuthorityVersionSnapshot:
        """Allow entries without changing any authority version or kill epoch."""

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute("COMMIT")
                return self.fail_closed_snapshot()
            current = self._snapshot(rows)
            if (
                current.bracket_version == _UNAVAILABLE_VERSION
                or current.health_version == _UNAVAILABLE_VERSION
            ):
                connection.execute("COMMIT")
                return current
            connection.execute(
                """
                UPDATE authority_versions
                SET kill_entries = 0, kill_reason = ''
                WHERE singleton_id = ?
                """,
                (_SINGLETON_ID,),
            )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read(self) -> AuthorityVersionSnapshot:
        try:
            with self._connect() as connection:
                return self.read_from_connection(connection)
        except (OSError, sqlite3.Error):
            return self.fail_closed_snapshot()

    @classmethod
    def read_from_connection(
        cls, connection: sqlite3.Connection
    ) -> AuthorityVersionSnapshot:
        """Read through a caller-owned transaction; failures are entry-killed."""

        try:
            return cls._snapshot(cls._rows(connection))
        except (KeyError, TypeError, ValueError, sqlite3.Error):
            return cls.fail_closed_snapshot()

    @classmethod
    def _require_readable(
        cls, connection: sqlite3.Connection
    ) -> AuthorityVersionSnapshot:
        try:
            return cls._snapshot(cls._rows(connection))
        except (KeyError, TypeError, ValueError, sqlite3.Error) as error:
            raise AuthorityStoreUnavailable(_UNREADABLE_REASON) from error

    @staticmethod
    def _rows(connection: sqlite3.Connection) -> list[sqlite3.Row]:
        return connection.execute("SELECT * FROM authority_versions").fetchall()

    @classmethod
    def _snapshot(cls, rows: list[sqlite3.Row]) -> AuthorityVersionSnapshot:
        if len(rows) != 1:
            raise ValueError("authority store must contain exactly one row")
        row = rows[0]
        if type(row["singleton_id"]) is not int or row["singleton_id"] != _SINGLETON_ID:
            raise ValueError("authority singleton id is invalid")
        raw_kill = row["kill_entries"]
        if type(raw_kill) is not int or raw_kill not in (0, 1):
            raise ValueError("kill_entries must be a SQLite boolean")
        epoch = cls._version(row["kill_epoch"], "kill_epoch")
        portfolio = cls._version(row["portfolio_version"], "portfolio_version")
        bracket = cls._text(row["bracket_version"], "bracket_version")
        health = cls._text(row["health_version"], "health_version")
        reason = row["kill_reason"]
        if not isinstance(reason, str):
            raise ValueError("kill_reason must be text")
        return AuthorityVersionSnapshot(
            kill_entries=bool(raw_kill),
            kill_epoch=epoch,
            portfolio_version=portfolio,
            bracket_version=bracket,
            health_version=health,
            kill_reason=reason,
        )

    @staticmethod
    def _version(value: object, name: str) -> int:
        if type(value) is not int or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
        return value

    @staticmethod
    def _text(value: object, name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be non-empty text")
        return value.strip()

    @staticmethod
    def fail_closed_snapshot() -> AuthorityVersionSnapshot:
        return AuthorityVersionSnapshot(
            kill_entries=True,
            kill_epoch=0,
            portfolio_version=0,
            bracket_version=_UNAVAILABLE_VERSION,
            health_version=_UNAVAILABLE_VERSION,
            kill_reason=_UNREADABLE_REASON,
        )


__all__ = [
    "AuthorityStoreUnavailable",
    "AuthorityVersionSnapshot",
    "AuthorityVersionStore",
]
