"""US macro event calendar — FOMC / CPI / NFP schedule + window state (O6 Stage 1).

Scope for Stage 1 = OBSERVATION ONLY: this module answers "what is the next high-impact
US macro release, and are we currently inside its window?" It does NOT block entries and
does NOT apply a size multiplier — that is Stage 2 (and the 2026-07-15 판정 is that the
window is a SIZE multiplier, never a hard block; re-litigating hard blocks is out of scope).

DATA PROVENANCE (no fabrication)
================================
The FOMC / CPI / NFP dates are copied VERBATIM from the V2 hardcoded schedule
(``git show 5dbc104^:trade/observe/scanner/event_calendar_client.py``, lines 35-120), the
same schedule V2 shipped. Release times of day are the published standard:

  * FOMC statement — 14:00 ET,
  * CPI / NFP (BLS)  — 08:30 ET,

converted to UTC per date with ``zoneinfo("America/New_York")`` so the DST boundary is
exact (V2 approximated this with a 18/19 & 12:30/13:30 UTC split).

EXHAUSTION GUARD (design §3.5 — mandatory, not optional)
========================================================
The hardcoded schedule runs out at 2026-12. ``calendar_runway_days`` /
``is_calendar_exhausting`` expose the remaining runway so the collector can raise a
loud alert well before the calendar silently stops detecting events — the direct fix for
"hardcoded dates run out and nobody notices" (a documented S2). Threshold = 60 days.

SCHEDULE REFRESH CONTRACT (P2-O6)
=================================
This module is the SCHEDULE SSOT and it is a CONSTANT, so it needs a human refresh:

  * WHEN — whenever ``is_calendar_exhausting(now)`` is True (runway < 60 days). The
    ``EventWindowFact`` published from it carries ``schedule_exhausted`` and the runway, so the
    condition is visible in the durable observation plane, not only in a log line.
  * FROM — the primary sources, never a guess (0-A): FOMC = federalreserve.gov calendar,
    CPI / NFP = bls.gov release schedule. Both publish the next calendar year in advance.
  * HOW — append the new year's dates to ``_FOMC_DATES`` / ``_CPI_DATES`` / ``_NFP_DATES``
    verbatim. Release times of day are structural (14:00 ET / 08:30 ET) and are NOT per-date data;
    DST is resolved per date by ``_et_to_utc``. Any edit changes ``SCHEDULE_DIGEST``, which every
    published fact carries — so a deploy running an old schedule is identifiable after the fact.
  * SUPPLEMENT (optional, keyless-safe) — a vendor economic calendar can be merged at runtime via
    ``merge_schedule`` (see ``observe/event_window.EventWindowPublisher``). It ENRICHES; it is never
    required, and its absence changes nothing.

VERIFICATION STATE OF THE 2026 CONSTANTS (2026-07-26 review — do NOT "correct" by guessing)
==========================================================================================
A review flagged four entries as convention-breaking (CPI usually Tue-Thu, NFP usually Friday):

  * VERIFIED CORRECT — CPI 2026-02-13 (Fri), 2026-03-11, 2026-04-10 (Fri), 2026-05-12, 2026-06-10,
    2026-07-14. Checked 2026-07-26 against same-day CPI-release reporting (usinflationcalculator.com
    article datelines: "January CPI" published 2026-02-13, "March CPI" published 2026-04-10, …), i.e.
    the releases demonstrably HAPPENED on these dates. The "CPI is never on a Friday" heuristic is
    simply wrong for 2026. Secondary source — corroboration, not the primary schedule.
  * 미확인 (unverified, LEFT AS INHERITED) — NFP 2026-02-11 (Wed) and 2026-07-02 (Thu), plus every
    CPI/NFP date after 2026-07-14 (e.g. CPI 2026-09-11, Fri). bls.gov blocks automated retrieval
    ("Access Denied" to /schedule/news_release/*, probed 2026-07-26), FRED's release-date API needs a
    credential this project does not add, and no secondary source was reachable that carries the
    forward schedule. 2026-07-02 is at least CONSISTENT with BLS practice of pulling a release
    forward off a holiday-adjacent Friday (2026-07-03), but that is an inference, not a check.
  * FOMC 2025-2026 — all 16 dates are Wednesdays, consistent with the statement calendar.

Consequence of a wrong date, stated plainly: the window would fire ~2-7h off, i.e. one entry sized
×0.5 that should not have been (or not sized down when it should). It cannot block an entry
(``risk/hazard_sizing_policy`` is size-only), so a wrong constant is a precision bug, not a safety
bug. Whoever next has an unblocked browser should verify the 미확인 set against bls.gov and stamp the
fetch date here.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from typing import List, Optional, Sequence, Tuple

try:  # pragma: no cover - normal path (tzdata present)
    from zoneinfo import ZoneInfo

    _ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    _ET = None


# --- Schedule SSOT (verbatim from V2 5dbc104^ event_calendar_client.py) -----------------

_FOMC_DATES = (
    # 2025
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18",
    "2025-07-30", "2025-09-17", "2025-10-29", "2025-12-10",
    # 2026
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
    "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
)

_CPI_DATES = (
    # 2025
    "2025-01-15", "2025-02-12", "2025-03-12", "2025-04-10",
    "2025-05-13", "2025-06-11", "2025-07-15", "2025-08-12",
    "2025-09-11", "2025-10-15", "2025-11-13", "2025-12-18",
    # 2026
    "2026-01-13", "2026-02-13", "2026-03-11", "2026-04-10",
    "2026-05-12", "2026-06-10", "2026-07-14", "2026-08-12",
    "2026-09-11", "2026-10-14", "2026-11-10", "2026-12-10",
)

_NFP_DATES = (
    # 2025
    "2025-01-10", "2025-02-07", "2025-03-07", "2025-04-04",
    "2025-05-02", "2025-06-06", "2025-07-03", "2025-08-01",
    "2025-09-05", "2025-10-03", "2025-11-07", "2025-12-16",
    # 2026
    "2026-01-09", "2026-02-11", "2026-03-06", "2026-04-03",
    "2026-05-08", "2026-06-05", "2026-07-02", "2026-08-07",
    "2026-09-04", "2026-10-02", "2026-11-06", "2026-12-04",
)

# Release time of day (ET) per event kind.
_FOMC_TIME = time(14, 0)  # 2:00 PM ET statement
_BLS_TIME = time(8, 30)  # 8:30 AM ET (CPI / NFP)

# Window geometry (V2 최종값 승계 — pre 3h, post 1h, post-vol window 6h).
_PRE_BUFFER = timedelta(hours=3.0)
_POST_BUFFER = timedelta(hours=1.0)
_VOL_WINDOW = timedelta(hours=6.0)

_EXHAUSTION_THRESHOLD_DAYS = 60


class EventKind(str, Enum):
    FOMC = "fomc"
    CPI = "cpi"
    NFP = "nfp"


class EventWindow(str, Enum):
    """Which macro window (if any) the current instant is inside."""

    NONE = "none"
    RELEASE = "release"  # D-3h .. D+1h — the release window (Stage 2: size ×0.5)
    POST_VOL = "post_vol"  # D+1h .. D+7h — post-release vol catch (Stage 2: size ×1.3)


@dataclass(frozen=True)
class MacroEvent:
    kind: EventKind
    label: str
    scheduled_at: datetime  # UTC instant of the release

    def hours_to(self, now: datetime) -> float:
        return (self.scheduled_at - now).total_seconds() / 3600.0


@dataclass(frozen=True)
class EventContext:
    """Point-in-time macro-event snapshot (observation only).

    ``schedule_digest`` / ``source`` are the PROVENANCE of the schedule this window was resolved
    from (P2-O6): they default to the empty/local values so every pre-existing constructor keeps
    working, and ``resolve_event_context`` fills them for anything the runtime publishes.
    """

    resolved_at: datetime
    window: EventWindow
    active_event: Optional[MacroEvent]  # the event whose window we are inside (if any)
    next_event: Optional[MacroEvent]  # the soonest future event (may equal active_event)
    runway_days: int  # days until the schedule is exhausted
    exhausting: bool  # runway < threshold ⇒ alert to refresh the schedule
    schedule_digest: str = ""  # digest of the schedule that produced this read ("" = unstamped)
    source: str = ""  # "local_schedule" / "local_schedule+supplement" ("" = unstamped)

    @property
    def schedule_exhausted(self) -> bool:
        """True once the schedule can no longer answer the question at all.

        NOT ``runway_days == 0``: the runway floors to 0 during the LAST event's own window, and
        suppressing a real RELEASE window there would silently disable the very hazard the
        calendar exists to flag. Exhausted = no future event AND no active window, i.e. every
        ``NONE`` from here on is "we do not know" rather than "there is nothing".
        """
        return self.next_event is None and self.window is EventWindow.NONE


def _et_to_utc(day: date, local: time) -> datetime:
    if _ET is not None:
        return datetime.combine(day, local, tzinfo=_ET).astimezone(timezone.utc)
    # Rule-based EST/EDT fallback (tzdata absent). Within an hour of the true boundary —
    # the event windows are >= 4h wide, so this is safe.
    naive = datetime.combine(day, local)
    probe = naive.replace(tzinfo=timezone.utc)
    year = probe.year
    mar_first = datetime(year, 3, 1, tzinfo=timezone.utc)
    mar_second_sun = mar_first + timedelta(days=(6 - mar_first.weekday()) % 7 + 7)
    nov_first = datetime(year, 11, 1, tzinfo=timezone.utc)
    nov_first_sun = nov_first + timedelta(days=(6 - nov_first.weekday()) % 7)
    offset = -4 if mar_second_sun <= probe < nov_first_sun else -5
    return naive.replace(tzinfo=timezone(timedelta(hours=offset))).astimezone(timezone.utc)


def _build_events() -> Tuple[MacroEvent, ...]:
    events: List[MacroEvent] = []
    for raw in _FOMC_DATES:
        day = date.fromisoformat(raw)
        events.append(MacroEvent(EventKind.FOMC, "FOMC", _et_to_utc(day, _FOMC_TIME)))
    for raw in _CPI_DATES:
        day = date.fromisoformat(raw)
        events.append(MacroEvent(EventKind.CPI, "CPI", _et_to_utc(day, _BLS_TIME)))
    for raw in _NFP_DATES:
        day = date.fromisoformat(raw)
        events.append(MacroEvent(EventKind.NFP, "Nonfarm Payrolls", _et_to_utc(day, _BLS_TIME)))
    events.sort(key=lambda event: event.scheduled_at)
    return tuple(events)


_ALL_EVENTS: Tuple[MacroEvent, ...] = _build_events()
_LAST_SCHEDULED: datetime = _ALL_EVENTS[-1].scheduled_at

LOCAL_SCHEDULE_SOURCE = "local_schedule"
SUPPLEMENTED_SCHEDULE_SOURCE = "local_schedule+supplement"


def compute_schedule_digest(events: Sequence[MacroEvent]) -> str:
    """Stable short digest of a schedule — the provenance stamp every published fact carries.

    Content-addressed (kind + UTC instant per event, in order), so two processes running the same
    schedule agree and a refreshed/supplemented schedule is a DIFFERENT digest. 16 hex chars is
    plenty to separate the handful of schedules that can exist while staying log-readable.
    """
    payload = "\n".join(
        f"{event.kind.value}|{event.scheduled_at.astimezone(timezone.utc).isoformat()}"
        for event in events
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


SCHEDULE_DIGEST: str = compute_schedule_digest(_ALL_EVENTS)


def all_events() -> Tuple[MacroEvent, ...]:
    return _ALL_EVENTS


def merge_schedule(
    base: Sequence[MacroEvent], supplement: Sequence[MacroEvent]
) -> Tuple[MacroEvent, ...]:
    """``base`` enriched by ``supplement`` — one schedule, deterministic order.

    Identity is ``(kind, UTC date)``: a supplement entry for a day the local schedule already
    knows is a RESCHEDULE (its instant wins — a vendor knows the actual release time better than a
    constant compiled months ago), and an entry for an unknown day is an ADDITION. Nothing is ever
    dropped: a local date the supplement omits stays, because a partial vendor window must not be
    able to delete a release we already know about (fail-closed on omission).

    KNOWN LIMIT of that identity (accepted, 2026-07-26): a release moved to a DIFFERENT DAY is an
    addition, not a replacement — both the stale local date and the vendor's new date remain, so the
    axis would flag two windows where one is real. That is the fail-closed direction (an extra window
    only ever makes sizing smaller, never larger), and date-level reconciliation needs a vendor field
    that says "this replaces that", which no wired source provides — no supplement is wired at all
    today, so this path is unreachable in production. Revisit when a real calendar source lands.
    """
    merged = {
        (event.kind, event.scheduled_at.astimezone(timezone.utc).date()): event
        for event in base
    }
    for event in supplement:
        if not isinstance(event, MacroEvent):
            raise ValueError("supplement entries must be MacroEvent instances")
        if event.scheduled_at.tzinfo is None or event.scheduled_at.utcoffset() is None:
            raise ValueError("supplement event scheduled_at must be timezone-aware")
        merged[(event.kind, event.scheduled_at.astimezone(timezone.utc).date())] = event
    return tuple(sorted(merged.values(), key=lambda event: event.scheduled_at))


def calendar_runway_days(
    now: datetime, events: Optional[Sequence[MacroEvent]] = None
) -> int:
    """Whole days between ``now`` and the last scheduled event (0 once exhausted).

    ``events`` defaults to the module schedule; a supplemented schedule passes its own so the
    runway describes the schedule actually in use rather than the constant.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    last = _LAST_SCHEDULED if events is None else max(e.scheduled_at for e in events)
    delta = (last - now).total_seconds()
    return max(0, int(delta // 86400))


def is_calendar_exhausting(
    now: datetime,
    *,
    events: Optional[Sequence[MacroEvent]] = None,
    threshold_days: int = _EXHAUSTION_THRESHOLD_DAYS,
) -> bool:
    """True when the schedule runs out within ``threshold_days`` — the refresh alert.

    ``events`` is schedule-aware for the same reason ``calendar_runway_days`` is: an alert about a
    schedule must describe the schedule in use, not the module constant (a supplemented schedule with
    a year of extra runway must not keep alerting).
    """
    return calendar_runway_days(now, events) < threshold_days


def _window_of(event: MacroEvent, now: datetime) -> EventWindow:
    start = event.scheduled_at - _PRE_BUFFER
    release_end = event.scheduled_at + _POST_BUFFER
    vol_end = release_end + _VOL_WINDOW
    if start <= now < release_end:
        return EventWindow.RELEASE
    if release_end <= now < vol_end:
        return EventWindow.POST_VOL
    return EventWindow.NONE


def resolve_event_context(
    now: datetime,
    *,
    events: Optional[Sequence[MacroEvent]] = None,
    source: str = LOCAL_SCHEDULE_SOURCE,
) -> EventContext:
    """Resolve the current macro-event window + next event (pure, network-free).

    RELEASE takes precedence over POST_VOL (the pre/release window of a nearer event wins
    over the tail of a prior one), matching V2's evaluate-release-first ordering.

    ``events`` defaults to the module schedule (the credential-free path every deploy has);
    a merged/supplemented schedule is passed in with its own ``source`` label. The returned
    context stamps the digest of whatever schedule was used, so provenance travels with the fact.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    schedule = _ALL_EVENTS if events is None else tuple(events)
    if not schedule:
        raise ValueError("event schedule must not be empty")
    # ``next_event`` is resolved in its OWN pass over the whole schedule (2026-07-26 fix). The
    # previous single loop broke out as soon as it found a RELEASE window, so inside [D, D+1h) of any
    # non-final event — where the active event is already in the past — later events were never
    # scanned and ``next_event`` came back None, i.e. "nothing else is ever scheduled". Using ``min``
    # rather than "first future entry" also makes the answer independent of the input ordering.
    future = [event for event in schedule if event.scheduled_at > now]
    next_event: Optional[MacroEvent] = (
        min(future, key=lambda event: event.scheduled_at) if future else None
    )
    active_event: Optional[MacroEvent] = None
    active_window = EventWindow.NONE
    for event in schedule:
        window = _window_of(event, now)
        if window is EventWindow.NONE:
            continue
        # Prefer a RELEASE window over a POST_VOL one; among equal precedence keep the EARLIEST
        # scheduled event so the choice is deterministic for any input ordering.
        if (
            active_window is EventWindow.NONE
            or (window is EventWindow.RELEASE and active_window is EventWindow.POST_VOL)
            or (
                window is active_window
                and active_event is not None
                and event.scheduled_at < active_event.scheduled_at
            )
        ):
            active_window = window
            active_event = event
    runway = calendar_runway_days(now, schedule)
    return EventContext(
        resolved_at=now,
        window=active_window,
        active_event=active_event,
        next_event=next_event,
        runway_days=runway,
        exhausting=runway < _EXHAUSTION_THRESHOLD_DAYS,
        schedule_digest=(
            SCHEDULE_DIGEST if events is None else compute_schedule_digest(schedule)
        ),
        source=source,
    )


__all__ = [
    "LOCAL_SCHEDULE_SOURCE",
    "SCHEDULE_DIGEST",
    "SUPPLEMENTED_SCHEDULE_SOURCE",
    "EventContext",
    "EventKind",
    "EventWindow",
    "MacroEvent",
    "all_events",
    "calendar_runway_days",
    "compute_schedule_digest",
    "is_calendar_exhausting",
    "merge_schedule",
    "resolve_event_context",
]
