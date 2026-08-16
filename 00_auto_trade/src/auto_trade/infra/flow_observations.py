"""Append-only flow-observation history — the 42i-h ADVERSE/REVERSAL detector input plane.

V3 persisted no OI / taker / funding TIME-SERIES: the coherent-snapshot registry is latest-only and
the effect store holds only execution/shadow rows, so the two P2 flow detectors
(:mod:`auto_trade.manage.flow_facts`) had no rolling distribution to z-score against and stayed
dormant (``flow_reads=None``). This store is that missing producer: one append-only row per symbol
per scan tick — ``{observed_at, open_interest, taker_buy_sell_ratio (+event_time), funding_rate
(+event_time), mark_price}`` captured at the coherent watermark (point-in-time). The
:class:`auto_trade.app.flow_reader.FlowObservationReader` reads a rolling window and derives the
z / percentile / run inputs (research.md §5 "percentile/z 만이 문헌-정합"; a min-n gate returns
``None`` until a real distribution exists, so the detectors abstain until history accrues and then
activate naturally — no fabricated z).

Placement (lead judgment, documented in the slice report): a DEDICATED ``observations.sqlite3`` file,
NOT the effect store's ``runtime.sqlite3`` (execution truth on the manage tick's critical write lock)
NOR the M9 ``learning.sqlite3`` (decision-attribution plane). The flow history has a distinct writer
(the scan lane, ~2s/symbol) and cadence from both; isolating it on its own WAL file means a scan-side
observation append never contends for the execution-truth write lock, and the manage-side read never
blocks a decision-journal write. Same subordinate-plane discipline as the M9 sinks: WAL, a short
connect timeout (fail-soft in ~1s under contention), one connection per writer thread. Writes are idempotent
(``INSERT OR IGNORE`` on ``(symbol, observed_at)``), so a crash-replayed scan tick is a no-op.

Timestamps are stored as REAL epoch seconds (UTC), never ISO strings: epoch comparison is
unambiguous for range/order (no offset-format pitfalls) and is exactly the coordinate the reader's
1h-ago-partner bisect and dedup-by-bucket need.

No order path, no signing — a pure durable observation sink.
"""

from __future__ import annotations

import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from auto_trade.infra.sqlite_conn import SqliteConnectionPool
from auto_trade.observe.health import FUTURE_SKEW_TOLERANCE_SECONDS

# Same subordinate-plane discipline as the M9 sinks (learn/ledger.py, infra/decision_journal.py): the
# flow-observation plane is never on the tick's critical path, so its connect timeout is short and it
# fails soft (~1s) under any residual contention rather than stalling scan or manage.
_CONNECT_TIMEOUT_SECONDS = 1.0

# Binance USD-M funding settlement interval (8h). ``funding_rate`` rides on the premiumIndex ``time``
# (a CONTINUOUS ~now clock, unlike the taker /futures/data ``timestamp`` which is already the 5m bucket
# boundary), so funding is deduped to its 8h SETTLEMENT GRID — floor(event_time / 28800) — not the raw
# event_time. The grid aligns to 00:00/08:00/16:00 UTC (epoch 0 is UTC midnight), matching Binance's
# schedule, so a 30d percentile ranks against the ~90 distinct settlement windows the research pins
# ("0.05%/8h"), never ~86k dense repeats of the same slowly-varying rate.
_FUNDING_SETTLEMENT_GRID_SECONDS = 28800


def _epoch(value: datetime, name: str) -> float:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.timestamp()


@dataclass(frozen=True)
class FlowObservationWindow:
    """Three flow series read from one SQLite WAL snapshot."""

    oi_price: Tuple[Tuple[float, Optional[float], Optional[float]], ...]
    taker: Tuple[Tuple[float, float], ...]
    funding: Tuple[Tuple[float, float], ...]
    oi_available_at: Optional[float] = None
    taker_available_at: Optional[float] = None
    funding_available_at: Optional[float] = None


