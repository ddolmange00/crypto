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

Absent publish (replay/test harness with no injected macro worker) -> ``latest_within`` returns
None forever -> the manage tick's ``macro_context`` is None -> 기존 거동 그대로.

TWO INDEPENDENT LANES, ONE HOLDER (P2-O6)
=========================================
The holder carries two lanes with DIFFERENT producers, DIFFERENT clocks and SEPARATE slots:

  * the NUMERIC lane (US index / FRED fields, level regimes, gamma) — mixed keyless/credentialed,
    slow, published by the macro collector and read by ``latest_within``;
  * the EVENT lane (the FOMC/CPI/NFP schedule) — credential-free (``observe/event_window``),
    published every scan tick and read by ``latest_event_window``.

They are separate SLOTS, not one merged object, and that is load-bearing. A single merged slot made
the two lanes fight over one ``resolved_at``: the fast event lane advanced it every scan tick, which
then permanently REFUSED the slow numeric frame as "older than what we hold" — the numeric fields
would never land, and the news/volatility sizing axes that read them would go silently dead
(self-perpetuating starvation). With independent slots neither lane can refuse, overwrite or age the
other, and each read applies its own point-in-time + staleness gates.

The event lane's ``MarketContext.events`` field is NOT a decision input: the event-axis SSOT is
``latest_event_window`` (read-time resolution from the published schedule). A collector-stamped
``events`` value stays on the context purely as that frame's own journal stamp.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Optional

from auto_trade.market_data.event_window import (
    EVENT_WINDOW_MAX_AGE_SECONDS,
    EventSchedulePublication,
    EventWindowFact,
    grade_event_window,
)
from auto_trade.market_data.market_context import MarketContext


class LatestMarketContextHolder:
    """A lock-guarded holder for the newest NUMERIC macro frame and the newest EVENT schedule."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._context: Optional[MarketContext] = None
        self._event_publication: Optional[EventSchedulePublication] = None
        # EVENT-lane publication identity. It advances only when the published CONTENT changes (see
        # ``publish_event_window``), so two consumers reading the same content read the same number.
        # IDENTITY ONLY — in-process, restarts at 0, never ordered or persisted (contract in
        # ``observe/event_window`` module docstring). Durable content identity = ``schedule_digest``.
        self._revision = 0

    @property
    def revision(self) -> int:
        """Identity of the currently held EVENT publication (0 = nothing published yet)."""
        with self._lock:
            return self._revision

    def publish(self, context: MarketContext) -> None:
        """Replace the held NUMERIC frame, unless that would move its lane BACKWARDS in time.

        A cycle may publish more than once (the macro lanes land first, then the slower options lane
        enriches the same frame), and two cycles can overlap if one runs long. Both make ordering a
        real concern, so an OLDER ``resolved_at`` is refused: the numeric slot may only ever move
        forward or be re-published at the same instant.

        This lane is judged ONLY against previous numeric publications — the event lane has its own
        slot and clock, so an event publication can neither age nor refuse a numeric frame (the
        starvation latch that a merged slot created).
        """
        if not isinstance(context, MarketContext):
            raise ValueError("context must be a MarketContext")
        with self._lock:
            held = self._context
            if held is not None and context.resolved_at < held.resolved_at:
                return
            self._context = context

    def publish_event_window(self, publication: EventSchedulePublication) -> None:
        """Publish the EVENT lane's schedule (the credential-free producer's only write path).

        Ordering: an older ``published_at`` is refused (a late/slow producer cycle cannot walk the
        lane backwards). Identity: a re-publication of the SAME content (same schedule digest, source
        and failure state) keeps the current revision, so ``revision`` means "which reading" and not
        "how many ticks have passed" — a consumer comparing two facts for identity is not defeated by
        a producer that simply re-published the same constant.
        """
        if not isinstance(publication, EventSchedulePublication):
            raise ValueError("publication must be an EventSchedulePublication")
        with self._lock:
            held = self._event_publication
            if held is not None and publication.published_at < held.published_at:
                return
            same_content = held is not None and held.content_key == publication.content_key
            self._event_publication = publication
            if not same_content:
                self._revision += 1

    def latest_event_window(
        self,
        now: datetime,
        max_age_seconds: float = EVENT_WINDOW_MAX_AGE_SECONDS,
    ) -> EventWindowFact:
        """The versioned EVENT_WINDOW fact as-of ``now`` — the single read for every consumer.

        The window is resolved AT ``now`` from the published schedule (read-time grading), so a
        window that opens or closes between two publications is seen exactly on its boundary rather
        than up to a staleness bound late. Never returns None and never raises: an unusable read
        comes back as a fact whose ``source_status`` says WHY (missing / stale / future / error /
        schedule_exhausted / before_coverage), which is what keeps "no window" distinguishable
        from "no reading".
        """
        with self._lock:
            publication = self._event_publication
            revision = self._revision
        return grade_event_window(
            publication,
            available_at=now,
            revision=revision,
            max_age_seconds=max_age_seconds,
        )

    def latest_within(self, now: datetime, max_age_seconds: float) -> Optional[MarketContext]:
        """The held NUMERIC frame iff it is in the past (<= now) AND fresher than ``max_age_seconds``.

        Returns None when no numeric frame has been published (for example an isolated replay/test
        harness; production keyless Yahoo/Deribit lanes can publish here), the held frame
        resolved AFTER ``now`` (clock-skew lookahead guard), or it is older than the staleness bound.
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
