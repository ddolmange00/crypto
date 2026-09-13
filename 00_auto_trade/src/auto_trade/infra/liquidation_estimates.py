"""Durable sealed liquidation-ESTIMATE surfaces plus their post-hoc evaluations.

Two planes, one file:

* ``liquidation_estimates_v1`` — one SEALED surface per symbol per scan tick. Sealing is the
  whole reason this store exists: an estimate that could be rewritten after its horizon closed
  would grade itself, so a row's cells and its assumption payload are append-only and its
  ``visible_at`` is stamped in a SEPARATE transaction after the source COMMIT (the same
  post-commit visibility fence :mod:`auto_trade.infra.observation_snapshots` uses).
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

from auto_trade.infra.sqlite_conn import SqliteConnectionPool
from auto_trade.infra.visibility_clock import attest_visibility_clock
from auto_trade.observe.liquidation_estimate import (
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

#: How many times one ``(estimate, horizon)`` may fail to score before it is retired from the due
#: queue. A deterministic failure (a boundary bug, a corrupt cell payload) repeats forever
#: otherwise, and because :meth:`due_evaluations` orders oldest-first it holds the page hostage
#: while newer surfaces are never looked at (A6 #3: two passes, 0 written, 3 waiting).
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
                CREATE TABLE IF NOT EXISTS liquidation_estimate_evaluation_failures_v1 (
                    estimate_id TEXT NOT NULL,
                    horizon_seconds INTEGER NOT NULL,
                    attempts INTEGER NOT NULL,
                    last_reason TEXT NOT NULL,
                    last_attempt_at_us INTEGER NOT NULL,
                    PRIMARY KEY (estimate_id, horizon_seconds)
                );
                """
            )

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
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO liquidation_estimate_evaluations_v1 (
                    estimate_id, horizon_seconds, symbol, evaluated_at_us, prints_observed,
                    prints_notional, captured_notional, capture_ratio, topk, topk_precision,
                    topk_recall, price_err_atr_median, brier, sampling_saturation,
                    denominator_basis, metrics_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    evaluation.estimate_digest,
                    int(evaluation.horizon_seconds),
                    evaluation.symbol,
                    _micros(evaluation.evaluated_at, "evaluated_at"),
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
            if written:
                # A pair that finally scored owes nothing more; clearing its failure row keeps
                # the ledger a record of what is STILL broken rather than of what once was.
                connection.execute(
                    "DELETE FROM liquidation_estimate_evaluation_failures_v1 "
                    "WHERE estimate_id=? AND horizon_seconds=?",
                    (evaluation.estimate_digest, int(evaluation.horizon_seconds)),
                )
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
        """Record one failed scoring attempt; return the new attempt count.

        The durable terminus behind :data:`_EVALUATION_MAX_ATTEMPTS`. Without it a failure is a
        log line, and a log line cannot stop the same row from being handed back on the next tick
        forever — which is exactly how a boundary bug turned into a permanently stalled queue
        (A6 #3). The reason is stored verbatim so a retired pair says WHY it was retired.
        """
        self._writable()
        if isinstance(horizon_seconds, bool) or not isinstance(horizon_seconds, int):
            raise ValueError("horizon_seconds must be an integer")
        text = str(reason).strip() or "unspecified"
        moment = _micros(at, "at")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO liquidation_estimate_evaluation_failures_v1 (
                    estimate_id, horizon_seconds, attempts, last_reason, last_attempt_at_us
                ) VALUES (?,?,1,?,?)
                ON CONFLICT(estimate_id, horizon_seconds) DO UPDATE SET
                    attempts = attempts + 1,
                    last_reason = excluded.last_reason,
                    last_attempt_at_us = excluded.last_attempt_at_us
                """,
                (str(estimate_id), int(horizon_seconds), text, moment),
            )
            row = connection.execute(
                "SELECT attempts FROM liquidation_estimate_evaluation_failures_v1 "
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

    def evaluation_failure(self, estimate_id: str, horizon_seconds: int) -> Optional[dict]:
        """The failure ledger row for one ``(estimate, horizon)``, or None when it never failed."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT attempts, last_reason, last_attempt_at_us "
                "FROM liquidation_estimate_evaluation_failures_v1 "
                "WHERE estimate_id=? AND horizon_seconds=?",
                (str(estimate_id), int(horizon_seconds)),
            ).fetchone()
        if row is None:
            return None
        return {
            "attempts": int(row["attempts"]),
            "last_reason": row["last_reason"],
            "last_attempt_at": _instant(int(row["last_attempt_at_us"])),
            "retired": int(row["attempts"]) >= _EVALUATION_MAX_ATTEMPTS,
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
                    LEFT JOIN liquidation_estimate_evaluation_failures_v1 f
                      ON f.estimate_id = e.estimate_id AND f.horizon_seconds = ?
                    WHERE e.status = ?
                      AND e.visible_at_us IS NOT NULL AND e.visible_at_us <= ?
                      AND e.decision_at_us + ? <= ?
                      AND v.estimate_id IS NULL
                      AND (f.attempts IS NULL OR f.attempts < ?)
                    ORDER BY e.decision_at_us ASC LIMIT ?
                    """,
                    (
                        horizon, horizon, ESTIMATE_STATUS_ESTIMATED, moment,
                        horizon * 1_000_000, moment, _EVALUATION_MAX_ATTEMPTS, limit,
                    ),
                ).fetchall()
                for row in rows:
                    due.append(
                        {
                            "estimate_id": row["estimate_id"],
                            "symbol": row["symbol"],
                            "decision_at": _instant(int(row["decision_at_us"])),
                            "horizon_seconds": horizon,
                            "mark": None if row["mark"] is None else float(row["mark"]),
                            "atr_1h": _optional_float(row["atr_1h"]),
                        }
                    )
        due.sort(key=lambda item: (item["decision_at"], item["horizon_seconds"]))
        return due[:limit]

    def evaluations(self, symbol: str, *, as_of: datetime, limit: int = 50) -> List[dict]:
        """Recorded scores for ``symbol``, newest first, knowable at ``as_of``.

        BOTH visibilities are checked (A6 #5): the score's own ``evaluated_at`` and the estimate
        it grades. A score whose subject is not yet knowable at ``as_of`` is not knowable either —
        otherwise ``latest(as_of=T)`` says "no surface" while this says "here is its score".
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
                  AND e.visible_at_us IS NOT NULL AND e.visible_at_us<=?
                ORDER BY v.evaluated_at_us DESC LIMIT ?
                """,
                (normalized, ceiling, ceiling, limit),
            ).fetchall()
        return [
            {
                "estimate_id": row["estimate_id"],
                "horizon_seconds": int(row["horizon_seconds"]),
                "evaluated_at": _instant(int(row["evaluated_at_us"])),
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
                DELETE FROM liquidation_estimate_evaluation_failures_v1 WHERE estimate_id IN (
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
