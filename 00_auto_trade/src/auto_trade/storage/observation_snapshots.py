"""Append-only per-symbol observation-summary history — the always-visible observation plane.

The bot recomputes a rich observation layer for EVERY configured symbol every scan tick
(:class:`~auto_trade.market_data.models.SymbolSnapshot` = mark, 2-axis regime + overlays, VPVR
volume-profile levels, data health), but V3 persisted none of it: the snapshot is in-memory
ephemeral and only the derived flow series (:mod:`auto_trade.storage.flow_observations`) reached
disk. So a downstream consumer (the dashboard) could show an observation story ONLY for a symbol
that happened to materialize a scenario — a symbol the bot saw, judged, and moved on from left no
trace. This store persists each distinct observation frame, including same-watermark revisions, as a
FAITHFUL SUMMARY of what the bot actually observed and judged on — never a re-derivation.

"봇 사고의 거울" discipline (feedback_dashboard_mirror_of_bot): every field stored here is a value
the bot itself computed and carried on the snapshot / level book — the regime label, the overlay
set, the condition ``evidence`` strings VERBATIM (they already embed the ADX / Hurst / ATR%
percentile the classifier derived), the VPVR level coordinates. A consumer quotes these; it does not
re-judge. Nothing here is a new calculation — the scan lane extracts the summary from the snapshot +
level book it already built and hands the primitives in.

Placement (lead judgment, same rationale as :mod:`auto_trade.storage.flow_observations`): a DEDICATED
``observation_snapshots.sqlite3`` file, NOT the effect store's ``runtime.sqlite3`` (execution truth
on the manage tick's critical write lock) NOR ``learning.sqlite3`` (decision attribution). The writer
is the scan lane (~30s cadence, per-symbol executor threads); isolating it on its own WAL file means
an observation append never contends for a trading write lock. Same subordinate-plane discipline as
the flow sink: WAL, a short connect timeout (fail-soft in ~1s under contention), one connection
per writer thread, idempotent conflict handling on ``(symbol, observed_at, frame_id)`` so a crash-replayed
scan tick is a no-op.

Timestamps are REAL epoch seconds (UTC), never ISO strings — unambiguous range/order, exactly the
coordinate the "latest per symbol" read needs.

Schema growth preserves legacy column values and nullable metadata. S11 transactionally expands
the identity constraint while retaining explicit sequence values, future columns and auxiliary
indexes/triggers. New rows are visible only after source-COMMIT then a separate visibility seal;
legacy rows retain unknown physical clocks and captured-at fallback.

Retention: rows are fat (they carry a JSON level summary), so the default window is short (3 days) —
enough for a dashboard to render a recent observation trail without unbounded growth. The dashboard's
primary read is "latest row per symbol", so history depth is a convenience, not a load-bearing need.

No order path, no signing — a pure durable observation sink.
"""

from __future__ import annotations

import math
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Generator, List, Optional, Sequence, Tuple
from uuid import uuid4

from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.storage.visibility_clock import attest_visibility_clock
from auto_trade.market_data.models import MarketEvidenceState

# Same subordinate-plane discipline as the flow sink: the observation plane is never on the tick's
# critical path, so its connect timeout is short and it fails soft (~1s) under any residual
# contention rather than stalling scan. READS keep this budget.
_CONNECT_TIMEOUT_SECONDS = 1.0
#: Busy budget the two WRITE paths (:meth:`SqliteObservationSnapshotStore.record` and
#: :meth:`record_market_evidence`) raise themselves to for the duration of the write, restoring the
#: connection's previous value on the way out.
#:
#: WHY it is not the read budget: a read that loses the race returns a stale panel; a write that
#: loses it destroys the observation — the row is the only copy of that symbol's frame and nothing
#: re-captures it. 실측 2026-09-13 19:26~19:38 (부하 25분): ``database is locked`` 6건 = symbol
#: snapshot 6행 **유실**. The scan lane writes from five per-symbol threads at once and each write
#: takes TWO exclusive transactions (the row's ``BEGIN IMMEDIATE`` and then ``_seal_visibility``'s),
#: so a writer waits on its own siblings' fsyncs, which exceed 1 s whenever the disk is contended.
#: 5 s is sized against the SCAN budget (40 s), not the manage tick: this store is only written from
#: the scan lane, and 5 s is an eighth of that lane's own deadline, so a pathological wait still
#: cannot make the lane overrun. It is a BUSY ceiling, not a cost — an uncontended write never waits.
_WRITE_BUSY_TIMEOUT_SECONDS = 5.0
#: One retry after the busy ceiling is exhausted, because the loser of a five-way race is usually
#: a loser by microseconds and the winner's transaction is already gone by the time we are told.
_WRITE_BUSY_RETRIES = 1
_WRITE_BUSY_BACKOFF_SECONDS = 0.05
logger = logging.getLogger(__name__)


