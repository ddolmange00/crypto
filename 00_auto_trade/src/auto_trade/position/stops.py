"""Side-correct monotonic stop helpers + version-guarded stop CAS (Goal.md §4.2).

``enforce_no_retreat`` is the raw directional clamp (long stops only rise, short
stops only fall). ``apply_stop_update`` wraps it with a compare-and-set on the
position version so a *stale* manager write can never overwrite a fresher stop,
and reports a no-op when the clamp yields no improvement (churn suppression).

Wiring contract for 42f: this CAS is the **single funnel** for every payoff stop
candidate (``runner_trail_stop`` / ``breakeven_stop``). Managers must route stop moves
through :func:`apply_stop_update` rather than writing ``current_stop`` directly, so the
no-retreat direction and stale-version rejection are enforced in one place.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from auto_trade.strategies.models import Side

_REASON_ACCEPTED = "accepted"
_REASON_STALE_VERSION = "stale_version"
_REASON_NO_IMPROVEMENT = "no_improvement"


def enforce_no_retreat(side: Side, current_stop: float, proposed_stop: float) -> float:
    if not all(math.isfinite(value) and value > 0 for value in (current_stop, proposed_stop)):
        raise ValueError("stop prices must be finite and positive")
    if side is Side.LONG:
        return max(current_stop, proposed_stop)
    if side is Side.SHORT:
        return min(current_stop, proposed_stop)
    raise ValueError("unsupported position side")


@dataclass(frozen=True)
class StopUpdateOutcome:
    """Result of a version-guarded stop update.

    ``accepted`` is True only when the version matched and the clamp strictly
    improved the stop; ``effective_stop`` carries the new stop in that case and is
    ``None`` otherwise. ``reason`` is one of ``accepted`` / ``stale_version`` /
    ``no_improvement``.
    """

    accepted: bool
    effective_stop: Optional[float]
    reason: str


def apply_stop_update(
    side: Side,
    current_stop: float,
    proposed_stop: float,
    *,
    position_version: int,
    expected_position_version: int,
) -> StopUpdateOutcome:
    """Compare-and-set a protective stop against the position version.

    A mismatch (``position_version != expected_position_version``) means a stale
    manager is trying to write over a fresher stop -> rejected untouched. On a match
    the directional :func:`enforce_no_retreat` clamp runs; if it returns the existing
    stop the update is a no-op (``no_improvement``), else the improved stop is accepted.
    Versions must be non-negative ints (``bool`` rejected). Input validation is
    path-independent: a non-finite/non-positive stop raises *before* the version
    compare, so a corrupt stop is never silently swallowed as ``stale_version``.
    """
    for name, version in (
        ("position_version", position_version),
        ("expected_position_version", expected_position_version),
    ):
        if isinstance(version, bool) or not isinstance(version, int) or version < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if not all(math.isfinite(value) and value > 0 for value in (current_stop, proposed_stop)):
        raise ValueError("stop prices must be finite and positive")
    if position_version != expected_position_version:
        return StopUpdateOutcome(False, None, _REASON_STALE_VERSION)
    clamped = enforce_no_retreat(side, current_stop, proposed_stop)
    if clamped == current_stop:
        return StopUpdateOutcome(False, None, _REASON_NO_IMPROVEMENT)
    return StopUpdateOutcome(True, clamped, _REASON_ACCEPTED)


__all__ = ["StopUpdateOutcome", "apply_stop_update", "enforce_no_retreat"]
