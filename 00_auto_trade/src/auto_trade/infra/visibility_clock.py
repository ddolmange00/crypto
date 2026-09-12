"""Durable physical clock fence for post-commit visibility attestations."""
from __future__ import annotations

import math
import sqlite3


def attest_visibility_clock(connection: sqlite3.Connection, scope: str, observed: float) -> None:
    """Reject clock regression under the caller's existing SQLite write fence.

    This is the actual clock observation, not a source/event timestamp floor.
    Unsealed source rows remain retryable until the clock catches up. The fence
    survives reopening and source retention/reaping; it never rewrites receipts.
    """
    if not connection.in_transaction:
        raise RuntimeError("visibility clock requires the caller's write transaction")
    if not scope or isinstance(observed, bool) or not math.isfinite(observed):
        raise ValueError("visibility clock requires finite epoch seconds and a scope")
    connection.execute("""CREATE TABLE IF NOT EXISTS visibility_clocks_v1 (
        scope TEXT PRIMARY KEY, last_observed REAL NOT NULL)""")
    row = connection.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope = ?",
                             (scope,)).fetchone()
    if row is not None and observed < float(row[0]):
        raise ValueError("visibility clock regressed behind its durable observation")
    connection.execute("INSERT INTO visibility_clocks_v1 VALUES (?, ?) "
                       "ON CONFLICT(scope) DO UPDATE SET last_observed=excluded.last_observed",
                       (scope, observed))
