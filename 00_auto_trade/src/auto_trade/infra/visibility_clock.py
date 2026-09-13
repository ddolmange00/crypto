"""Durable physical clock fence for post-commit visibility attestations."""
from __future__ import annotations

import math
import sqlite3

#: Sub-tick tie-break tolerance between a DECISION coordinate and a physical store clock.
#:
#: The tick clock carries a +1us monotonic tie-breaker (``app/ticks.RuntimeTicks._monotonic_now``)
#: whenever the injected/host clock has not advanced between two ticks, so a decision coordinate
#: legitimately leads a store clock sampled microseconds later. That lead is an artefact of the
#: tie-breaker, not a clock fault; a lead LARGER than this tolerance is a real fault (e.g. a
#: backwards host-clock step) and must still fail closed. One SSOT so the gate, the exposure
#: publisher and the campaign journal cannot drift apart.
CLOCK_TIEBREAK_TOLERANCE_SECONDS = 0.001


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


def clock_trails_evidence(observed: float, evidence: float, *,
                          tolerance: float = CLOCK_TIEBREAK_TOLERANCE_SECONDS) -> bool:
    """True when a physical observation trails its evidence by MORE than the sub-tick tie-break.

    Callers fence ``observed`` (the RAW physical read) through :func:`attest_visibility_clock`
    and then stamp their durable row at ``max(observed, evidence)`` — the row never predates the
    event it records, and no clock observation is invented. This predicate decides only the
    remaining question: is the trail a tie-breaker artefact (False, floor and continue) or a real
    clock fault (True, fail closed)? Same floor idiom as the receipt seals in
    ``infra/scenario_store`` (``visible_at_us=MAX(written_at_us,?)``).
    """
    if not math.isfinite(observed) or not math.isfinite(evidence) or not math.isfinite(tolerance):
        raise ValueError("clock tie-break requires finite epoch seconds")
    return evidence - observed > tolerance


def stamp_after_cutoff(stamp: float, cutoff: float,
                       tolerance: float = CLOCK_TIEBREAK_TOLERANCE_SECONDS) -> bool:
    """True when a durable row's stamp leads a same-tick read cutoff by MORE than the tie-break.

    The read-side twin of :func:`clock_trails_evidence`. Every campaign/exposure row stamps
    ``written_at``/``visible_at`` at the later of the physical clock and the decision coordinate
    it records (the floor idiom), and that coordinate carries the tick clock's +1us monotonic
    tie-breaker (``app/ticks.RuntimeTicks._monotonic_now``). A reader that samples the RAW store
    clock as its cutoff therefore sees an available row stamped microseconds AHEAD of itself.
    Sub-tick leads are that bookkeeping artefact, not knowledge from the future; anything larger
    is still treated as unavailable, so the PIT/no-lookahead intent of each call site is kept
    (replay/live tick coordinates are seconds apart, far outside this tolerance).
    """
    return clock_trails_evidence(cutoff, stamp, tolerance=tolerance)
