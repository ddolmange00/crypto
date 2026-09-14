"""US macro event calendar — FOMC / CPI / NFP schedule + window state (O6 Stage 1).

Scope for Stage 1 = OBSERVATION ONLY: this module answers "what is the next high-impact
US macro release, and are we currently inside its window?" It does NOT block entries and
does NOT apply a size multiplier — that is Stage 2 (and the 2026-07-15 판정 is that the
window is a SIZE multiplier, never a hard block; re-litigating hard blocks is out of scope).

DATA PROVENANCE (no fabrication)
================================
The 2025-2026 dates are copied VERBATIM from the V2 hardcoded schedule
(``git show 5dbc104^:trade/observe/scanner/event_calendar_client.py``, lines 35-120), the
same schedule V2 shipped. The 2021-08 .. 2024-12 dates were BACKFILLED from the primary
publishers on 2026-08-16 (see BACKFILL below). Release times of day are the published standard:

  * FOMC statement — 14:00 ET,
  * CPI / NFP (BLS)  — 08:30 ET,

converted to UTC per date with ``zoneinfo("America/New_York")`` so the DST boundary is
exact (V2 approximated this with a 18/19 & 12:30/13:30 UTC split).

BACKFILL 2021-08 .. 2024-12 + 2025 CORRECTIONS (retrieved 2026-08-16, A5 slice D1)
=================================================================================
WHY — a 5-year replay (2021-08 .. 2026-07) ran ~3.4 years against tables that started at
2025-01-29, so the whole pre-2025 stretch resolved to ``EventWindow.NONE``. That is not "no
events", it is NO DATA, and it was reported as the former: the ×0.5 release-window size
multiplier silently stayed 1.0 across every FOMC/CPI/NFP of the 2022 hiking cycle. The dates
below close the data half; ``SCHEDULE_COVERAGE_START`` closes the honesty half.

SOURCES (primary, retrieved 2026-08-16)
  * FOMC — https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm ("Meeting calendars,
    statements, and minutes (2021-2027)"). The stored date is the SECOND (decision) day of each
    two-day meeting, i.e. the 14:00 ET statement, which is also the date encoded in that meeting's
    minutes filename (``fomcminutes<YYYYMMDD>.pdf``) on the same page.
    Cross-check — the statement press releases themselves, each carrying its own dateline and
    "For release at 2:00 p.m. ET": ``.../newsevents/pressreleases/monetary<YYYYMMDD>a.htm``,
    spot-checked for 2021-09-22, 2022-06-15 (the 75bp hike), 2023-02-01 and 2024-05-01.
  * CPI — https://www.bls.gov/bls/news-release/cpi.htm (BLS "Consumer Price Index Archived News
    Releases"). Each archived release is filed under its ACTUAL release date
    (``cpi_<MMDDYYYY>.htm``), which is what a hazard window needs (the date the print hit the
    tape), not the reference month.
  * NFP — https://www.bls.gov/bls/news-release/empsit.htm (BLS "Employment Situation Archived
    News Releases"), same ``empsit_<MMDDYYYY>.htm`` convention.
  * Cross-check of the BLS filename -> release-date convention: the embargo dateline INSIDE four
    releases spanning both series and four years — cpi_08112021 ("8:30 a.m. (ET) August 11,
    2021"), cpi_09132022 ("Tuesday, September 13, 2022"), empsit_01062023 ("Friday, January 6,
    2023"), empsit_11012024 ("Friday, November 1, 2024"). All four matched their filename, and all
    four confirm the 08:30 ET constant above.

EXCLUDED / KNOWN GAPS (recorded, not guessed — 0-A)
  * FOMC 2025-08-22 "notation vote" (listed on the Fed calendar) is NOT in the table: a notation
    vote has no 14:00 ET statement release, so it has no release window. Only the eight regularly
    scheduled statement decisions per year are hazard events.
  * 2025 US federal appropriations lapse — BLS states verbatim that the October 2025 CPI and the
    October 2025 Employment Situation were "Not published because of 2025 lapse in federal
    government appropriations", and the September prints were pushed back. The inherited V2 table
    carried the ORIGINALLY SCHEDULED dates, which is wrong in both directions (a window on a day
    with no print, and no window on the day the delayed print actually landed). Corrected against
    the archives on 2026-08-16:
      - CPI  2025-10-15 -> 2025-10-24 (September CPI); 2025-11-13 REMOVED (never published).
      - NFP  2025-10-03 REMOVED (never published); 2025-11-07 -> 2025-11-20 (September ES).
    2025-12-18 (CPI) and 2025-12-16 (NFP) were already correct.
  * Nothing before 2021-08-01 was compiled. That is a DECLARED boundary, not silence — see
    ``SCHEDULE_COVERAGE_START``.

COVERAGE WINDOW (both ends now honest)
======================================
The tables answer for ``SCHEDULE_COVERAGE_START`` (2021-08-01) .. the last scheduled event, and
BOTH edges report themselves:

  * before the start — ``EventContext.before_coverage`` / ``EventWindowSourceStatus.BEFORE_COVERAGE``
  * after the end    — ``EventContext.schedule_exhausted`` / ``...SCHEDULE_EXHAUSTED``

Outside either edge the axis does not participate (multiplier 1.0, same number as before) but it is
LABELLED as unknown instead of passing for a quiet tape.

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

VERIFICATION STATE OF THE 2026 CONSTANTS (updated 2026-08-16 — do NOT "correct" by guessing)
==========================================================================================
A 2026-07-26 review flagged four entries as convention-breaking (CPI usually Tue-Thu, NFP usually
Friday) and could not check them: bls.gov blocked automated retrieval of /schedule/news_release/*
at the time. The BLS *archive* pages (``/bls/news-release/{cpi,empsit}.htm``) ARE reachable and
were used on 2026-08-16, which resolves every one of those flags against the primary publisher:

  * VERIFIED PAST (the release demonstrably happened on this date — BLS archive filename +, for the
    four spot-checks listed under BACKFILL, the embargo dateline inside the release):
      - CPI 2026-01-13 .. 2026-08-12, i.e. every 2026 CPI date up to and including 2026-08-12.
        This SUPERSEDES the 2026-07-26 secondary-source check of the Feb/Mar/Apr/May/Jun/Jul dates
        with the primary one, and confirms the Friday dates were right.
      - NFP 2026-01-09 .. 2026-07-02 from the archive, and 2026-08-07 from the live release
        (``/news.release/empsit.nr0.htm``: "embargoed until 8:30 a.m. (ET) Friday, August 7, 2026").
        The two 미확인 entries of the previous review — NFP 2026-02-11 (Wed) and 2026-07-02 (Thu) —
        are hereby CONFIRMED CORRECT as inherited; the Friday heuristic was simply wrong.
  * STILL 미확인 (FUTURE dates, inherited, unverifiable by definition) — CPI 2026-09-11, 2026-10-14,
    2026-11-10, 2026-12-10 and NFP 2026-09-04, 2026-10-02, 2026-11-06, 2026-12-04. These have not
    happened yet, so no archive can confirm them; they are BLS's published forward schedule as V2
    inherited it. Re-verify from the archive as each lands (that is what the runway alert is for).
  * FOMC 2021-2026 — every date in the table is a scheduled meeting's decision day on the Fed
    calendar page cited above (2027 is deliberately NOT loaded; see the refresh contract).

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
from typing import List, Optional, Protocol, Sequence, Tuple

from auto_trade.market_data.us_session import new_york_local_to_utc

# --- Schedule SSOT ---------------------------------------------------------------------
#
# 2021-08 .. 2024-12 = backfilled 2026-08-16 from federalreserve.gov / bls.gov (see the BACKFILL
# section of the module docstring for the exact URLs, the cross-checks and the excluded entries).
# 2025-2026 = inherited from V2 5dbc104^ event_calendar_client.py, with the two 2025 shutdown
# corrections per series that the BLS archive proved wrong (marked inline below).

_FOMC_DATES = (
    # 2021 (from 2021-08-01; the Jul 27-28 meeting predates the coverage start)
    "2021-09-22", "2021-11-03", "2021-12-15",
    # 2022
    "2022-01-26", "2022-03-16", "2022-05-04", "2022-06-15",
    "2022-07-27", "2022-09-21", "2022-11-02", "2022-12-14",
    # 2023
    "2023-02-01", "2023-03-22", "2023-05-03", "2023-06-14",
    "2023-07-26", "2023-09-20", "2023-11-01", "2023-12-13",
    # 2024
    "2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12",
    "2024-07-31", "2024-09-18", "2024-11-07", "2024-12-18",
    # 2025 (2025-08-22 was a notation vote — no 14:00 ET statement, so no window)
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18",
    "2025-07-30", "2025-09-17", "2025-10-29", "2025-12-10",
    # 2026
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
    "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
)

_CPI_DATES = (
    # 2021 (from 2021-08-01)
    "2021-08-11", "2021-09-14", "2021-10-13", "2021-11-10", "2021-12-10",
    # 2022
    "2022-01-12", "2022-02-10", "2022-03-10", "2022-04-12",
    "2022-05-11", "2022-06-10", "2022-07-13", "2022-08-10",
    "2022-09-13", "2022-10-13", "2022-11-10", "2022-12-13",
    # 2023
    "2023-01-12", "2023-02-14", "2023-03-14", "2023-04-12",
    "2023-05-10", "2023-06-13", "2023-07-12", "2023-08-10",
    "2023-09-13", "2023-10-12", "2023-11-14", "2023-12-12",
    # 2024
    "2024-01-11", "2024-02-13", "2024-03-12", "2024-04-10",
    "2024-05-15", "2024-06-12", "2024-07-11", "2024-08-14",
    "2024-09-11", "2024-10-10", "2024-11-13", "2024-12-11",
    # 2025 — 11 releases, not 12: the September print slipped to 10-24 and the October print was
    # never published (2025 appropriations lapse). Corrected 2026-08-16 from the BLS archive.
    "2025-01-15", "2025-02-12", "2025-03-12", "2025-04-10",
    "2025-05-13", "2025-06-11", "2025-07-15", "2025-08-12",
    "2025-09-11", "2025-10-24", "2025-12-18",
    # 2026
    "2026-01-13", "2026-02-13", "2026-03-11", "2026-04-10",
    "2026-05-12", "2026-06-10", "2026-07-14", "2026-08-12",
    "2026-09-11", "2026-10-14", "2026-11-10", "2026-12-10",
)

_NFP_DATES = (
    # 2021 (from 2021-08-01)
    "2021-08-06", "2021-09-03", "2021-10-08", "2021-11-05", "2021-12-03",
    # 2022
    "2022-01-07", "2022-02-04", "2022-03-04", "2022-04-01",
    "2022-05-06", "2022-06-03", "2022-07-08", "2022-08-05",
    "2022-09-02", "2022-10-07", "2022-11-04", "2022-12-02",
    # 2023
    "2023-01-06", "2023-02-03", "2023-03-10", "2023-04-07",
    "2023-05-05", "2023-06-02", "2023-07-07", "2023-08-04",
    "2023-09-01", "2023-10-06", "2023-11-03", "2023-12-08",
    # 2024
    "2024-01-05", "2024-02-02", "2024-03-08", "2024-04-05",
    "2024-05-03", "2024-06-07", "2024-07-05", "2024-08-02",
    "2024-09-06", "2024-10-04", "2024-11-01", "2024-12-06",
    # 2025 — 11 releases, not 12: the September report slipped to 11-20 and the October report was
    # never published (2025 appropriations lapse). Corrected 2026-08-16 from the BLS archive.
    "2025-01-10", "2025-02-07", "2025-03-07", "2025-04-04",
    "2025-05-02", "2025-06-06", "2025-07-03", "2025-08-01",
    "2025-09-05", "2025-11-20", "2025-12-16",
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

# Declared START of the tables' coverage (2026-08-16 backfill boundary). The FRONT counterpart of
# ``_LAST_SCHEDULED``: it is what lets ``EventWindow.NONE`` before this instant be reported as "no
# data" instead of "no event" (see ``EventContext.before_coverage`` and the docstring's COVERAGE
# WINDOW section). It is a DECLARATION about this module's tables, not a derivation from them —
# 2021-08-01 .. 2021-08-05 genuinely had no FOMC/CPI/NFP release, so deriving the start from the
# first stored event (2021-08-06 NFP) would report those five real, known-quiet days as unknown.
SCHEDULE_COVERAGE_START: datetime = datetime(2021, 8, 1, tzinfo=timezone.utc)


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
    revision: str = ""
    available_at: Optional[datetime] = None

    @property
    def schedule_exhausted(self) -> bool:
        """True once the schedule can no longer answer the question at all.

        NOT ``runway_days == 0``: the runway floors to 0 during the LAST event's own window, and
        suppressing a real RELEASE window there would silently disable the very hazard the
        calendar exists to flag. Exhausted = no future event AND no active window, i.e. every
        ``NONE`` from here on is "we do not know" rather than "there is nothing".
        """
        return self.next_event is None and self.window is EventWindow.NONE

    @property
    def before_coverage(self) -> bool:
        """True when this instant PREDATES the tables — the mirror of ``schedule_exhausted``.

        Same distinction at the other edge: before ``SCHEDULE_COVERAGE_START`` the module holds no
        dates at all, so ``NONE`` there means "we cannot tell", not "there is no event". Without
        this, a replay of 2019 (or of 2021-01) is measured as a permanently quiet tape and the
        event-hazard size multiplier stays 1.0 with nothing recorded to say why — the silent-fallback
        class this axis exists to refuse.

        DECLARED, not derived: the constant describes THIS MODULE's tables, so a caller-supplied
        schedule is graded against the same boundary rather than its own first entry. That is
        deliberate — every production publication is built from ``all_events()`` and
        ``merge_schedule`` can only extend the END, so the declared start stays true for them; a
        wholly synthetic schedule (tests) is simply not making a coverage claim.
        """
        return self.resolved_at < SCHEDULE_COVERAGE_START


def _et_to_utc(day: date, local: time) -> datetime:
    """Compatibility alias for the centralized New York/DST conversion contract."""
    return new_york_local_to_utc(day, local)


def _build_events() -> Tuple[MacroEvent, ...]:
    events: List[MacroEvent] = []
    for raw in _FOMC_DATES:
        day = date.fromisoformat(raw)
        events.append(MacroEvent(EventKind.FOMC, "FOMC", new_york_local_to_utc(day, _FOMC_TIME)))
    for raw in _CPI_DATES:
        day = date.fromisoformat(raw)
        events.append(MacroEvent(EventKind.CPI, "CPI", new_york_local_to_utc(day, _BLS_TIME)))
    for raw in _NFP_DATES:
        day = date.fromisoformat(raw)
        events.append(MacroEvent(EventKind.NFP, "Nonfarm Payrolls", new_york_local_to_utc(day, _BLS_TIME)))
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
LOCAL_SCHEDULE_REVISION = f"local:{SCHEDULE_DIGEST}"


@dataclass(frozen=True)
class MacroScheduleRevision:
    """One fetched schedule revision and the instant it became usable."""

    source: str
    revision: str
    available_at: datetime
    received_at: datetime
    events: Tuple[MacroEvent, ...]

    def __post_init__(self) -> None:
        if not self.source.strip() or not self.revision.strip():
            raise ValueError("schedule source and revision must be non-empty")
        for name in ("available_at", "received_at"):
            value = getattr(self, name)
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"{name} must be timezone-aware")
        if self.available_at > self.received_at:
            raise ValueError("schedule cannot be available after it was received")
        if any(not isinstance(event, MacroEvent) for event in self.events):
            raise ValueError("schedule revision events must be MacroEvent instances")


class OfficialMacroScheduleSource(Protocol):
    """Fetch seam only; S02 intentionally selects no provider or runtime collector."""

    def fetch(self, *, as_of: datetime) -> MacroScheduleRevision: ...


def select_schedule_revision(
    revisions: Sequence[MacroScheduleRevision], *, as_of: datetime
) -> Optional[MacroScheduleRevision]:
    """Latest revision both published and received by ``as_of``; future knowledge is invisible."""

    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    eligible = tuple(
        revision
        for revision in revisions
        if revision.available_at <= as_of and revision.received_at <= as_of
    )
    return max(eligible, key=lambda revision: revision.received_at) if eligible else None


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
    that says "this replaces that", which no wired source provides. Revision-aware consumers use
    this merge path today; revisit the identity contract when a replacement-aware source lands.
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
    revision: Optional[str] = None,
    available_at: Optional[datetime] = None,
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
    if available_at is not None:
        if available_at.tzinfo is None or available_at.utcoffset() is None:
            raise ValueError("available_at must be timezone-aware")
        if available_at > now:
            raise ValueError("future schedule revision is not available at now")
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
        revision=(
            LOCAL_SCHEDULE_REVISION
            if revision is None and events is None
            else (revision or compute_schedule_digest(schedule))
        ),
        available_at=now if available_at is None else available_at,
    )


def resolve_event_context_from_revisions(
    now: datetime,
    *,
    revisions: Sequence[MacroScheduleRevision],
    base: Optional[Sequence[MacroEvent]] = None,
) -> EventContext:
    """Resolve with the latest PIT-safe fetched revision, else the local schedule."""

    selected = select_schedule_revision(revisions, as_of=now)
    if selected is None:
        return resolve_event_context(
            now,
            events=base,
            source=LOCAL_SCHEDULE_SOURCE,
            revision=LOCAL_SCHEDULE_REVISION,
            available_at=now,
        )
    schedule = merge_schedule(all_events() if base is None else base, selected.events)
    return resolve_event_context(
        now,
        events=schedule,
        source=selected.source,
        revision=selected.revision,
        available_at=max(selected.available_at, selected.received_at),
    )


__all__ = [
    "LOCAL_SCHEDULE_SOURCE",
    "LOCAL_SCHEDULE_REVISION",
    "SCHEDULE_COVERAGE_START",
    "SCHEDULE_DIGEST",
    "SUPPLEMENTED_SCHEDULE_SOURCE",
    "EventContext",
    "EventKind",
    "EventWindow",
    "MacroEvent",
    "MacroScheduleRevision",
    "OfficialMacroScheduleSource",
    "all_events",
    "calendar_runway_days",
    "compute_schedule_digest",
    "is_calendar_exhausting",
    "merge_schedule",
    "resolve_event_context",
    "resolve_event_context_from_revisions",
    "select_schedule_revision",
]
