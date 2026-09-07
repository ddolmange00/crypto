"""US equity session calendar + macro-freshness state machine (O6 Stage 1).

THE PROBLEM THIS SOLVES
=======================
US index data has a different cadence from 24/7 crypto: the equity market is open only
~19% of the week (Mon-Fri, 09:30-16:00 ET, minus holidays). V3's field-freshness check
is fail-closed, so declaring a US field with a naive wall-clock age budget would put any
strategy that needs it into a failed state ~80% of the time — the exact VOL_SHOCK
failure mode (a conditional statistic turned into an always-on breaker).

The fix is to separate three clocks and PROMOTE "market closed" from a failure to a
normal state:

  * ``UsSessionState``  — where the US calendar says we are (open / extended / closed),
    computed from the wall clock + the NYSE holiday calendar,
  * ``MacroFreshness``  — how to read a field's ``event_time`` GIVEN the session state:

        FRESH          market open  and the quote is recent               (normal)
        SESSION_CLOSED market closed and we hold the last regular close    (NORMAL — not a failure)
        DEGRADED       market open  but the quote is lagging               (anomaly)
        DEAD           we do not even hold the last close / feed is down    (ALERT)

``SESSION_CLOSED`` vs ``DEAD`` is the structural antidote to the V2 FRED silent death:
"closed so nothing arrives" and "broken so nothing arrives" are told apart BY THE
CALENDAR, so a dead host surfaces as ``DEAD`` at the first open bell instead of masquerading
as a normal quiet feed.

Strategies gate on ``MacroFreshness``, not on wall-clock age. ``SESSION_CLOSED`` is not a
disqualifier for a slow-macro strategy; it IS for a session-tied one — that choice is the
strategy's ``accept_session_closed`` philosophy (declared in ``strategy/spec`` at Stage 3).

CALENDAR BASIS
==============
Session state uses ``zoneinfo("America/New_York")`` (DST-correct) with a rule-based EST
fallback if tzdata is somehow absent. NYSE holidays are derived by rule (fixed dates +
nth-weekday + Good Friday via the Gregorian computus) with weekend-observance shifting,
plus the standard 13:00 ET early-close days. The holiday rules are evaluated per-year on
demand, so there is no hardcoded date list to exhaust.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from typing import Optional

try:  # pragma: no cover - exercised only when tzdata is present (the normal case)
    from zoneinfo import ZoneInfo

    _ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - tzdata absent
    _ET = None


class UsSessionState(str, Enum):
    """Where the US equity calendar says the current instant is."""

    REGULAR = "REGULAR"
    PRE_MARKET = "PRE_MARKET"
    AFTER_HOURS = "AFTER_HOURS"
    CLOSED_OVERNIGHT = "CLOSED_OVERNIGHT"  # weekday, outside 04:00-20:00 ET
    CLOSED_WEEKEND = "CLOSED_WEEKEND"
    CLOSED_HOLIDAY = "CLOSED_HOLIDAY"

    @property
    def is_open(self) -> bool:
        """True for the tradeable states (regular + extended hours) where quotes stream."""
        return self in (
            UsSessionState.REGULAR,
            UsSessionState.PRE_MARKET,
            UsSessionState.AFTER_HOURS,
        )

    @property
    def is_closed(self) -> bool:
        return not self.is_open


class MacroFreshness(str, Enum):
    """How to read a macro field's ``event_time`` given the session state."""

    FRESH = "FRESH"
    SESSION_CLOSED = "SESSION_CLOSED"
    DEGRADED = "DEGRADED"
    DEAD = "DEAD"


# Session boundaries in ET local wall-clock (minutes from midnight).
_PRE_OPEN = time(4, 0)
_REGULAR_OPEN = time(9, 30)
_REGULAR_CLOSE = time(16, 0)
_EARLY_CLOSE = time(13, 0)
_AFTER_CLOSE = time(20, 0)
_EARLY_AFTER_CLOSE = time(17, 0)  # extended hours also end early on half-days
KST = timezone(timedelta(hours=9), name="Asia/Seoul")


