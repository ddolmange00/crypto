"""Append-only durable history of O6 macro observations (Stage 1 record-only).

Placement (mirrors ``infra/flow_observations`` discipline): a DEDICATED
``macro_observations.sqlite3`` file, isolated from the effect store's execution-truth write
lock (``runtime.sqlite3``), the M9 attribution plane (``learning.sqlite3``), and the flow
history (``observations.sqlite3``). The macro writer has its OWN slow cadence (minutes, not
the ~2s scan lane) and its OWN external-IO failure modes, so isolating it means a macro
append never contends with any critical lane and a macro-feed outage never touches trading.

Each row is one macro field at one resolve instant, WITH its source ``event_time`` — the
point-in-time coordinate. Reads are ceilinged by ``observed_at <= as_of`` so a replay can
never surface a field recorded after the decision instant (lookahead safety, S0 area), and
``event_time`` is stored alongside so the field's own provenance is auditable.

WAL, a short connect timeout (fail-soft under contention), a fresh connection per op, and
idempotent ``INSERT OR IGNORE`` on ``(kind, symbol, observed_at)`` — same subordinate-plane
discipline as the flow sink. No order path, no signing — a pure observation sink.
"""

from __future__ import annotations

import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional

_CONNECT_TIMEOUT_SECONDS = 1.0


def _epoch(value: datetime, name: str) -> float:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.timestamp()


def _finite_or_none(value: Optional[float]) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    return numeric if math.isfinite(numeric) else None


@dataclass(frozen=True)
class MacroObservationRow:
    """One persisted macro observation (read shape)."""

    observed_at: float  # epoch seconds (UTC) — the no-lookahead coordinate
    kind: str  # "etf" | "fred"
    symbol: str  # SPY / DGS10 / …
    value: Optional[float]
    change_pct: Optional[float]
    prev_close: Optional[float]
    event_time: Optional[float]  # epoch seconds of the SOURCE timestamp
    session_state: str
    freshness: str
    source: str = "legacy_unstamped"
    received_at: Optional[float] = None
    available_at: float = 0.0
    reception_status: str = "delivered"
    coverage: str = "point"
    calculation_version: str = "raw_v1"


