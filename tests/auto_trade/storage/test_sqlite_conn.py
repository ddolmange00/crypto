"""Thread-local SQLite connection reuse (``infra/sqlite_conn``).

The pool sits behind every store's ``_connect()`` seam, so its contract is: a reused
handle must be indistinguishable from a freshly opened one (no leaked transaction, no
leaked per-connection PRAGMA), each thread must get its own handle, and a reentrant
checkout must get an independent one.
"""

from __future__ import annotations

import gc
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.storage.sqlite_conn import _NESTED_STREAK_WARN, SqliteConnectionPool

NOW = datetime(2026, 7, 1, tzinfo=timezone.utc)


def _pool(tmp_path, name: str = "probe") -> SqliteConnectionPool:
    pool = SqliteConnectionPool(str(tmp_path / "probe.sqlite3"), timeout=10, name=name)
    connection = pool.connect()
    try:
        connection.execute("CREATE TABLE IF NOT EXISTS t (k TEXT PRIMARY KEY, v INTEGER)")
    finally:
        connection.close()
    return pool


# ── reuse ────────────────────────────────────────────────────────────────────────────


def test_a_thread_reuses_one_handle(tmp_path) -> None:
    pool = _pool(tmp_path)
    try:
        first = pool.connect()
        first.close()
        second = pool.connect()
        second.close()

        assert first is second
        assert pool.nested_checkouts == 0
    finally:
        pool.close()


def test_each_thread_gets_its_own_handle(tmp_path) -> None:
    pool = _pool(tmp_path)
    try:
        def checkout() -> sqlite3.Connection:
            connection = pool.connect()
            connection.close()
            return connection

        mine = checkout()
        with ThreadPoolExecutor(max_workers=1) as executor:
            theirs = executor.submit(checkout).result()

        assert mine is not theirs
    finally:
        pool.close()


def test_a_reentrant_checkout_gets_an_independent_handle(tmp_path) -> None:
    """A nested checkout must not hand out the handle the caller is still using."""

    pool = _pool(tmp_path)
    try:
        outer = pool.connect()
        try:
            outer.execute("BEGIN IMMEDIATE")
            inner = pool.connect()
            try:
                assert inner is not outer
                assert pool.nested_checkouts == 1
            finally:
                inner.close()
            # The outer transaction is untouched by the nested handle's lifecycle.
            assert outer.in_transaction
            outer.execute("INSERT INTO t (k, v) VALUES ('nested', 1)")
            outer.execute("COMMIT")
        finally:
            outer.close()

        reader = pool.connect()
        try:
            assert reader.execute("SELECT v FROM t WHERE k = 'nested'").fetchone()[0] == 1
        finally:
            reader.close()
    finally:
        pool.close()


def test_a_never_released_handle_is_reported_not_silent(tmp_path, caplog) -> None:
    """A leaked checkout turns every later connect() into a fresh open — say so once."""

    pool = _pool(tmp_path)
    try:
        leaked = pool.connect()  # never closed: the release convention is broken here
        with caplog.at_level("WARNING"):
            extras = [pool.connect() for _ in range(_NESTED_STREAK_WARN)]

        assert sum("nested checkouts in a row" in record.message for record in caplog.records) == 1
        assert pool.nested_checkouts == _NESTED_STREAK_WARN
        for connection in extras:
            connection.close()  # unpooled handles close for real
        leaked.close()

        # Recovered: the next checkout is pooled again and the streak resets.
        caplog.clear()
        with caplog.at_level("WARNING"):
            recovered = pool.connect()
            recovered.close()
        assert recovered is leaked
        assert not caplog.records
    finally:
        pool.close()


# ── a reused handle looks freshly opened ─────────────────────────────────────────────


