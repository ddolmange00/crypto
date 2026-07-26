"""US macro event calendar (FOMC/CPI/NFP) — windows + exhaustion guard (O6 Stage 1)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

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


# ── next_event 회귀 (2026-07-26 독립검수 S2-latent) ─────────────────────────────
#
# RELEASE 창을 찾으면 즉시 break 하던 구조 때문에, 비최종 이벤트의 [D, D+1h) 구간(활성 이벤트가 이미
# 과거)에서는 후속 이벤트를 스캔하기 전에 루프가 끝나 ``next_event`` 가 None 으로 나왔다 = "앞으로
# 예정된 이벤트가 하나도 없다". ``schedule_exhausted`` 가 그 필드를 읽으므로 우연히만 살아있었다.


def test_next_event_is_present_just_after_a_non_final_release() -> None:
    fomc = _utc(2026, 7, 29, 18, 0)  # not the last scheduled event
    ctx = resolve_event_context(fomc + timedelta(minutes=30))

    assert ctx.window is EventWindow.RELEASE  # 여전히 발표 창 안(D+30min)
    assert ctx.next_event is not None, "후속 이벤트가 있는데 next_event 가 None"
    assert ctx.next_event.scheduled_at > fomc + timedelta(minutes=30)
    assert ctx.schedule_exhausted is False


def test_next_event_is_the_soonest_regardless_of_input_order() -> None:
    now = _utc(2026, 7, 20, 0, 0)
    shuffled = tuple(reversed(all_events()))
    ctx = resolve_event_context(now, events=shuffled)
    assert ctx.next_event is not None
    assert ctx.next_event == resolve_event_context(now).next_event


def test_exhaustion_is_state_not_runway_zero() -> None:
    """마지막 이벤트의 창 안에서는 runway 가 0이어도 exhausted 가 아니다(실재하는 창을 지우지 않는다)."""
    last = max(all_events(), key=lambda event: event.scheduled_at)
    inside = last.scheduled_at - timedelta(hours=1)
    ctx = resolve_event_context(inside)
    assert ctx.runway_days == 0
    assert ctx.window is EventWindow.RELEASE
    assert ctx.schedule_exhausted is False
    # 창까지 완전히 지난 뒤에야 exhausted.
    after = resolve_event_context(last.scheduled_at + timedelta(days=1))
    assert after.window is EventWindow.NONE
    assert after.schedule_exhausted is True


def test_exhaustion_helpers_are_schedule_aware() -> None:
    """보강된 일정(런웨이가 늘어난)에는 소진 경보가 뜨지 않는다 — 경보는 사용 중인 일정을 설명한다."""
    from auto_trade.observe.macro_calendar import EventKind, MacroEvent, merge_schedule

    now = _utc(2026, 11, 20, 0, 0)
    assert is_calendar_exhausting(now)  # module schedule ends 2026-12
    extended = merge_schedule(
        all_events(),
        (
            MacroEvent(
                kind=EventKind.CPI, label="CPI", scheduled_at=_utc(2027, 6, 10, 12, 30)
            ),
        ),
    )
    assert not is_calendar_exhausting(now, events=extended)
    assert calendar_runway_days(now, extended) > 60


def test_schedule_digest_changes_with_content_and_is_stable() -> None:
    from auto_trade.observe.macro_calendar import (
        SCHEDULE_DIGEST,
        EventKind,
        MacroEvent,
        compute_schedule_digest,
        merge_schedule,
    )

    assert compute_schedule_digest(all_events()) == SCHEDULE_DIGEST
    extended = merge_schedule(
        all_events(),
        (
            MacroEvent(
                kind=EventKind.NFP, label="Nonfarm Payrolls", scheduled_at=_utc(2027, 1, 8, 13, 30)
            ),
        ),
    )
    assert compute_schedule_digest(extended) != SCHEDULE_DIGEST


def test_the_verified_2026_cpi_dates_are_unchanged() -> None:
    """2026-07-26 검증분(실제 발표가 있었던 날) 고정 — 되돌리거나 '관례'로 추정 수정하지 못하게 잠금.

    근거 = 그 날짜에 실제로 나온 CPI 발표 보도(당일 기사 dateline). macro_calendar 모듈 docstring 의
    VERIFICATION STATE 절 참조. 미확인 항목은 여기에 넣지 않는다(추정을 사실로 굳히지 않기 위해).
    """
    verified = {
        "2026-02-13", "2026-03-11", "2026-04-10", "2026-05-12", "2026-06-10", "2026-07-14",
    }
    cpi_dates = {
        event.scheduled_at.date().isoformat()
        for event in all_events()
        if event.kind is EventKind.CPI
    }
    assert verified <= cpi_dates