class SqliteMacroObservationStore:
    """Durable (WAL) append-only macro-observation history: record + windowed reads + retention."""

    def __init__(
        self, path: str | Path, *, connect_timeout: float = _CONNECT_TIMEOUT_SECONDS
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._prune_lock = threading.Lock()
        self._last_prune_monotonic: Optional[float] = None
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._connect_timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS macro_observations (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    observed_at REAL NOT NULL,
                    kind TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    value REAL,
                    change_pct REAL,
                    prev_close REAL,
                    event_time REAL,
                    session_state TEXT NOT NULL,
                    freshness TEXT NOT NULL,
                    UNIQUE (kind, symbol, observed_at)
                );
                """
            )
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(macro_observations)")
            }
            backfill_available_at = "available_at" not in columns
            additions = {
                "source": "TEXT NOT NULL DEFAULT 'legacy_unstamped'",
                "received_at": "REAL",
                "available_at": "REAL NOT NULL DEFAULT 0",
                "reception_status": "TEXT NOT NULL DEFAULT 'delivered'",
                "coverage": "TEXT NOT NULL DEFAULT 'point'",
                "calculation_version": "TEXT NOT NULL DEFAULT 'raw_v1'",
            }
            for name, declaration in additions.items():
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE macro_observations ADD COLUMN {name} {declaration}"
                    )
            if backfill_available_at:
                connection.execute(
                    "UPDATE macro_observations SET available_at = observed_at "
                    "WHERE available_at = 0"
                )
            # Every read here is "the window [since, as_of] that was knowable at as_of", and the
            # table carried NO index at all, so each one scanned it whole and re-hydrated every
            # matching row. 실측 2026-09-13 (live bot, py-spy 30 s / 459 samples):
            # ``_refresh_macro_relations -> read -> history_all -> _row`` was 106 samples (~23% of
            # the process) and pushed the scan tick past its budget under contention. The two
            # clock columns are the whole WHERE clause, so this plans the range as a search; the
            # projected columns still open the row, which is the part the caller actually needs.
            # Additive and idempotent.
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_macro_observations_clock "
                "ON macro_observations(observed_at, available_at)"
            )

    # -- write ---------------------------------------------------------------

    def record(
        self,
        *,
        observed_at: datetime,
        kind: str,
        symbol: str,
        value: Optional[float],
        event_time: Optional[datetime],
        session_state: str,
        freshness: str,
        change_pct: Optional[float] = None,
        prev_close: Optional[float] = None,
        source: str = "legacy_unstamped",
        received_at: Optional[datetime] = None,
        available_at: Optional[datetime] = None,
        reception_status: str = "delivered",
        coverage: str = "point",
        calculation_version: str = "raw_v1",
    ) -> bool:
        """Append one macro observation; return True if a new row was inserted.

        Idempotent: a duplicate ``(kind, symbol, observed_at)`` is an ``INSERT OR IGNORE``
        no-op (crash-replayed cycle). A DEAD field (no value/event_time) is STILL recorded —
        the freshness column preserves the alert state so the outage is auditable, never
        dropped (the anti-silent-death rule at the storage layer).
        """
        normalized_symbol = symbol.strip().upper()
        if not normalized_symbol:
            raise ValueError("symbol must be non-empty")
        normalized_kind = kind.strip().lower()
        if not normalized_kind:
            raise ValueError("kind must be non-empty")
        observed_epoch = _epoch(observed_at, "observed_at")
        available_epoch = _epoch(
            observed_at if available_at is None else available_at, "available_at"
        )
        received_epoch = _epoch(
            observed_at if received_at is None else received_at, "received_at"
        )
        if available_epoch > observed_epoch:
            raise ValueError("available_at cannot follow observed_at")
        for name, contract_value in (
            ("source", source),
            ("reception_status", reception_status),
            ("coverage", coverage),
            ("calculation_version", calculation_version),
        ):
            if not str(contract_value).strip():
                raise ValueError(f"{name} must be non-empty")
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO macro_observations (
                    observed_at, kind, symbol, value, change_pct, prev_close,
                    event_time, session_state, freshness
                    , source, received_at, available_at, reception_status, coverage,
                    calculation_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    observed_epoch,
                    normalized_kind,
                    normalized_symbol,
                    _finite_or_none(value),
                    _finite_or_none(change_pct),
                    _finite_or_none(prev_close),
                    _epoch(event_time, "event_time") if event_time is not None else None,
                    str(session_state),
                    str(freshness),
                    str(source),
                    received_epoch,
                    available_epoch,
                    str(reception_status),
                    str(coverage),
                    str(calculation_version),
                ),
            )
            return cursor.rowcount > 0
        finally:
            connection.close()

    # -- read (windowed; observed_at is the no-lookahead coordinate) ----------

    def latest_as_of(self, as_of: datetime) -> List[MacroObservationRow]:
        """The newest row per ``(kind, symbol)`` with ``observed_at <= as_of``.

        The ``<= as_of`` ceiling is the lookahead guard: a replay at decision instant
        ``as_of`` never sees a macro observation recorded after it.
        """
        ceiling = _epoch(as_of, "as_of")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT observed_at, kind, symbol, value, change_pct, prev_close,
                       event_time, session_state, freshness, source, received_at,
                       available_at, reception_status, coverage, calculation_version
                FROM macro_observations
                WHERE observed_at <= ? AND available_at <= ?
                  AND observed_at = (
                    SELECT MAX(inner.observed_at) FROM macro_observations AS inner
                    WHERE inner.kind = macro_observations.kind
                      AND inner.symbol = macro_observations.symbol
                      AND inner.observed_at <= ? AND inner.available_at <= ?
                  )
                ORDER BY kind ASC, symbol ASC
                """,
                (ceiling, ceiling, ceiling, ceiling),
            ).fetchall()
        return [self._row(row) for row in rows]

    def history(
        self, kind: str, symbol: str, since: datetime, as_of: datetime
    ) -> List[MacroObservationRow]:
        """All rows for one ``(kind, symbol)`` in ``[since, as_of]``, ascending by observed_at."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT observed_at, kind, symbol, value, change_pct, prev_close,
                       event_time, session_state, freshness, source, received_at,
                       available_at, reception_status, coverage, calculation_version
                FROM macro_observations
                WHERE kind = ? AND symbol = ?
                  AND observed_at >= ? AND observed_at <= ? AND available_at <= ?
                ORDER BY observed_at ASC
                """,
                (
                    kind.strip().lower(),
                    symbol.strip().upper(),
                    _epoch(since, "since"),
                    _epoch(as_of, "as_of"),
                    _epoch(as_of, "as_of"),
                ),
            ).fetchall()
        return [self._row(row) for row in rows]

    def history_all(self, since: datetime, as_of: datetime) -> List[MacroObservationRow]:
        """All macro rows in ``[since, as_of]`` under one point-in-time ceiling.

        N5 relation measurement consumes the cross-asset universe as one frame.  A single query
        keeps every component on the same decision ceiling and avoids one SQLite round-trip per
        optional provider.  Ordering is deterministic for equal collection instants.
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT observed_at, kind, symbol, value, change_pct, prev_close,
                       event_time, session_state, freshness, source, received_at,
                       available_at, reception_status, coverage, calculation_version
                FROM macro_observations
                WHERE observed_at >= ? AND observed_at <= ? AND available_at <= ?
                ORDER BY observed_at ASC, kind ASC, symbol ASC, seq ASC
                """,
                (_epoch(since, "since"), _epoch(as_of, "as_of"), _epoch(as_of, "as_of")),
            ).fetchall()
        return [self._row(row) for row in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> MacroObservationRow:
        return MacroObservationRow(
            observed_at=row["observed_at"],
            kind=row["kind"],
            symbol=row["symbol"],
            value=row["value"],
            change_pct=row["change_pct"],
            prev_close=row["prev_close"],
            event_time=row["event_time"],
            session_state=row["session_state"],
            freshness=row["freshness"],
            source=row["source"],
            received_at=row["received_at"],
            available_at=row["available_at"],
            reception_status=row["reception_status"],
            coverage=row["coverage"],
            calculation_version=row["calculation_version"],
        )

    # -- retention -----------------------------------------------------------

    def prune(self, before: datetime) -> int:
        """Delete every observation strictly older than ``before``; return rows deleted."""
        cutoff = _epoch(before, "before")
        connection = self._connect()
        try:
            cursor = connection.execute(
                "DELETE FROM macro_observations WHERE observed_at < ?", (cutoff,)
            )
            return cursor.rowcount
        finally:
            connection.close()

    def maybe_prune(
        self, before: datetime, *, now_monotonic: float, min_interval_seconds: float
    ) -> bool:
        """Rate-limited :meth:`prune` — prunes at most once per interval (thread-safe)."""
        with self._prune_lock:
            last = self._last_prune_monotonic
            if last is not None and (now_monotonic - last) < min_interval_seconds:
                return False
            self._last_prune_monotonic = now_monotonic
        self.prune(before)
        return True


__all__ = ["MacroObservationRow", "SqliteMacroObservationStore"]
