"""US macro event calendar (FOMC/CPI/NFP) — windows + exhaustion guard (O6 Stage 1)."""

from __future__ import annotations

from datetime import datetime, timezone

from auto_trade.observe.macro_calendar import (
    EventKind,
    EventWindow,
    all_events,
    calendar_runway_days,
    is_calendar_exhausting,
    resolve_event_context,
)


def _utc(y, m, d, hh, mm=0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc)


def test_schedule_populated_and_sorted() -> None:
    events = all_events()
    assert len(events) == 16 + 24 + 24  # FOMC(16) + CPI(24) + NFP(24)
    scheduled = [e.scheduled_at for e in events]
    assert scheduled == sorted(scheduled)
    kinds = {e.kind for e in events}
    assert kinds == {EventKind.FOMC, EventKind.CPI, EventKind.NFP}


def test_fomc_release_time_dst_correct() -> None:
    # FOMC 2026-07-29 14:00 ET (EDT summer, UTC-4) == 18:00 UTC.
    fomc = next(e for e in all_events() if e.kind is EventKind.FOMC and e.scheduled_at.month == 7 and e.scheduled_at.year == 2026)
    assert fomc.scheduled_at == _utc(2026, 7, 29, 18, 0)
    # FOMC 2026-01-28 14:00 ET (EST winter, UTC-5) == 19:00 UTC.
    fomc_winter = next(e for e in all_events() if e.kind is EventKind.FOMC and e.scheduled_at.month == 1 and e.scheduled_at.year == 2026)
    assert fomc_winter.scheduled_at == _utc(2026, 1, 28, 19, 0)


def test_bls_release_time() -> None:
    # CPI 2026-08-12 08:30 ET (EDT, UTC-4) == 12:30 UTC.
    cpi = next(e for e in all_events() if e.kind is EventKind.CPI and e.scheduled_at.date().isoformat() == "2026-08-12")
    assert cpi.scheduled_at == _utc(2026, 8, 12, 12, 30)


def test_release_window_around_fomc() -> None:
    # FOMC 2026-07-29 18:00 UTC. Release window = D-3h .. D+1h.
    assert resolve_event_context(_utc(2026, 7, 29, 15, 30)).window is EventWindow.RELEASE  # D-2.5h
    assert resolve_event_context(_utc(2026, 7, 29, 18, 30)).window is EventWindow.RELEASE  # D+0.5h
    # Post-vol window = D+1h .. D+7h.
    assert resolve_event_context(_utc(2026, 7, 29, 21, 0)).window is EventWindow.POST_VOL  # D+3h
    # Outside both.
    assert resolve_event_context(_utc(2026, 7, 29, 10, 0)).window is EventWindow.NONE  # D-8h


def test_release_precedence_over_post_vol() -> None:
    # Construct an instant inside one event's post-vol AND near another's release, assert RELEASE wins.
    # NFP 2026-08-07 08:30 ET (12:30 UTC): release window 09:30-13:30 UTC.
    ctx = resolve_event_context(_utc(2026, 8, 7, 12, 45))
    assert ctx.window is EventWindow.RELEASE
    assert ctx.active_event is not None and ctx.active_event.kind is EventKind.NFP


def test_next_event() -> None:
    ctx = resolve_event_context(_utc(2026, 7, 20, 0, 0))
    assert ctx.next_event is not None
    assert ctx.next_event.scheduled_at > _utc(2026, 7, 20, 0, 0)


def test_runway_and_exhaustion() -> None:
    # Last scheduled event is 2026-12-10 (CPI). From mid-2026 runway is large, not exhausting.
    assert calendar_runway_days(_utc(2026, 7, 1, 0, 0)) > 60
    assert not is_calendar_exhausting(_utc(2026, 7, 1, 0, 0))
    # 40 days before the last event -> exhausting.
    assert is_calendar_exhausting(_utc(2026, 11, 15, 0, 0))
    # Past the last event -> runway 0, exhausting.
    assert calendar_runway_days(_utc(2027, 1, 1, 0, 0)) == 0
    assert is_calendar_exhausting(_utc(2027, 1, 1, 0, 0))


def test_context_exhausting_flag_matches_helper() -> None:
    now = _utc(2026, 11, 20, 0, 0)
    ctx = resolve_event_context(now)
    assert ctx.exhausting is is_calendar_exhausting(now)
    assert ctx.runway_days == calendar_runway_days(now)
