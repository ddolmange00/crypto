"""Fill model: conservative same-bar handling (no favorable-path picking).

Execution chronology (R6-F1 erratum fix):
- A signal with ``bar_idx == p`` is final at the CLOSE of bar ``p``.
- The earliest executable timestamp is the OPEN of bar ``p + 1``.
- The signal bar's already-formed high/low (which occurred BEFORE the close)
  must never be used for stop/target resolution of that entry.
- Engines enforce this by opening at executable pos ``e = p + 1`` with the
  entry fill at ``bars[e].open`` and starting resolution at ``e``.
"""

from __future__ import annotations

from ..campaign.events import AMBIGUOUS, stop_vs_target_order
from ..data.models import Bar


def earliest_executable_pos(signal_pos: int) -> int:
    """Return the earliest bar position executable for a signal at ``signal_pos``.

    Signal is final at signal-bar close; execution is next-bar open or later.
    """
    return signal_pos + 1


def resolve_bar(side: str, bar: Bar, entry: float, stop: float,
                target: float | None) -> str:
    """Return OUTCOME: 'STOP' | 'TARGET' | 'ORDER_AMBIGUOUS' | 'OPEN'.

    If both stop and target are touchable inside one OHLC bar and order is
    unknown -> AMBIGUOUS; caller must take the conservative branch (stop first).
    """
    hit_stop = bar.low <= stop if side == "LONG" else bar.high >= stop
    hit_tgt = target is not None and (
        bar.high >= target if side == "LONG" else bar.low <= target)
    if hit_stop and hit_tgt:
        if stop_vs_target_order(bar, stop, target) == AMBIGUOUS:  # type: ignore[arg-type]
            return AMBIGUOUS
    if hit_stop:
        return "STOP"
    if hit_tgt:
        return "TARGET"
    return "OPEN"
