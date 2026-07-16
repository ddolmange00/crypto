"""Side-correct monotonic stop helpers."""

from __future__ import annotations

import math

from auto_trade.strategy.models import Side


def enforce_no_retreat(side: Side, current_stop: float, proposed_stop: float) -> float:
    if not all(math.isfinite(value) and value > 0 for value in (current_stop, proposed_stop)):
        raise ValueError("stop prices must be finite and positive")
    if side is Side.LONG:
        return max(current_stop, proposed_stop)
    if side is Side.SHORT:
        return min(current_stop, proposed_stop)
    raise ValueError("unsupported position side")


__all__ = ["enforce_no_retreat"]