def test_release_rolls_back_a_transaction_left_open(tmp_path, caplog) -> None:
    """The pre-pool ``close()`` rolled an open transaction back; the pool must too."""

    pool = _pool(tmp_path)
    try:
        leaked = pool.connect()
        leaked.execute("BEGIN IMMEDIATE")
        leaked.execute("INSERT INTO t (k, v) VALUES ('leaked', 1)")
        with caplog.at_level("ERROR"):
            leaked.close()  # abnormal exit: neither COMMIT nor ROLLBACK ran

        assert "released inside a transaction" in caplog.text
        reused = pool.connect()
        try:
            assert reused is leaked
            assert not reused.in_transaction
            assert reused.execute("SELECT COUNT(*) FROM t WHERE k = 'leaked'").fetchone()[0] == 0
        finally:
            reused.close()
    finally:
        pool.close()


def test_release_restores_the_foreign_keys_pragma(tmp_path) -> None:
    """``PRAGMA foreign_keys`` is per-CONNECTION state that write paths turn ON."""

    pool = _pool(tmp_path)
    try:
        writer = pool.connect()
        try:
            writer.execute("PRAGMA foreign_keys=ON")
            assert writer.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        finally:
            writer.close()

        reused = pool.connect()
        try:
            assert reused is writer
            assert reused.execute("PRAGMA foreign_keys").fetchone()[0] == 0
        finally:
            reused.close()
    finally:
        pool.close()


def test_context_manager_exit_releases_the_handle(tmp_path) -> None:
    """``with self._connect() as c:`` never calls close(); it must still release."""

    pool = _pool(tmp_path)
    try:
        with pool.connect() as connection:
            connection.execute("INSERT INTO t (k, v) VALUES ('cm', 7)")
        assert pool.connect() is connection  # released, not stuck busy
        assert pool.nested_checkouts == 0
        connection.close()
    finally:
        pool.close()


def test_close_releases_the_file(tmp_path) -> None:
    """Teardown must leave no handle pinning the database file (Windows deletes it)."""

    path = tmp_path / "probe.sqlite3"
    pool = _pool(tmp_path)
    connection = pool.connect()
    connection.close()

    pool.close()

    path.unlink()
    assert not path.exists()


def test_close_releases_a_wal_database_held_by_another_thread(tmp_path) -> None:
    """The real stores are WAL and multi-threaded — the -wal/-shm must go too.

    The worker stays ALIVE (idle) across ``close()``: the pool must not depend on a dying
    thread to hand its handle back, and it cannot close it itself (``check_same_thread``).
    """

    path = tmp_path / "wal.sqlite3"
    pool = SqliteConnectionPool(str(path), timeout=10, name="wal-probe")
    ready = threading.Event()
    finish = threading.Event()

    def touch() -> None:
        # A frame that RETURNS, exactly like a reducer/scan op: afterwards only the pool's
        # thread-local holds the handle.
        connection = pool.connect()
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("CREATE TABLE IF NOT EXISTS t (k TEXT)")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT INTO t VALUES ('x')")
            connection.execute("COMMIT")
        finally:
            connection.close()

    def worker() -> None:
        touch()
        ready.set()
        finish.wait(timeout=30)

    thread = threading.Thread(target=worker, name="wal-probe-worker")
    thread.start()
    try:
        assert ready.wait(timeout=30)
        assert path.with_name(path.name + "-wal").exists()  # a live handle == WAL present

        pool.close()

        assert thread.is_alive()  # the owner thread never had to die for this
        assert not path.with_name(path.name + "-wal").exists()
        assert not path.with_name(path.name + "-shm").exists()
        path.unlink()
        assert not path.exists()
    finally:
        finish.set()
        thread.join(timeout=30)


