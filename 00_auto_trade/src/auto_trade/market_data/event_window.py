"""EVENT_WINDOW — the single versioned provenance axis for scheduled macro events (P2-O6).

WHY THIS MODULE EXISTS (the audit it closes, 2026-07-26)
=======================================================
Before this slice the scheduled-event hazard existed TWICE and worked ZERO times:

  * ``observe/macro_calendar.py`` could resolve a FOMC/CPI/NFP window with no network at all, but
    the only thing that ever published it was the macro collector — and the collector is built ONLY
    when a Finnhub/FRED credential is configured. A keyless deploy therefore had NO producer, so
    the ×0.5 release-window sizing in ``app/entry_execution.py`` never fired once in live.
  * ``observe/conditions.py`` reported ``EVENT_WINDOW`` as ``no_feed(o6_macro_calendar_unbuilt)``
    while that very feed sat in the same package — the snapshot said "no such fact" about a fact it
    could have computed.

WHAT IS PUBLISHED IS THE SCHEDULE, NOT THE WINDOW (read-time grading)
====================================================================
A publication (:class:`EventSchedulePublication`) carries the SCHEDULE + its digest, and the window
is resolved at the instant a consumer READS it (``grade_event_window(..., available_at=now)``).
Freezing a resolved window at publish time was a real defect: with any staleness bound at all, a
window that OPENED after the last publication would be missed for the whole bound (and one that had
CLOSED would keep being applied). The schedule is a constant, so re-resolving per read costs
arithmetic over ~56 timestamps and makes the D-3h / D+1h boundaries EXACT for every consumer.

STATUS AXIS (the six distinctions the audit demanded)
====================================================
``EventWindowFact.label`` collapses the two axes into ONE journal token:

  * ``none`` / ``release`` / ``post_vol`` — a healthy read (``source_status`` OK); which window
    is on the ``window`` axis, so there is exactly one place that says "we are in a window".
  * ``missing`` — nothing has ever been published (no publisher wired at all).
  * ``stale`` — the newest publication is older than the caller's freshness bound. With read-time
    grading this is a PRODUCER-LIVENESS signal (the schedule itself does not rot), so it degrades
    the axis to "not participating" rather than pretending to know the window.
  * ``future`` — the publication is stamped AFTER the decision instant (thread clock skew) —
    refused, never read ahead of our own clock.
  * ``error`` — resolving the schedule raised, or the producer itself failed and RECORDED that
    failure (so the scan frame and the entry lane report the identical fault).
  * ``schedule_exhausted`` — the read is past the schedule's last date, so ``NONE`` no longer means
    "there is no event", it means "we cannot tell" (see ``EventContext.schedule_exhausted``).
  * ``before_coverage`` — the read is BEFORE the schedule's first covered date
    (``macro_calendar.SCHEDULE_COVERAGE_START``), the same "we cannot tell" at the other edge. Added
    2026-08-16 with the 2021-08 backfill: a multi-year replay walks a virtual clock through instants
    the tables may not cover, and without this edge those instants graded OK/``none`` — a measured
    quiet tape fabricated out of missing data (the exact silent-fallback shape this axis refuses).

Any status other than OK forces ``window = NONE`` and carries a ``fallback_reason``: an unusable
read can only ever mean "this axis does not participate", never a fabricated neutral and never a
block.

REVISION IS AN IDENTITY TOKEN, NOT A COUNTER TO COMPARE
======================================================
``revision`` exists so two consumers can prove they judged THE SAME reading (``a.revision ==
b.revision``). It is in-process only: it restarts at 0 with the process, and it does NOT advance when
identical content is republished (the holder compares ``EventSchedulePublication.content_key``).
ORDERING comparisons (``>`` / ``<``) and persisting the number are therefore forbidden — for a
durable content identity use ``schedule_digest``, which is content-addressed and restart-stable.

POLICY IS NOT HERE (01 stays fact-only)
=======================================
This module produces a FACT. What to do with it lives in ``risk/event_window_policy.py``: a
SIZE-ONLY multiplier, applied ratio-preservingly so it can never turn into an entry denial. There is
deliberately NO strategy hard-block channel — inventing a veto capability with zero declared
consumers is how a size dial becomes a blackout, so if a weapon ever must stand down inside a release
window that is its own designed slice, contract first.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Callable, Optional, Sequence, Tuple

from auto_trade.market_data.macro_calendar import (
    LOCAL_SCHEDULE_REVISION,
    LOCAL_SCHEDULE_SOURCE,
    SCHEDULE_COVERAGE_START,
    SUPPLEMENTED_SCHEDULE_SOURCE,
    EventKind,
    EventWindow,
    MacroEvent,
    MacroScheduleRevision,
    all_events,
    compute_schedule_digest,
    merge_schedule,
    resolve_event_context,
    select_schedule_revision,
)

logger = logging.getLogger(__name__)

# Freshness bound for the EVENT axis, shared by every consumer so entry / scan cannot disagree about
# what "current" means. The publisher rides the scan cadence (tens of seconds), so 600s is ~an order
# of magnitude of headroom: it tolerates a slow tick while still surfacing a dead producer.
EVENT_WINDOW_MAX_AGE_SECONDS = 600.0


class EventWindowSourceStatus(str, Enum):
    """Why (or whether) the event-window read is usable — see the module docstring."""

    OK = "ok"
    MISSING = "missing"
    STALE = "stale"
    FUTURE = "future"
    ERROR = "error"
    SCHEDULE_EXHAUSTED = "schedule_exhausted"
    BEFORE_COVERAGE = "before_coverage"


def _require_aware(moment: datetime, name: str) -> None:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


# One-shot latch for the "read predates the tables" alert. A replay walks thousands of ticks through
# an uncovered stretch, so the condition must be LOUD (it invalidates the event axis for that whole
# stretch) but must not flood — the durable record is the fact itself (label ``before_coverage`` +
# fallback_reason), which every journal row carries.
_BEFORE_COVERAGE_WARNED = False


def _warn_before_coverage_once(available_at: datetime) -> None:
    global _BEFORE_COVERAGE_WARNED
    if _BEFORE_COVERAGE_WARNED:
        return
    _BEFORE_COVERAGE_WARNED = True
    logger.warning(
        "event window read at %s PREDATES the macro schedule coverage start %s — the "
        "FOMC/CPI/NFP tables hold no dates there, so this stretch is graded 'before_coverage' "
        "(unknown) and the scheduled-hazard size multiplier is inert. It is NOT a quiet tape. "
        "Backfill observe/macro_calendar to cover it if this window is being measured.",
        available_at.isoformat(),
        SCHEDULE_COVERAGE_START.isoformat(),
    )


def reset_before_coverage_alert() -> None:
    """Re-arm the one-shot alert above. Test-support only — nothing in the runtime calls it."""
    global _BEFORE_COVERAGE_WARNED
    _BEFORE_COVERAGE_WARNED = False


@dataclass(frozen=True)
class EventSchedulePublication:
    """What the credential-free producer publishes: a SCHEDULE + its provenance.

    ``failure_reason`` is the recorded-fault form: when the producer could not build a schedule it
    publishes the failure instead of staying silent, so every consumer grades ERROR with the same
    reason rather than each inventing its own story (a scan frame saying "unpublished" while the
    entry lane says "stale" would be two truths about one fault).
    """

    published_at: datetime
    schedule: Tuple[MacroEvent, ...]
    schedule_digest: str
    source: str
    failure_reason: Optional[str] = None
    schedule_revision: str = ""
    schedule_available_at: Optional[datetime] = None

    def __post_init__(self) -> None:
        _require_aware(self.published_at, "published_at")
        if self.schedule_available_at is not None:
            _require_aware(self.schedule_available_at, "schedule_available_at")
        if self.failure_reason is None and not self.schedule:
            raise ValueError("a successful publication must carry a schedule")
        if self.failure_reason is not None and self.schedule:
            raise ValueError("a failed publication must not carry a schedule")

    @property
    def content_key(self) -> Tuple[str, str, Optional[str], str]:
        """Content identity (publication time excluded) — the holder's re-publication test."""
        return (
            self.schedule_digest,
            self.source,
            self.failure_reason,
            self.schedule_revision,
        )


