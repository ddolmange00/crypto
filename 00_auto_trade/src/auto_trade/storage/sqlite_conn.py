"""Thread-local SQLite connection reuse behind each store's ``_connect()`` seam.

Every durable store used to open **and close** a fresh ``sqlite3`` connection per method
call. A 600-tick replay profile measured 18,053 ``sqlite3.connect`` calls (~30 per tick,
~24s of connect+close for 600 ticks ≈ 10% of tick cost) — pure per-call setup, zero
useful work.

This pool keeps **one connection per (pool, thread)** so a store method reuses the
calling thread's handle instead of opening a new one. It is deliberately invisible to
call sites: ``connect()`` returns a :class:`PooledConnection` whose ``close()`` (and
``with connection:`` exit) *releases* the handle instead of closing it, so the existing
``finally: connection.close()`` / ``with closing(self._connect()) as c, c:`` /
``with self._connect() as c:`` shapes keep working unchanged.

Semantics a released handle is restored to (a reused connection must be
indistinguishable from a freshly opened one):

* **transaction state** — a release inside a transaction rolls back (exactly what the
  old ``close()`` did implicitly) and logs loudly, because reaching it means a caller
  left a transaction open on an abnormal path.
* **``PRAGMA foreign_keys``** — per-*connection* state that several write paths turn ON
  (``effect_store.claim`` / ``prepare_management``, ``scenario_store.write_candidate``).
  The value observed when the handle was opened is restored on release, so no later
  method inherits an enforcement mode it never asked for.
* **reentrancy** — a *nested* checkout (a second ``connect()`` on the same thread before
  the first was released) returns a fresh, unpooled connection, so reentrant paths keep
  the independent-connection isolation they had before.

CALLER CONTRACT — **a handle is dead to its caller once released.** ``close()`` and the
``with connection:`` exit do not close anything: they alias the handle back into the pool,
where the very next ``_connect()`` on this thread hands it to someone else. So a call site
must never touch a connection after its ``with`` block / ``close()``, and must never
release it twice through two different constructs that still have work between them. The
tree's ``with closing(self._connect()) as c, c:`` shape (kill.py) releases at BOTH exits
and is only safe because nothing follows it — do not point that shape at a pooled store.

Threading: one handle per thread, and each thread only ever touches its own — except
``close()``, which closes them all. That is why the handles are opened with
``check_same_thread=False``: **an unclosed sqlite connection is never freed by refcount**
(measured on CPython 3.12: the statement cache is ``functools.lru_cache(n)(connection)``,
i.e. a self-reference cycle, so a dropped connection survives until a cyclic-GC pass),
so a teardown that cannot close another thread's idle handle guarantees nothing — it
would leave the run's files pinned on Windows for an unbounded time.

Cross-thread close is only safe for an **idle** handle, and that is enforced here rather
than assumed. A checkout holds the handle's ``_use_lock`` for its whole duration and
``close()`` must acquire that lock before disposing, so a teardown can never free the
native connection under a running statement. This is not a theoretical hazard: it is the
crash. 실측 2026-08-16 (Windows 11 / CPython 3.12.10) — four threads looping
``connect() -> SELECT -> close()`` while another thread called ``pool.close()`` took a
``Windows fatal exception: access violation`` in 3 runs out of 3, and the reported fault
frame was *arbitrary* (``worker``'s SELECT, ``_open``'s ``sqlite3.connect``, and in the
runtime an unrelated pure-Python list comprehension in ``observe/indicators.py``) because
a freed sqlite object corrupts the heap and the next allocation anywhere pays for it.
The live trigger was real: ``loops.CadencedLoop.run`` cancels a tick on its timeout and
``supervisor._supervise`` cancels it at stop, but neither can interrupt a callable already
running in ``run_in_executor(None, ...)`` — so ``ticks._run_calibration_sync`` was still
inside ``effect_store.terminalize_settled_orders`` when ``runtime._release_resources``
reached ``boot.close_store()``.

This build reports ``sqlite3.threadsafety == 3`` (SQLite serialized mode), so concurrent
*use* is fine; it is concurrent use-and-free that is not. The remaining cost of
``check_same_thread=False`` is that Python's same-thread guard no longer catches a handle
smuggled across threads; the pool logs an error if a release ever arrives from the wrong
thread.

The registry is a ``WeakSet`` and a handle's back-reference to its pool is a
``weakref.proxy``, so the pool adds no cycle of its own: dropping a store drops its pool
and thread-local map immediately. The handles it owned are still only *finalized* by the
cyclic GC (the sqlite3 cycle above) — call ``close()`` when the release must be prompt.
Stores that no ``AssembledRuntime.close()`` reaches (``app/fees.py``, ``app/__main__.py``,
``observe/macro_collector.py``, ``scripts/ops/prune_dead_scenarios.py``) therefore hold
their files until GC or process exit, exactly as an unclosed connection always did.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import weakref
from typing import Optional

logger = logging.getLogger(__name__)


class PooledConnection(sqlite3.Connection):
    """Connection whose ``close()``/context exit returns it to its pool.

    ``_pool`` is ``None`` for handles the pool intentionally does not own (nested
    checkouts) — those close for real, exactly like the pre-pool behavior. When it is set
    it is a ``weakref.proxy``: a handle must not keep its pool (and through it that pool's
    whole thread-local map) alive, so a dropped store's pool dies at once. A dead proxy
    means the pool is gone and nobody can hand this handle out again — close for real.
    """

    _pool: Optional["SqliteConnectionPool"] = None
    #: Held for the whole checkout (``connect()`` acquires, ``release()`` drops) so a
    #: teardown on another thread cannot dispose this handle mid-statement. Reentrant
    #: because ``release()`` still holds it when it hands a sick handle to ``_discard``,
    #: which must dispose under the same guard. ``None`` on the unpooled nested handles,
    #: which no pool owns and no ``close()`` ever reaches.
    _use_lock: Optional["threading._RLock"] = None
    #: ``threading.get_ident()`` of the thread currently inside a checkout, else ``None``.
    #: Checkout state lives on the HANDLE, not in the pool's thread-local map, because
    #: ``close()`` replaces that map wholesale: a handle checked out while a teardown ran
    #: would otherwise fail its own ``release()`` guard and strand ``_use_lock`` forever
    #: (실측: every later ``close()`` then burned the full timeout and the process hung).
    _checked_out_by: Optional[int] = None
    #: Set by :meth:`dispose` so a thread that was waiting on ``_use_lock`` while a
    #: teardown closed the handle takes a fresh one instead of a dead one.
    _disposed: bool = False

    def close(self) -> None:
        pool = self._pool
        if pool is None:
            super().close()
            return
        try:
            pool.release(self)
        except ReferenceError:
            super().close()

    def __exit__(self, exc_type, exc, traceback):  # type: ignore[override]
        # ``with connection:`` commits/rolls back; that is also where the caller is done
        # with a handle it never explicitly closes (``with self._connect() as c:``), so it
        # is a release point. ``finally`` so a failing COMMIT cannot strand the handle.
        try:
            return super().__exit__(exc_type, exc, traceback)
        finally:
            pool = self._pool
            if pool is not None:
                try:
                    pool.release(self)
                except ReferenceError:
                    super().close()

    def dispose(self) -> None:
        """Really close the handle. **Callers must hold ``_use_lock``** (module docstring)."""

        self._pool = None
        self._disposed = True
        super().close()


#: A thread that keeps taking *nested* checkouts without ever getting a pooled one has
#: stopped honoring the release convention (a handle checked out and never closed). The
#: optimization is then silently off for that thread, so say so once per streak.
_NESTED_STREAK_WARN = 8


class SqliteConnectionPool:
    """One reusable ``sqlite3`` connection per (pool instance, thread).

    Construction takes the connection parameters as data — never a callable bound to the
    owning store — and a handle's back-reference is a ``weakref.proxy``, so the pool adds
    no reference cycle of its own: dropping the store drops the pool and its thread-local
    map at once. It does NOT make the handles refcount-collectable — sqlite3's own
    statement-cache self-cycle decides that (module docstring), so a prompt release needs
    ``close()``.
    """

    def __init__(
        self,
        database: str,
        *,
        timeout: float,
        uri: bool = False,
        name: str,
    ) -> None:
        self._database = database
        self._timeout = float(timeout)
        self._uri = bool(uri)
        self._name = name
        self._local = threading.local()
        self._lock = threading.Lock()
        self._handles: "weakref.WeakSet[PooledConnection]" = weakref.WeakSet()
        self._nested_checkouts = 0

    # -- checkout / release ----------------------------------------------------------
    def connect(self) -> sqlite3.Connection:
        """Return this thread's connection (opening it on first use)."""

        connection: Optional[PooledConnection] = getattr(self._local, "connection", None)
        if connection is not None and connection._disposed:
            # A teardown closed this thread's IDLE handle. (A busy one cannot land here:
            # a checkout holds ``_use_lock``, which ``close()`` must take before disposing.)
            self._local.connection = None
            connection = None
        if connection is not None and connection._checked_out_by is not None:
            # Reentrant checkout: the caller already holds this thread's handle. Hand out
            # an independent one so a nested transaction can never touch the outer one.
            streak = getattr(self._local, "nested_streak", 0) + 1
            self._local.nested_streak = streak
            with self._lock:
                self._nested_checkouts += 1
            if streak == _NESTED_STREAK_WARN:
                # Genuine reentrancy unwinds (the outer releases, the next checkout is
                # pooled and resets the streak), so a streak this long means a handle was
                # checked out and never released on this thread — every connect() from here
                # pays a full open again.
                logger.warning(
                    "%s: %d nested checkouts in a row on thread %s — a pooled connection "
                    "was never released; connection reuse is off for this thread",
                    self._name,
                    streak,
                    threading.current_thread().name,
                )
            return self._open(pooled=False)
        if connection is not None and connection.in_transaction:
            # Only reachable when a release could not clean the handle (its ROLLBACK
            # failed). Never inherit a half-open transaction: drop it and open fresh.
            logger.error(
                "%s: discarding a pooled connection left inside a transaction", self._name
            )
            self._discard(connection)
            connection = None
        while True:
            if connection is None:
                connection = self._open(pooled=True)
                self._local.connection = connection
            # Taken for the whole checkout so a concurrent ``close()`` cannot free the
            # native connection under the statements that follow (module docstring).
            connection._use_lock.acquire()  # type: ignore[union-attr]
            if not connection._disposed:
                break
            # A teardown won the race for this handle while we waited; take a fresh one.
            connection._use_lock.release()  # type: ignore[union-attr]
            self._local.connection = None
            connection = None
        connection._checked_out_by = threading.get_ident()
        self._local.nested_streak = 0
        return connection

    def release(self, connection: PooledConnection) -> None:
        """Return a pooled handle to its thread (idempotent)."""

        owner = connection._checked_out_by
        if owner is None:
            # Already released. The tree's ``with closing(self._connect()) as c, c:`` shape
            # (kill.py) releases at BOTH exits, and dropping ``_use_lock`` twice would raise.
            return
        if owner != threading.get_ident():
            # Not this thread's handle — closing it here would be a cross-thread close.
            logger.error("%s: release of a foreign pooled connection ignored", self._name)
            return
        try:
            if connection.in_transaction:
                # The pre-pool ``close()`` rolled this back implicitly; do the same, but say
                # so — a caller reaching here exited an open transaction on an abnormal path.
                logger.error(
                    "%s: pooled connection released inside a transaction; rolling back",
                    self._name,
                )
                try:
                    connection.rollback()
                except sqlite3.Error:
                    logger.exception(
                        "%s: rollback of a released connection failed", self._name
                    )
                    self._discard(connection)
                    return
            try:
                self._restore_pragmas(connection)
            except sqlite3.Error:
                logger.exception("%s: could not restore connection pragmas", self._name)
                self._discard(connection)
                return
        finally:
            # The checkout is over on every path, including the ``_discard`` ones (that
            # dispose happens under this same reentrant lock, as ``dispose`` requires).
            connection._checked_out_by = None
            lock = connection._use_lock
            if lock is not None:
                lock.release()

    def close(self) -> None:
        """Close every handle this pool opened, including other threads' (teardown/tests).

        What is guaranteed: when this returns, every handle the pool knows about has had
        ``sqlite3.Connection.close()`` called on it — bar the ones still checked out past the
        wait below, which are logged and kept for a retry — so the OS file handles (and the
        WAL / SHM sidecars) are released even though the Python objects may linger in the
        sqlite3 statement-cache cycle until a GC pass. Dropping the references alone would
        NOT do this — see the module docstring.

        Correctness does NOT rest on the caller having joined every thread first — that
        assumption is what crashed the process (module docstring: the runtime joins only its
        dedicated reducer executor, never the loop's default executor, and a cancelled tick
        leaves its executor callable running). Each handle is disposed only while holding its
        ``_use_lock``, so a checkout in flight is *waited out*, never freed underneath.

        The wait is bounded by the pool's own sqlite busy timeout — the same order as the
        longest single operation a handle can be inside. A handle still checked out after
        that is left OPEN and kept registered for a later ``close()``: an open handle costs a
        file descriptor until GC (exactly what every pre-pool unreachable store already did),
        while closing it costs the process.

        The lock is reentrant, so a thread that calls this while holding its OWN checkout
        still disposes it — correctly: that thread is here, not inside a statement, so there
        is nothing to free underneath. Only *other* threads' checkouts are waited out.

        Idempotent, and the pool stays usable: a later ``connect()`` opens a fresh handle.
        """

        with self._lock:
            handles = tuple(self._handles)
            self._handles.clear()
        self._local = threading.local()
        stranded: list[PooledConnection] = []
        for handle in handles:
            lock = handle._use_lock
            if lock is not None and not lock.acquire(timeout=self._timeout):
                logger.error(
                    "%s: pooled connection still checked out after %.1fs; leaving it open "
                    "(freeing it under a live statement faults the process)",
                    self._name,
                    self._timeout,
                )
                stranded.append(handle)
                continue
            try:
                handle.dispose()
            except sqlite3.Error:
                logger.warning(
                    "%s: pooled connection did not close cleanly", self._name, exc_info=True
                )
            finally:
                if lock is not None:
                    lock.release()
        if stranded:
            with self._lock:
                self._handles.update(stranded)

    @property
    def nested_checkouts(self) -> int:
        """Count of reentrant checkouts served with an unpooled connection."""

        with self._lock:
            return self._nested_checkouts

    # -- internals ------------------------------------------------------------------
    def _open(self, *, pooled: bool = True) -> PooledConnection:
        connection: PooledConnection = sqlite3.connect(  # type: ignore[assignment]
            self._database,
            timeout=self._timeout,
            isolation_level=None,
            uri=self._uri,
            factory=PooledConnection,
            # Not "so several threads may share a handle" — they never do (one per thread).
            # It is so ``close()`` can actually close them; see the module docstring.
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        if not pooled:
            return connection
        connection._foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        # weakref: the handle must not keep its pool alive (see the class docstring).
        connection._pool = weakref.proxy(self)
        connection._use_lock = threading.RLock()
        with self._lock:
            self._handles.add(connection)
        return connection

    @staticmethod
    def _restore_pragmas(connection: PooledConnection) -> None:
        """Reset per-connection PRAGMA state to what a fresh handle would carry."""

        opened_with = getattr(connection, "_foreign_keys", None)
        if opened_with is None:
            return
        current = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        if current != opened_with:
            connection.execute(f"PRAGMA foreign_keys={int(opened_with)}")

    def _discard(self, connection: PooledConnection) -> None:
        """Drop a sick handle. Disposes under ``_use_lock`` — reentrant for the ``release()``
        callers, which are already inside the checkout."""

        self._local.connection = None
        with self._lock:
            self._handles.discard(connection)
        lock = connection._use_lock
        if lock is not None:
            lock.acquire()
        try:
            connection.dispose()
        except sqlite3.Error:
            logger.debug("%s: discard could not close the handle", self._name, exc_info=True)
        finally:
            if lock is not None:
                lock.release()


__all__ = ["PooledConnection", "SqliteConnectionPool"]