def test_close_waits_out_a_checkout_in_flight_on_another_thread(tmp_path) -> None:
    """``close()`` must never free a handle another thread is still inside.

    This is the process-killer, not a tidiness point: ``sqlite3.Connection.close()`` frees
    the native connection, so doing it under a live statement is a use-after-free. 실측
    2026-08-16 (Windows 11 / CPython 3.12.10): 3 runs out of 3 took a ``Windows fatal
    exception: access violation``, and the reported fault frame was arbitrary (the SELECT,
    ``sqlite3.connect``, and in the runtime a pure-Python list comprehension in
    ``observe/indicators.hurst_exponent``) because a freed sqlite object corrupts the heap.

    The live trigger is real and unavoidable from the caller side: a tick cancelled by
    ``loops.CadencedLoop``'s timeout or by ``supervisor._supervise`` at stop cannot
    interrupt a callable already running in ``run_in_executor(None, ...)``, so
    ``ticks._run_calibration_sync`` was still inside ``effect_store`` when
    ``runtime._release_resources`` reached ``boot.close_store()``.
    """

    pool = _pool(tmp_path)
    checked_out = threading.Event()
    may_finish = threading.Event()
    worked: list[object] = []
    failures: list[BaseException] = []

    def holder() -> None:
        connection = pool.connect()
        try:
            checked_out.set()
            assert may_finish.wait(timeout=30)
            # The whole point: still usable AFTER close() was called and blocked.
            worked.append(connection.execute("SELECT COUNT(*) FROM t").fetchone()[0])
        except BaseException as error:  # noqa: BLE001 — the probe reports, never swallows
            failures.append(error)
        finally:
            connection.close()

    closed = threading.Event()

    def teardown() -> None:
        pool.close()
        closed.set()

    holder_thread = threading.Thread(target=holder, name="holder")
    teardown_thread = threading.Thread(target=teardown, name="teardown")
    holder_thread.start()
    try:
        assert checked_out.wait(timeout=30)
        teardown_thread.start()
        # It must BLOCK while the checkout is live rather than disposing underneath it.
        assert not closed.wait(timeout=0.5)
    finally:
        may_finish.set()
        holder_thread.join(timeout=30)
        teardown_thread.join(timeout=30)

    assert not failures
    assert worked == [0]  # the statement ran on a live handle, after close() was pending
    assert closed.is_set()  # and close() completed once the checkout ended


def test_close_gives_up_on_a_stuck_checkout_instead_of_faulting(tmp_path, caplog) -> None:
    """A checkout that outlasts the wait leaves the handle OPEN, logged, and retryable.

    Leaking a file descriptor is recoverable (it is what every pre-pool unreachable store
    already did); closing it under a live statement is not.
    """

    path = tmp_path / "probe.sqlite3"
    pool = SqliteConnectionPool(str(path), timeout=0.05, name="stuck")
    seed = pool.connect()
    seed.execute("CREATE TABLE t (k TEXT)")
    seed.close()

    checked_out = threading.Event()
    may_finish = threading.Event()
    readings: list[object] = []

    def holder() -> None:
        connection = pool.connect()  # another thread: the case close() cannot barge into
        try:
            checked_out.set()
            assert may_finish.wait(timeout=30)
            readings.append(connection.execute("SELECT COUNT(*) FROM t").fetchone()[0])
        finally:
            connection.close()

    thread = threading.Thread(target=holder, name="stuck-holder")
    thread.start()
    try:
        assert checked_out.wait(timeout=30)
        with caplog.at_level("ERROR"):
            pool.close()
        assert "still checked out" in caplog.text
    finally:
        may_finish.set()
        thread.join(timeout=30)

    assert readings == [0]  # the stranded handle stayed usable instead of being freed

    # Still registered, so the next close() actually reclaims it.
    pool.close()
    path.unlink()
    assert not path.exists()


def test_dropping_a_pool_without_close_holds_the_file_until_gc(tmp_path) -> None:
    """The honest lifetime of an unclosed handle — do not claim refcount releases it.

    CPython's sqlite3 statement cache is ``lru_cache(n)(connection)``, i.e. a self-cycle,
    so ANY unclosed connection outlives its last reference (verified for a plain
    ``sqlite3.connect`` too, not just this pool). Stores that no ``AssembledRuntime.close()``
    reaches (app/fees, ``__main__``, the macro collector, ops scripts) therefore hold their
    file until a GC pass or process exit — which is what the pre-pool ``with self._connect()``
    sites already did. ``close()`` is the only prompt release.
    """

    path = tmp_path / "probe.sqlite3"
    gc.disable()
    try:
        pool = _pool(tmp_path)
        connection = pool.connect()
        connection.close()  # released to the pool, NOT closed
        del connection
        del pool

        with pytest.raises(PermissionError):
            path.unlink()
    finally:
        gc.enable()

    gc.collect()
    path.unlink()
    assert not path.exists()


