"""U10-5: the observation write must survive a contended write lock.

실측 2026-09-13 19:26~19:38 (부하 25분): six ``database is locked`` failures on this store =
six symbol snapshots that exist nowhere. The scan lane writes from five per-symbol threads and each
write takes TWO exclusive transactions (the row, then the post-commit visibility seal), so a writer
waits on its siblings' fsyncs — which exceed the old 1 s budget whenever the disk is contended.

These tests are deterministic: a second connection holds ``BEGIN IMMEDIATE`` for a fixed span from
another thread, and the store must still land the row.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage import observation_snapshots as module
from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore

BASE = datetime(2026, 7, 20, 12, 0, 0, tzinfo=timezone.utc)
#: How long the competing transaction is held. Comfortably above the OLD 1 s budget and comfortably
#: below the new 5 s one, so the test distinguishes the two rather than straddling either.
HELD_SECONDS = 2.0


def _record(store, *, symbol="BTCUSDT", observed_at=BASE, frame_id="frame-1"):
    return store.record(
        symbol,
        observed_at,
        captured_at=observed_at + timedelta(seconds=1),
        frame_id=frame_id,
        mark_price=64000.0,
        data_health="healthy",
        regime="trend",
        overlays="",
        condition_evidence=json.dumps(["regime=trend"]),
        condition_revision=1,
        level_book_quality="valid",
        levels_json=json.dumps({"mark_price": 64000.0, "supports": [], "resistances": [], "nodes": []}),
    )


class _Blocker:
    """Holds ``BEGIN IMMEDIATE`` on the database for ``seconds`` from its own thread."""

    def __init__(self, path, seconds: float) -> None:
        self._path = str(path)
        self._seconds = seconds
        self._acquired = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        connection = sqlite3.connect(self._path, timeout=30.0, isolation_level=None)
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO market_evidence_states "
                "(symbol,as_of,state_digest,previous_digest,reason,payload_json,written_at) "
                "VALUES ('ZZZUSDT',0,'blocker',NULL,'blocker','{}',0)"
            )
            self._acquired.set()
            time.sleep(self._seconds)
            connection.execute("ROLLBACK")
        finally:
            connection.close()

    def __enter__(self) -> "_Blocker":
        self._thread.start()
        assert self._acquired.wait(timeout=10.0), "the blocking transaction never started"
        return self

    def __exit__(self, *exc) -> None:
        self._thread.join(timeout=30.0)


def test_record_survives_a_two_second_write_lock(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    with _Blocker(tmp_path / "obs.sqlite3", HELD_SECONDS):
        started = time.monotonic()
        assert _record(store) is True
        waited = time.monotonic() - started
    assert waited >= HELD_SECONDS * 0.5, "the write should have actually waited on the lock"
    assert store.latest("BTCUSDT") is not None
    retries, lost = store.write_contention()
    assert lost == 0


def test_a_second_symbol_write_also_waits_out_the_lock(tmp_path) -> None:
    """The budget is per-write, so every per-symbol writer of the scan lane gets it."""
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    with _Blocker(tmp_path / "obs.sqlite3", HELD_SECONDS):
        assert _record(store, symbol="ETHUSDT", frame_id="frame-2") is True
    assert store.latest("ETHUSDT") is not None


def test_one_retry_recovers_a_write_that_lost_the_race_by_a_hair(tmp_path) -> None:
    """The retry contract itself: exactly one re-attempt, counted, then success."""
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    attempts = []

    def flaky() -> bool:
        attempts.append(1)
        if len(attempts) == 1:
            raise sqlite3.OperationalError("database is locked")
        return True

    assert store._write_with_retry(flaky, lane="unit") is True
    assert len(attempts) == 2
    assert store.write_contention() == (1, 0)


def test_a_refusal_that_survives_the_retry_is_counted_as_a_lost_row(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")

    def always_locked() -> bool:
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        store._write_with_retry(always_locked, lane="unit")
    assert store.write_contention() == (1, 1)


def test_mutation_the_old_one_second_budget_loses_the_row(tmp_path, monkeypatch) -> None:
    """MUTATION: restoring the pre-U10 1 s ceiling (and no retry) must make the same write FAIL.

    This is what proves the fix is load-bearing rather than decorative: the identical contention
    that the 5 s budget absorbs destroys the observation under the old one.
    """
    monkeypatch.setattr(module, "_WRITE_BUSY_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(module, "_WRITE_BUSY_RETRIES", 0)
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    with _Blocker(tmp_path / "obs.sqlite3", HELD_SECONDS):
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            _record(store)
    assert store.latest("BTCUSDT") is None, "the row is gone — that is the incident being fixed"
    retries, lost = store.write_contention()
    assert (retries, lost) == (0, 1), "a destroyed observation must be COUNTED, not just logged"


def test_the_write_budget_is_scoped_and_does_not_leak_onto_the_pooled_reader(tmp_path) -> None:
    """A pooled handle handed to the next reader must carry its original busy ceiling."""
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    with store._connect() as connection:
        opened_with = connection.execute("PRAGMA busy_timeout").fetchone()[0]
    assert _record(store) is True
    with store._connect() as connection:
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == opened_with


def test_a_non_lock_error_is_raised_on_the_first_attempt_and_not_counted_as_a_lost_row(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    with pytest.raises(ValueError, match="symbol must be non-empty"):
        _record(store, symbol="   ")
    assert store.write_contention() == (0, 0)
