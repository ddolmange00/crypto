"""Thread-safe single-slot holder for the latest O6 :class:`MarketContext` (B4 plumbing).

The macro-collector runs on a SLOW (minutes) worker thread and the manage tick reads on the
reducer thread, so the newest ``MarketContext`` crosses threads through this one-slot mailbox:
the collector ``publish``es each cycle, the manage pipeline ``latest_within``s it.

TWO SAFETY GATES on the read (both here, not at the call site, so no consumer can forget them):

  * **Point-in-time (lookahead):** a context whose ``resolved_at`` is AFTER the decision ``now``
    (a clock skew across threads) is refused (returns None) — a live manage decision never reads
    a macro frame from its own future. (Each :class:`MacroField`'s own ``event_time`` is already
    <= its ``resolved_at`` in the collector, so a returned context is fully in the past.)
  * **Staleness:** a context older than ``max_age_seconds`` is refused — if the macro worker has
    died (feed DEAD across many cycles, or the loop crashed), the manage tick degrades to "no
    macro context" (byte-identical to the pre-B4 pure profit gate) rather than acting on an
    ancient read. This bound is on ``resolved_at`` (WHEN the worker last assembled), NOT on the
    field event_time — a SESSION_CLOSED field legitimately holds an old close while the worker
    itself ran seconds ago.

Absent publish (keyless deploy / every test with no macro worker) -> ``latest_within`` returns
None forever -> the manage tick's ``macro_context`` is None -> 기존 거동 그대로.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Optional

from auto_trade.observe.market_context import MarketContext


class LatestMarketContextHolder:
    """A lock-guarded single slot holding the most recently published ``MarketContext``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._context: Optional[MarketContext] = None

    def publish(self, context: MarketContext) -> None:
        """Replace the held context, unless that would move the slot BACKWARDS in time.

        A cycle may publish more than once (the macro lanes land first, then the slower options lane
        enriches the same frame), and two cycles can overlap if one runs long. Both make ordering a
        real concern, so an OLDER ``resolved_at`` is refused: the slot may only ever move forward or
        be re-published at the same instant. Without this, a slow cycle finishing late could
        overwrite a newer frame and hand the manage tick staler evidence than it already had.
        """
        if not isinstance(context, MarketContext):
            raise ValueError("context must be a MarketContext")
        with self._lock:
            held = self._context
            if held is not None and context.resolved_at < held.resolved_at:
                return
            self._context = context

    def latest_within(self, now: datetime, max_age_seconds: float) -> Optional[MarketContext]:
        """The held context iff it is in the past (<= now) AND fresher than ``max_age_seconds``.

        Returns None when nothing has been published, the held context resolved AFTER ``now``
        (clock-skew lookahead guard), or it is older than the staleness bound.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if max_age_seconds <= 0:
            raise ValueError("max_age_seconds must be positive")
        with self._lock:
            context = self._context
        if context is None:
            return None
        resolved_at = context.resolved_at
        if resolved_at.tzinfo is None or resolved_at.utcoffset() is None:
            return None
        if resolved_at > now:  # future-dated frame (thread clock skew) — never read ahead.
            return None
        if now - resolved_at > timedelta(seconds=max_age_seconds):
            return None
        return context


__all__ = ["LatestMarketContextHolder"]