@dataclass(frozen=True)
class EventWindowFact:
    """One versioned reading of the scheduled-macro-event axis, resolved AT ``available_at``.

    ``available_at`` is the DECISION instant (the point-in-time coordinate a 09 journal record is
    stamped with) and — for a usable fact — also ``resolved_at``, because the window is derived from
    the schedule at read time. ``published_at`` is when the producer last published the schedule,
    kept separately so producer liveness stays visible. ``revision`` identifies WHICH reading was
    consumed (identity only — see the module docstring).
    """

    available_at: datetime
    source_status: EventWindowSourceStatus
    window: EventWindow = EventWindow.NONE
    event_kind: Optional[EventKind] = None
    event_label: Optional[str] = None
    scheduled_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None
    published_at: Optional[datetime] = None
    revision: int = 0
    schedule_digest: str = ""
    schedule_exhausted: bool = False
    runway_days: Optional[int] = None
    source: str = ""
    schedule_revision: str = ""
    schedule_available_at: Optional[datetime] = None
    fallback_reason: Optional[str] = None

    def __post_init__(self) -> None:
        _require_aware(self.available_at, "available_at")
        if not isinstance(self.source_status, EventWindowSourceStatus):
            raise ValueError("source_status must be an EventWindowSourceStatus")
        if not isinstance(self.window, EventWindow):
            raise ValueError("window must be an EventWindow")
        if self.revision < 0:
            raise ValueError("event window revision must be non-negative")
        if self.resolved_at is not None:
            _require_aware(self.resolved_at, "resolved_at")
            if self.resolved_at > self.available_at:
                raise ValueError(
                    "event window resolved_at must not exceed available_at (lookahead guard)"
                )
        if self.schedule_available_at is not None:
            _require_aware(self.schedule_available_at, "schedule_available_at")
        if self.source_status is EventWindowSourceStatus.OK:
            if self.resolved_at is None:
                raise ValueError("a usable event window fact must carry resolved_at")
            if self.window is not EventWindow.NONE and (
                self.event_kind is None or self.scheduled_at is None
            ):
                raise ValueError("an active event window must name its event")
            if self.fallback_reason is not None:
                raise ValueError("a usable event window fact has no fallback reason")
        else:
            # Fail-closed shape: an unusable read may not smuggle a window through, and it must say
            # WHY (the reason is what a journal/dashboard shows instead of a silent blank).
            if self.window is not EventWindow.NONE:
                raise ValueError("an unusable event window fact must not carry a window")
            if not (self.fallback_reason or "").strip():
                raise ValueError("an unusable event window fact must carry a fallback reason")

    @property
    def usable(self) -> bool:
        return self.source_status is EventWindowSourceStatus.OK

    @property
    def active(self) -> bool:
        """Inside a macro window (release or post-release vol) on a usable reading."""
        return self.usable and self.window is not EventWindow.NONE

    @property
    def label(self) -> str:
        """The single provenance token for logs/evidence/journal (see module docstring)."""
        return self.window.value if self.usable else self.source_status.value


