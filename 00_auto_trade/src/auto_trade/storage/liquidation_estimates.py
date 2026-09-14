"""Durable sealed liquidation-ESTIMATE surfaces plus their post-hoc evaluations.

Two planes, one file:

* ``liquidation_estimates_v1`` — one SEALED surface per symbol per scan tick. Sealing is the
  whole reason this store exists: an estimate that could be rewritten after its horizon closed
  would grade itself, so a row's cells and its assumption payload are append-only and its
  ``visible_at`` is stamped in a SEPARATE transaction after the source COMMIT (the same
  post-commit visibility fence :mod:`auto_trade.storage.observation_snapshots` uses).
* ``liquidation_estimate_evaluations_v1`` — at most one score per ``(estimate, horizon)``,
  written only once that horizon has closed and only from prints the evaluation instant could
  have known.

Placement: a DEDICATED ``liquidation_estimates.sqlite3``, never ``runtime.sqlite3`` (execution
truth on the manage tick's write lock) and never ``learning.sqlite3`` (decision attribution).
Nothing on a decision path reads this file — the surface is observation-only.

No network, no order path, no signing.
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.storage.visibility_clock import attest_visibility_clock
from auto_trade.market_data.liquidation_estimate import (
    ESTIMATE_STATUS_ESTIMATED,
    LiquidationCell,
    LiquidationEstimate,
    LiquidationEstimateEvaluation,
)

logger = logging.getLogger(__name__)

#: Short like every subordinate observation plane: a blocked estimate write fails soft in ~1s
#: rather than holding a scan-executor thread.
_CONNECT_TIMEOUT_SECONDS = 1.0

#: Stored per row so a later shape change reads back distinguishably.
LIQUIDATION_ESTIMATE_SCHEMA_VERSION = 1

#: Visibility-clock scope name (regression-checked under the caller's write fence).
_VISIBILITY_SCOPE = "liquidation_estimates"
#: Same durable fence for the two OTHER physical clocks this store stamps (A6b #4). A failure
#: receipt and an evaluation's availability are knowledge events like any other: a caller that
#: hands back a clock earlier than one already written is a fault, not a late arrival.
_FAILURE_CLOCK_SCOPE = "liquidation_estimate_evaluation_failures"
_EVALUATION_CLOCK_SCOPE = "liquidation_estimate_evaluations"

#: How many times one ``(estimate, horizon)`` may fail to score before it is retired from the due
#: queue. A deterministic failure (a boundary bug, a corrupt cell payload) repeats forever
#: otherwise, and because :meth:`due_evaluations` serves the oldest obligation first it holds the
#: page hostage while newer surfaces are never looked at (A6 #3: two passes, 0 written, 3 waiting).
#: unverified initial — large enough to ride out a transient store error, small enough that a
#: permanent one stops costing work within a few ticks.
_EVALUATION_MAX_ATTEMPTS = 3

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _utc(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def _micros(value: datetime, name: str) -> int:
    delta = _utc(value, name) - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def _instant(value: Optional[int]) -> Optional[datetime]:
    if value is None:
        return None
    return _EPOCH + timedelta(microseconds=int(value))


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _optional_float(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    result = float(value)
    return result if math.isfinite(result) else None


class SqliteLiquidationEstimateStore:
    """Append-only sealed estimate surfaces + one evaluation per (estimate, horizon)."""

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
        knowledge_clock: Optional[Callable[[], datetime]] = None,
        read_only: bool = False,
    ) -> None:
        """``read_only=True`` opens a ``mode=ro`` handle and performs NO constructor side effect.

        WHY it exists (2026-09-13 A6 #6): the Desk instantiated the writable store once per HTTP
        request against the LIVE bot's file, and the constructor is not passive — ``_initialize()``
        runs ``PRAGMA journal_mode=WAL`` + ``BEGIN IMMEDIATE`` + DDL, and ``_seal_visibility()``
        takes a second ``BEGIN IMMEDIATE`` and UPDATEs every unsealed row. A display process was
        therefore stamping the bot's visibility clock and competing for the bot's write lock (실측:
        the Desk's py-spy sample showed ``liquidation_estimates._seal_visibility`` under
        ``do_GET -> observe_extras -> liquidation_estimate_read_model.__init__``). Reads are
        identical in this mode; every write path refuses, and a missing file raises instead of
        being created (same contract as ``SourceAvailabilityStore(read_only=True)``).
        """
        self._path = str(path)
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        self._prune_lock = threading.Lock()
        self._read_only = bool(read_only)
        if self._read_only:
            if not Path(self._path).exists():
                raise FileNotFoundError(f"read-only estimate store requires an existing file: {self._path}")
            self._pool = SqliteConnectionPool(
                Path(self._path).resolve().as_uri() + "?mode=ro", timeout=float(connect_timeout),
                uri=True, name="liquidation_estimates_ro",
            )
            return
        self._pool = SqliteConnectionPool(
            self._path, timeout=float(connect_timeout), name="liquidation_estimates"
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

    def _writable(self) -> None:
        """Refuse a mutation on a read-only handle BEFORE it reaches sqlite's own error."""

        if self._read_only:
            raise ValueError("read-only liquidation estimate store cannot write")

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
            connection.execute("BEGIN IMMEDIATE")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS liquidation_estimates_v1 (
                    estimate_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    decision_at_us INTEGER NOT NULL,
                    available_at_us INTEGER NOT NULL,
                    visible_at_us INTEGER,
                    policy_version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    mark REAL,
                    cell_count INTEGER NOT NULL,
                    total_expected_notional REAL NOT NULL,
                    assumptions_json TEXT NOT NULL,
                    cells_json TEXT NOT NULL,
                    estimate_digest TEXT NOT NULL,
                    schema_version INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_liquidation_estimates_symbol_decision
                    ON liquidation_estimates_v1(symbol, decision_at_us DESC);
                CREATE TABLE IF NOT EXISTS liquidation_estimate_evaluations_v1 (
                    estimate_id TEXT NOT NULL,
                    horizon_seconds INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    evaluated_at_us INTEGER NOT NULL,
                    prints_observed INTEGER NOT NULL,
                    prints_notional REAL NOT NULL,
                    captured_notional REAL NOT NULL,
                    capture_ratio REAL,
                    topk INTEGER NOT NULL,
                    topk_precision REAL,
                    topk_recall REAL,
                    price_err_atr_median REAL,
                    brier REAL,
                    sampling_saturation REAL,
                    denominator_basis TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    PRIMARY KEY (estimate_id, horizon_seconds),
                    FOREIGN KEY (estimate_id) REFERENCES liquidation_estimates_v1(estimate_id)
                );
                CREATE INDEX IF NOT EXISTS idx_liquidation_evaluations_symbol
                    ON liquidation_estimate_evaluations_v1(symbol, evaluated_at_us DESC);
                CREATE TABLE IF NOT EXISTS liquidation_estimate_evaluation_failures_v2 (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    estimate_id TEXT NOT NULL,
                    horizon_seconds INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    recorded_at_us INTEGER NOT NULL,
                    available_at_us INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_liquidation_failures_pair_available
                    ON liquidation_estimate_evaluation_failures_v2(
                        estimate_id, horizon_seconds, available_at_us);
                """
            )
        self._migrate()

    def _migrate(self) -> None:
        """Additive, idempotent migrations for a store that already has rows.

        Two of them, both from A6b #4:

        * ``liquidation_estimate_evaluations_v1.available_at_us`` — the PHYSICAL write clock of a
          score. Without it a score stored at 15:00 carrying ``evaluated_at=13:00`` was visible to
          a 13:00 reader. Rows written before this column existed keep ``NULL``, and the reader
          treats ``NULL`` as "available at ``evaluated_at``" — the best that can be said about a
          row whose write instant was never recorded. That fallback applies ONLY to pre-migration
          rows: every row written from here on carries a real clock.
        * the v1 failure table -> append-only v2 receipts. A v1 row is a COUNTER that was
          overwritten in place, so it could not say when each attempt happened and a time filter
          could not reconstruct it. Each v1 row is replayed as ``attempts`` receipts stamped at
          the only instant it knew (``last_attempt_at_us``) and marked ``legacy_migrated``, which
          preserves the one thing that must survive — a retired pair stays retired — while saying
          plainly that the individual attempt times are not recoverable. The v1 table is then
          dropped so there is no second source of the same fact.
        """
        connection = self._connect()
        try:
            columns = {
                str(row[1])
                for row in connection.execute(
                    "PRAGMA table_info(liquidation_estimate_evaluations_v1)"
                ).fetchall()
            }
            legacy = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND "
                "name='liquidation_estimate_evaluation_failures_v1'"
            ).fetchone()
            if "available_at_us" in columns and legacy is None:
                return
            connection.execute("BEGIN IMMEDIATE")
            try:
                if "available_at_us" not in columns:
                    connection.execute(
                        "ALTER TABLE liquidation_estimate_evaluations_v1 "
                        "ADD COLUMN available_at_us INTEGER"
                    )
                if legacy is not None:
                    rows = connection.execute(
                        "SELECT estimate_id, horizon_seconds, attempts, last_reason, "
                        "last_attempt_at_us FROM liquidation_estimate_evaluation_failures_v1"
                    ).fetchall()
                    for row in rows:
                        for _ in range(max(1, int(row["attempts"]))):
                            connection.execute(
                                """
                                INSERT INTO liquidation_estimate_evaluation_failures_v2 (
                                    estimate_id, horizon_seconds, reason,
                                    recorded_at_us, available_at_us
                                ) VALUES (?,?,?,?,?)
                                """,
                                (
                                    row["estimate_id"],
                                    int(row["horizon_seconds"]),
                                    "legacy_migrated: " + str(row["last_reason"]),
                                    int(row["last_attempt_at_us"]),
                                    int(row["last_attempt_at_us"]),
                                ),
                            )
                    connection.execute(
                        "DROP TABLE liquidation_estimate_evaluation_failures_v1"
                    )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        finally:
            connection.close()

    # -- visibility ----------------------------------------------------------

    def _seal_visibility(self, connection: sqlite3.Connection) -> None:
        """Stamp committed rows visible, taking the write fence BEFORE reading the clock."""
        if connection.in_transaction:
            raise RuntimeError("visibility sealing requires a committed source transaction")
        connection.execute("BEGIN IMMEDIATE")
        try:
            pending = connection.execute(
                "SELECT 1 FROM liquidation_estimates_v1 WHERE visible_at_us IS NULL LIMIT 1"
            ).fetchone()
            if pending is None:
                connection.commit()
                return  # An exact retry or a reopen must not advance the physical fence.
            sealed = self._knowledge_clock()
            attest_visibility_clock(connection, _VISIBILITY_SCOPE, _utc(sealed, "clock").timestamp())
            connection.execute(
                """
                UPDATE liquidation_estimates_v1
                SET visible_at_us = MAX(?, available_at_us, decision_at_us)
                WHERE visible_at_us IS NULL
                """,
                (_micros(sealed, "knowledge_clock"),),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    # -- write ---------------------------------------------------------------

    def record(
        self, estimate: LiquidationEstimate, *, available_at: datetime
    ) -> str:
        """Append one sealed surface; return its ``estimate_id``.

        Idempotent on the content identity: the same surface presented twice (a replayed tick)
        collapses to one row rather than duplicating the denominator an evaluation later reads.
        ``available_at`` is the WRITER's clock — when this process could durably answer for the
        surface — and is kept apart from ``decision_at`` (what the surface claims to describe)
        so a point-in-time reader can never see a row the decision instant could not have.
        """
        self._writable()
        if not isinstance(estimate, LiquidationEstimate):
            raise ValueError("estimate must be a LiquidationEstimate")
        sealed_at = _utc(available_at, "available_at")
        if sealed_at < estimate.decision_at:
            raise ValueError("availability precedes the estimate's decision instant")
        estimate_id = estimate.estimate_digest
        payload = estimate.payload()
        connection = self._connect()
        try:
            try:
                connection.execute("BEGIN IMMEDIATE")
                self._insert(connection, estimate, estimate_id, sealed_at)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            # Separate transaction, after the source COMMIT: a failed seal leaves an invisible,
            # retryable row rather than a row that claims a visibility it never had.
            try:
                self._seal_visibility(connection)
            except Exception:
                logger.warning("estimate committed but visibility remains unsealed", exc_info=True)
        finally:
            connection.close()
        return estimate_id

    @staticmethod
    def _insert(
        connection: sqlite3.Connection,
        estimate: LiquidationEstimate,
        estimate_id: str,
        sealed_at: datetime,
    ) -> None:
        payload = estimate.payload()
        connection.execute(
            """
            INSERT OR IGNORE INTO liquidation_estimates_v1 (
                estimate_id, symbol, decision_at_us, available_at_us, visible_at_us,
                policy_version, status, reason, mark, cell_count, total_expected_notional,
                assumptions_json, cells_json, estimate_digest, schema_version
            ) VALUES (?,?,?,?,NULL,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                estimate_id,
                estimate.symbol,
                _micros(estimate.decision_at, "decision_at"),
                _micros(sealed_at, "available_at"),
                estimate.policy_version,
                estimate.status,
                estimate.reason,
                estimate.mark,
                len(estimate.cells),
                estimate.total_expected_notional,
                _json(payload["assumptions"]),
                _json(payload["cells"]),
                estimate_id,
                LIQUIDATION_ESTIMATE_SCHEMA_VERSION,
            ),
        )

    def record_evaluation(self, evaluation: LiquidationEstimateEvaluation) -> bool:
        """Write one score for ``(estimate, horizon)``; return False if it was already scored.

        Re-scoring is refused rather than overwritten. A second pass would run over a LONGER
        print history than the first (later rows keep arriving with earlier event times), so an
        overwrite would quietly replace a point-in-time score with a hindsight one.

        TWO clocks are checked, not one (A6 #5). The horizon must have closed — and the estimate
        must already have been KNOWABLE at the instant the score claims. Checking only the horizon
        let a surface decided at 12:00 but sealed visible at 14:00 be scored at 13:00: ``latest``
        correctly reported nothing at 13:00 while ``evaluations`` handed back a score for a row
        the reader could not yet see. A score cannot exist before its own subject does.
        """
        self._writable()
        if not isinstance(evaluation, LiquidationEstimateEvaluation):
            raise ValueError("evaluation must be a LiquidationEstimateEvaluation")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT decision_at_us, visible_at_us FROM liquidation_estimates_v1 WHERE estimate_id=?",
                (evaluation.estimate_digest,),
            ).fetchone()
            if row is None:
                raise ValueError("cannot evaluate an estimate that was never recorded")
            horizon_end = _instant(int(row["decision_at_us"])) + timedelta(
                seconds=evaluation.horizon_seconds
            )
            if evaluation.evaluated_at < horizon_end:
                raise ValueError("evaluation precedes the horizon it claims to score")
            if row["visible_at_us"] is None:
                raise ValueError("cannot score an estimate whose visibility is still unsealed")
            if _micros(evaluation.evaluated_at, "evaluated_at") < int(row["visible_at_us"]):
                raise ValueError("evaluation precedes the instant its estimate became knowable")
            # The PHYSICAL write clock (A6b #4). ``evaluated_at`` is the instant the score CLAIMS
            # to speak for; this is when the process could first answer for it. Floored at
            # ``evaluated_at`` so a row never predates the fact it records, and fenced so a
            # backwards clock is a fault rather than a silently retro-dated score.
            observed = _utc(self._knowledge_clock(), "knowledge_clock")
            attest_visibility_clock(connection, _EVALUATION_CLOCK_SCOPE, observed.timestamp())
            available_at_us = max(
                _micros(observed, "knowledge_clock"),
                _micros(evaluation.evaluated_at, "evaluated_at"),
            )
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO liquidation_estimate_evaluations_v1 (
                    estimate_id, horizon_seconds, symbol, evaluated_at_us, available_at_us,
                    prints_observed,
                    prints_notional, captured_notional, capture_ratio, topk, topk_precision,
                    topk_recall, price_err_atr_median, brier, sampling_saturation,
                    denominator_basis, metrics_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    evaluation.estimate_digest,
                    int(evaluation.horizon_seconds),
                    evaluation.symbol,
                    _micros(evaluation.evaluated_at, "evaluated_at"),
                    available_at_us,
                    int(evaluation.prints_observed),
                    float(evaluation.prints_notional),
                    float(evaluation.captured_notional),
                    _optional_float(evaluation.capture_ratio),
                    int(evaluation.topk),
                    _optional_float(evaluation.topk_precision),
                    _optional_float(evaluation.topk_recall),
                    _optional_float(evaluation.price_err_atr_median),
                    _optional_float(evaluation.brier),
                    _optional_float(evaluation.sampling_saturation),
                    evaluation.denominator_basis,
                    _json(evaluation.payload()),
                ),
            )
            written = bool(cursor.rowcount and cursor.rowcount > 0)
            # The failure receipts are NOT rewritten here. U5b deleted them on success, which is
            # exactly the in-place mutation A6b #4 rejected: a past attempt is a fact, and a
            # later success does not un-happen it. A pair that has a score leaves the queue on
            # its own (``v.estimate_id IS NULL`` stops matching), and
            # :meth:`evaluation_failure` reports ``scored`` beside the attempt count so a reader
            # can tell "retired and still broken" from "retired, then fixed and scored".
            connection.commit()
            return written
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def record_evaluation_failure(
        self, estimate_id: str, horizon_seconds: int, *, reason: str, at: datetime
    ) -> int:
        """Append one failed-attempt RECEIPT; return how many failures are now on record.

        The durable terminus behind :data:`_EVALUATION_MAX_ATTEMPTS`. Without it a failure is a
        log line, and a log line cannot stop the same row from being handed back on the next tick
        forever — which is exactly how a boundary bug turned into a permanently stalled queue
        (A6 #3). The reason is stored verbatim so a retired pair says WHY it was retired.

        APPEND-ONLY, WITH ITS OWN CLOCK (A6b #4). U5b kept a counter and overwrote it in place,
        which made the ledger lie about the past in two directions: a 13:00 reader saw the
        failures of 15:00 (the queue "had" 0 pending at an instant where it had 1), and a caller
        could hand back an 11:00 timestamp and rewrite the record backwards. Each attempt is now
        its own row carrying ``recorded_at`` (the instant the attempt claims) and ``available_at``
        (the physical write clock, floored at ``recorded_at``), and the write clock is fenced
        against regression by the same durable attestation the visibility seal uses. A time
        filter can therefore reconstruct the queue as it stood at any past instant, which a
        counter never could.
        """
        self._writable()
        if isinstance(horizon_seconds, bool) or not isinstance(horizon_seconds, int):
            raise ValueError("horizon_seconds must be an integer")
        text = str(reason).strip() or "unspecified"
        moment = _micros(at, "at")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            observed = _utc(self._knowledge_clock(), "knowledge_clock")
            attest_visibility_clock(connection, _FAILURE_CLOCK_SCOPE, observed.timestamp())
            available_at_us = max(_micros(observed, "knowledge_clock"), moment)
            connection.execute(
                """
                INSERT INTO liquidation_estimate_evaluation_failures_v2 (
                    estimate_id, horizon_seconds, reason, recorded_at_us, available_at_us
                ) VALUES (?,?,?,?,?)
                """,
                (str(estimate_id), int(horizon_seconds), text, moment, available_at_us),
            )
            row = connection.execute(
                "SELECT COUNT(*) AS attempts FROM liquidation_estimate_evaluation_failures_v2 "
                "WHERE estimate_id=? AND horizon_seconds=?",
                (str(estimate_id), int(horizon_seconds)),
            ).fetchone()
            attempts = int(row["attempts"])
            connection.commit()
            if attempts >= _EVALUATION_MAX_ATTEMPTS:
                logger.warning(
                    "liquidation estimate score retired after %d attempts estimate=%s horizon=%ds "
                    "reason=%s",
                    attempts, estimate_id, int(horizon_seconds), text,
                )
            return attempts
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    # -- read ----------------------------------------------------------------

    def evaluation_failure(
        self, estimate_id: str, horizon_seconds: int, *, as_of: Optional[datetime] = None
    ) -> Optional[dict]:
        """The failure ledger for one ``(estimate, horizon)``, or None when it never failed.

        ``as_of`` is a KNOWLEDGE ceiling over the receipts' ``available_at``: it answers "what did
        this ledger say at that instant", which is the question a counter could not answer at all
        (A6b #4). Omitted, it reports everything on record. ``scored`` says whether the pair
        eventually got a score, so a retired-then-fixed pair is distinguishable from a retired-
        and-still-broken one without the ledger ever being rewritten.
        """
        ceiling = None if as_of is None else _micros(as_of, "as_of")
        with self._connect() as connection:
            if ceiling is None:
                rows = connection.execute(
                    "SELECT reason, recorded_at_us, available_at_us "
                    "FROM liquidation_estimate_evaluation_failures_v2 "
                    "WHERE estimate_id=? AND horizon_seconds=? ORDER BY seq ASC",
                    (str(estimate_id), int(horizon_seconds)),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT reason, recorded_at_us, available_at_us "
                    "FROM liquidation_estimate_evaluation_failures_v2 "
                    "WHERE estimate_id=? AND horizon_seconds=? AND available_at_us<=? "
                    "ORDER BY seq ASC",
                    (str(estimate_id), int(horizon_seconds), ceiling),
                ).fetchall()
            scored = connection.execute(
                "SELECT 1 FROM liquidation_estimate_evaluations_v1 "
                "WHERE estimate_id=? AND horizon_seconds=?",
                (str(estimate_id), int(horizon_seconds)),
            ).fetchone()
        if not rows:
            return None
        last = rows[-1]
        return {
            "attempts": len(rows),
            "last_reason": last["reason"],
            "last_attempt_at": _instant(int(last["recorded_at_us"])),
            "last_available_at": _instant(int(last["available_at_us"])),
            "retired": len(rows) >= _EVALUATION_MAX_ATTEMPTS,
            "scored": scored is not None,
        }

    def latest(self, symbol: str, *, as_of: datetime) -> Optional[dict]:
        """The newest SEALED surface for ``symbol`` knowable at ``as_of`` (or None)."""
        rows = self.recent(symbol, as_of=as_of, limit=1)
        return rows[0] if rows else None

    def recent(self, symbol: str, *, as_of: datetime, limit: int = 24) -> List[dict]:
        """Sealed surfaces for ``symbol``, newest first, under one knowledge ceiling.

        ``visible_at_us <= as_of`` is the no-lookahead gate: a row committed after the read
        instant stays invisible however old the surface it describes is.
        """
        normalized = symbol.strip().upper()
        if not normalized:
            raise ValueError("symbol must be non-empty")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        ceiling = _micros(as_of, "as_of")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM liquidation_estimates_v1
                WHERE symbol=? AND visible_at_us IS NOT NULL AND visible_at_us<=?
                ORDER BY decision_at_us DESC LIMIT ?
                """,
                (normalized, ceiling, limit),
            ).fetchall()
        return [self._row(row) for row in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> dict:
        return {
            "estimate_id": row["estimate_id"],
            "symbol": row["symbol"],
            "decision_at": _instant(int(row["decision_at_us"])),
            "available_at": _instant(int(row["available_at_us"])),
            "visible_at": _instant(row["visible_at_us"]),
            "policy_version": row["policy_version"],
            "status": row["status"],
            "reason": row["reason"],
            "mark": None if row["mark"] is None else float(row["mark"]),
            "cell_count": int(row["cell_count"]),
            "total_expected_notional": float(row["total_expected_notional"]),
            "assumptions": json.loads(row["assumptions_json"]),
            "cells": json.loads(row["cells_json"]),
            "estimate_digest": row["estimate_digest"],
        }

    def cells(self, estimate_id: str) -> Tuple[LiquidationCell, ...]:
        """Rehydrate one stored surface's cells (used by the evaluation lane)."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT cells_json FROM liquidation_estimates_v1 WHERE estimate_id=?",
                (estimate_id,),
            ).fetchone()
        if row is None:
            return ()
        return tuple(LiquidationCell.from_payload(item) for item in json.loads(row["cells_json"]))

    def due_evaluations(
        self, *, now: datetime, horizons_seconds: Sequence[int], limit: int = 8
    ) -> List[dict]:
        """Sealed, NON-refused surfaces whose horizon has closed and that are still unscored.

        Point-in-time, twice over: the surface must be visible at ``now`` AND its horizon must
        already have ended by ``now``. Both bounds are SQL, not a caller convention, so an
        evaluation cannot be scheduled early by a caller that forgot one of them.

        A pair that has already failed :data:`_EVALUATION_MAX_ATTEMPTS` times is RETIRED from the
        queue (A6 #3) — it stays in the failure ledger with its reason, but it stops consuming the
        page that newer surfaces need. ``atr_1h`` rides along out of the sealed assumption payload
        so the caller can hand the evaluator the ATR the surface was actually built with (A6 #8).

        THE FAILURE COUNT IS POINT-IN-TIME (A6b #4): only receipts that were AVAILABLE by ``now``
        are counted, so asking what the queue held at a past instant returns what it actually
        held then rather than what later attempts made of it.

        Rows come back in DUE order — ``decision_at + horizon`` ascending — not in decision order.
        Decision order let every obligation of an old surface, including its 24h one, sort ahead
        of a fresh surface's 1h obligation, so under a backlog the newest work was pushed behind
        scores that were not owed yet (A6b #8). Serving obligations in the order they became owed
        is the FIFO the queue is supposed to be. It does not manufacture capacity: a sustained
        inflow above the per-turn ceiling still grows the backlog, by arithmetic.
        """
        moment = _micros(now, "now")
        horizons = sorted({int(value) for value in horizons_seconds})
        if not horizons or any(value <= 0 for value in horizons):
            raise ValueError("horizons_seconds must be positive integers")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        due: List[dict] = []
        with self._connect() as connection:
            for horizon in horizons:
                rows = connection.execute(
                    """
                    SELECT e.estimate_id, e.symbol, e.decision_at_us, e.mark,
                           json_extract(e.assumptions_json, '$.coverage.atr_1h') AS atr_1h
                    FROM liquidation_estimates_v1 e
                    LEFT JOIN liquidation_estimate_evaluations_v1 v
                      ON v.estimate_id = e.estimate_id AND v.horizon_seconds = ?
                    LEFT JOIN (
                        SELECT estimate_id, horizon_seconds, COUNT(*) AS attempts
                        FROM liquidation_estimate_evaluation_failures_v2
                        WHERE available_at_us <= ?
                        GROUP BY estimate_id, horizon_seconds
                    ) f
                      ON f.estimate_id = e.estimate_id AND f.horizon_seconds = ?
                    WHERE e.status = ?
                      AND e.visible_at_us IS NOT NULL AND e.visible_at_us <= ?
                      AND e.decision_at_us + ? <= ?
                      AND v.estimate_id IS NULL
                      AND (f.attempts IS NULL OR f.attempts < ?)
                    ORDER BY e.decision_at_us ASC LIMIT ?
                    """,
                    (
                        horizon, moment, horizon, ESTIMATE_STATUS_ESTIMATED, moment,
                        horizon * 1_000_000, moment, _EVALUATION_MAX_ATTEMPTS, limit,
                    ),
                ).fetchall()
                for row in rows:
                    decision_at = _instant(int(row["decision_at_us"]))
                    due.append(
                        {
                            "estimate_id": row["estimate_id"],
                            "symbol": row["symbol"],
                            "decision_at": decision_at,
                            "due_at": decision_at + timedelta(seconds=horizon),
                            "horizon_seconds": horizon,
                            "mark": None if row["mark"] is None else float(row["mark"]),
                            "atr_1h": _optional_float(row["atr_1h"]),
                        }
                    )
        due.sort(key=lambda item: (item["due_at"], item["horizon_seconds"], item["estimate_id"]))
        return due[:limit]

    def evaluations(self, symbol: str, *, as_of: datetime, limit: int = 50) -> List[dict]:
        """Recorded scores for ``symbol``, newest first, knowable at ``as_of``.

        THREE clocks are checked. The estimate's own visibility (A6 #5) — a score whose subject is
        not yet knowable at ``as_of`` is not knowable either, otherwise ``latest(as_of=T)`` says
        "no surface" while this says "here is its score". The score's ``evaluated_at``, the
        instant it speaks for. And its ``available_at``, the instant it was physically written
        (A6b #4): a score stored at 15:00 that claims ``evaluated_at=13:00`` did not exist at
        13:00, and a 13:00 reader must not see it.

        ``available_at`` is NULL only for rows written before that column existed; for those, and
        only for those, ``COALESCE`` falls back to ``evaluated_at`` — the best that can be said
        about a row whose write instant was never recorded.
        """
        normalized = symbol.strip().upper()
        ceiling = _micros(as_of, "as_of")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT v.* FROM liquidation_estimate_evaluations_v1 v
                JOIN liquidation_estimates_v1 e ON e.estimate_id = v.estimate_id
                WHERE v.symbol=? AND v.evaluated_at_us<=?
                  AND COALESCE(v.available_at_us, v.evaluated_at_us)<=?
                  AND e.visible_at_us IS NOT NULL AND e.visible_at_us<=?
                ORDER BY v.evaluated_at_us DESC LIMIT ?
                """,
                (normalized, ceiling, ceiling, ceiling, limit),
            ).fetchall()
        return [
            {
                "estimate_id": row["estimate_id"],
                "horizon_seconds": int(row["horizon_seconds"]),
                "evaluated_at": _instant(int(row["evaluated_at_us"])),
                "available_at": (
                    None if row["available_at_us"] is None else _instant(int(row["available_at_us"]))
                ),
                "prints_observed": int(row["prints_observed"]),
                "prints_notional": float(row["prints_notional"]),
                "captured_notional": float(row["captured_notional"]),
                "capture_ratio": None if row["capture_ratio"] is None else float(row["capture_ratio"]),
                "topk": int(row["topk"]),
                "topk_precision": None if row["topk_precision"] is None else float(row["topk_precision"]),
                "topk_recall": None if row["topk_recall"] is None else float(row["topk_recall"]),
                "price_err_atr_median": (
                    None if row["price_err_atr_median"] is None else float(row["price_err_atr_median"])
                ),
                "brier": None if row["brier"] is None else float(row["brier"]),
                "sampling_saturation": (
                    None if row["sampling_saturation"] is None else float(row["sampling_saturation"])
                ),
                "denominator_basis": row["denominator_basis"],
            }
            for row in rows
        ]

    # -- retention -----------------------------------------------------------

    def prune(self, before: datetime) -> int:
        """Delete surfaces (and their scores) whose decision instant precedes ``before``.

        Evaluations go FIRST so the foreign key never sees an orphan mid-transaction, and the
        deletes share one transaction so a crash cannot leave a score — or a failure ledger row —
        without its surface.
        """
        self._writable()
        cutoff = _micros(before, "before")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                DELETE FROM liquidation_estimate_evaluations_v1 WHERE estimate_id IN (
                    SELECT estimate_id FROM liquidation_estimates_v1 WHERE decision_at_us < ?
                )
                """,
                (cutoff,),
            )
            connection.execute(
                """
                DELETE FROM liquidation_estimate_evaluation_failures_v2 WHERE estimate_id IN (
                    SELECT estimate_id FROM liquidation_estimates_v1 WHERE decision_at_us < ?
                )
                """,
                (cutoff,),
            )
            cursor = connection.execute(
                "DELETE FROM liquidation_estimates_v1 WHERE decision_at_us < ?", (cutoff,)
            )
            deleted = cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
            connection.commit()
            return deleted
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


__all__ = [
    "LIQUIDATION_ESTIMATE_SCHEMA_VERSION",
    "SqliteLiquidationEstimateStore",
]