def test_closing_the_pool_releases_the_file_without_a_gc_pass(tmp_path) -> None:
    """``close()`` must be the deterministic release (no cyclic-GC dependency)."""

    path = tmp_path / "probe.sqlite3"
    gc.disable()
    try:
        pool = _pool(tmp_path)
        connection = pool.connect()
        connection.close()

        pool.close()

        path.unlink()  # PermissionError here == close() did not really close
        assert not path.exists()
    finally:
        gc.enable()


def test_a_read_only_pooled_handle_survives_checkout_and_release(tmp_path) -> None:
    """The effect store's ``read_only=True`` pool opens ``file:...?mode=ro`` (uri=True).

    The pool reads ``PRAGMA foreign_keys`` at open and restores it on release; neither may
    fault on a read-only handle.
    """

    path = tmp_path / "ro.sqlite3"
    seed = sqlite3.connect(str(path))
    try:
        seed.execute("CREATE TABLE t (k TEXT)")
        seed.execute("INSERT INTO t VALUES ('x')")
        seed.commit()
    finally:
        seed.close()

    pool = SqliteConnectionPool(
        f"file:{path.resolve()}?mode=ro", timeout=10, uri=True, name="ro-probe"
    )
    try:
        first = pool.connect()
        try:
            assert first.execute("SELECT k FROM t").fetchone()[0] == "x"
        finally:
            first.close()
        second = pool.connect()
        try:
            assert second is first  # reused, not reopened
            assert second.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1
        finally:
            second.close()
    finally:
        pool.close()


def test_close_leaves_the_pool_usable(tmp_path) -> None:
    pool = _pool(tmp_path)
    try:
        pool.close()
        connection = pool.connect()
        try:
            connection.execute("INSERT INTO t (k, v) VALUES ('after-close', 1)")
        finally:
            connection.close()
    finally:
        pool.close()


# ── concurrency (the runtime calls one store instance from several threads) ──────────


def test_four_threads_hammer_one_store_instance(tmp_path) -> None:
    """Reducer executor + per-symbol scan threads share ONE store object in production."""

    store = SqliteObservationSnapshotStore(tmp_path / "observations.sqlite3")
    symbols = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")
    rounds = 25
    errors: list[BaseException] = []
    barrier = threading.Barrier(len(symbols))

    def worker(symbol: str) -> int:
        written = 0
        try:
            barrier.wait(timeout=30)
            for index in range(rounds):
                if store.record(
                    symbol,
                    NOW + timedelta(seconds=index),
                    captured_at=NOW + timedelta(seconds=index),
                    frame_id=f"{symbol}:{index}",
                    data_health="VALID",
                    regime="trend/expansion",
                    overlays="",
                    condition_evidence="probe",
                    condition_revision=1,
                    level_book_quality="VALID",
                    levels_json="[]",
                    mark_price=100.0 + index,
                ):
                    written += 1
                assert store.latest(symbol) is not None  # interleaved read on the same handle
        except BaseException as error:  # noqa: BLE001 — the probe reports, never swallows
            errors.append(error)
            raise
        return written

    try:
        with ThreadPoolExecutor(max_workers=len(symbols)) as executor:
            written = [future.result() for future in [
                executor.submit(worker, symbol) for symbol in symbols
            ]]

        assert not errors
        assert written == [rounds] * len(symbols)
        for symbol in symbols:
            row = store.latest(symbol)
            assert row is not None
            assert row.symbol == symbol
            assert row.mark_price == pytest.approx(100.0 + rounds - 1)
        assert len(store.latest_all()) == len(symbols)
    finally:
        store.close()
