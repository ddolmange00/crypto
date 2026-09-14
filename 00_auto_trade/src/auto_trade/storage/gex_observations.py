"""Append-only durable history of dealer gamma-exposure (GEX) observations — record-only.

Placement mirrors ``infra/macro_observations`` / ``infra/news_observations`` discipline: a
DEDICATED ``gex_observations.sqlite3`` file, isolated from execution truth (``runtime.sqlite3``),
the attribution plane (``learning.sqlite3``), and the macro journal. This writer runs on the
SLOWEST cadence in the process (minutes) against an external venue, so isolating it means a
gamma append never contends with a trading lane and an options-feed outage never touches trading.

Each row is one currency's profile at the instant its chain finished being fetched, WITH the venue's
own response-snapshot stamp (``snapshot_at``). ``observed_at`` is the no-lookahead coordinate and is
stamped AFTER the fetch completes, never at the start of the collection cycle — back-dating it to
the cycle start would claim we knew the chain earlier than we did. Reads are ceilinged by
``observed_at <= as_of`` so a replay can never surface a profile recorded after the decision
instant, and ``sign_convention`` is stored on every row so a later slice can re-interpret history
(whose gamma it is) rather than re-collect it.

Retention is wired to the WRITE (rate-limited self-prune), so this plane cannot become the
unbounded append-only table that stalled the bot on 2026-07-25.

A DEAD cycle is STILL recorded (values NULL, ``freshness='DEAD'``): the outage stays auditable
instead of vanishing, which is what separates "we looked and the market is gamma-flat" from "we
could not look".

WAL, a short connect timeout (fail-soft under contention), one connection per thread, and
idempotent ``INSERT OR IGNORE`` on ``(currency, observed_at)``. No order path, no signing — a pure
observation sink.
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from auto_trade.storage.sqlite_conn import SqliteConnectionPool

logger = logging.getLogger(__name__)

_CONNECT_TIMEOUT_SECONDS = 1.0

# Retention. The gamma plane's purpose is a DISTRIBUTION study (is the flip level informative?), so
# it needs months of history, not days — but it must still be bounded, because an unpruned
# append-only table on a 300s cadence is the ``scenario_store`` no-clock-expiry failure again
# (2026-07-25: 24k rows / 124 MB ground the bot to a stall). 180 days × 2 currencies × 288
# rows/day ≈ 104k rows, which is trivial for sqlite and long enough to cover a regime change.
_RETENTION_DAYS = 180.0
# Sweeping on every append would put a DELETE in front of every observation; hourly is far more
# often than needed to hold the ceiling. Mirrors ``news_observations``' self-prune discipline.
_PRUNE_MIN_INTERVAL_SECONDS = 3600.0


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
class GexObservationRow:
    """One persisted gamma profile (read shape). ``None`` values mark a DEAD cycle."""

    observed_at: float  # epoch seconds (UTC) — the no-lookahead coordinate
    currency: str
    spot: Optional[float]
    gex_total: Optional[float]
    gamma_notional_total: Optional[float]
    sign_convention: str
    gamma_flip_level: Optional[float]
    max_pain: Optional[float]
    max_pain_expiry: Optional[float]
    max_pain_open_interest: Optional[float]
    call_wall: Optional[float]
    put_wall: Optional[float]
    walls: Tuple[dict, ...]  # decoded [{strike, call_oi, put_oi, gamma_notional}, …]
    instrument_count: Optional[int]
    expiry_count: Optional[int]
    #: epoch seconds of the venue's RESPONSE SNAPSHOT stamp (see OptionChain.snapshot_at) —
    #: plays the point-in-time-provenance role that ``macro_observations.event_time`` plays,
    #: named for what it actually is rather than for a per-quote time it is not.
    snapshot_at: Optional[float]
    freshness: str


class SqliteGexObservationStore:
    """Durable (WAL) append-only gamma-profile history: record + windowed reads + retention."""

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._prune_lock = threading.Lock()
        self._last_prune_monotonic: Optional[float] = None
        # Injected so the write-wired retention sweep is testable without sleeping an hour.
        self._monotonic = monotonic
        self._pool = SqliteConnectionPool(
            self._path, timeout=self._connect_timeout, name="gex_observations"
        )
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        """Close the pooled connections this store opened (teardown; safe to repeat)."""

        self._pool.close()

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
                CREATE TABLE IF NOT EXISTS gex_observations (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    observed_at REAL NOT NULL,
                    currency TEXT NOT NULL,
                    spot REAL,
                    gex_total REAL,
                    gamma_notional_total REAL,
                    sign_convention TEXT NOT NULL,
                    gamma_flip_level REAL,
                    max_pain REAL,
                    max_pain_expiry REAL,
                    max_pain_open_interest REAL,
                    call_wall REAL,
                    put_wall REAL,
                    walls TEXT NOT NULL,
                    instrument_count INTEGER,
                    expiry_count INTEGER,
                    snapshot_at REAL,
                    freshness TEXT NOT NULL,
                    UNIQUE (currency, observed_at)
                );
                CREATE INDEX IF NOT EXISTS idx_gex_observations_currency_time
                    ON gex_observations (currency, observed_at);
                """
            )

    # -- write ---------------------------------------------------------------

    def record(
        self,
        *,
        observed_at: datetime,
        currency: str,
        sign_convention: str,
        freshness: str,
        spot: Optional[float] = None,
        gex_total: Optional[float] = None,
        gamma_notional_total: Optional[float] = None,
        gamma_flip_level: Optional[float] = None,
        max_pain: Optional[float] = None,
        max_pain_expiry: Optional[datetime] = None,
        max_pain_open_interest: Optional[float] = None,
        call_wall: Optional[float] = None,
        put_wall: Optional[float] = None,
        walls: Sequence[dict] = (),
        instrument_count: Optional[int] = None,
        expiry_count: Optional[int] = None,
        snapshot_at: Optional[datetime] = None,
    ) -> bool:
        """Append one gamma observation; return True if a new row was inserted.

        Idempotent: a duplicate ``(currency, observed_at)`` is an ``INSERT OR IGNORE`` no-op
        (crash-replayed cycle).
        """
        normalized_currency = currency.strip().upper()
        if not normalized_currency:
            raise ValueError("currency must be non-empty")
        convention = str(sign_convention).strip()
        if not convention:
            raise ValueError("sign_convention must be non-empty")
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO gex_observations (
                    observed_at, currency, spot, gex_total, gamma_notional_total,
                    sign_convention, gamma_flip_level, max_pain, max_pain_expiry,
                    max_pain_open_interest, call_wall, put_wall, walls,
                    instrument_count, expiry_count, snapshot_at, freshness
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _epoch(observed_at, "observed_at"),
                    normalized_currency,
                    _finite_or_none(spot),
                    _finite_or_none(gex_total),
                    _finite_or_none(gamma_notional_total),
                    convention,
                    _finite_or_none(gamma_flip_level),
                    _finite_or_none(max_pain),
                    _epoch(max_pain_expiry, "max_pain_expiry")
                    if max_pain_expiry is not None
                    else None,
                    _finite_or_none(max_pain_open_interest),
                    _finite_or_none(call_wall),
                    _finite_or_none(put_wall),
                    json.dumps(list(walls), separators=(",", ":")),
                    int(instrument_count) if instrument_count is not None else None,
                    int(expiry_count) if expiry_count is not None else None,
                    _epoch(snapshot_at, "snapshot_at") if snapshot_at is not None else None,
                    str(freshness),
                ),
            )
            inserted = cursor.rowcount > 0
        finally:
            connection.close()
        # Self-pruning sink (news_observations pattern): retention is wired to the WRITE, so the
        # table cannot grow unbounded just because nobody remembered to schedule a sweep.
        self._self_prune(observed_at)
        return inserted

    def _self_prune(self, observed_at: datetime) -> None:
        """Rate-limited retention sweep. Fail-soft — never blocks or breaks a record."""
        try:
            self.maybe_prune(
                observed_at - timedelta(days=_RETENTION_DAYS),
                now_monotonic=self._monotonic(),
                min_interval_seconds=_PRUNE_MIN_INTERVAL_SECONDS,
            )
        except Exception:  # noqa: BLE001 - retention must never cost an observation
            logger.warning("gex observation retention sweep failed", exc_info=True)

    # -- read (windowed; observed_at is the no-lookahead coordinate) ----------

    def latest_as_of(
        self, as_of: datetime, *, currencies: Optional[Sequence[str]] = None
    ) -> List[GexObservationRow]:
        """The newest row per currency with ``observed_at <= as_of`` (lookahead-ceilinged).

        ONE INDEXED SEEK PER CURRENCY. The original form was a correlated ``MAX`` subquery, which
        SQLite re-evaluates per candidate row — the whole table gets walked on every read, so cost
        grew with RETENTION (180 days x 2 currencies x 288/day ~ 104k rows) while the answer stayed
        two rows. That is the shape that ground the bot to a stall on 2026-07-25
        (``scenario_store`` no-clock-expiry), and this lane is read on the SCAN TICK. The rewrite is
        ``currency = ? AND observed_at <= ? ORDER BY observed_at DESC LIMIT 1`` per currency, which
        ``idx_gex_observations_currency_time`` serves as a seek + backward scan of one entry — cost
        independent of table size.

        ``currencies`` lets a caller that already knows its universe (the scan-lane reader) skip the
        discovery step entirely; ``None`` keeps the original signature's behaviour by discovering
        the distinct currencies first (also index-served, on the leading column).
        """
        ceiling = _epoch(as_of, "as_of")
        # ``with sqlite3.Connection`` is a TRANSACTION context manager, not a closing one — it
        # commits and leaves the handle (and its file descriptor) open. Reads therefore close
        # explicitly, so a long-lived collector cannot leak a descriptor per cycle.
        connection = self._connect()
        try:
            if currencies is None:
                wanted = [
                    str(row["currency"])
                    for row in connection.execute(
                        "SELECT DISTINCT currency FROM gex_observations ORDER BY currency ASC"
                    ).fetchall()
                ]
            else:
                wanted = sorted(
                    {
                        currency.strip().upper()
                        for currency in currencies
                        if currency.strip()
                    }
                )
            rows = []
            for currency in wanted:
                row = connection.execute(
                    """
                    SELECT * FROM gex_observations
                    WHERE currency = ? AND observed_at <= ?
                    ORDER BY observed_at DESC
                    LIMIT 1
                    """,
                    (currency, ceiling),
                ).fetchone()
                if row is not None:
                    rows.append(row)
        finally:
            connection.close()
        return [self._row(row) for row in rows]

    def history(
        self, currency: str, since: datetime, as_of: datetime
    ) -> List[GexObservationRow]:
        """All rows for one currency in ``[since, as_of]``, ascending by ``observed_at``."""
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT * FROM gex_observations
                WHERE currency = ? AND observed_at >= ? AND observed_at <= ?
                ORDER BY observed_at ASC
                """,
                (
                    currency.strip().upper(),
                    _epoch(since, "since"),
                    _epoch(as_of, "as_of"),
                ),
            ).fetchall()
        finally:
            connection.close()
        return [self._row(row) for row in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> GexObservationRow:
        try:
            walls = json.loads(row["walls"])
        except (TypeError, ValueError):
            walls = []
        if not isinstance(walls, list):
            walls = []
        return GexObservationRow(
            observed_at=row["observed_at"],
            currency=row["currency"],
            spot=row["spot"],
            gex_total=row["gex_total"],
            gamma_notional_total=row["gamma_notional_total"],
            sign_convention=row["sign_convention"],
            gamma_flip_level=row["gamma_flip_level"],
            max_pain=row["max_pain"],
            max_pain_expiry=row["max_pain_expiry"],
            max_pain_open_interest=row["max_pain_open_interest"],
            call_wall=row["call_wall"],
            put_wall=row["put_wall"],
            walls=tuple(wall for wall in walls if isinstance(wall, dict)),
            instrument_count=row["instrument_count"],
            expiry_count=row["expiry_count"],
            snapshot_at=row["snapshot_at"],
            freshness=row["freshness"],
        )

    # -- retention -----------------------------------------------------------

    def prune(self, before: datetime) -> int:
        """Delete every observation strictly older than ``before``; return rows deleted."""
        cutoff = _epoch(before, "before")
        connection = self._connect()
        try:
            cursor = connection.execute(
                "DELETE FROM gex_observations WHERE observed_at < ?", (cutoff,)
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


def utc_from_epoch(value: Optional[float]) -> Optional[datetime]:
    """Decode a stored epoch column back to an aware UTC instant (``None`` passes through)."""
    if value is None:
        return None
    return datetime.fromtimestamp(float(value), tz=timezone.utc)


__all__ = ["GexObservationRow", "SqliteGexObservationStore", "utc_from_epoch"]
