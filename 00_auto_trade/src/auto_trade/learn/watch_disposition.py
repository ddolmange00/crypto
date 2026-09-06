"""Durable census of the 05 watch lane's DEFER verdicts (per leg, per hour bucket).

Why this plane exists (2026-09-06 실사고). For 3.5 hours after the live-decision-frame restart the
only armed leg in the book (A6 XRPUSDT long) re-confirmed its trigger on every 5s tick and was held
by the opportunity gate's V-3 universe rule (``market_view:not_selected``) every time — and that
verdict left **zero** trace: the gate logged nothing for it, the watch summary logged only the
quarter-boundary cooloff, and ``daily_self_review.py`` had to print "미기록(인메모리)" because the
codes lived only in ``WatchTickReport.defer_codes``. The same class the E-5 outbox-conflict fix closed
for one code, closed here for every code and made durable so the daily report can read it.

Contract
--------
* One row per (UTC hour bucket, scenario, leg, stage, code): ``count`` accumulates, ``first_at``
  / ``last_at`` bound the observations. Hour buckets align with the KST day boundary (15:00Z), so
  the daily report sums buckets inside its window without splitting a row.
* ``stage`` = ``"watch"`` (a :func:`auto_trade.entry.watcher.watch_leg` DEFER — cooloff, stale
  mark, confirmation lost, ...), ``"gate"`` (an INTENT verdict the opportunity gate did not
  admit — ``market_view:*``, ``arbiter_deferred``, ``outbox_conflict``, ...) or ``"event"`` (a
  lifecycle EVENT the tick applied — ``leg_approached`` / ``leg_armed`` / ``scenario_invalidated`` /
  ``scenario_expired`` / ``intent_emitted``; scenario rows are reaped, this is their only trace).
* Observation only: nothing reads this plane on a decision path. The writer (``app/ticks.py``)
  is fail-soft — a store fault degrades to a WARNING, never a skipped watch tick.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, Tuple

STAGE_WATCH = "watch"
STAGE_GATE = "gate"
#: A lifecycle EVENT the watch tick applied (``leg_approached`` / ``leg_armed`` /
#: ``scenario_invalidated`` / ``scenario_expired`` / ``intent_emitted``). Scenario rows are REAPED
#: after they die and no ledger keeps their leg events, so this census is the only durable trace of
#: the supply funnel "materialized → armed → intent" (2026-09-06, 선별 심볼 위 공급 진단).
STAGE_EVENT = "event"
#: A NOOP verdict (``waiting_for_approach`` / ``waiting_for_confirmation`` / ``leg_not_triggerable``
#: / ``leg_not_watchable``): the steady state of a leg that is alive but not yet at its band. Recorded
#: so a leg that NEVER approaches leaves a trace (otherwise "materialized, then nothing" is invisible).
STAGE_NOOP = "noop"
_STAGES = frozenset({STAGE_WATCH, STAGE_GATE, STAGE_EVENT, STAGE_NOOP})
BUCKET_SECONDS = 3600.0
_CONNECT_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class LegDisposition:
    """One leg's DEFER verdict in one watch tick — the unit this census counts."""

    scenario_id: str
    leg_id: str
    symbol: str
    strategy_id: str
    side: str
    stage: str
    code: str

    def __post_init__(self) -> None:
        for name in ("scenario_id", "leg_id", "symbol", "strategy_id", "side", "code"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"LegDisposition.{name} must be a non-empty string")
        if self.stage not in _STAGES:
            raise ValueError(f"LegDisposition.stage must be one of {sorted(_STAGES)}")

    @property
    def key(self) -> Tuple[str, str, str, str]:
        return (self.scenario_id, self.leg_id, self.stage, self.code)


def bucket_start(now: datetime) -> float:
    """UTC hour bucket (epoch seconds) that contains ``now``."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("bucket_start requires a timezone-aware datetime")
    epoch = now.timestamp()
    return float(int(epoch // BUCKET_SECONDS) * BUCKET_SECONDS)


class SqliteWatchDispositionStore:
    """Durable (WAL) upsert census of 05 watch-lane DEFER verdicts."""

    def __init__(self, path: str | Path, *, connect_timeout: float = _CONNECT_TIMEOUT_SECONDS) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._connect_timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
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
                CREATE TABLE IF NOT EXISTS watch_dispositions (
                    bucket_start REAL NOT NULL,
                    scenario_id TEXT NOT NULL,
                    leg_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    side TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    code TEXT NOT NULL,
                    count INTEGER NOT NULL,
                    first_at REAL NOT NULL,
                    last_at REAL NOT NULL,
                    PRIMARY KEY (bucket_start, scenario_id, leg_id, stage, code)
                );
                CREATE INDEX IF NOT EXISTS idx_watch_dispositions_last_at
                    ON watch_dispositions(last_at);
                """
            )
        finally:
            connection.close()

    def close(self) -> None:
        """No pooled handle is held (each call connects and closes) — kept for the runtime's
        uniform store teardown."""

    def record_tick(self, now: datetime, dispositions: Iterable[LegDisposition]) -> int:
        """Fold one watch tick's DEFER verdicts into the census. Returns rows touched.

        Duplicates of one key inside the tick (two legs of one scenario share a key only when
        ``leg_id`` differs, so this is rare) are pre-aggregated so the upsert is one statement
        per key.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("record_tick requires a timezone-aware clock")
        folded: Dict[Tuple[str, str, str, str], Tuple[LegDisposition, int]] = {}
        for item in dispositions:
            if not isinstance(item, LegDisposition):
                raise TypeError("record_tick accepts LegDisposition items only")
            prior = folded.get(item.key)
            folded[item.key] = (item, 1 if prior is None else prior[1] + 1)
        if not folded:
            return 0
        bucket = bucket_start(now)
        moment = float(now.timestamp())
        rows = [
            (
                bucket,
                item.scenario_id,
                item.leg_id,
                item.symbol,
                item.strategy_id,
                item.side,
                item.stage,
                item.code,
                count,
                moment,
                moment,
            )
            for item, count in folded.values()
        ]
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.executemany(
                """
                INSERT INTO watch_dispositions (
                    bucket_start, scenario_id, leg_id, symbol, strategy_id, side, stage, code,
                    count, first_at, last_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(bucket_start, scenario_id, leg_id, stage, code) DO UPDATE SET
                    count = count + excluded.count,
                    first_at = MIN(first_at, excluded.first_at),
                    last_at = MAX(last_at, excluded.last_at)
                """,
                rows,
            )
            connection.execute("COMMIT")
        except Exception:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()
        return len(rows)


__all__ = [
    "BUCKET_SECONDS",
    "LegDisposition",
    "STAGE_EVENT",
    "STAGE_GATE",
    "STAGE_NOOP",
    "STAGE_WATCH",
    "SqliteWatchDispositionStore",
    "bucket_start",
]