def unusable_fact(
    *,
    available_at: datetime,
    source_status: EventWindowSourceStatus,
    fallback_reason: str,
    revision: int = 0,
    resolved_at: Optional[datetime] = None,
    published_at: Optional[datetime] = None,
    schedule_digest: str = "",
    schedule_exhausted: bool = False,
    runway_days: Optional[int] = None,
    source: str = "",
    schedule_revision: str = "",
    schedule_available_at: Optional[datetime] = None,
) -> EventWindowFact:
    """An honest "this axis has no usable reading" fact — the ONLY way a consumer sees an absence."""
    return EventWindowFact(
        available_at=available_at,
        source_status=source_status,
        resolved_at=resolved_at,
        published_at=published_at,
        revision=revision,
        schedule_digest=schedule_digest,
        schedule_exhausted=schedule_exhausted,
        runway_days=runway_days,
        source=source,
        schedule_revision=schedule_revision,
        schedule_available_at=schedule_available_at,
        fallback_reason=fallback_reason,
    )


def grade_event_window(
    publication: Optional[EventSchedulePublication],
    *,
    available_at: datetime,
    revision: int,
    max_age_seconds: float = EVENT_WINDOW_MAX_AGE_SECONDS,
) -> EventWindowFact:
    """Resolve + grade the event window from a publication AS OF ``available_at`` (the only grader).

    Order is the safety order — FUTURE (clock skew) before STALE before a recorded producer failure
    before resolution — because each later check is only meaningful once the earlier one passed. Any
    malformed publication degrades to ERROR rather than raising: reading this axis must never be able
    to abort a caller (a scan tick or an entry).
    """
    _require_aware(available_at, "available_at")
    if max_age_seconds <= 0:
        raise ValueError("max_age_seconds must be positive")
    if publication is None:
        return unusable_fact(
            available_at=available_at,
            source_status=EventWindowSourceStatus.MISSING,
            fallback_reason="no_event_schedule_published",
            revision=revision,
        )
    try:
        published_at = publication.published_at
        schedule = tuple(publication.schedule)
        digest = publication.schedule_digest
        source = publication.source
        failure_reason = publication.failure_reason
        schedule_revision = publication.schedule_revision
        schedule_available_at = publication.schedule_available_at or published_at
        _require_aware(schedule_available_at, "schedule_available_at")
        _require_aware(published_at, "published_at")
    except Exception as exc:  # noqa: BLE001 — a malformed publication is a status, not a crash
        return unusable_fact(
            available_at=available_at,
            source_status=EventWindowSourceStatus.ERROR,
            fallback_reason=f"malformed_publication:{type(exc).__name__}",
            revision=revision,
        )

    common = {
        "available_at": available_at,
        "revision": revision,
        "published_at": published_at,
        "schedule_digest": digest,
        "source": source,
        "schedule_revision": schedule_revision,
        "schedule_available_at": schedule_available_at,
    }
    if published_at > available_at:
        return unusable_fact(
            source_status=EventWindowSourceStatus.FUTURE,
            fallback_reason="publication_stamped_after_decision_instant",
            **common,
        )
    if schedule_available_at > available_at:
        return unusable_fact(
            source_status=EventWindowSourceStatus.FUTURE,
            fallback_reason="schedule_revision_available_after_decision_instant",
            **common,
        )
    if available_at - published_at > timedelta(seconds=max_age_seconds):
        age = (available_at - published_at).total_seconds()
        return unusable_fact(
            source_status=EventWindowSourceStatus.STALE,
            fallback_reason=f"publication_age_{age:.0f}s_over_{max_age_seconds:.0f}s",
            **common,
        )
    if failure_reason is not None:
        return unusable_fact(
            source_status=EventWindowSourceStatus.ERROR,
            fallback_reason=f"producer_failed:{failure_reason}",
            **common,
        )
    try:
        # READ-TIME resolution: the window is derived for THIS instant, so the D-3h / D+1h boundaries
        # are exact no matter when the schedule was last published.
        events = resolve_event_context(available_at, events=schedule, source=source)
        window = events.window
        active = events.active_event
        exhausted = events.schedule_exhausted
        before_coverage = events.before_coverage
        runway = events.runway_days
        if not isinstance(window, EventWindow):
            raise ValueError("resolved window must be an EventWindow")
    except Exception as exc:  # noqa: BLE001 — an unresolvable schedule is a status, not a crash
        return unusable_fact(
            source_status=EventWindowSourceStatus.ERROR,
            fallback_reason=f"schedule_unresolvable:{type(exc).__name__}",
            **common,
        )
    if before_coverage:
        # Checked BEFORE exhaustion for the same reason exhaustion is checked before OK: an instant
        # the tables do not cover cannot yield a truthful window, and reporting the front edge as a
        # healthy ``none`` is what made a 5-year replay measure 3.4 years of missing data as calm.
        _warn_before_coverage_once(available_at)
        return unusable_fact(
            source_status=EventWindowSourceStatus.BEFORE_COVERAGE,
            fallback_reason=(
                f"read_predates_schedule_coverage_start_{SCHEDULE_COVERAGE_START.date().isoformat()}"
            ),
            runway_days=runway,
            **common,
        )
    if exhausted:
        return unusable_fact(
            source_status=EventWindowSourceStatus.SCHEDULE_EXHAUSTED,
            fallback_reason=f"schedule_ran_out_runway_days_{runway}",
            schedule_exhausted=True,
            runway_days=runway,
            **common,
        )
    try:
        return EventWindowFact(
            source_status=EventWindowSourceStatus.OK,
            window=window,
            event_kind=None if active is None else active.kind,
            event_label=None if active is None else active.label,
            scheduled_at=None if active is None else active.scheduled_at,
            resolved_at=available_at,
            runway_days=runway,
            **common,
        )
    except Exception as exc:  # noqa: BLE001 — includes a malformed active_event object
        # An incoherent resolution (an active window whose event cannot be named or read) is reported
        # as ERROR with the invariant it broke. Fail-CLOSED: the axis does not participate, and the
        # reason is preserved instead of a window nobody can attribute.
        return unusable_fact(
            source_status=EventWindowSourceStatus.ERROR,
            fallback_reason=f"incoherent_resolution:{type(exc).__name__}",
            **common,
        )


