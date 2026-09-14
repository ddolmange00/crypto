"""Append-only flow-observation history — the 42i-h ADVERSE/REVERSAL detector input plane.

V3 persisted no OI / taker / funding TIME-SERIES: the coherent-snapshot registry is latest-only and
the effect store holds only execution/shadow rows, so the two P2 flow detectors
(:mod:`auto_trade.position.flow_facts`) had no rolling distribution to z-score against and stayed
dormant (``flow_reads=None``). This store is that missing producer: one append-only row per symbol
per scan tick — ``{observed_at, open_interest (+source event_time),
taker_buy_sell_ratio (+event_time), funding_rate (+event_time), mark_price}`` captured at
the coherent watermark (point-in-time). The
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
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.market_data.health import FUTURE_SKEW_TOLERANCE_SECONDS
from auto_trade.market_data.models import LiquidationPrint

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

#: Durable liquidation-print schema generation. Stored per row so a later shape change can be
#: read back distinguishably instead of being inferred from column presence.
_LIQUIDATION_PRINT_SCHEMA_VERSION = 1


def _epoch(value: datetime, name: str) -> float:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.timestamp()


@dataclass(frozen=True)
class FlowObservationWindow:
    """Four source-time flow series read from one SQLite WAL snapshot."""

    oi: Tuple[Tuple[float, float], ...]
    mark: Tuple[Tuple[float, float], ...]
    taker: Tuple[Tuple[float, float], ...]
    funding: Tuple[Tuple[float, float], ...]
    oi_available_at: Optional[float] = None
    mark_available_at: Optional[float] = None
    taker_available_at: Optional[float] = None
    funding_available_at: Optional[float] = None
    funding_current_event_time: Optional[float] = None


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
                    open_interest_event_time REAL,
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
            # U4 청산 프린트 평면. 같은 파일의 두 번째 테이블로 두는 이유: 같은 writer(스캔 레인),
            # 같은 구독-평면 규율(WAL·짧은 timeout·fail-soft)이고, 프린트를 읽는 쪽은 언제나 그
            # 순간의 OI/taker/funding 과 함께 읽는다 — 두 파일로 나누면 한 WAL 스냅샷에서 볼 수
            # 없어 "한 순간에 존재한 적 없는 문맥"이 만들어진다(read_window_snapshot 과 동일 논거).
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS liquidation_prints_v1 (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    event_time_ms INTEGER NOT NULL,
                    received_at REAL NOT NULL,
                    available_at REAL NOT NULL,
                    side TEXT NOT NULL,
                    price REAL NOT NULL,
                    quantity REAL NOT NULL,
                    notional_usdt REAL NOT NULL,
                    order_status TEXT,
                    payload_digest TEXT NOT NULL,
                    schema_version INTEGER NOT NULL,
                    UNIQUE (symbol, event_time_ms, side, price, quantity, payload_digest)
                );
                CREATE INDEX IF NOT EXISTS idx_liquidation_prints_symbol_event
                    ON liquidation_prints_v1(symbol, event_time_ms);
                """
            )
            self._widen_liquidation_identity(connection)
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
            if "open_interest_event_time" not in columns:
                # A legacy OI value's source time is unrecoverable. Keep it NULL so the
                # factor reader excludes it; backfilling observed_at would be the exact
                # stale-VALID re-timestamping this column exists to prevent.
                connection.execute(
                    "ALTER TABLE flow_observations ADD COLUMN open_interest_event_time REAL"
                )
            # The UNIQUE(symbol, observed_at) index already serves every (symbol, observed_at)
            # range scan the reader issues, so no additional index is created.

    @staticmethod
    def _widen_liquidation_identity(connection: sqlite3.Connection) -> None:
        """Rebuild a pre-A3 print table whose UNIQUE omitted ``payload_digest`` (no row lost).

        The first shape keyed a print by ``(symbol, event_time_ms, side, price, quantity)``, which
        merges two DIFFERENT source messages — a ``PARTIALLY_FILLED`` body and the ``FILLED`` body
        that follows it agree on all five and differ only in the text the venue actually sent. The
        five coordinates prove the messages differ; they cannot prove whether they are one economic
        fill reported twice, so the write side preserves every distinct message and that judgment
        moves to an explicit read-side decision.

        Idempotent and additive-in-spirit: every existing row is distinct under the WIDER key, so
        the copy cannot collide or drop anything. A table already carrying the wide key is left
        untouched (this runs on every open).
        """
        indexes = connection.execute("PRAGMA index_list(liquidation_prints_v1)").fetchall()
        for index in indexes:
            if not index["unique"]:
                continue
            name = index["name"].replace('"', '""')
            keys = tuple(
                row["name"] for row in connection.execute(f'PRAGMA index_info("{name}")')
            )
            if keys == ("symbol", "event_time_ms", "side", "price", "quantity"):
                break
        else:
            return
        connection.executescript(
            """
            BEGIN IMMEDIATE;
            ALTER TABLE liquidation_prints_v1 RENAME TO liquidation_prints_v1_narrow;
            CREATE TABLE liquidation_prints_v1 (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                event_time_ms INTEGER NOT NULL,
                received_at REAL NOT NULL,
                available_at REAL NOT NULL,
                side TEXT NOT NULL,
                price REAL NOT NULL,
                quantity REAL NOT NULL,
                notional_usdt REAL NOT NULL,
                order_status TEXT,
                payload_digest TEXT NOT NULL,
                schema_version INTEGER NOT NULL,
                UNIQUE (symbol, event_time_ms, side, price, quantity, payload_digest)
            );
            INSERT INTO liquidation_prints_v1 (
                seq, symbol, event_time_ms, received_at, available_at, side, price, quantity,
                notional_usdt, order_status, payload_digest, schema_version
            ) SELECT seq, symbol, event_time_ms, received_at, available_at, side, price, quantity,
                notional_usdt, order_status, payload_digest, schema_version
              FROM liquidation_prints_v1_narrow;
            DROP TABLE liquidation_prints_v1_narrow;
            CREATE INDEX IF NOT EXISTS idx_liquidation_prints_symbol_event
                ON liquidation_prints_v1(symbol, event_time_ms);
            COMMIT;
            """
        )

    # -- write ---------------------------------------------------------------

    def record(
        self,
        symbol: str,
        observed_at: datetime,
        *,
        open_interest: Optional[float] = None,
        open_interest_event_time: Optional[datetime] = None,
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
        OI/taker/funding NULL (the reader treats a NULL as "no sample this tick"). Every flow value
        is meaningful only with its source ``event_time`` (the reader dedups/ages by it), so the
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
        oi_value, oi_epoch = self._paired(
            open_interest, open_interest_event_time, "open_interest_event_time"
        )
        taker_value, taker_epoch = self._paired(taker_ratio, taker_event_time, "taker_event_time")
        funding_value, funding_epoch = self._paired(
            funding_rate, funding_event_time, "funding_event_time"
        )
        future_boundary = available_epoch + FUTURE_SKEW_TOLERANCE_SECONDS
        if oi_epoch is not None and oi_epoch > future_boundary:
            raise ValueError("open_interest_event_time exceeds the availability future-skew boundary")
        if taker_epoch is not None and taker_epoch > future_boundary:
            raise ValueError("taker_event_time exceeds the availability future-skew boundary")
        if funding_epoch is not None and funding_epoch > future_boundary:
            raise ValueError("funding_event_time exceeds the availability future-skew boundary")
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO flow_observations (
                    symbol, observed_at, open_interest, open_interest_event_time, mark_price,
                    taker_ratio, taker_event_time, funding_rate, funding_event_time
                    , available_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized,
                    observed_epoch,
                    oi_value,
                    oi_epoch,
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
                SELECT open_interest_event_time AS event_time, open_interest AS value,
                       MAX(available_at) AS available_at
                FROM flow_observations
                WHERE symbol = ? AND observed_at >= ? AND observed_at <= ?
                  AND available_at IS NOT NULL AND available_at <= ?
                  AND open_interest IS NOT NULL AND open_interest_event_time IS NOT NULL
                  AND open_interest_event_time >= ? AND open_interest_event_time <= ?
                GROUP BY open_interest_event_time
                ORDER BY open_interest_event_time ASC
                """,
                (
                    normalized,
                    _epoch(oi_since, "oi_since"),
                    as_of_epoch,
                    as_of_epoch,
                    _epoch(oi_since, "oi_since"),
                    as_of_epoch + FUTURE_SKEW_TOLERANCE_SECONDS,
                ),
            ).fetchall()
            mark_rows = connection.execute(
                """
                SELECT observed_at AS event_time, mark_price AS value, available_at
                FROM flow_observations
                WHERE symbol = ? AND observed_at >= ? AND observed_at <= ?
                  AND available_at IS NOT NULL AND available_at <= ?
                  AND mark_price IS NOT NULL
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
            # Apply the actual source cutoff BEFORE choosing a representative for each grid.
            # Flooring first would hide a future source time inside an already-open 8h window.
            # Capture's clock-skew tolerance admits storage, never decision statistics.
            funding_rows = connection.execute(
                """
                SELECT
                    CAST(funding_event_time / ? AS INTEGER) AS grid,
                    funding_rate AS value,
                    funding_event_time AS current_event_time,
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
                    as_of_epoch,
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
            oi=tuple((row["event_time"], row["value"]) for row in oi_rows),
            mark=tuple((row["event_time"], row["value"]) for row in mark_rows),
            taker=tuple((row["event_time"], row["value"]) for row in taker_rows),
            funding=tuple(
                (float(row["grid"]) * _FUNDING_SETTLEMENT_GRID_SECONDS, row["value"])
                for row in funding_rows
            ),
            oi_available_at=max(
                (row["available_at"] for row in oi_rows), default=None
            ),
            mark_available_at=max(
                (row["available_at"] for row in mark_rows), default=None
            ),
            taker_available_at=max(
                (row["available_at"] for row in taker_rows), default=None
            ),
            funding_available_at=max(
                (row["available_at"] for row in funding_rows), default=None
            ),
            funding_current_event_time=(
                funding_rows[-1]["current_event_time"] if funding_rows else None
            ),
        )

    def oi_price_samples(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> List[Tuple[float, Optional[float], Optional[float]]]:
        """Legacy raw ``(observed_at, OI, mark)`` diagnostic rows, ascending.

        Kept for desk/tests that inspect scan writes. Decision factors do not use this method:
        :meth:`read_window_snapshot` exposes OI by its preserved source event time and mark by its
        coherent watermark. ``as_of`` remains the knowledge-time no-lookahead ceiling here.
        """
        rows = self._range(
            symbol,
            since,
            as_of,
            "observed_at, open_interest, mark_price",
            extra="",
        )
        return [(row["observed_at"], row["open_interest"], row["mark_price"]) for row in rows]

    def mark_samples_known_between(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> List[Tuple[datetime, float]]:
        """Valid marks keyed by when the process knew them, under one PIT ceiling.

        ``observed_at`` is the coherent market watermark, while ``available_at`` is the knowledge
        clock.  A macro/crypto relation must pair a macro publication only with a mark whose
        ``available_at`` is no later than that publication; returning the latter explicitly makes
        that invariant impossible for the relation builder to confuse with market event time.
        """
        normalized = symbol.strip().upper()
        lower = _epoch(since, "since")
        upper = _epoch(as_of, "as_of")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT available_at, mark_price
                FROM flow_observations
                WHERE symbol = ?
                  AND observed_at >= ? AND observed_at <= ?
                  AND available_at IS NOT NULL
                  AND available_at >= ? AND available_at <= ?
                  AND mark_price IS NOT NULL
                ORDER BY available_at ASC, seq ASC
                """,
                (normalized, lower, upper, lower, upper),
            ).fetchall()
        return [
            (datetime.fromtimestamp(float(row["available_at"]), tz=timezone.utc), float(row["mark_price"]))
            for row in rows
        ]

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

        Source time is strictly causal before grouping, matching read_window_snapshot; a newer
        captured-but-future row cannot replace the last eligible row in its grid.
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
                    _epoch(as_of, "as_of"),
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

    # -- 청산 프린트 (U4 durable plane) ---------------------------------------

    def record_liquidation_prints(
        self, prints: Sequence[LiquidationPrint], *, available_at: datetime
    ) -> int:
        """Append force-liquidation prints; return how many were NEW rows.

        Idempotent on ``(symbol, event_time_ms, side, price, quantity)`` — the stream can redeliver
        a body across a reconnect, and the collector's own in-memory dedup only covers the retained
        30-minute window, so the durable identity is re-asserted here rather than trusted upstream.
        Two genuinely distinct prints that agree on all five coordinates are indistinguishable at
        the source too (the public stream carries no order id), so collapsing them is the honest
        reading, not a loss.

        ``available_at`` is the WRITER's clock — when this process could durably answer for the
        print — kept separate from each print's own ``received_at`` (when the frame arrived) so a
        point-in-time read can never see a row the decision instant could not have known.
        """
        rows = tuple(prints)
        if not rows:
            return 0
        available_epoch = _epoch(available_at, "available_at")
        payload = []
        for item in rows:
            if not isinstance(item, LiquidationPrint):
                raise ValueError("liquidation prints must be LiquidationPrint")
            received_epoch = _epoch(item.received_at, "received_at")
            if received_epoch > available_epoch + FUTURE_SKEW_TOLERANCE_SECONDS:
                raise ValueError("liquidation print received_at exceeds the availability boundary")
            payload.append(
                (
                    item.symbol,
                    item.event_time_ms,
                    received_epoch,
                    available_epoch,
                    item.side,
                    item.price,
                    item.quantity,
                    item.notional_usdt,
                    item.order_status,
                    item.payload_digest,
                    _LIQUIDATION_PRINT_SCHEMA_VERSION,
                )
            )
        connection = self._connect()
        try:
            cursor = connection.executemany(
                """
                INSERT OR IGNORE INTO liquidation_prints_v1 (
                    symbol, event_time_ms, received_at, available_at, side, price, quantity,
                    notional_usdt, order_status, payload_digest, schema_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
            return cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
        finally:
            connection.close()

    def liquidation_prints(
        self,
        symbol: str,
        *,
        since: datetime,
        until: datetime,
        decision_at: datetime,
    ) -> List[LiquidationPrint]:
        """Prints whose SOURCE time lies in ``[since, until]`` and that were knowable by ``decision_at``.

        Three clocks, all strict: the market window is the print's own ``event_time_ms``, while
        ``decision_at`` bounds BOTH ``available_at`` (the durable commit) and ``received_at`` (the
        frame's arrival). Bounding only the commit was a leak (A3 #10): the writer tolerates a
        receipt slightly ahead of its own commit as normal clock skew, so a row stamped
        ``available_at=T, received_at=T+1s`` was returned to a decision taken at ``T`` — a frame the
        process had not yet received. A row is visible only once every clock on it has passed.

        Each returned row is one distinct SOURCE MESSAGE, not one economic fill: two bodies that
        agree on symbol/time/side/price/quantity and differ elsewhere are both preserved (A3 #4).
        Collapsing them is a judgment a caller makes explicitly, on evidence this plane keeps.

        BOUNDARY CONTRACT. The event clock this plane stores is MILLISECONDS, while callers reason
        in microseconds, so the two bounds round in OPPOSITE directions: ``since`` rounds UP to the
        first whole millisecond at or after it, ``until`` rounds DOWN to the last one at or before
        it. Both comparisons are then inclusive on that grid, and the returned set is exactly
        ``since <= event_time <= until`` with no millisecond smuggled in from outside.

        Rounding ``since`` DOWN was a real defect (A6 #3): the liquidation-estimate evaluator asks
        for ``decision_at + 1µs`` precisely to exclude a print stamped AT the decision instant, and
        truncation put that print straight back in — the evaluator then refused the whole batch,
        which was retried forever because the refused rows are the oldest and the queue is ordered
        oldest-first. The ``round(..., 3)`` is a microsecond-resolution snap so a float ``timestamp``
        one ULP under a whole millisecond cannot push the ceiling a millisecond too far.
        """
        normalized = symbol.strip().upper()
        if not normalized:
            raise ValueError("symbol must be non-empty")
        lower = math.ceil(round(_epoch(since, "since") * 1000, 3))
        upper = math.floor(round(_epoch(until, "until") * 1000, 3))
        cutoff = _epoch(decision_at, "decision_at")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT symbol, event_time_ms, received_at, side, price, quantity,
                       order_status, payload_digest
                FROM liquidation_prints_v1
                WHERE symbol = ? AND event_time_ms >= ? AND event_time_ms <= ?
                  AND available_at IS NOT NULL AND available_at <= ?
                  AND received_at IS NOT NULL AND received_at <= ?
                ORDER BY event_time_ms ASC, seq ASC
                """,
                (normalized, lower, upper, cutoff, cutoff),
            ).fetchall()
        return [
            LiquidationPrint(
                symbol=row["symbol"],
                event_time_ms=int(row["event_time_ms"]),
                received_at=datetime.fromtimestamp(float(row["received_at"]), tz=timezone.utc),
                side=row["side"],
                price=float(row["price"]),
                quantity=float(row["quantity"]),
                payload_digest=row["payload_digest"],
                order_status=row["order_status"],
            )
            for row in rows
        ]

    def funding_snapshot_samples(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> List[Tuple[float, float]]:
        """Distinct ``(premiumIndex event epoch, lastFundingRate)`` samples in ``[since, as_of]``.

        The ESTIMATED funding series, deduplicated by its own continuous source clock — deliberately
        NOT the 8h settlement grid :meth:`funding_settlements` collapses to. The two are different
        facts (a forming estimate vs a realized charge) and the kinetics organ keeps them apart:
        collapsing the estimate onto the settlement grid would erase exactly the intra-window drift
        its velocity is meant to measure.
        """
        return self._bucket_series(symbol, since, as_of, "funding_event_time", "funding_rate")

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
            deleted = cursor.rowcount
            # The print plane shares this retention floor: it is the same subordinate observation
            # plane with the same rolling-window need, so one cutoff keeps the file bounded without
            # a second dial nobody would remember to set. Its own clock is the SOURCE event time.
            connection.execute(
                "DELETE FROM liquidation_prints_v1 WHERE event_time_ms < ?",
                (int(cutoff * 1000),),
            )
            return deleted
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