@dataclass(frozen=True)
class MacroFreshnessPolicy:
    """Numeric budgets for the freshness grade (typed dial, not env).

    ``open_budget_seconds`` — the FRESH ceiling. A quote younger than this is FRESH in any
    state; older than this DURING THE REGULAR SESSION grades DEGRADED (a genuine feed lag,
    since the regular session streams dense prints). ETF quotes update within seconds while
    the regular session is live, so a few minutes is a generous ceiling.

    ``degraded_to_dead_seconds`` — during the REGULAR session, a quote older than this is
    DEAD, not merely DEGRADED (the feed is not just slow, it has stopped).

    ``closed_tolerance_seconds`` — outside the regular session (extended hours OR fully
    closed), the held quote's ``event_time`` may sit this far before the last regular close
    and still count as SESSION_CLOSED (the close print settles a little after the bell, and
    thin extended-hours liquidity legitimately leaves the close as the newest print). Older
    than that ⇒ we never got the close ⇒ DEAD.
    """

    open_budget_seconds: float = 300.0
    degraded_to_dead_seconds: float = 6 * 3600.0
    # 30 min (not hours): a healthy feed stamps its last value within seconds of the close
    # (live probe: Finnhub stamps the ETF close instant exactly), so a tight tolerance keeps
    # the SESSION_CLOSED-vs-DEAD blind window small — a feed that died >30 min before the
    # close is caught as DEAD immediately, not masked as "holding the close" all weekend.
    # Per-symbol tuning (thinner proxies may legitimately last-print earlier) is a Stage-2 dial.
    closed_tolerance_seconds: float = 30 * 60.0
    # A quote whose event_time leads "now" by more than this is a feed/clock anomaly, not
    # data — graded DEAD so a future-dated timestamp can never read as FRESH (age<0) and can
    # never be journaled as a real value (R6 event_time<=captured_at alignment).
    future_skew_seconds: float = 120.0

    def __post_init__(self) -> None:
        for name in (
            "open_budget_seconds",
            "degraded_to_dead_seconds",
            "closed_tolerance_seconds",
            "future_skew_seconds",
        ):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"{name} must be positive")
        if self.degraded_to_dead_seconds < self.open_budget_seconds:
            raise ValueError("degraded_to_dead_seconds must be >= open_budget_seconds")


# ---------------------------------------------------------------------------
# ET conversion
# ---------------------------------------------------------------------------


def _to_et(moment: datetime) -> datetime:
    """Convert an aware UTC instant to ET (zoneinfo; rule-based EST/EDT fallback)."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("moment must be timezone-aware")
    if _ET is not None:
        return moment.astimezone(_ET)
    # Fallback: approximate US DST (2nd Sun Mar 02:00 .. 1st Sun Nov 02:00, computed in UTC
    # which is within an hour of the true local boundary — acceptable for a tzdata-absent
    # degraded environment; the production host ships tzdata).
    offset_hours = -4 if _is_us_dst(moment) else -5
    return moment.astimezone(timezone(timedelta(hours=offset_hours)))


def to_new_york(moment: datetime) -> datetime:
    """Public DST-correct America/New_York conversion used by session consumers."""
    return _to_et(moment)


def new_york_local_to_utc(day: date, local: time) -> datetime:
    """Convert a New York wall-clock release/session instant to UTC."""
    if _ET is not None:
        return datetime.combine(day, local, tzinfo=_ET).astimezone(timezone.utc)
    naive = datetime.combine(day, local)
    probe = naive.replace(tzinfo=timezone.utc)
    offset_hours = -4 if _is_us_dst(probe) else -5
    return naive.replace(tzinfo=timezone(timedelta(hours=offset_hours))).astimezone(timezone.utc)


def kst_calendar_day(moment: datetime) -> date:
    """Operational/performance calendar day (Asia/Seoul, UTC+09)."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("moment must be timezone-aware")
    return moment.astimezone(KST).date()


def kst_day_bounds(day: date) -> tuple[datetime, datetime]:
    """UTC half-open bounds for one KST operational day."""
    start = datetime.combine(day, time.min, tzinfo=KST).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def _is_us_dst(moment_utc: datetime) -> bool:
    year = moment_utc.year
    mar_first = datetime(year, 3, 1, tzinfo=timezone.utc)
    mar_second_sun = mar_first + timedelta(days=(6 - mar_first.weekday()) % 7 + 7)
    nov_first = datetime(year, 11, 1, tzinfo=timezone.utc)
    nov_first_sun = nov_first + timedelta(days=(6 - nov_first.weekday()) % 7)
    return mar_second_sun <= moment_utc < nov_first_sun


def _et_close_to_utc(trading_day: date, close_local: time) -> datetime:
    """The UTC instant of ``close_local`` ET on ``trading_day`` (DST-correct)."""
    return new_york_local_to_utc(trading_day, close_local)