def _is_busy(exc: BaseException) -> bool:
    """True for SQLite's two lock refusals, which are the only retryable write failures here."""

    return isinstance(exc, sqlite3.OperationalError) and (
        "locked" in str(exc).lower() or "busy" in str(exc).lower()
    )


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
    # Additive (V-2, 2026-09-05): the cross-symbol :class:`~auto_trade.market_data.market_view.MarketView`
    # THAT WAS IN EFFECT while this frame was captured — i.e. the readings the 04 admission gate was
    # conditioning on at that moment (normally the previous tick's, since this tick's view can only
    # be assembled after every symbol's frame exists). It carries ``inputs_active`` and ``reasons``,
    # so a tick where the readings were UNUSABLE is durably visible with its cause instead of
    # looking identical to a tick where they were fine (§3-O② 조용한 폴백 금지). S07 renamed the
    # flag from ``selection_active``: the three-symbol membership rule it used to gate is gone.
    # NULL = the row predates the column, or no view had been published yet (first tick after boot).
    market_view_json: Optional[str] = None
    # Additive (U4, 2026-09-13): the per-timeframe KINETICS facts (level / velocity /
    # acceleration per measured series, with the horizon policy and normalization window that
    # produced them) the snapshot carried, summarized by the scan lane on the same mirror
    # contract as the three blocks above — the values are ``SymbolSnapshot``'s own
    # ``kinetics_facts``, never re-derived here. This is the durable sample the change-rate
    # distribution needs: nothing consumes it yet, and a percentile/z only means something
    # against a history that exists on disk. Same two-level absence rule: ``None`` = the row
    # predates the column / the producer derived nothing; a JSON ``null`` member = that reading
    # ABSTAINED on this frame, with ``insufficient_history`` naming which requirement was short.
    #
    # PRECEDENCE, stated because it is NOT the same as the other blocks (A3 #11): the three above
    # are pure functions of the hashed candle window, so re-deriving this ``frame_id`` reproduces
    # them exactly. Kinetics is not — it also reads the point-in-time tick history, which is not an
    # input to the frame hash, so a crash-replayed tick re-derives the SAME frame against MORE
    # history and would carry different numbers. The row keeps the FIRST write (the identity
    # conflict is a no-op, see :meth:`SqliteObservationSnapshotStore.record`), i.e. the kinetics the
    # frame was actually judged on at its own decision instant. That is the point-in-time answer and
    # the deliberate choice; widening the identity would instead store both, which is a different
    # (replay-diagnostic) question this plane is not asked. Locked by
    # ``test_a_replayed_frame_keeps_its_original_point_in_time_kinetics``.
    kinetics_json: Optional[str] = None
    condition_witnesses_json: Optional[str] = None
    written_at: Optional[datetime] = None
    visible_at: Optional[datetime] = None


