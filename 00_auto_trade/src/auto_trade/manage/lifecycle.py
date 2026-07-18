"""Pure replayable 7-state lifecycle reducer (Goal.md §5, 123-124).

Lifecycle is ``SEED | PROOF | TREND_ALIVE | EXHAUSTION | EXIT_PENDING | CLOSED |
UNKNOWN_RECONCILE``. It is classified exactly once per tick and injected into every consumer
so no module recomputes runner/exhaustion independently (the V2 same-tick contradiction —
``trade/manage/lifecycle_state.py`` reference only, never imported).

The payoff core (SEED/PROOF/TREND_ALIVE/EXHAUSTION) mirrors the V2 pure classifier: a position
is *proven* once ``favorable_r >= proof_r``; a proven runner stays ``TREND_ALIVE`` while the
trend is aligned and giveback stays within cap, otherwise it is ``EXHAUSTION``. Before proof it
is ``SEED`` inside the fill grace and ``PROOF`` afterwards. The three process states dominate:
an unknown order forces ``UNKNOWN_RECONCILE``, a fully closed position is ``CLOSED``, and an
in-flight exit is ``EXIT_PENDING`` — so a stale payoff read can never mask a reconcile need.

Reducer discipline:

* deterministic and idempotent — same inputs give the same state, and re-feeding the output as
  ``prior`` is a fixpoint (``classify(classify(x)) == classify(x)``);
* two histories are impossible and rejected as illegal transitions: returning to ``SEED`` from
  any non-SEED state (fill grace is monotonic in time), and leaving ``CLOSED`` for the payoff or
  exit core. ``CLOSED`` is terminal for those states but is *not* strictly absorbing: a ghost or
  orphan order observed after close legitimately reopens ``UNKNOWN_RECONCILE`` (a reconcile need,
  never a crash), and that reconcile may return to ``CLOSED`` once resolved.
"""

from __future__ import annotations

import math
from enum import Enum
from typing import Optional


class LifecycleState(str, Enum):
    SEED = "seed"
    PROOF = "proof"
    TREND_ALIVE = "trend_alive"
    EXHAUSTION = "exhaustion"
    EXIT_PENDING = "exit_pending"
    CLOSED = "closed"
    UNKNOWN_RECONCILE = "unknown_reconcile"


# proof_r / giveback_cap default 0.5 = V2 ats-validated calibration reused (0-A: documented
# basis, not an intuited constant). Callers may override per style once 09 IC matures.
_DEFAULT_PROOF_R = 0.5
_DEFAULT_GIVEBACK_CAP = 0.5


def _classify_payoff(
    within_grace: bool,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    proof_r: float,
    giveback_cap: float,
) -> LifecycleState:
    if favorable_r is None or not math.isfinite(float(favorable_r)):
        return LifecycleState.SEED if within_grace else LifecycleState.PROOF
    fav = float(favorable_r)
    if fav < proof_r:
        return LifecycleState.SEED if within_grace else LifecycleState.PROOF
    # Proven. Peak unknown/corrupt → giveback unevaluable → cannot confirm a live runner →
    # EXHAUSTION (the same conservative fallback the V2 core takes).
    if max_favorable_r is None or not math.isfinite(float(max_favorable_r)):
        return LifecycleState.EXHAUSTION
    # Normalize the peak against the current favorable read: observation lag can leave the
    # recorded max stale below a fresh ``fav`` (a new high in progress), which is a live runner,
    # not giveback. ``peak >= fav`` afterwards, so giveback is non-negative by construction.
    peak = max(float(max_favorable_r), fav)
    giveback = peak - fav
    if trend_aligned is True and giveback <= giveback_cap:
        return LifecycleState.TREND_ALIVE
    return LifecycleState.EXHAUSTION


def _is_legal_transition(
    prior: Optional[LifecycleState], target: LifecycleState
) -> bool:
    if prior is None or prior is target:
        return True
    if prior is LifecycleState.CLOSED:
        # Terminal for the payoff/exit core, but a ghost/orphan order observed after close
        # legitimately reopens a reconcile need — never a crash. Every other exit is illegal.
        return target is LifecycleState.UNKNOWN_RECONCILE
    if target is LifecycleState.SEED:
        return False  # fill grace is monotonic — SEED is never re-entered
    return True


def classify_lifecycle(
    *,
    prior: Optional[LifecycleState] = None,
    is_closed: bool,
    has_unknown_orders: bool,
    exit_pending: bool,
    within_grace: bool,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    proof_r: float = _DEFAULT_PROOF_R,
    giveback_cap: float = _DEFAULT_GIVEBACK_CAP,
) -> LifecycleState:
    """Classify the single lifecycle state for this tick and reject illegal transitions.

    Process states dominate the payoff core in reconcile-safety order: an unknown order is
    resolved before a close is declared, and an in-flight exit is not reclassified as a runner.
    Raises ``ValueError`` on a non-finite/out-of-range ``proof_r``/``giveback_cap`` (silent
    distortion of the payoff core is forbidden) or an impossible transition (leaving CLOSED for
    anything but UNKNOWN_RECONCILE, or re-entering SEED).
    """
    if not math.isfinite(proof_r) or proof_r <= 0:
        raise ValueError("proof_r must be finite and positive")
    if not math.isfinite(giveback_cap) or giveback_cap < 0:
        raise ValueError("giveback_cap must be finite and non-negative")
    if has_unknown_orders:
        target = LifecycleState.UNKNOWN_RECONCILE
    elif is_closed:
        target = LifecycleState.CLOSED
    elif exit_pending:
        target = LifecycleState.EXIT_PENDING
    else:
        target = _classify_payoff(
            within_grace,
            favorable_r,
            max_favorable_r,
            trend_aligned,
            proof_r,
            giveback_cap,
        )
    if not _is_legal_transition(prior, target):
        raise ValueError(
            f"illegal lifecycle transition {prior} -> {target}"
        )
    return target


__all__ = ["LifecycleState", "classify_lifecycle"]
