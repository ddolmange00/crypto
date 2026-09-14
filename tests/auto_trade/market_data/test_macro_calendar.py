"""US macro event calendar (FOMC/CPI/NFP) — windows + exhaustion guard (O6 Stage 1)."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone

import auto_trade.market_data.macro_calendar as macro_calendar
from auto_trade.market_data.macro_calendar import (
    SCHEDULE_COVERAGE_START,
    EventKind,
    MacroEvent,
    EventWindow,
    all_events,
    calendar_runway_days,
    is_calendar_exhausting,
    resolve_event_context,
    LOCAL_SCHEDULE_REVISION,
    MacroScheduleRevision,
    resolve_event_context_from_revisions,
)


def _utc(y, m, d, hh, mm=0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc)


def test_public_exports_are_unique() -> None:
    assert len(macro_calendar.__all__) == len(set(macro_calendar.__all__))


def test_merge_schedule_doc_acknowledges_its_revision_aware_consumer() -> None:
    doc = " ".join((inspect.getdoc(macro_calendar.merge_schedule) or "").split())

    assert "unreachable in production" not in doc
    assert "Revision-aware consumers use this merge path today" in doc


def test_schedule_populated_and_sorted() -> None:
    events = all_events()
    # 2026-08-16 backfill (2021-08 ..): FOMC 43 = 3(2021)+8×4(2022-25)+8(2026);
    # CPI/NFP 64 = 5(2021)+12×3(2022-24)+11(2025, 2 shutdown gaps)+12(2026).
    assert len(events) == 43 + 64 + 64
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
    from auto_trade.market_data.macro_calendar import EventKind, MacroEvent, merge_schedule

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
    from auto_trade.market_data.macro_calendar import (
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


# ── 2021-08 백필 잠금 (A5 D1, 2026-08-16) ──────────────────────────────────────
#
# 5년 리플레이(2021-08~2026-07)의 앞 ~3.4년이 "이벤트 없음"으로 측정되던 결손을 메운 데이터다.
# 아래 날짜는 전부 1차 출처 확인분(federalreserve.gov FOMC 캘린더 + 발표문 dateline,
# bls.gov 아카이브 파일명 + 릴리스 내부 embargo 문구)이며, 표를 되돌리거나 "관례"로 추정
# 수정하지 못하게 고정한다. 근거·URL = macro_calendar 모듈 docstring BACKFILL 절.


def _dates_of(kind: EventKind) -> set:
    return {e.scheduled_at.date().isoformat() for e in all_events() if e.kind is kind}


def test_backfilled_spot_checks_against_primary_sources() -> None:
    fomc = _dates_of(EventKind.FOMC)
    cpi = _dates_of(EventKind.CPI)
    nfp = _dates_of(EventKind.NFP)

    # FOMC — 발표문 dateline "For release at 2:00 p.m." 로 직접 확인한 4건.
    assert {"2021-09-22", "2022-06-15", "2023-02-01", "2024-05-01"} <= fomc
    # CPI/NFP — 릴리스 내부 embargo 문구까지 대조한 4건.
    assert {"2021-08-11", "2022-09-13"} <= cpi
    assert {"2023-01-06", "2024-11-01"} <= nfp
    # 각 연도가 실제로 채워졌는지(부분 백필 방지) — FOMC 는 연 8회, BLS 는 연 12회가 정상.
    for year in (2022, 2023, 2024):
        assert len([d for d in fomc if d.startswith(str(year))]) == 8
        assert len([d for d in cpi if d.startswith(str(year))]) == 12
        assert len([d for d in nfp if d.startswith(str(year))]) == 12


def test_fomc_2022_06_15_is_the_75bp_decision_instant_not_the_first_meeting_day() -> None:
    """2일 회의는 '둘째 날 14:00 ET'가 발표 시각이다 — 첫날을 넣으면 창이 하루 어긋난다."""
    fomc = next(
        e
        for e in all_events()
        if e.kind is EventKind.FOMC and e.scheduled_at.date().isoformat() == "2022-06-15"
    )
    assert fomc.scheduled_at == _utc(2022, 6, 15, 18, 0)  # 14:00 EDT
    # 회의 첫날(6/14)은 이벤트가 아니다.
    assert "2022-06-14" not in _dates_of(EventKind.FOMC)


def test_bls_backfill_times_are_0830_et_with_dst_resolved() -> None:
    cpi = next(
        e
        for e in all_events()
        if e.kind is EventKind.CPI and e.scheduled_at.date().isoformat() == "2022-09-13"
    )
    assert cpi.scheduled_at == _utc(2022, 9, 13, 12, 30)  # 08:30 EDT
    nfp = next(
        e
        for e in all_events()
        if e.kind is EventKind.NFP and e.scheduled_at.date().isoformat() == "2023-01-06"
    )
    assert nfp.scheduled_at == _utc(2023, 1, 6, 13, 30)  # 08:30 EST


def test_2025_shutdown_gaps_are_the_actual_releases_not_the_planned_ones() -> None:
    """2025 세출 실효로 취소·연기된 발표 — 예정일을 들고 있으면 창이 통째로 엉뚱한 날에 뜬다."""
    cpi, nfp = _dates_of(EventKind.CPI), _dates_of(EventKind.NFP)
    # 실제로 나온 날(BLS 아카이브).
    assert "2025-10-24" in cpi and "2025-11-20" in nfp
    # 원래 예정이었으나 발표가 없었던 날.
    assert "2025-10-15" not in cpi and "2025-11-13" not in cpi
    assert "2025-10-03" not in nfp and "2025-11-07" not in nfp


def test_no_duplicate_or_unsorted_entries_after_the_backfill() -> None:
    keyed = [(e.kind, e.scheduled_at) for e in all_events()]
    assert len(set(keyed)) == len(keyed)
    assert [e.scheduled_at for e in all_events()] == sorted(e.scheduled_at for e in all_events())


# ── 커버리지 앞단 경계 (D1 "명시 결손 기록") ────────────────────────────────────


def test_2021_08_is_inside_coverage_and_earlier_is_not() -> None:
    """2021-08 은 커버 대상, 그 이전은 '조용함'이 아니라 '모름'."""
    assert SCHEDULE_COVERAGE_START == _utc(2021, 8, 1, 0, 0)

    # 커버 시작 직후: 아직 이벤트가 없는 5일 구간이지만 그건 '실제로 없었던' 것이므로 결손이 아니다.
    inside_head = resolve_event_context(_utc(2021, 8, 3, 12, 0))
    assert inside_head.before_coverage is False
    assert inside_head.window is EventWindow.NONE
    assert inside_head.next_event is not None  # 2021-08-06 NFP

    # 2022 리플레이 한복판 = 정상 커버.
    assert resolve_event_context(_utc(2022, 6, 15, 17, 0)).before_coverage is False

    # 커버 시작 이전 = 결손. 창이 NONE 인 것은 같지만 그 NONE 의 의미가 다르다.
    outside = resolve_event_context(_utc(2019, 6, 15, 17, 0))
    assert outside.before_coverage is True
    assert outside.window is EventWindow.NONE
    assert outside.schedule_exhausted is False  # 뒤쪽 소진과 혼동되지 않는다


def test_coverage_start_boundary_is_inclusive() -> None:
    assert resolve_event_context(SCHEDULE_COVERAGE_START).before_coverage is False
    just_before = SCHEDULE_COVERAGE_START - timedelta(microseconds=1)
    assert resolve_event_context(just_before).before_coverage is True


def test_a_2022_replay_instant_now_resolves_a_real_release_window() -> None:
    """백필 이전엔 이 시각이 NONE 이었다 — 2022 긴축 사이클 전체가 '조용한 장'으로 측정됐다."""
    ctx = resolve_event_context(_utc(2022, 6, 15, 17, 0))  # FOMC D-1h
    assert ctx.window is EventWindow.RELEASE
    assert ctx.active_event is not None and ctx.active_event.kind is EventKind.FOMC
    assert ctx.before_coverage is False

    cpi_ctx = resolve_event_context(_utc(2022, 9, 13, 12, 0))  # CPI D-30min
    assert cpi_ctx.window is EventWindow.RELEASE
    assert cpi_ctx.active_event is not None and cpi_ctx.active_event.kind is EventKind.CPI


def test_future_schedule_revision_cannot_replace_the_revision_available_as_of() -> None:
    old_event = MacroEvent(EventKind.CPI, "CPI old", _utc(2026, 9, 10, 12, 30))
    revised_event = MacroEvent(EventKind.CPI, "CPI revised", _utc(2026, 9, 11, 12, 30))
    revisions = (
        MacroScheduleRevision(
            source="official_fixture",
            revision="r1",
            available_at=_utc(2026, 9, 8, 10, 0),
            received_at=_utc(2026, 9, 8, 10, 0),
            events=(old_event,),
        ),
        MacroScheduleRevision(
            source="official_fixture",
            revision="r2",
            available_at=_utc(2026, 9, 8, 10, 20),
            received_at=_utc(2026, 9, 8, 10, 20),
            events=(revised_event,),
        ),
    )

    context = resolve_event_context_from_revisions(
        _utc(2026, 9, 8, 10, 10), revisions=revisions, base=()
    )
    assert context.revision == "r1"
    assert context.source == "official_fixture"
    assert context.available_at == _utc(2026, 9, 8, 10, 0)
    assert context.next_event == old_event


def test_local_schedule_carries_an_explicit_revision() -> None:
    context = resolve_event_context(_utc(2026, 9, 8, 10, 0))
    assert context.source == "local_schedule"
    assert context.revision == LOCAL_SCHEDULE_REVISION