class SqliteFlowObservationStore:
    """Durable (WAL) append-only flow-observation history: record + windowed reads + retention."""

    def __init__(
        self, path: str | Path, *, connect_timeout: float = _CONNECT_TIMEOUT_SECONDS
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        # Rate-limit state for maybe_prune (production prunes at most once per interval; tests call
        # prune() directly for determinism). Guarded so concurrent scan-executor threads never both
        # trip the interval and double-prune.
        self._prune_lock = threading.Lock()
        self._last_prune_monotonic: Optional[float] = None
        self._pool = SqliteConnectionPool(
            self._path, timeout=self._connect_timeout, name="flow_observations"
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
                CREATE TABLE IF NOT EXISTS flow_observations (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    observed_at REAL NOT NULL,
                    open_interest REAL,
                    mark_price REAL,
                    taker_ratio REAL,
                    taker_event_time REAL,
                    funding_rate REAL,
                    funding_event_time REAL,
                    available_at REAL,
                    UNIQUE (symbol, observed_at)
                );
                """
            )
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(flow_observations)"
                ).fetchall()
            }
            if "available_at" not in columns:
                # Legacy rows stay NULL: their true commit time is unrecoverable and must not be
                # invented as equal to observed_at (which would backdate late inserts).
                connection.execute(
                    "ALTER TABLE flow_observations ADD COLUMN available_at REAL"
                )
            # The UNIQUE(symbol, observed_at) index already serves every (symbol, observed_at)
            # range scan the reader issues, so no additional index is created.

    # -- write ---------------------------------------------------------------

    def record(
        self,
        symbol: str,
        observed_at: datetime,
        *,
        open_interest: Optional[float] = None,
        mark_price: Optional[float] = None,
        taker_ratio: Optional[float] = None,
        taker_event_time: Optional[datetime] = None,
        funding_rate: Optional[float] = None,
        funding_event_time: Optional[datetime] = None,
        available_at: Optional[datetime] = None,
    ) -> bool:
        """Append one point-in-time observation; return True if a new row was inserted.

        Idempotent: a duplicate ``(symbol, observed_at)`` (a crash-replayed scan tick with the same
        coherent watermark) is an ``INSERT OR IGNORE`` no-op and returns False. Each flow field is
        nullable and independent — a tick where only the mark graded VALID stores the mark and leaves
        OI/taker/funding NULL (the reader treats a NULL as "no sample this tick"). A taker/funding
        value is only meaningful with its bucket ``event_time`` (the reader dedups by it), so the
        caller pairs them; a value without its event_time is stored as NULL/NULL.
        """
        normalized = symbol.strip().upper()
        if not normalized:
            raise ValueError("symbol must be non-empty")
        observed_epoch = _epoch(observed_at, "observed_at")
        available_epoch = _epoch(
            observed_at if available_at is None else available_at, "available_at"
        )
        if available_epoch < observed_epoch:
            raise ValueError("available_at must not precede observed_at")
        taker_value, taker_epoch = self._paired(taker_ratio, taker_event_time, "taker_event_time")
        funding_value, funding_epoch = self._paired(
            funding_rate, funding_event_time, "funding_event_time"
        )
        future_boundary = available_epoch + FUTURE_SKEW_TOLERANCE_SECONDS
        if taker_epoch is not None and taker_epoch > future_boundary:
            raise ValueError("taker_event_time exceeds the availability future-skew boundary")
        if funding_epoch is not None and funding_epoch > future_boundary:
            raise ValueError("funding_event_time exceeds the availability future-skew boundary")
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO flow_observations (
                    symbol, observed_at, open_interest, mark_price,
                    taker_ratio, taker_event_time, funding_rate, funding_event_time
                    , available_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized,
                    observed_epoch,
                    _finite_or_none(open_interest),
                    _finite_or_none(mark_price),
                    taker_value,
                    taker_epoch,
                    funding_value,
                    funding_epoch,
                    available_epoch,
                ),
            )
            return cursor.rowcount > 0
        finally:
            connection.close()

    @staticmethod
    def _paired(
        value: Optional[float], event_time: Optional[datetime], name: str
    ) -> Tuple[Optional[float], Optional[float]]:
        """A (value, event_epoch) pair — both None unless the value AND a finite event_time exist."""
        finite = _finite_or_none(value)
        if finite is None or event_time is None:
            return None, None
        return finite, _epoch(event_time, name)

    # -- read (windowed; all bounds inclusive on observed_at, the no-lookahead coordinate) ----

    def read_window_snapshot(
        self,
        symbol: str,
        *,
        oi_since: datetime,
        taker_since: datetime,
        funding_since: datetime,
        as_of: datetime,
    ) -> FlowObservationWindow:
        """Read every factor series under one WAL snapshot and one PIT ceiling.

        Separate connections can observe a writer commit between OI, taker, and funding queries,
        yielding a context that never existed at one instant.  The explicit read transaction pins a
        single WAL end-mark across all three selects; late/future rows remain excluded by ``as_of``.
        """
        normalized = symbol.strip().upper()
        if not normalized:
            raise ValueError("symbol must be non-empty")
        as_of_epoch = _epoch(as_of, "as_of")
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            oi_rows = connection.execute(
                """
                SELECT observed_at, open_interest, mark_price, available_at
                FROM flow_observations
                WHERE symbol = ? AND observed_at >= ? AND observed_at <= ?
                  AND available_at IS NOT NULL AND available_at <= ?
                ORDER BY observed_at ASC
                """,
                (normalized, _epoch(oi_since, "oi_since"), as_of_epoch, as_of_epoch),
            ).fetchall()
            taker_rows = connection.execute(
                """
                SELECT taker_event_time AS event_time, taker_ratio AS value,
                       MAX(available_at) AS available_at
                FROM flow_observations
                WHERE symbol = ?
                  AND observed_at >= ? AND observed_at <= ?
                  AND available_at IS NOT NULL AND available_at <= ?
                  AND taker_ratio IS NOT NULL AND taker_event_time IS NOT NULL
                  AND taker_event_time >= ? AND taker_event_time <= ?
                GROUP BY taker_event_time
                ORDER BY taker_event_time ASC
                """,
                (
                    normalized,
                    _epoch(taker_since, "taker_since"),
                    as_of_epoch,
                    as_of_epoch,
                    _epoch(taker_since, "taker_since"),
                    as_of_epoch + FUTURE_SKEW_TOLERANCE_SECONDS,
                ),
            ).fetchall()
            funding_rows = connection.execute(
                """
                SELECT
                    CAST(funding_event_time / ? AS INTEGER) AS grid,
                    funding_rate AS value,
                    MAX(observed_at) AS obs,
                    available_at AS available_at
                FROM flow_observations
                WHERE symbol = ?
                  AND observed_at >= ? AND observed_at <= ?
                  AND available_at IS NOT NULL AND available_at <= ?
                  AND funding_rate IS NOT NULL AND funding_event_time IS NOT NULL
                  AND funding_event_time >= ? AND funding_event_time <= ?
                GROUP BY grid
                ORDER BY grid ASC
                """,
                (
                    _FUNDING_SETTLEMENT_GRID_SECONDS,
                    normalized,
                    _epoch(funding_since, "funding_since"),
                    as_of_epoch,
                    as_of_epoch,
                    _epoch(funding_since, "funding_since"),
                    as_of_epoch + FUTURE_SKEW_TOLERANCE_SECONDS,
                ),
            ).fetchall()
            connection.execute("COMMIT")
        except Exception:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()
        return FlowObservationWindow(
            oi_price=tuple(
                (row["observed_at"], row["open_interest"], row["mark_price"])
                for row in oi_rows
            ),
            taker=tuple((row["event_time"], row["value"]) for row in taker_rows),
            funding=tuple(
                (float(row["grid"]) * _FUNDING_SETTLEMENT_GRID_SECONDS, row["value"])
                for row in funding_rows
            ),
            oi_available_at=max(
                (row["available_at"] for row in oi_rows), default=None
            ),
            taker_available_at=max(
                (row["available_at"] for row in taker_rows), default=None
            ),
            funding_available_at=max(
                (row["available_at"] for row in funding_rows), default=None
            ),
        )

    def oi_price_samples(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> List[Tuple[float, Optional[float], Optional[float]]]:
        """``(observed_at_epoch, open_interest, mark_price)`` rows in ``[since, as_of]``, ascending.

        One row per scan tick (OI updates every poll, so no bucket dedup applies here). The reader
        derives the 1h-ΔOI rolling z (needs the OI series + a 1h-ago partner per anchor) and the 1h
        price return (needs the mark series) from this single joint window. ``as_of`` is the
        no-lookahead ceiling — never returns an observation recorded after the decision instant.
        """
        rows = self._range(
            symbol,
            since,
            as_of,
            "observed_at, open_interest, mark_price",
            extra="",
        )
        return [(row["observed_at"], row["open_interest"], row["mark_price"]) for row in rows]

    def taker_buckets(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> List[Tuple[float, float]]:
        """Distinct ``(taker_event_time_epoch, taker_ratio)`` 5m buckets in ``[since, as_of]``.

        Deduped by ``taker_event_time`` (the completed-bucket timestamp) so the ~30s scan cadence
        does not over-count a single 5m bucket into a long fake run / a variance-shrunk z: the
        research pins the run at ">=3봉@5m", not ">=3 scan ticks". The bucket value is fixed once its
        5m window settles, so ``GROUP BY taker_event_time`` returns one stable value per bucket.
        """
        return self._bucket_series(symbol, since, as_of, "taker_event_time", "taker_ratio")

    def funding_settlements(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> List[Tuple[float, float]]:
        """Distinct 8h-settlement ``(grid_epoch, funding_rate)`` windows in ``[since, as_of]``.

        Deduped to the 8h settlement GRID (not the continuous funding event_time — see
        :data:`_FUNDING_SETTLEMENT_GRID_SECONDS`), taking the LATEST-observed funding in each window
        (``MAX(observed_at)`` — the reading closest to that settlement) as its representative. So a 30d
        percentile ranks against ~90 distinct settlement windows, and the current (forming) window's
        latest funding is the value being ranked (the last row).
        """
        normalized = symbol.strip().upper()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    CAST(funding_event_time / ? AS INTEGER) AS grid,
                    funding_rate AS value,
                    MAX(observed_at) AS obs
                FROM flow_observations
                WHERE symbol = ?
                  AND observed_at >= ? AND observed_at <= ?
                  AND available_at IS NOT NULL AND available_at <= ?
                  AND funding_rate IS NOT NULL AND funding_event_time IS NOT NULL
                  AND funding_event_time >= ? AND funding_event_time <= ?
                GROUP BY grid
                ORDER BY grid ASC
                """,
                (
                    _FUNDING_SETTLEMENT_GRID_SECONDS,
                    normalized,
                    _epoch(since, "since"),
                    _epoch(as_of, "as_of"),
                    _epoch(as_of, "as_of"),
                    _epoch(since, "since"),
                    _epoch(as_of, "as_of") + FUTURE_SKEW_TOLERANCE_SECONDS,
                ),
            ).fetchall()
        # Representative epoch = the grid window start (grid * 8h); value = the MAX(observed_at) row's
        # funding_rate (SQLite's bare-column-follows-MAX rule).
        return [
            (float(row["grid"]) * _FUNDING_SETTLEMENT_GRID_SECONDS, row["value"]) for row in rows
        ]

    def _bucket_series(
        self, symbol: str, since: datetime, as_of: datetime, time_col: str, value_col: str
    ) -> List[Tuple[float, float]]:
        normalized = symbol.strip().upper()
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT {time_col} AS event_time, {value_col} AS value
                FROM flow_observations
                WHERE symbol = ?
                  AND observed_at >= ? AND observed_at <= ?
                  AND available_at IS NOT NULL AND available_at <= ?
                  AND {value_col} IS NOT NULL AND {time_col} IS NOT NULL
                  AND {time_col} >= ? AND {time_col} <= ?
                GROUP BY {time_col}
                ORDER BY {time_col} ASC
                """,
                (
                    normalized,
                    _epoch(since, "since"),
                    _epoch(as_of, "as_of"),
                    _epoch(as_of, "as_of"),
                    _epoch(since, "since"),
                    _epoch(as_of, "as_of") + FUTURE_SKEW_TOLERANCE_SECONDS,
                ),
            ).fetchall()
        return [(row["event_time"], row["value"]) for row in rows]

    def _range(
        self, symbol: str, since: datetime, as_of: datetime, columns: str, extra: str
    ) -> List[sqlite3.Row]:
        normalized = symbol.strip().upper()
        with self._connect() as connection:
            return connection.execute(
                f"""
                SELECT {columns}
                FROM flow_observations
                WHERE symbol = ? AND observed_at >= ? AND observed_at <= ?
                  AND available_at IS NOT NULL AND available_at <= ? {extra}
                ORDER BY observed_at ASC
                """,
                (
                    normalized,
                    _epoch(since, "since"),
                    _epoch(as_of, "as_of"),
                    _epoch(as_of, "as_of"),
                ),
            ).fetchall()

    # -- retention -----------------------------------------------------------

    def prune(self, before: datetime) -> int:
        """Delete every observation strictly older than ``before``; return rows deleted.

        The only mutation besides append. Retention keeps exactly the reader's rolling-window need
        plus a margin (the 30d funding window dominates), so history never grows unbounded.
        """
        cutoff = _epoch(before, "before")
        connection = self._connect()
        try:
            cursor = connection.execute(
                "DELETE FROM flow_observations WHERE observed_at < ?", (cutoff,)
            )
            return cursor.rowcount
        finally:
            connection.close()

    def maybe_prune(
        self, before: datetime, *, now_monotonic: float, min_interval_seconds: float
    ) -> bool:
        """Rate-limited :meth:`prune` for the scan hot path — prunes at most once per interval.

        Returns True when a prune ran this call. Thread-safe: concurrent scan-executor threads take
        the lock, so only the first past the interval prunes and the rest short-circuit. Fail-soft is
        the caller's job (a prune error must never abort a scan tick).
        """
        with self._prune_lock:
            last = self._last_prune_monotonic
            if last is not None and (now_monotonic - last) < min_interval_seconds:
                return False
            self._last_prune_monotonic = now_monotonic
        self.prune(before)
        return True


def _finite_or_none(value: Optional[float]) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    return numeric


__all__ = ["FlowObservationWindow", "SqliteFlowObservationStore"]