def _epoch(value: datetime, name: str) -> float:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    result = value.timestamp()
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _aware(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


#: How many distinct ``marks_by_tick`` argument shapes keep a cached panel. The live runtime asks
#: for ONE symbol set; the bound only stops a test/replay sweep from retaining many 3-day panels.
_PANEL_CACHE_MAX_KEYS = 2


def _observation_visibility(
    as_of: Optional[datetime], *, has_clocks: bool = True,
) -> tuple[str, tuple]:
    # Legacy NULL/NULL clocks are explicitly unknown: retain captured-at fallback.
    # New written-but-unsealed rows never enter reads, even without a cutoff.
    seal = ("((written_at IS NULL AND visible_at IS NULL) OR visible_at IS NOT NULL)"
            if has_clocks else "1=1")
    if as_of is None:
        return seal, ()
    upper = _epoch(as_of, "as_of")
    clause = seal + " AND observed_at<=? AND captured_at<=?"
    args = (upper, upper)
    if has_clocks:
        clause += " AND (written_at IS NULL OR written_at<=?) AND (visible_at IS NULL OR visible_at<=?)"
        args += (upper, upper)
    return clause, args


@contextmanager
def observation_read_snapshot(
    connection: sqlite3.Connection,
) -> Generator[sqlite3.Cursor, None, None]:
    """Yield a Row cursor pinned to one read snapshot, preserving the caller's transaction.

    SAVEPOINT alone is deferred. Reading sqlite_master before yielding establishes
    the snapshot so schema inspection and later data reads cannot straddle migration.
    Only our savepoint is released/rolled back; an existing outer transaction and
    the connection's row factory remain owned by the caller. Works with mode=ro.
    The yielded cursor belongs to this context and must not be closed by callers.
    """
    cursor = connection.cursor()
    savepoint = "observation_read_" + uuid4().hex
    started = False
    try:
        cursor.row_factory = sqlite3.Row
        cursor.execute(f"SAVEPOINT {savepoint}")
        started = True
        try:
            cursor.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
            yield cursor
        except BaseException:
            cursor.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            raise
        finally:
            if started:
                cursor.execute(f"RELEASE SAVEPOINT {savepoint}")
    finally:
        cursor.close()


def latest_observation_rows(
    connection: sqlite3.Connection, *, symbol: Optional[str] = None,
    as_of: Optional[datetime] = None,
) -> list[sqlite3.Row]:
    """Read latest sealed rows using ONLY the supplied connection (including mode=ro).

    No store construction, migration, write or connection setting is performed.
    Schema and row reads share a dedicated read savepoint; any outer transaction is preserved.
    Legacy schemas without knowledge columns use captured-at fallback. A partially
    migrated clock schema is rejected explicitly, never treated as trusted legacy.
    Returns all original columns as sqlite3.Row without changing the connection's
    row factory, preserving nullable witness/clock fields for downstream consumers.
    """
    with observation_read_snapshot(connection) as cursor:
        columns = {row["name"] for row in cursor.execute("PRAGMA table_info(observation_snapshots)")}
        clocks = {"written_at", "visible_at"} & columns
        if clocks and len(clocks) != 2:
            raise sqlite3.DatabaseError("unsupported partial observation knowledge-clock schema")
        clause, args = _observation_visibility(as_of, has_clocks=bool(clocks))
        if symbol is not None:
            clause += " AND symbol=?"
            args += (symbol.strip().upper(),)
        return cursor.execute(f"""
            WITH ranked AS (
                SELECT seq, ROW_NUMBER() OVER (
                    PARTITION BY symbol ORDER BY observed_at DESC, captured_at DESC, seq DESC
                ) AS revision_rank FROM observation_snapshots WHERE {clause}
            )
            SELECT observation_snapshots.* FROM observation_snapshots
            JOIN ranked ON ranked.seq=observation_snapshots.seq
            WHERE ranked.revision_rank=1 ORDER BY observation_snapshots.symbol
        """, args).fetchall()


def market_evidence_history(
    connection: sqlite3.Connection, *, symbol: str, as_of: datetime, limit: int = 100,
) -> list[dict]:
    """Read a bounded, sealed timeline from an existing (possibly read-only) DB."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("timeline limit must be in [1,1000]")
    cutoff = _epoch(as_of, "as_of")
    with observation_read_snapshot(connection) as cursor:
        if cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='market_evidence_states'").fetchone() is None:
            return []
        rows = cursor.execute("""SELECT * FROM market_evidence_states
            WHERE symbol=? AND as_of<=? AND written_at<=? AND visible_at<=?
            ORDER BY seq DESC LIMIT ?""", (symbol.strip().upper(), cutoff, cutoff, cutoff, limit)).fetchall()
        return [{"transition_id": f"market:{row['symbol']}:{row['seq']}:{row['state_digest']}",
                 "state_digest": row["state_digest"], "previous_state_digest": row["previous_digest"],
                 "reason": row["reason"], "available_at": _aware(row["visible_at"]).isoformat(),
                 "state": json.loads(row["payload_json"])} for row in rows]


class SqliteObservationSnapshotStore:
    """Durable (WAL) append-only observation-summary history: record + latest reads + retention."""

    def __init__(
        self, path: str | Path, *, connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
        knowledge_clock: Optional[Callable[[], datetime]] = None
    ) -> None:
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        # Rate-limit state for maybe_prune (production prunes at most once per interval; tests call
        # prune() directly for determinism). Guarded so concurrent scan-executor threads never both
        # trip the interval and double-prune.
        self._prune_lock = threading.Lock()
        self._last_prune_monotonic: Optional[float] = None
        # Write-contention accounting. ``rows_lost`` counts writes that exhausted the busy budget
        # AND its retry — each one is a symbol frame that no longer exists anywhere, so it is
        # reported rather than merely logged (the scan summary reads the delta).
        self._contention_lock = threading.Lock()
        self._write_retries = 0
        self._rows_lost = 0
        # Revision-keyed covariance-panel reuse (see ``marks_by_tick``). Bounded because one entry
        # holds a whole 3-day panel; the live caller asks for exactly one symbol set.
        self._panel_lock = threading.Lock()
        self._panel_cache: dict = {}
        self._pool = SqliteConnectionPool(
            self._path, timeout=self._connect_timeout, name="observation_snapshots"
        )
        try:
            self._initialize()
            with self._connect() as connection:
                self._seal_visibility(connection)
        except BaseException:
            self.close()
            raise

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        """Close the pooled connections this store opened (teardown; safe to repeat)."""

        self._pool.close()

    @contextmanager
    def _write_budget(self, connection: sqlite3.Connection) -> Generator[None, None, None]:
        """Raise this connection's busy ceiling to the WRITE budget for one operation.

        Scoped rather than global because the handle is POOLED: the very next ``_connect()`` on
        this thread hands the same connection to a reader, and a reader inheriting a 5 s ceiling
        would turn a fail-soft stale panel into a five-second stall. The previous value is read
        back and restored on every exit path, so a reader is indistinguishable from one taken on a
        freshly opened handle (the same contract ``SqliteConnectionPool._restore_pragmas`` keeps
        for ``foreign_keys``).
        """

        previous = connection.execute("PRAGMA busy_timeout").fetchone()[0]
        connection.execute(f"PRAGMA busy_timeout={int(_WRITE_BUSY_TIMEOUT_SECONDS * 1000)}")
        try:
            yield
        finally:
            connection.execute(f"PRAGMA busy_timeout={int(previous)}")

    def _write_with_retry(self, operation: Callable[[], bool], *, lane: str) -> bool:
        """Run one write, retrying ONLY a lock refusal, and count a row that was lost anyway.

        Everything else (a schema error, an ancestry conflict, a clock regression) is a statement
        about the data and is re-raised untouched on the first attempt — retrying those would
        merely repeat the same verdict more slowly.
        """

        for attempt in range(_WRITE_BUSY_RETRIES + 1):
            try:
                return operation()
            except BaseException as exc:
                if not _is_busy(exc) or attempt == _WRITE_BUSY_RETRIES:
                    if _is_busy(exc):
                        with self._contention_lock:
                            self._rows_lost += 1
                        logger.warning(
                            "observation write LOST to lock contention after %.1fs + %d retry "
                            "(lane=%s): %s — this observation has no second copy",
                            _WRITE_BUSY_TIMEOUT_SECONDS, _WRITE_BUSY_RETRIES, lane, exc,
                        )
                    raise
                with self._contention_lock:
                    self._write_retries += 1
                time.sleep(_WRITE_BUSY_BACKOFF_SECONDS * (attempt + 1))
        raise AssertionError("unreachable: the retry loop returns or raises")

    def write_contention(self) -> Tuple[int, int]:
        """``(retries, rows_lost)`` since construction — monotonic, for the scan summary line."""

        with self._contention_lock:
            return self._write_retries, self._rows_lost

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
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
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
                    condition_witnesses_json TEXT,
                    written_at REAL,
                    visible_at REAL,
                    -- Appended LAST, matching the additive ALTER order below, so a freshly created
                    -- database and a migrated one carry identical column ORDER (every read here is
                    -- by name, but a divergence would still bite any positional consumer).
                    kinetics_json TEXT,
                    UNIQUE (symbol, observed_at, frame_id)
                );
                """
            )
            self._migrate(connection)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS market_evidence_states (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    as_of REAL NOT NULL,
                    state_digest TEXT NOT NULL,
                    previous_digest TEXT,
                    reason TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    written_at REAL NOT NULL,
                    visible_at REAL
                )
            """)
            connection.execute("""CREATE INDEX IF NOT EXISTS idx_market_evidence_symbol_seq
                ON market_evidence_states(symbol, seq DESC)""")

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        """Transactional identity migration plus nullable schema growth.

        ``CREATE TABLE IF NOT EXISTS`` is a no-op on an existing table, so a live 3-day history opened
        by a newer build would otherwise lack ``bar_flow_json`` / ``range_vol_json`` and every append
        would fail. The column-presence guard makes each ALTER safe to re-run (an interrupted
        construction simply re-adds nothing), and every appended column is NULLABLE so existing rows
        stay valid unrewritten — a pre-column row honestly reports "not recorded" rather than a
        fabricated reading. New summary columns are appended to this list, never inserted mid-table.
        """
        # Inspect/rebuild before any additive ALTER. Unsupported schemas fail atomically.
        SqliteObservationSnapshotStore._migrate_identity(connection)
        columns = {row["name"] for row in connection.execute(
            "PRAGMA table_info(observation_snapshots)"
        )}
        for column, kind in (
            ("bar_flow_json", "TEXT"), ("range_vol_json", "TEXT"), ("trend_json", "TEXT"),
            ("index_price", "REAL"), ("obi_json", "TEXT"), ("tick_as_of", "REAL"),
            ("market_view_json", "TEXT"), ("condition_witnesses_json", "TEXT"),
            ("written_at", "REAL"), ("visible_at", "REAL"), ("kinetics_json", "TEXT"),
        ):
            if column not in columns:
                connection.execute(f"ALTER TABLE observation_snapshots ADD COLUMN {column} {kind}")
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_observation_snapshots_unsealed
            ON observation_snapshots(visible_at)
            WHERE visible_at IS NULL AND written_at IS NOT NULL
        """)
        # Every per-symbol read here (latest revision, ``marks_after``, ``iter_recent``,
        # ``kinetics_samples``) filters on symbol and orders/ranges on ``observed_at``, but the
        # table carried only its ``seq`` primary key and the UNIQUE(symbol, observed_at, frame_id)
        # index — whose leading column ordering serves the identity lookup, not a range scan over
        # one symbol's watermarks. Live 2026-09-13 evidence: a manage tick logged
        # ``position_marks=1.15s`` of a 2.14s total against ~28k rows. Additive and idempotent, so
        # an existing database gains it on open without a rewrite.
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_observation_snapshots_symbol_observed
            ON observation_snapshots(symbol, observed_at)
        """)
        # ``marks_by_tick`` is the joint-allocation covariance panel: every manage tick that
        # carries a campaign parent (and every entry allocation) reads the WHOLE 3-day panel of
        # every symbol through it. It ranges on (symbol, tick_as_of), ranks on observed_at /
        # captured_at / seq and filters on the two knowledge clocks — every column it touches is
        # in this index, so the read never opens a row. That matters because a row's summaries
        # (levels/flow/kinetics/market-view JSON, ~8 KB) spill into overflow pages and the clock
        # columns sit BEHIND them in the record, so any row-level read pays for the JSON it never
        # uses. Live 2026-09-13 19:06 KST (py-spy, 75 s): 2,037 of 2,223 manage-tick samples were
        # inside this query — 3–4 s CPU per 5 s tick against a 4 s lane budget; the manage worker
        # was killed twice (``worker_critical:manage``). With this index the same read plans as a
        # COVERING INDEX search (~50 ms on the live 27k-row panel). Additive and idempotent.
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_observation_snapshots_symbol_tick_marks
            ON observation_snapshots(symbol, tick_as_of, observed_at, captured_at, seq,
                                     written_at, visible_at, mark_price)
        """)

    @staticmethod
    def _migrate_identity(connection: sqlite3.Connection) -> None:
        table = "observation_snapshots"
        indexes = connection.execute(f"PRAGMA index_list({table})").fetchall()
        old = []
        current = False
        for index in indexes:
            if not index["unique"]:
                continue
            name = index["name"].replace('"', '""')
            keys = tuple(row["name"] for row in connection.execute(f'PRAGMA index_info("{name}")'))
            if keys == ("symbol", "observed_at"):
                old.append(index)
            if keys == ("symbol", "observed_at", "frame_id") and not index["partial"]:
                current = True
        if not old:
            if not current:
                raise ValueError("unsupported observation identity schema")
            return
        sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()[0]
        pattern = r"\bUNIQUE\s*\(\s*symbol\s*,\s*observed_at\s*\)"
        # Match SQL code only, never a future column's literal/default or a comment.
        masked = re.sub(
            r"'(?:(?:'')|[^'])*'|\"(?:(?:\"\")|[^\"])*\"|`[^`]*`|\[[^\]]*\]|--[^\r\n]*|/\*[\s\S]*?\*/",
            lambda match: " " * len(match.group()), sql,
        )
        matches = list(re.finditer(pattern, masked, re.I))
        if len(old) != 1 or old[0]["origin"] != "u" or len(matches) != 1:
            raise ValueError("unsupported legacy observation identity constraint")
        info = connection.execute(f"PRAGMA table_xinfo({table})").fetchall()
        if any(row["hidden"] for row in info):
            raise ValueError("unsupported generated observation column")
        # A table rebuild must not rewrite/cascade foreign objects. Refuse them before DDL.
        objects = connection.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall()
        for obj in objects:
            if obj["type"] == "table":
                name = obj["name"].replace('"', '""')
                refs = connection.execute(f'PRAGMA foreign_key_list("{name}")').fetchall()
                if any(obj["name"] == table or ref["table"].lower() == table for ref in refs):
                    raise ValueError("unsupported observation foreign-key dependency")
            if obj["type"] == "view" and re.search(r"\bobservation_snapshots\b", obj["sql"] or "", re.I):
                raise ValueError("unsupported observation view dependency")
        auxiliary = [obj["sql"] for obj in objects
                     if obj["tbl_name"] == table and obj["type"] in ("index", "trigger") and obj["sql"]]
        sequence = connection.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone()
        match = matches[0]
        replacement = sql[:match.start()] + "UNIQUE (symbol, observed_at, frame_id)" + sql[match.end():]
        replacement, count = re.subn(
            r'^(CREATE\s+TABLE\s+)(?:"observation_snapshots"|observation_snapshots)(?=\s*\()',
            r'\1observation_snapshots_s11_migration', replacement, count=1, flags=re.I,
        )
        if count != 1:
            raise ValueError("unsupported observation CREATE TABLE syntax")
        connection.execute(replacement)
        names = ",".join('"' + row["name"].replace('"', '""') + '"' for row in info)
        connection.execute(f"INSERT INTO observation_snapshots_s11_migration ({names}) SELECT {names} FROM {table}")
        connection.execute(f"DROP TABLE {table}")
        connection.execute(f"ALTER TABLE observation_snapshots_s11_migration RENAME TO {table}")
        for statement in auxiliary:
            connection.execute(statement)
        if sequence is not None:
            connection.execute("UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name=?", (sequence[0], table))

    def _seal_visibility(self, connection: sqlite3.Connection) -> None:
        """Attest already-committed source rows, taking the write fence BEFORE the clock."""
        if connection.in_transaction:
            raise RuntimeError("visibility sealing requires a committed source transaction")
        connection.execute("BEGIN IMMEDIATE")
        try:
            pending = connection.execute("""SELECT 1 FROM observation_snapshots
                WHERE visible_at IS NULL AND written_at IS NOT NULL
                  AND typeof(written_at) IN ('real', 'integer') LIMIT 1""").fetchone()
            if pending is None and connection.execute(
                "SELECT 1 FROM market_evidence_states WHERE visible_at IS NULL LIMIT 1"
            ).fetchone() is None:
                connection.commit()
                return  # An exact retry or reopen must not advance the physical fence.
            sealed = _epoch(self._knowledge_clock(), "knowledge_clock")
            attest_visibility_clock(connection, "observation_snapshots", sealed)
            connection.execute("""
                UPDATE observation_snapshots
                SET visible_at = MAX(?, written_at, captured_at, observed_at)
                WHERE visible_at IS NULL AND written_at IS NOT NULL
                  AND typeof(written_at) IN ('real', 'integer')
            """, (sealed,))
            connection.execute("""
                UPDATE market_evidence_states SET visible_at=MAX(?, written_at, as_of)
                WHERE visible_at IS NULL
            """, (sealed,))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    def _seal_after_commit(self, connection: sqlite3.Connection) -> None:
        try:
            self._seal_visibility(connection)
        except Exception:
            logger.warning("observation committed but visibility remains unsealed", exc_info=True)

    # -- write ---------------------------------------------------------------

    def record_market_evidence(self, state: MarketEvidenceState) -> bool:
        """Append a real state transition; repeated polls do not add confirmations.

        Shares the existing post-COMMIT visibility fence. An unsealed committed
        transition participates in dedup/recovery but remains invisible to readers.

        Runs under the WRITE busy budget with one retry (:data:`_WRITE_BUSY_TIMEOUT_SECONDS`);
        a refusal that survives both is counted as a lost row before it is re-raised.
        """
        return self._write_with_retry(
            lambda: self._record_market_evidence_once(state), lane="market_evidence"
        )

    def _record_market_evidence_once(self, state: MarketEvidenceState) -> bool:
        connection = self._connect()
        try:
            with self._write_budget(connection):
                return self._record_market_evidence_locked(connection, state)
        finally:
            connection.close()

    def _record_market_evidence_locked(
        self, connection: sqlite3.Connection, state: MarketEvidenceState
    ) -> bool:
        try:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute("""SELECT state_digest, as_of FROM market_evidence_states
                WHERE symbol=? ORDER BY seq DESC LIMIT 1""", (state.symbol,)).fetchone()
            as_of = _epoch(state.as_of, "as_of")
            if prior is not None and as_of < prior["as_of"]:
                raise ValueError("market evidence transition is out of order")
            if prior is not None and prior["state_digest"] == state.digest:
                connection.commit()
                self._seal_after_commit(connection)
                return False
            if prior is not None and prior["state_digest"] != state.previous_state_digest:
                raise ValueError("market evidence ancestry conflict")
            written_at = _epoch(self._knowledge_clock(), "knowledge_clock")
            attest_visibility_clock(connection, "observation_snapshots", written_at)
            connection.execute("""INSERT INTO market_evidence_states
                (symbol,as_of,state_digest,previous_digest,reason,payload_json,written_at)
                VALUES (?,?,?,?,?,?,?)""", (
                    state.symbol, as_of, state.digest, state.previous_state_digest,
                    state.transition_reason,
                    json.dumps(state.payload(), sort_keys=True, separators=(",", ":"), allow_nan=False),
                    written_at,
                ))
            connection.commit()
            self._seal_after_commit(connection)
            return True
        except BaseException:
            connection.rollback()
            raise

    def latest_market_evidence(self, symbol: str, *, as_of: datetime) -> Optional[MarketEvidenceState]:
        with self._connect() as connection:
            rows = market_evidence_history(connection, symbol=symbol, as_of=as_of, limit=1)
        return MarketEvidenceState.from_payload(rows[0]["state"]) if rows else None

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
        kinetics_json: Optional[str] = None,
        condition_witnesses_json: Optional[str] = None,
    ) -> bool:
        """Append one observation summary; return True if a new row was inserted.

        Idempotent: a duplicate ``(symbol, observed_at, frame_id)`` (a crash-replayed scan tick with the same
        coherent watermark and frame) is a no-op and returns False. A changed frame appends a revision. ``mark_price``,
        ``bar_flow_json`` and ``range_vol_json`` are the nullable fields — a symbol whose mark graded
        non-VALID still gets a row (with the health diagnosis explaining why), so the observation plane
        is never blank for a degraded symbol, and a producer that derived no flow / range-vol facts
        records ``NULL`` rather than an empty-but-present summary.

        Runs under the WRITE busy budget with one retry (:data:`_WRITE_BUSY_TIMEOUT_SECONDS`).
        A refusal that survives both is counted as a lost row before it is re-raised: this row is
        the only copy of that symbol's frame, and the scan lane that catches the error cannot
        re-capture the instant it described.
        """
        normalized = symbol.strip().upper()
        if not normalized:
            raise ValueError("symbol must be non-empty")
        frame = frame_id.strip()
        if not frame:
            raise ValueError("frame_id must be non-empty")
        arguments = dict(
            captured_at=captured_at, data_health=data_health, regime=regime, overlays=overlays,
            condition_evidence=condition_evidence, condition_revision=condition_revision,
            level_book_quality=level_book_quality, levels_json=levels_json,
            mark_price=mark_price, bar_flow_json=bar_flow_json, range_vol_json=range_vol_json,
            trend_json=trend_json, index_price=index_price, obi_json=obi_json,
            tick_as_of=tick_as_of, market_view_json=market_view_json, kinetics_json=kinetics_json,
            condition_witnesses_json=condition_witnesses_json,
        )
        return self._write_with_retry(
            lambda: self._record_once(normalized, observed_at, frame, arguments),
            lane=f"snapshot:{normalized}",
        )

    def _record_once(
        self, normalized: str, observed_at: datetime, frame: str, arguments: dict,
    ) -> bool:
        connection = self._connect()
        try:
            with self._write_budget(connection):
                return self._record_locked(connection, normalized, observed_at, frame, arguments)
        finally:
            connection.close()

    def _record_locked(
        self, connection: sqlite3.Connection, normalized: str, observed_at: datetime,
        frame: str, arguments: dict,
    ) -> bool:
        captured_at = arguments["captured_at"]
        data_health = arguments["data_health"]
        regime = arguments["regime"]
        overlays = arguments["overlays"]
        condition_evidence = arguments["condition_evidence"]
        condition_revision = arguments["condition_revision"]
        level_book_quality = arguments["level_book_quality"]
        levels_json = arguments["levels_json"]
        mark_price = arguments["mark_price"]
        bar_flow_json = arguments["bar_flow_json"]
        range_vol_json = arguments["range_vol_json"]
        trend_json = arguments["trend_json"]
        index_price = arguments["index_price"]
        obi_json = arguments["obi_json"]
        tick_as_of = arguments["tick_as_of"]
        market_view_json = arguments["market_view_json"]
        kinetics_json = arguments["kinetics_json"]
        condition_witnesses_json = arguments["condition_witnesses_json"]
        try:
            connection.execute("BEGIN IMMEDIATE")
            observed_epoch = _epoch(observed_at, "observed_at")
            if connection.execute(
                "SELECT 1 FROM observation_snapshots WHERE symbol=? AND observed_at=? AND frame_id=?",
                (normalized, observed_epoch, frame),
            ).fetchone() is not None:
                connection.commit()
                self._seal_after_commit(connection)
                return False
            written_at = _epoch(self._knowledge_clock(), "knowledge_clock")
            # Persist the actual observation before any source/event visibility floor.
            # A post-COMMIT clock regression must not make a descendant visible earlier.
            attest_visibility_clock(connection, "observation_snapshots", written_at)
            cursor = connection.execute(
                """
                INSERT INTO observation_snapshots (
                    symbol, observed_at, captured_at, frame_id, mark_price, data_health,
                    regime, overlays, condition_evidence, condition_revision,
                    level_book_quality, levels_json, bar_flow_json, range_vol_json,
                    trend_json, index_price, obi_json, tick_as_of, market_view_json,
                    kinetics_json, condition_witnesses_json, written_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, observed_at, frame_id) DO NOTHING
                """,
                (
                    normalized,
                    observed_epoch,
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
                    None if kinetics_json is None else str(kinetics_json),
                    None if condition_witnesses_json is None else str(condition_witnesses_json),
                    written_at,
                ),
            )
            inserted = cursor.rowcount > 0
            connection.commit()
            self._seal_after_commit(connection)
            return inserted
        except BaseException:
            connection.rollback()
            raise

    # -- read ----------------------------------------------------------------

    def latest(self, symbol: str, *, as_of: Optional[datetime] = None) -> Optional[ObservationSnapshotRow]:
        """Latest sealed revision by watermark, capture, sequence; optional knowledge cut."""
        with self._connect() as connection:
            rows = latest_observation_rows(connection, symbol=symbol, as_of=as_of)
        return _row_to_summary(rows[0]) if rows else None

    def latest_all(self, *, as_of: Optional[datetime] = None) -> List[ObservationSnapshotRow]:
        """Latest sealed revision per symbol; late history cannot replace newer observations."""
        with self._connect() as connection:
            rows = latest_observation_rows(connection, as_of=as_of)
        return [_row_to_summary(row) for row in rows]

    def iter_recent(
        self, symbol: str, *, as_of: datetime, since: datetime,
    ) -> Generator[ObservationSnapshotRow, None, None]:
        """Stream all visible revisions captured in [since, as_of], newest capture first.

        The same snapshot covers the whole scan; batches are 128 rows, with no total
        row cap. Market/capture/write/visibility clocks are bounded before returning
        evidence. Legacy unknown physical clocks retain captured-at fallback.
        Use ``with contextlib.closing(store.iter_recent(...)) as rows`` when breaking
        early so the generator releases its read cursor, savepoint and pooled handle.
        """
        lower = _epoch(since, "since")
        clause, args = _observation_visibility(as_of)
        connection = self._connect()
        try:
            with observation_read_snapshot(connection) as cursor:
                cursor.execute(f"""
                    SELECT * FROM observation_snapshots
                    WHERE symbol=? AND captured_at>=? AND {clause}
                    ORDER BY captured_at DESC, seq DESC
                """, (symbol.strip().upper(), lower, *args))
                while rows := cursor.fetchmany(128):
                    for row in rows:
                        yield _row_to_summary(row)
        finally:
            connection.close()

    def marks_after(
        self, symbol: str, after: datetime, *, until: Optional[datetime] = None,
        observed_until: Optional[datetime] = None,
    ) -> List[Tuple[datetime, float]]:
        """One latest visible revision per watermark in (after, until].

        Filter knowledge clocks BEFORE ranking. A newly abstained mark supersedes an
        older price, so NULL filtering happens AFTER ranking (no resurrection).

        ``until`` is the KNOWLEDGE cut and is unchanged. ``observed_until`` is a separate,
        optional MARKET-time ceiling: a caller reading a closed trade's excursion wants marks up to
        the close, not every mark since, and without this bound it fetched the whole tail and threw
        it away inside Python. Default ``None`` = the previous behaviour exactly.
        """
        clause, args = _observation_visibility(until)
        if observed_until is not None:
            clause += " AND observed_at<=?"
            args += (_epoch(observed_until, "observed_until"),)
        with self._connect() as connection:
            rows = connection.execute(f"""
                SELECT observed_at, mark_price FROM (
                    SELECT seq, observed_at, captured_at, mark_price, ROW_NUMBER() OVER (
                        PARTITION BY observed_at ORDER BY captured_at DESC, seq DESC
                    ) AS revision_rank FROM observation_snapshots
                    WHERE symbol=? AND observed_at>? AND {clause}
                ) WHERE revision_rank=1 AND mark_price IS NOT NULL ORDER BY observed_at
            """, (symbol.strip().upper(), _epoch(after, "after"), *args)).fetchall()
        return [(_aware(row["observed_at"]), float(row["mark_price"])) for row in rows]

    def _panel_revision(self, connection: sqlite3.Connection) -> Tuple[tuple, Optional[float]]:
        """``(revision, newest clock)`` of the whole snapshot table — the panel cache key.

        REVISION, NOT A TTL. ``(row count, MAX(seq), MIN(seq), unsealed count)`` pins the exact row
        set AND its seal state, because those are the only three ways this table changes:

          * INSERT — ``seq`` is ``INTEGER PRIMARY KEY AUTOINCREMENT``, so ``MAX(seq)`` strictly
            increases and can never be reused;
          * DELETE (:meth:`prune`, oldest first) — the count falls and ``MIN(seq)`` rises;
          * SEAL (:meth:`_seal_visibility`) — the only writer of ``visible_at``, and it only ever
            turns NULL into a value, so with no INSERT the unsealed count strictly falls.

        Equal revision therefore PROVES the same rows with the same clocks, not merely "recently
        read". ``newest clock`` is the largest value any filtered column carries, which is what
        lets a LATER knowledge cutoff reuse an EARLIER read: if nothing in the table is newer than
        the cutoff already served, widening the cutoff cannot admit a row.
        """
        row = connection.execute("""
            SELECT COUNT(*), MAX(seq), MIN(seq),
                   SUM(CASE WHEN visible_at IS NULL AND written_at IS NOT NULL THEN 1 ELSE 0 END),
                   MAX(tick_as_of), MAX(observed_at), MAX(captured_at),
                   MAX(written_at), MAX(visible_at)
            FROM observation_snapshots
        """).fetchone()
        clocks = [value for value in tuple(row)[4:] if value is not None]
        return (tuple(row)[:4], max(clocks) if clocks else None)

    def marks_by_tick(
        self, symbols: Sequence[str], after: datetime, *, until: datetime,
        observed_until: Optional[datetime] = None,
    ) -> List[Tuple[datetime, str, float]]:
        """One visible snapshot per symbol/tick, with all clocks filtered before ranking.

        ``observed_until`` is the same optional MARKET-time ceiling :meth:`marks_after` takes and
        has the same default (``None`` = unchanged behaviour); ``until`` remains the knowledge cut.

        REVISION-KEYED REUSE (I1). This is the joint-allocation covariance panel: the gate reads
        the WHOLE 3-day panel of every symbol through it, several times per scan tick and again on
        every manage-lane allocation, and each read costs ~65-97 ms on the live 28k-row store
        against ~2-4 ms for the revision probe (실측 2026-09-14). The cutoffs move by milliseconds
        between those calls, so an argument-keyed cache would never hit; this one is keyed on the
        STORE REVISION and reuses an earlier answer only when the earlier answer is provably the
        same answer:

          * same revision — the identical rows with identical clocks (:meth:`_panel_revision`);
          * ``until`` did not move BACK and nothing in the table is newer than the ``until``
            already served, so every clock predicate evaluates identically under the new cutoff;
          * ``after`` did not move BACK and no served row sits at or below the new ``after``. The
            rank partition is ``(symbol, tick_as_of)``, so raising ``after`` can only DROP whole
            partitions — i.e. exactly the served rows at those coordinates — and the first served
            row carries the smallest ``tick_as_of``.

        Anything else re-reads. No entry is served across a write, a prune or a seal.
        """
        normalized = sorted({symbol.strip().upper() for symbol in symbols})
        if not normalized:
            return []
        clause, args = _observation_visibility(until)
        if observed_until is not None:
            clause += " AND observed_at<=?"
            args += (_epoch(observed_until, "observed_until"),)
        placeholders = ",".join("?" for _ in normalized)
        after_epoch = _epoch(after, "after")
        until_epoch = _epoch(until, "until")
        key = (tuple(normalized), None if observed_until is None else _epoch(observed_until, "observed_until"))
        with self._connect() as connection:
            revision, newest = self._panel_revision(connection)
            with self._panel_lock:
                cached = self._panel_cache.get(key)
            if cached is not None:
                served_revision, served_after, served_until, served = cached
                if (served_revision == revision and newest is not None and newest <= served_until
                        and until_epoch >= served_until and after_epoch >= served_after
                        and (not served or served[0][0].timestamp() > after_epoch)):
                    return list(served)
            rows = connection.execute(f"""
                SELECT tick_as_of, symbol, mark_price FROM (
                    SELECT seq, symbol, tick_as_of, observed_at, captured_at, mark_price,
                           ROW_NUMBER() OVER (
                        PARTITION BY symbol, tick_as_of
                        ORDER BY observed_at DESC, captured_at DESC, seq DESC
                    ) AS revision_rank FROM observation_snapshots
                    WHERE symbol IN ({placeholders}) AND tick_as_of>? AND tick_as_of<=?
                      AND {clause}
                ) WHERE revision_rank=1 AND mark_price IS NOT NULL
                ORDER BY tick_as_of, symbol
            """, (*normalized, after_epoch, until_epoch, *args)).fetchall()
        panel = tuple((_aware(row["tick_as_of"]), str(row["symbol"]), float(row["mark_price"])) for row in rows)
        with self._panel_lock:
            if len(self._panel_cache) >= _PANEL_CACHE_MAX_KEYS and key not in self._panel_cache:
                self._panel_cache.pop(next(iter(self._panel_cache)))
            self._panel_cache[key] = (revision, after_epoch, until_epoch, panel)
        return list(panel)

    def kinetics_samples(
        self, symbol: str, *, since: datetime, as_of: datetime,
    ) -> List[Tuple[float, Optional[float], Optional[float], Optional[float]]]:
        """``(observed_at, mark, index, obi imbalance)`` per visible revision in ``[since, as_of]``.

        The narrow read the U4 change-rate organ needs, and deliberately not
        :meth:`iter_recent`: that streams whole rows including the fat ``levels_json`` summary, and
        pulling a normalization window of them every tick for every symbol would put a real cost on
        an observation plane that must stay off the critical path. Four columns, one per series the
        flow plane has no column for (the basis legs and the depth census), with the SAME
        knowledge-clock filter every other read here applies — a row committed after ``as_of`` is
        invisible however old its watermark.

        The OBI value is quoted from the recorded fact and only when that fact graded USABLE: an
        unusable census is a recorded reason, not a zero imbalance. A malformed blob yields ``None``
        for that row rather than aborting the read — one bad row must not blind a whole window.
        """
        clause, args = _observation_visibility(as_of)
        with self._connect() as connection:
            columns = {row["name"] for row in connection.execute(
                "PRAGMA table_info(observation_snapshots)"
            )}
            obi_column = "obi_json" if "obi_json" in columns else "NULL AS obi_json"
            index_column = "index_price" if "index_price" in columns else "NULL AS index_price"
            rows = connection.execute(f"""
                SELECT observed_at, mark_price, index_price, obi_json FROM (
                    SELECT seq, observed_at, captured_at, mark_price, {index_column}, {obi_column},
                           ROW_NUMBER() OVER (
                        PARTITION BY observed_at ORDER BY captured_at DESC, seq DESC
                    ) AS revision_rank FROM observation_snapshots
                    WHERE symbol=? AND observed_at>=? AND observed_at<=? AND {clause}
                ) WHERE revision_rank=1 ORDER BY observed_at
            """, (
                symbol.strip().upper(), _epoch(since, "since"), _epoch(as_of, "as_of"), *args,
            )).fetchall()
        samples = []
        for row in rows:
            imbalance = None
            blob = row["obi_json"]
            if blob:
                try:
                    fact = json.loads(blob)
                    if isinstance(fact, dict) and fact.get("usable") is True:
                        imbalance = _finite_or_none(fact.get("imbalance"))
                except (ValueError, TypeError):
                    imbalance = None
            samples.append((
                float(row["observed_at"]),
                _finite_or_none(row["mark_price"]),
                _finite_or_none(row["index_price"]),
                imbalance,
            ))
        return samples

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
        condition_witnesses_json=(row["condition_witnesses_json"] if "condition_witnesses_json" in row.keys() else None),
        written_at=(_aware(row["written_at"]) if "written_at" in row.keys() and row["written_at"] is not None else None),
        visible_at=(_aware(row["visible_at"]) if "visible_at" in row.keys() and row["visible_at"] is not None else None),
        market_view_json=(
            row["market_view_json"] if "market_view_json" in row.keys() else None
        ),
        kinetics_json=(row["kinetics_json"] if "kinetics_json" in row.keys() else None),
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
    "latest_observation_rows",
    "observation_read_snapshot",
]
