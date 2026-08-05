"""Append-only durable history of crypto news headlines (DISPLAY-ONLY observation sink).

Placement mirrors ``infra/macro_observations`` discipline: a DEDICATED
``news_observations.sqlite3`` file, isolated from the effect store's execution-truth write lock
(``runtime.sqlite3``), the M9 attribution plane (``learning.sqlite3``), the flow history
(``observations.sqlite3``), and the macro plane. The news writer has its OWN slow cadence and its
OWN external-IO failure modes, so isolating it means a news append never contends with a critical
lane and a news-feed outage never touches trading.

SCOPE — DISPLAY ONLY (2026-07-22). Nothing on any judgment path reads this store: it exists so the
dashboard's market-briefing panel can show real headlines instead of the standing
"뉴스 피드 미관측 — 생산자가 아직 배선되지 않았습니다" placeholder. It is deliberately NOT wired
into scan / scenario / risk / manage, so a headline can never become a trading input by accident.
If that ever changes it must go through the normal observe->evidence contract (point-in-time
fields, freshness grading), not through this sink.

Each row is one article at one record instant. ``published_at`` is the vendor's own timestamp (the
point-in-time coordinate); ``observed_at`` is when we recorded it. Reads are ceilinged by
``observed_at <= as_of`` — the same lookahead guard the macro plane uses — so a replay can never
surface a headline recorded after the instant being replayed.

WAL, a short connect timeout (fail-soft under contention), a fresh connection per op, and
idempotent ``INSERT OR IGNORE`` on ``article_id`` — same subordinate-plane discipline as the macro
and flow sinks. No order path, no signing — a pure observation sink.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional

_CONNECT_TIMEOUT_SECONDS = 1.0
# Headlines older than this are pruned: the panel shows a short recent window, and an unbounded
# news table would grow forever for zero benefit (the macro plane's retention rationale).
_RETENTION_DAYS = 14
_PRUNE_MIN_INTERVAL_SECONDS = 900.0


def _epoch(value: datetime, name: str) -> float:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.timestamp()


@dataclass(frozen=True)
class NewsObservationRow:
    """One recorded headline (display projection — no trading semantics)."""

    observed_at: float
    published_at: float
    article_id: str
    headline: str
    source: str
    url: str
    summary: str


class SqliteNewsObservationStore:
    """Durable (WAL) append-only news history: record + windowed reads + retention."""

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._wall_clock = wall_clock or (lambda: datetime.now(timezone.utc))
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
                CREATE TABLE IF NOT EXISTS news_observations (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    observed_at REAL NOT NULL,
                    published_at REAL NOT NULL,
                    article_id TEXT NOT NULL UNIQUE,
                    headline TEXT NOT NULL,
                    source TEXT NOT NULL,
                    url TEXT NOT NULL,
                    summary TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS news_observations_published
                    ON news_observations (published_at DESC);
                """
            )

    # -- write ---------------------------------------------------------------

    def record(
        self,
        *,
        observed_at: datetime,
        published_at: datetime,
        article_id: str,
        headline: str,
        source: str,
        url: str,
        summary: str = "",
    ) -> bool:
        """Append one headline; return True if a NEW row was inserted.

        Idempotent on ``article_id``: re-polling the feed (every cycle returns the same recent
        articles) is an ``INSERT OR IGNORE`` no-op, so the store accumulates each headline exactly
        once regardless of cadence or a crash-replayed cycle.
        """
        normalized_id = article_id.strip()
        if not normalized_id:
            raise ValueError("article_id must be non-empty")
        normalized_headline = headline.strip()
        if not normalized_headline:
            raise ValueError("headline must be non-empty")
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO news_observations (
                    observed_at, published_at, article_id, headline, source, url, summary
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _epoch(observed_at, "observed_at"),
                    _epoch(published_at, "published_at"),
                    normalized_id,
                    normalized_headline,
                    source.strip() or "unknown",
                    url.strip(),
                    summary.strip(),
                ),
            )
            inserted = cursor.rowcount > 0
        finally:
            connection.close()
        self._maybe_prune()
        return inserted

    # -- read ----------------------------------------------------------------

    def recent(self, as_of: datetime, *, limit: int = 12) -> List[NewsObservationRow]:
        """The newest headlines recorded at-or-before ``as_of``, newest first.

        The ``<= as_of`` ceiling is the lookahead guard, identical to the macro plane's: a replay at
        instant ``as_of`` never sees a headline recorded after it. Ordering is by the VENDOR's
        ``published_at`` (what a reader means by "latest news"), not by our record instant.
        """
        ceiling = _epoch(as_of, "as_of")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT observed_at, published_at, article_id, headline, source, url, summary
                FROM news_observations
                WHERE observed_at <= ?
                ORDER BY published_at DESC, seq DESC
                LIMIT ?
                """,
                (ceiling, int(max(1, limit))),
            ).fetchall()
        return [
            NewsObservationRow(
                observed_at=float(row["observed_at"]),
                published_at=float(row["published_at"]),
                article_id=str(row["article_id"]),
                headline=str(row["headline"]),
                source=str(row["source"]),
                url=str(row["url"]),
                summary=str(row["summary"]),
            )
            for row in rows
        ]

    # -- retention -----------------------------------------------------------

    def _maybe_prune(self) -> None:
        """Rate-limited retention sweep (fail-soft — never blocks or breaks a record)."""
        now_monotonic = time.monotonic()
        with self._prune_lock:
            last = self._last_prune_monotonic
            if last is not None and now_monotonic - last < _PRUNE_MIN_INTERVAL_SECONDS:
                return
            self._last_prune_monotonic = now_monotonic
        cutoff = (
            _epoch(self._wall_clock(), "wall_clock")
            - timedelta(days=_RETENTION_DAYS).total_seconds()
        )
        try:
            connection = self._connect()
            try:
                connection.execute(
                    "DELETE FROM news_observations WHERE published_at < ?", (cutoff,)
                )
            finally:
                connection.close()
        except sqlite3.Error:
            # Retention is housekeeping; a locked/busy DB must never surface as a record failure.
            pass


__all__ = ["NewsObservationRow", "SqliteNewsObservationStore"]