# ---------------------------------------------------------------------------
# NYSE holiday calendar (rule-based, per-year — no list to exhaust)
# ---------------------------------------------------------------------------


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The ``n``-th ``weekday`` (Mon=0) of ``month`` in ``year`` (n>=1)."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    """The last ``weekday`` (Mon=0) of ``month``."""
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    """Gregorian Easter Sunday (Anonymous Gregorian / computus)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed(holiday: date) -> date:
    """NYSE weekend observance: Saturday -> Friday, Sunday -> Monday."""
    if holiday.weekday() == 5:  # Saturday
        return holiday - timedelta(days=1)
    if holiday.weekday() == 6:  # Sunday
        return holiday + timedelta(days=1)
    return holiday


def _observed_new_year(year: int) -> Optional[date]:
    """New Year's observance — NYSE does NOT close the preceding Dec 31 when Jan 1 is Saturday.

    Unlike the generic weekend shift, a Saturday New Year is simply not observed (the market
    is already closed for the weekend and Dec 31 stays a normal trading day). A Sunday New
    Year is observed on Monday Jan 2. Returns None when there is no observed closure.
    """
    new_year = date(year, 1, 1)
    if new_year.weekday() == 5:  # Saturday -> not observed (no Dec 31 back-shift)
        return None
    if new_year.weekday() == 6:  # Sunday -> Monday
        return new_year + timedelta(days=1)
    return new_year


def nyse_full_holidays(year: int) -> frozenset:
    """Full-close NYSE holidays for ``year`` (weekend-observed), as a set of dates."""
    holidays = {
        _nth_weekday(year, 1, 0, 3),  # MLK Day (3rd Mon Jan)
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday (3rd Mon Feb)
        _easter(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),  # Memorial Day (last Mon May)
        _observed(date(year, 6, 19)),  # Juneteenth
        _observed(date(year, 7, 4)),  # Independence Day
        _nth_weekday(year, 9, 0, 1),  # Labor Day (1st Mon Sep)
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving (4th Thu Nov)
        _observed(date(year, 12, 25)),  # Christmas
    }
    new_year = _observed_new_year(year)  # special: no Saturday back-shift into prior year
    if new_year is not None:
        holidays.add(new_year)
    return frozenset(holidays)


def nyse_early_close_days(year: int) -> frozenset:
    """Standard 13:00 ET early-close days: July 3 (obs), day after Thanksgiving, Dec 24 (obs)."""
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    days = set()
    # Day before Independence Day when Jul 4 is a normal weekday (else the holiday shift covers it).
    jul3 = date(year, 7, 3)
    if jul3.weekday() < 5 and date(year, 7, 4).weekday() < 5:
        days.add(jul3)
    days.add(thanksgiving + timedelta(days=1))  # Black Friday
    dec24 = date(year, 12, 24)
    if dec24.weekday() < 5:
        days.add(dec24)
    return frozenset(days)


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in nyse_full_holidays(day.year)


def regular_close_time(day: date) -> time:
    """The regular-session close time for a trading ``day`` (13:00 on early-close days)."""
    return _EARLY_CLOSE if day in nyse_early_close_days(day.year) else _REGULAR_CLOSE


def regular_session_window(day: date) -> Optional[tuple[datetime, datetime]]:
    """DST-correct UTC open/close for a NYSE trading day, else ``None``."""
    if not is_trading_day(day):
        return None
    return (
        new_york_local_to_utc(day, _REGULAR_OPEN),
        new_york_local_to_utc(day, regular_close_time(day)),
    )


# ---------------------------------------------------------------------------
# Session state + last close
# ---------------------------------------------------------------------------


def session_state(moment: datetime) -> UsSessionState:
    """Classify an aware UTC instant into a :class:`UsSessionState`."""
    et = _to_et(moment)
    day = et.date()
    if et.weekday() >= 5:
        return UsSessionState.CLOSED_WEEKEND
    if day in nyse_full_holidays(day.year):
        return UsSessionState.CLOSED_HOLIDAY
    local = et.time()
    early = day in nyse_early_close_days(day.year)
    regular_close = _EARLY_CLOSE if early else _REGULAR_CLOSE
    after_close = _EARLY_AFTER_CLOSE if early else _AFTER_CLOSE
    if local < _PRE_OPEN or local >= after_close:
        return UsSessionState.CLOSED_OVERNIGHT
    if local < _REGULAR_OPEN:
        return UsSessionState.PRE_MARKET
    if local < regular_close:
        return UsSessionState.REGULAR
    return UsSessionState.AFTER_HOURS


