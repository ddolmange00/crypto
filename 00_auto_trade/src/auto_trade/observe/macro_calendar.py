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
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from typing import List, Optional, Tuple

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
    """Point-in-time macro-event snapshot (observation only)."""

    resolved_at: datetime
    window: EventWindow
    active_event: Optional[MacroEvent]  # the event whose window we are inside (if any)
    next_event: Optional[MacroEvent]  # the soonest future event (may equal active_event)
    runway_days: int  # days until the schedule is exhausted
    exhausting: bool  # runway < threshold ⇒ alert to refresh the schedule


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


def all_events() -> Tuple[MacroEvent, ...]:
    return _ALL_EVENTS


def calendar_runway_days(now: datetime) -> int:
    """Whole days between ``now`` and the last scheduled event (0 once exhausted)."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    delta = (_LAST_SCHEDULED - now).total_seconds()
    return max(0, int(delta // 86400))


def is_calendar_exhausting(now: datetime, *, threshold_days: int = _EXHAUSTION_THRESHOLD_DAYS) -> bool:
    """True when the hardcoded schedule runs out within ``threshold_days`` — refresh alert."""
    return calendar_runway_days(now) < threshold_days


def _window_of(event: MacroEvent, now: datetime) -> EventWindow:
    start = event.scheduled_at - _PRE_BUFFER
    release_end = event.scheduled_at + _POST_BUFFER
    vol_end = release_end + _VOL_WINDOW
    if start <= now < release_end:
        return EventWindow.RELEASE
    if release_end <= now < vol_end:
        return EventWindow.POST_VOL
    return EventWindow.NONE


def resolve_event_context(now: datetime) -> EventContext:
    """Resolve the current macro-event window + next event (pure, network-free).

    RELEASE takes precedence over POST_VOL (the pre/release window of a nearer event wins
    over the tail of a prior one), matching V2's evaluate-release-first ordering.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    active_event: Optional[MacroEvent] = None
    active_window = EventWindow.NONE
    next_event: Optional[MacroEvent] = None
    for event in _ALL_EVENTS:
        if next_event is None and event.scheduled_at > now:
            next_event = event
        window = _window_of(event, now)
        if window is EventWindow.NONE:
            continue
        # Prefer a RELEASE window over a POST_VOL one; among equal precedence keep the first.
        if active_window is EventWindow.NONE or (
            window is EventWindow.RELEASE and active_window is EventWindow.POST_VOL
        ):
            active_window = window
            active_event = event
            if window is EventWindow.RELEASE:
                break
    runway = calendar_runway_days(now)
    return EventContext(
        resolved_at=now,
        window=active_window,
        active_event=active_event,
        next_event=next_event,
        runway_days=runway,
        exhausting=runway < _EXHAUSTION_THRESHOLD_DAYS,
    )


__all__ = [
    "EventContext",
    "EventKind",
    "EventWindow",
    "MacroEvent",
    "all_events",
    "calendar_runway_days",
    "is_calendar_exhausting",
    "resolve_event_context",
]
