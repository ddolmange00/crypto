"""Append-only per-symbol observation-summary history — the always-visible observation plane.

The bot recomputes a rich observation layer for EVERY configured symbol every scan tick
(:class:`~auto_trade.observe.models.SymbolSnapshot` = mark, 2-axis regime + overlays, VPVR
volume-profile levels, data health), but V3 persisted none of it: the snapshot is in-memory
ephemeral and only the derived flow series (:mod:`auto_trade.infra.flow_observations`) reached
disk. So a downstream consumer (the dashboard) could show an observation story ONLY for a symbol
that happened to materialize a scenario — a symbol the bot saw, judged, and moved on from left no
trace. This store is that missing producer: one append-only row per symbol per scan tick carrying a
FAITHFUL SUMMARY of what the bot actually observed and judged on — never a re-derivation.

"봇 사고의 거울" discipline (feedback_dashboard_mirror_of_bot): every field stored here is a value
the bot itself computed and carried on the snapshot / level book — the regime label, the overlay
set, the condition ``evidence`` strings VERBATIM (they already embed the ADX / Hurst / ATR%
percentile the classifier derived), the VPVR level coordinates. A consumer quotes these; it does not
re-judge. Nothing here is a new calculation — the scan lane extracts the summary from the snapshot +
level book it already built and hands the primitives in.

Placement (lead judgment, same rationale as :mod:`auto_trade.infra.flow_observations`): a DEDICATED
``observation_snapshots.sqlite3`` file, NOT the effect store's ``runtime.sqlite3`` (execution truth
on the manage tick's critical write lock) NOR ``learning.sqlite3`` (decision attribution). The writer
is the scan lane (~30s cadence, per-symbol executor threads); isolating it on its own WAL file means
an observation append never contends for a trading write lock. Same subordinate-plane discipline as
the flow sink: WAL, a short connect timeout (fail-soft in ~1s under contention), one connection
per writer thread, idempotent ``INSERT OR IGNORE`` on ``(symbol, observed_at)`` so a crash-replayed
scan tick is a no-op.

Timestamps are REAL epoch seconds (UTC), never ISO strings — unambiguous range/order, exactly the
coordinate the "latest per symbol" read needs.

Schema growth is an additive, nullable column + an idempotent ALTER (:meth:`_migrate`): every reader in
the tree selects EXPLICIT columns (``dashboard/crypto_reader``, ``infra/telegram_desk``) or maps by
name, so appending one never disturbs them, and a pre-column row stays valid unrewritten.

Retention: rows are fat (they carry a JSON level summary), so the default window is short (3 days) —
enough for a dashboard to render a recent observation trail without unbounded growth. The dashboard's
primary read is "latest row per symbol", so history depth is a convenience, not a load-bearing need.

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

from auto_trade.infra.sqlite_conn import SqliteConnectionPool

# Same subordinate-plane discipline as the flow sink: the observation plane is never on the tick's
# critical path, so its connect timeout is short and it fails soft (~1s) under any residual
# contention rather than stalling scan.
_CONNECT_TIMEOUT_SECONDS = 1.0


@dataclass(frozen=True)
class ObservationSnapshotConfig:
    """Retention / prune-cadence dials for the observation-summary plane."""

    retention_window_sec: float = 259200.0  # 3 days of the ~30s-cadence per-symbol summaries
    prune_min_interval_sec: float = 3600.0

    def __post_init__(self) -> None:
        for name in ("retention_window_sec", "prune_min_interval_sec"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be a finite positive duration")


@dataclass(frozen=True)
class ObservationSnapshotRow:
    """One persisted observation summary — the typed read contract the dashboard consumes.

    Every field is a value the bot itself computed (mirror discipline): ``mark_price`` is the
    snapshot mark, ``regime`` / ``overlays`` / ``condition_evidence`` are the ``MarketConditionSet``
    verbatim (the evidence strings embed ADX / Hurst / ATR% percentile), ``levels_json`` is the VPVR
    level book summarized. ``observed_at`` is the coherent watermark (point-in-time); ``captured_at``
    is the capture clock.
    """

    symbol: str
    observed_at: datetime
    captured_at: datetime
    frame_id: str
    mark_price: Optional[float]
    data_health: str
    regime: str
    overlays: str
    condition_evidence: str
    condition_revision: int
    level_book_quality: str
    levels_json: str
    # Additive (DC-2): the per-timeframe order-flow facts the snapshot carried, summarized by the scan
    # lane exactly like ``levels_json`` (mirror discipline — the values are ``SymbolSnapshot``'s own
    # ``bar_flow_facts``, never re-derived here). ``None`` = this row predates the column or the
    # producer supplied nothing; a recorded member that is JSON ``null`` = that reading ABSTAINED on
    # this frame (short window / no taker aggregate) — the two stay distinguishable.
    bar_flow_json: Optional[str] = None
    # Additive (S1a): the per-timeframe OHLC range-volatility facts (Garman-Klass / Rogers-Satchell
    # width + the GK percentile) the snapshot carried, summarized by the scan lane on the same mirror
    # contract — the values are ``SymbolSnapshot``'s own ``range_vol_facts``, never re-derived here.
    # Same two-level absence rule as above: ``None`` = predates the column / nothing supplied; a JSON
    # ``null`` member = that reading ABSTAINED on this frame (window shorter than the smoothing
    # period, or no usable prior distribution for the percentile).
    range_vol_json: Optional[str] = None
    # Additive (DC-4, 2026-08-04): the per-timeframe trend direction facts (EMA stack values +
    # ATR-normalized slope) the snapshot carried, summarized by the scan lane on the same mirror
    # contract — the values are ``SymbolSnapshot``'s own ``trend_facts``, never re-derived here.
    # This closes the "computed every scan, persisted nowhere" orphan (grok T1 finding 1): the
    # block's live distribution is unmeasured, and recording it here is the precondition for any
    # future 03/08 consumer. Same two-level absence rule: ``None`` = predates the column / nothing
    # supplied; a JSON ``null`` member = that EMA/slope ABSTAINED on this frame (short window).
    trend_json: Optional[str] = None
    # Additive D3 census input: the spot-index leg from the same premiumIndex response as mark.
    # None means the producer did not supply a valid leg; it is never coerced to zero.
    index_price: Optional[float] = None
    # D6 scheduled depth census. JSON carries the raw symmetric-band notionals, signed imbalance,
    # formula/window version, sequence and receive/freshness coordinates. NULL means the row predates
    # D6; an unusable fetch is a non-NULL typed payload with its reason.
    obi_json: Optional[str] = None
    # Additive (V-1, 2026-09-05): the SHARED per-tick clock the scan lane read ONCE at tick start.
    # ``observed_at`` / ``captured_at`` are per-symbol coordinates — the scan lane reads its clock
    # again inside every symbol's capture (``app/scan._default_clock`` via ``build_symbol_frame``), so
    # two symbols of the SAME tick carry capture instants seconds-to-tens-of-seconds apart. Any
    # cross-symbol read (relative strength, "what did the book look like at once") needs a coordinate
    # that says "these rows are one tick", and no combination of the per-symbol clocks supplies it.
    # NULL = the row predates the column, or the tick clock itself was unreadable.
    tick_as_of: Optional[datetime] = None
    # Additive (V-2, 2026-09-05): the cross-symbol :class:`~auto_trade.observe.market_view.MarketView`
    # THAT WAS IN EFFECT while this frame was captured — i.e. the readings the 04 admission gate was
    # conditioning on at that moment (normally the previous tick's, since this tick's view can only
    # be assembled after every symbol's frame exists). It carries ``inputs_active`` and ``reasons``,
    # so a tick where the readings were UNUSABLE is durably visible with its cause instead of
    # looking identical to a tick where they were fine (§3-O② 조용한 폴백 금지). S07 renamed the
    # flag from ``selection_active``: the three-symbol membership rule it used to gate is gone.
    # NULL = the row predates the column, or no view had been published yet (first tick after boot).
    market_view_json: Optional[str] = None


def _epoch(value: datetime, name: str) -> float:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.timestamp()


def _aware(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


class SqliteObservationSnapshotStore:
    """Durable (WAL) append-only observation-summary history: record + latest reads + retention."""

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
            self._path, timeout=self._connect_timeout, name="observation_snapshots"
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
                CREATE TABLE IF NOT EXISTS observation_snapshots (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    observed_at REAL NOT NULL,
                    captured_at REAL NOT NULL,
                    frame_id TEXT NOT NULL,
                    mark_price REAL,
                    data_health TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    overlays TEXT NOT NULL,
                    condition_evidence TEXT NOT NULL,
                    condition_revision INTEGER NOT NULL,
                    level_book_quality TEXT NOT NULL,
                    levels_json TEXT NOT NULL,
                    bar_flow_json TEXT,
                    range_vol_json TEXT,
                    trend_json TEXT,
                    index_price REAL,
                    obi_json TEXT,
                    tick_as_of REAL,
                    market_view_json TEXT,
                    UNIQUE (symbol, observed_at)
                );
                """
            )
            self._migrate(connection)

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        """Idempotent DDL append for a database created before a column existed.

        ``CREATE TABLE IF NOT EXISTS`` is a no-op on an existing table, so a live 3-day history opened
        by a newer build would otherwise lack ``bar_flow_json`` / ``range_vol_json`` and every append
        would fail. The column-presence guard makes each ALTER safe to re-run (an interrupted
        construction simply re-adds nothing), and every appended column is NULLABLE so existing rows
        stay valid unrewritten — a pre-column row honestly reports "not recorded" rather than a
        fabricated reading. New summary columns are appended to this list, never inserted mid-table.
        """
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(observation_snapshots)").fetchall()
        }
        for column in ("bar_flow_json", "range_vol_json", "trend_json"):
            if column not in columns:
                connection.execute(
                    f"ALTER TABLE observation_snapshots ADD COLUMN {column} TEXT"
                )
        if "index_price" not in columns:
            connection.execute(
                "ALTER TABLE observation_snapshots ADD COLUMN index_price REAL"
            )
        if "obi_json" not in columns:
            connection.execute(
                "ALTER TABLE observation_snapshots ADD COLUMN obi_json TEXT"
            )
        if "tick_as_of" not in columns:
            connection.execute(
                "ALTER TABLE observation_snapshots ADD COLUMN tick_as_of REAL"
            )
        if "market_view_json" not in columns:
            connection.execute(
                "ALTER TABLE observation_snapshots ADD COLUMN market_view_json TEXT"
            )

    # -- write ---------------------------------------------------------------

    def record(
        self,
        symbol: str,
        observed_at: datetime,
        *,
        captured_at: datetime,
        frame_id: str,
        data_health: str,
        regime: str,
        overlays: str,
        condition_evidence: str,
        condition_revision: int,
        level_book_quality: str,
        levels_json: str,
        mark_price: Optional[float] = None,
        bar_flow_json: Optional[str] = None,
        range_vol_json: Optional[str] = None,
        trend_json: Optional[str] = None,
        index_price: Optional[float] = None,
        obi_json: Optional[str] = None,
        tick_as_of: Optional[datetime] = None,
        market_view_json: Optional[str] = None,
    ) -> bool:
        """Append one observation summary; return True if a new row was inserted.

        Idempotent: a duplicate ``(symbol, observed_at)`` (a crash-replayed scan tick with the same
        coherent watermark) is an ``INSERT OR IGNORE`` no-op and returns False. ``mark_price``,
        ``bar_flow_json`` and ``range_vol_json`` are the nullable fields — a symbol whose mark graded
        non-VALID still gets a row (with the health diagnosis explaining why), so the observation plane
        is never blank for a degraded symbol, and a producer that derived no flow / range-vol facts
        records ``NULL`` rather than an empty-but-present summary.
        """
        normalized = symbol.strip().upper()
        if not normalized:
            raise ValueError("symbol must be non-empty")
        frame = frame_id.strip()
        if not frame:
            raise ValueError("frame_id must be non-empty")
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO observation_snapshots (
                    symbol, observed_at, captured_at, frame_id, mark_price, data_health,
                    regime, overlays, condition_evidence, condition_revision,
                    level_book_quality, levels_json, bar_flow_json, range_vol_json,
                    trend_json, index_price, obi_json, tick_as_of, market_view_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized,
                    _epoch(observed_at, "observed_at"),
                    _epoch(captured_at, "captured_at"),
                    frame,
                    _finite_or_none(mark_price),
                    str(data_health),
                    str(regime),
                    str(overlays),
                    str(condition_evidence),
                    int(condition_revision),
                    str(level_book_quality),
                    str(levels_json),
                    None if bar_flow_json is None else str(bar_flow_json),
                    None if range_vol_json is None else str(range_vol_json),
                    None if trend_json is None else str(trend_json),
                    _finite_or_none(index_price),
                    None if obi_json is None else str(obi_json),
                    None if tick_as_of is None else _epoch(tick_as_of, "tick_as_of"),
                    None if market_view_json is None else str(market_view_json),
                ),
            )
            return cursor.rowcount > 0
        finally:
            connection.close()

    # -- read ----------------------------------------------------------------

    def latest(self, symbol: str) -> Optional[ObservationSnapshotRow]:
        """The most recent observation summary for ``symbol`` (highest ``observed_at``), or None."""
        normalized = symbol.strip().upper()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM observation_snapshots
                WHERE symbol = ?
                ORDER BY observed_at DESC
                LIMIT 1
                """,
                (normalized,),
            ).fetchone()
        return _row_to_summary(row) if row is not None else None

    def latest_all(self) -> List[ObservationSnapshotRow]:
        """The most recent summary for every symbol, ascending by symbol (the dashboard grid).

        ``seq`` is a monotonic autoincrement, so ``MAX(seq)`` per symbol is the last-inserted (=
        latest ``observed_at``) row for that symbol — the always-visible current observation.
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM observation_snapshots
                WHERE seq IN (SELECT MAX(seq) FROM observation_snapshots GROUP BY symbol)
                ORDER BY symbol ASC
                """
            ).fetchall()
        return [_row_to_summary(row) for row in rows]

    def marks_after(
        self, symbol: str, after: datetime, *, until: Optional[datetime] = None
    ) -> List[Tuple[datetime, float]]:
        """The observed ``(observed_at, mark_price)`` pairs for ``symbol`` in ``(after, until]``.

        The post-hoc exit-review markout plane (:mod:`auto_trade.learn.exit_review`) reads this: after
        a position closes, its markout is the price CONTINUATION the bot observed AFTER the exit, and
        the only durable per-symbol price series the bot recorded is this observation plane's marks.
        Rows are filtered to ``observed_at`` STRICTLY greater than ``after`` (the close instant — the
        same ``open_time > closed_at`` post-exit exclusion :func:`compute_markout` applies) and, when
        ``until`` is given, at-or-before it (a point-in-time upper bound so a review at ``now`` never
        reads a mark stamped after ``now``). The physical ``captured_at`` clock is bounded by the
        same cut: a late/backfilled mark may keep its market event time, but it cannot appear before
        the process actually knew it. Only rows with a non-NULL ``mark_price`` are returned (a
        degraded-mark row carries no price continuation). Ascending by ``observed_at``.

        This is a pure read of already-observed marks — never a re-derivation. The consumer wraps each
        mark as the close of a post-exit price point; nothing here judges or re-computes anything.
        """
        normalized = symbol.strip().upper()
        lower = _epoch(after, "after")
        upper = None if until is None else _epoch(until, "until")
        with self._connect() as connection:
            if upper is None:
                rows = connection.execute(
                    """
                    SELECT observed_at, mark_price FROM observation_snapshots
                    WHERE symbol = ? AND observed_at > ? AND mark_price IS NOT NULL
                    ORDER BY observed_at ASC
                    """,
                    (normalized, lower),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT observed_at, mark_price FROM observation_snapshots
                    WHERE symbol = ? AND observed_at > ? AND observed_at <= ?
                      AND captured_at <= ?
                      AND mark_price IS NOT NULL
                    ORDER BY observed_at ASC
                    """,
                    (normalized, lower, upper, upper),
                ).fetchall()
        return [(_aware(row["observed_at"]), float(row["mark_price"])) for row in rows]

    def marks_by_tick(
        self,
        symbols: Sequence[str],
        after: datetime,
        *,
        until: datetime,
    ) -> List[Tuple[datetime, str, float]]:
        """``(tick_as_of, symbol, mark_price)`` rows in ``(after, until]``, for a covariance panel.

        S07 (R4 §2-c item 1: "공분산은 동기화된 손익에서 추정하고"). A cross-symbol covariance is
        only legitimate when the readings share a clock, and ``observed_at`` does NOT: the scan lane
        reads its clock once per symbol, so per-symbol capture drifts seconds-to-tens-of-seconds
        inside one tick. ``tick_as_of`` is the tick's own start coordinate — identical for every
        symbol of that tick — so grouping on it is what makes the returns synchronous. Rows whose
        ``tick_as_of`` was never written (pre-column history) are excluded rather than approximated
        by ``observed_at``.

        POINT-IN-TIME HONEST, exactly as :meth:`marks_after`: both the market coordinate
        (``tick_as_of``) and the physical knowledge clock (``captured_at``) are bounded by ``until``,
        so an estimate made at ``now`` can never read a mark the process learned afterwards. This is
        a pure read of already-observed marks — the return series and the covariance are derived by
        the risk layer (``risk/joint_allocation``), never here.

        Ascending by ``(tick_as_of, symbol)`` so the caller's panel is deterministic.
        """
        normalized = sorted({symbol.strip().upper() for symbol in symbols})
        if not normalized:
            return []
        lower = _epoch(after, "after")
        upper = _epoch(until, "until")
        placeholders = ",".join("?" for _ in normalized)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT tick_as_of, symbol, mark_price FROM observation_snapshots
                WHERE symbol IN ({placeholders})
                  AND tick_as_of IS NOT NULL
                  AND tick_as_of > ? AND tick_as_of <= ?
                  AND captured_at <= ?
                  AND mark_price IS NOT NULL
                ORDER BY tick_as_of ASC, symbol ASC
                """,
                (*normalized, lower, upper, upper),
            ).fetchall()
        return [
            (_aware(row["tick_as_of"]), str(row["symbol"]), float(row["mark_price"]))
            for row in rows
        ]

    # -- retention -----------------------------------------------------------

    def prune(self, before: datetime) -> int:
        """Delete every observation strictly older than ``before``; return rows deleted."""
        cutoff = _epoch(before, "before")
        connection = self._connect()
        try:
            cursor = connection.execute(
                "DELETE FROM observation_snapshots WHERE observed_at < ?", (cutoff,)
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


def _row_to_summary(row: sqlite3.Row) -> ObservationSnapshotRow:
    return ObservationSnapshotRow(
        symbol=row["symbol"],
        observed_at=_aware(row["observed_at"]),
        captured_at=_aware(row["captured_at"]),
        frame_id=row["frame_id"],
        mark_price=row["mark_price"],
        data_health=row["data_health"],
        regime=row["regime"],
        overlays=row["overlays"],
        condition_evidence=row["condition_evidence"],
        condition_revision=int(row["condition_revision"]),
        level_book_quality=row["level_book_quality"],
        levels_json=row["levels_json"],
        # Column-presence guard: the store migrates its own database, but this mapper is also handed
        # rows from a hand-built table in tests / an older dump. A missing COLUMN and a NULL value mean
        # the same thing here ("this row carries no flow summary"), so mapping both to None is honest
        # rather than a silent fallback — a recorded summary is never turned into None by this branch.
        bar_flow_json=row["bar_flow_json"] if "bar_flow_json" in row.keys() else None,
        range_vol_json=row["range_vol_json"] if "range_vol_json" in row.keys() else None,
        trend_json=row["trend_json"] if "trend_json" in row.keys() else None,
        index_price=row["index_price"] if "index_price" in row.keys() else None,
        obi_json=row["obi_json"] if "obi_json" in row.keys() else None,
        # Same column-presence guard as the blocks above: a missing COLUMN and a NULL value both
        # mean "this row carries no tick coordinate / no view", so mapping both to None is honest.
        tick_as_of=(
            _aware(row["tick_as_of"])
            if "tick_as_of" in row.keys() and row["tick_as_of"] is not None
            else None
        ),
        market_view_json=(
            row["market_view_json"] if "market_view_json" in row.keys() else None
        ),
    )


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


__all__ = [
    "ObservationSnapshotConfig",
    "ObservationSnapshotRow",
    "SqliteObservationSnapshotStore",
]