def last_regular_close(moment: datetime) -> datetime:
    """UTC instant of the most recent regular-session close at or before ``moment``.

    Walks back day by day (bounded) to skip weekends/holidays, so a Monday morning sees
    the previous Friday's 16:00 ET close as the reference — the SESSION_CLOSED anchor.
    """
    et = _to_et(moment)
    day = et.date()
    for _ in range(12):  # >= longest possible closed run (holiday weekend)
        if is_trading_day(day):
            close_utc = _et_close_to_utc(day, regular_close_time(day))
            if close_utc <= moment:
                return close_utc
        day -= timedelta(days=1)
    # Extremely defensive: 12 days with no trading day at/under moment is impossible for a
    # real calendar, but never return a future/None — fall back to the earliest probed close.
    return _et_close_to_utc(day, _REGULAR_CLOSE)


def grade_freshness(
    *,
    event_time: Optional[datetime],
    now: datetime,
    policy: MacroFreshnessPolicy,
    state: Optional[UsSessionState] = None,
) -> MacroFreshness:
    """Grade a macro field's freshness from its ``event_time`` and the session state.

    ``event_time is None`` means the feed produced no timestamped value this cycle (a
    fetch failure or an unparseable payload) — graded DEAD (the anti-silent-death rule:
    absence is an alert, never a quiet neutral).
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if event_time is None:
        return MacroFreshness.DEAD
    if event_time.tzinfo is None or event_time.utcoffset() is None:
        raise ValueError("event_time must be timezone-aware")
    if state is None:
        state = session_state(now)
    reference_close = last_regular_close(now)
    age = (now - event_time).total_seconds()

    # A future-dated quote (event_time leads now) is a feed/clock anomaly. Guard it before
    # the FRESH check so a negative age can never read as FRESH, in every session state.
    if age < -policy.future_skew_seconds:
        return MacroFreshness.DEAD

    if state is UsSessionState.REGULAR:
        # Only the regular session streams dense prints, so this is the one state where a
        # lagging quote is a genuine feed anomaly (DEGRADED) rather than thin liquidity.
        if age <= policy.open_budget_seconds:
            return MacroFreshness.FRESH
        if age <= policy.degraded_to_dead_seconds:
            return MacroFreshness.DEGRADED
        return MacroFreshness.DEAD

    # Extended hours (pre/after) AND fully-closed (weekend/holiday/overnight) are treated the
    # same way, because ETF extended-hours liquidity is thin: holding the last regular close
    # is NORMAL there, not a feed lag. (Discovered via the live probe 2026-07-21: right after
    # the 16:00 close, Finnhub's ETF ``t`` is the close print, which a naive "open ⇒ must be
    # fresh" rule mislabels DEGRADED.) So a genuinely recent extended print is FRESH, holding
    # the last close is SESSION_CLOSED (normal), and only a quote OLDER than the last close by
    # more than the settle tolerance is DEAD — the feed was down through the close.
    if age <= policy.open_budget_seconds:
        return MacroFreshness.FRESH
    if event_time >= reference_close - timedelta(seconds=policy.closed_tolerance_seconds):
        return MacroFreshness.SESSION_CLOSED
    return MacroFreshness.DEAD


def grade_daily_freshness(
    *,
    event_time: Optional[datetime],
    now: datetime,
    fresh_days: float = 5.0,
    dead_days: float = 14.0,
) -> MacroFreshness:
    """Freshness for a DAILY series (FRED), which has no intraday session.

    FRED publishes on business days with a 1-3 day lag and never on weekends/holidays, so a
    several-day-old value is normal, not stale. There is therefore no SESSION_CLOSED grade
    here (that concept is intraday-session-specific): a value within ``fresh_days`` is FRESH,
    up to ``dead_days`` is DEGRADED (unusually stale — a long holiday or a slow feed), and
    beyond that (or missing) is DEAD (the anti silent-death rule — the V2 FRED NXDOMAIN would
    land here because no value ever arrives).
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if event_time is None:
        return MacroFreshness.DEAD
    if event_time.tzinfo is None or event_time.utcoffset() is None:
        raise ValueError("event_time must be timezone-aware")
    age_days = (now - event_time).total_seconds() / 86400.0
    if age_days < -1.0:
        # A future-dated series value is a feed anomaly (FRED never publishes ahead).
        return MacroFreshness.DEAD
    if age_days <= fresh_days:
        return MacroFreshness.FRESH
    if age_days <= dead_days:
        return MacroFreshness.DEGRADED
    return MacroFreshness.DEAD


__all__ = [
    "KST",
    "MacroFreshness",
    "MacroFreshnessPolicy",
    "UsSessionState",
    "grade_daily_freshness",
    "grade_freshness",
    "is_trading_day",
    "kst_calendar_day",
    "kst_day_bounds",
    "last_regular_close",
    "nyse_early_close_days",
    "nyse_full_holidays",
    "regular_close_time",
    "regular_session_window",
    "session_state",
    "to_new_york",
    "new_york_local_to_utc",
]