class EventWindowPublisher:
    """Credential-free producer of the EVENT_WINDOW axis.

    It owns NO transport and NO key: the schedule is a constant in ``observe/macro_calendar.py``, so
    building a publication is pure arithmetic. That is precisely why it can be assembled
    unconditionally — the reason the axis was dead before was that its only publisher needed a
    vendor credential.

    ``supplement`` is an OPTIONAL vendor-calendar port (``now -> extra MacroEvents``). When present
    its events are merged into the local schedule (``merge_schedule``) and the published
    source/digest say so, which is how a revision accumulates real information instead of a second
    parallel truth. A supplement fault is swallowed: the local schedule is published anyway, because
    a vendor outage must not be able to turn the hazard axis off.
    """

    def __init__(
        self,
        *,
        sink: Callable[[EventSchedulePublication], None],
        supplement: Optional[Callable[[datetime], Sequence[MacroEvent]]] = None,
        revision_history: Optional[
            Callable[[datetime], Sequence[MacroScheduleRevision]]
        ] = None,
    ) -> None:
        if not callable(sink):
            raise ValueError("sink must be callable")
        if supplement is not None and not callable(supplement):
            raise ValueError("supplement must be callable when provided")
        if revision_history is not None and not callable(revision_history):
            raise ValueError("revision_history must be callable when provided")
        if supplement is not None and revision_history is not None:
            raise ValueError("supplement and revision_history are mutually exclusive")
        self._sink = sink
        self._supplement = supplement
        self._revision_history = revision_history

    def _schedule_contract(
        self, now: datetime
    ) -> Tuple[Tuple[MacroEvent, ...], str, str, datetime]:
        base = all_events()
        if self._revision_history is not None:
            try:
                revisions = tuple(self._revision_history(now))
                selected = select_schedule_revision(revisions, as_of=now)
                if selected is not None:
                    return (
                        merge_schedule(base, selected.events),
                        selected.source,
                        selected.revision,
                        max(selected.available_at, selected.received_at),
                    )
            except Exception:  # noqa: BLE001 - a schedule-source fault cannot erase local coverage
                logger.warning(
                    "event window revision history failed; using local schedule",
                    exc_info=True,
                )
        schedule, source = self.schedule_for(now)
        revision = (
            LOCAL_SCHEDULE_REVISION
            if source == LOCAL_SCHEDULE_SOURCE
            else compute_schedule_digest(schedule)
        )
        return schedule, source, revision, now

    def schedule_for(self, now: datetime) -> Tuple[Tuple[MacroEvent, ...], str]:
        """``(schedule, source)`` for ``now`` — local constant, enriched when a supplement answers."""
        base = all_events()
        if self._supplement is None:
            return base, LOCAL_SCHEDULE_SOURCE
        try:
            extra = tuple(self._supplement(now))
        except Exception:  # noqa: BLE001 — a vendor fault never disables the local schedule
            logger.warning("event window supplement failed; using local schedule", exc_info=True)
            return base, LOCAL_SCHEDULE_SOURCE
        if not extra:
            return base, LOCAL_SCHEDULE_SOURCE
        try:
            return merge_schedule(base, extra), SUPPLEMENTED_SCHEDULE_SOURCE
        except Exception:  # noqa: BLE001 — a malformed supplement entry is dropped, not fatal
            logger.warning("event window supplement rejected; using local schedule", exc_info=True)
            return base, LOCAL_SCHEDULE_SOURCE

    def publish(self, now: datetime) -> EventSchedulePublication:
        """Publish one schedule reading. RECORDS a failure publication instead of raising.

        Recording the fault (rather than letting each caller swallow it) is what keeps the scan
        frame's evidence and the entry lane's sizing on one story: both read the same publication and
        both grade ERROR with the same reason.
        """
        try:
            schedule, source, revision, schedule_available_at = self._schedule_contract(now)
            publication = EventSchedulePublication(
                published_at=now,
                schedule=tuple(schedule),
                schedule_digest=compute_schedule_digest(schedule),
                source=source,
                schedule_revision=revision,
                schedule_available_at=schedule_available_at,
            )
        except Exception as exc:  # noqa: BLE001 — publish the fault, never propagate it
            logger.warning("event window publication failed", exc_info=True)
            publication = EventSchedulePublication(
                published_at=now,
                schedule=(),
                schedule_digest="",
                source=LOCAL_SCHEDULE_SOURCE,
                failure_reason=type(exc).__name__,
                schedule_revision=LOCAL_SCHEDULE_REVISION,
                schedule_available_at=now,
            )
        self._sink(publication)
        return publication


__all__ = [
    "EVENT_WINDOW_MAX_AGE_SECONDS",
    "EventSchedulePublication",
    "EventWindowFact",
    "EventWindowPublisher",
    "EventWindowSourceStatus",
    "grade_event_window",
    "reset_before_coverage_alert",
    "unusable_fact",
]
