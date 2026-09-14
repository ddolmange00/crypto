"""P2-O6 EVENT_WINDOW — one credential-free producer, one versioned fact, six honest statuses.

이 파일이 잠그는 것(2026-07-26 감사 + codex/quant 독립검수 계약):
  ① keyless 발행 — 자격증명 없이도 FOMC/CPI/NFP 일정이 실제로 발행된다(과거엔 producer 0).
  ② revision 계약 — 같은 발행을 읽은 두 소비자가 같은 revision, 동일 내용 재발행은 무증가(식별자).
  ③ 상태 6종 — NONE/missing/stale/future/error/schedule_exhausted 가 서로 구분된다.
  ④ Finnhub 류 보강 — 있으면 merge(재스케줄 우선·추가·로컬 삭제 금지), 없거나 터지면 로컬 발행.
  ⑤ read-time 창 재판정 — 발행 시점의 창을 얼리지 않는다. 일정을 들고 소비 시각으로 재판정하므로
     D-3h·D+1h 경계가 발행 주기와 무관하게 정확하다.
  ⑥ 레인 독립 — 이벤트 발행이 수치(numeric) macro frame 을 굶기거나 파기하지 못한다.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.event_window import (
    EVENT_WINDOW_MAX_AGE_SECONDS,
    EventSchedulePublication,
    EventWindowFact,
    EventWindowPublisher,
    EventWindowSourceStatus,
    grade_event_window,
    reset_before_coverage_alert,
)
from auto_trade.market_data.latest_context import LatestMarketContextHolder
from auto_trade.market_data.macro_calendar import (
    LOCAL_SCHEDULE_REVISION,
    LOCAL_SCHEDULE_SOURCE,
    SCHEDULE_DIGEST,
    SUPPLEMENTED_SCHEDULE_SOURCE,
    EventKind,
    EventWindow,
    MacroEvent,
    MacroScheduleRevision,
    all_events,
    compute_schedule_digest,
    merge_schedule,
    resolve_event_context,
)
from auto_trade.market_data.market_context import MacroField, MarketContext, UsMarketContext
from auto_trade.risk.hazard_sizing_policy import (
    EVENT_RELEASE_SIZE_MULTIPLIER,
    event_size_multiplier,
)
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState

# 2026-07-29 18:00Z = the FOMC statement (14:00 ET, DST-resolved). D-2h -> RELEASE window.
FOMC_AT = datetime(2026, 7, 29, 18, 0, tzinfo=timezone.utc)
IN_RELEASE = FOMC_AT - timedelta(hours=2)
QUIET = datetime(2026, 7, 20, 0, 0, tzinfo=timezone.utc)  # no window (see test_macro_calendar)


def _capture(sink_list):
    return sink_list.append


def _publication(published_at, **overrides) -> EventSchedulePublication:
    base = dict(
        published_at=published_at,
        schedule=all_events(),
        schedule_digest=SCHEDULE_DIGEST,
        source=LOCAL_SCHEDULE_SOURCE,
    )
    base.update(overrides)
    return EventSchedulePublication(**base)


# ── ① keyless publication ────────────────────────────────────────────────────────


def test_publisher_needs_no_credential_and_publishes_the_schedule() -> None:
    """THE KEYLESS LOCK: 자격증명·네트워크 없이 발행된다 — 이 부재가 ×0.5 방어를 죽여놨던 원인."""
    published: list = []
    publisher = EventWindowPublisher(sink=_capture(published))

    publication = publisher.publish(IN_RELEASE)

    assert len(published) == 1 and published[0] is publication
    assert publication.schedule == all_events()
    assert publication.schedule_digest == SCHEDULE_DIGEST
    assert publication.source == LOCAL_SCHEDULE_SOURCE
    assert publication.schedule_revision == LOCAL_SCHEDULE_REVISION
    assert publication.schedule_available_at == IN_RELEASE
    assert publication.failure_reason is None


def test_publisher_never_applies_a_revision_received_after_the_replay_instant() -> None:
    original = next(
        event
        for event in all_events()
        if event.kind is EventKind.FOMC and event.scheduled_at == FOMC_AT
    )
    corrected = replace(original, scheduled_at=original.scheduled_at + timedelta(hours=3))
    historical = MacroScheduleRevision(
        source="official_test_schedule",
        revision="r1",
        available_at=IN_RELEASE - timedelta(days=1),
        received_at=IN_RELEASE - timedelta(days=1),
        events=(),
    )
    future_correction = MacroScheduleRevision(
        source="official_test_schedule",
        revision="r2",
        available_at=IN_RELEASE - timedelta(hours=1),
        received_at=IN_RELEASE + timedelta(minutes=1),
        events=(corrected,),
    )
    publisher = EventWindowPublisher(
        sink=lambda publication: None,
        revision_history=lambda now: (historical, future_correction),
    )

    before_receipt = publisher.publish(IN_RELEASE)
    after_receipt = publisher.publish(IN_RELEASE + timedelta(minutes=2))

    assert before_receipt.schedule_revision == "r1"
    assert original in before_receipt.schedule and corrected not in before_receipt.schedule
    assert after_receipt.schedule_revision == "r2"
    assert corrected in after_receipt.schedule and original not in after_receipt.schedule
    assert after_receipt.schedule_available_at == future_correction.received_at


def test_grader_rejects_a_schedule_revision_unavailable_at_the_decision_instant() -> None:
    publication = _publication(
        IN_RELEASE,
        schedule_revision="future-r1",
        schedule_available_at=IN_RELEASE + timedelta(seconds=1),
    )

    fact = grade_event_window(publication, available_at=IN_RELEASE, revision=1)

    assert fact.source_status is EventWindowSourceStatus.FUTURE
    assert fact.fallback_reason == "schedule_revision_available_after_decision_instant"
    assert fact.schedule_revision == "future-r1"


def test_keyless_publication_reaches_a_consumer_as_a_usable_fact() -> None:
    holder = LatestMarketContextHolder()
    EventWindowPublisher(sink=holder.publish_event_window).publish(IN_RELEASE)

    fact = holder.latest_event_window(IN_RELEASE)
    assert fact.usable and fact.active
    assert fact.window is EventWindow.RELEASE
    assert fact.label == "release"
    assert fact.event_kind is EventKind.FOMC
    assert fact.scheduled_at == FOMC_AT
    assert fact.schedule_digest == SCHEDULE_DIGEST


def test_quiet_instant_is_a_usable_none_not_an_absence() -> None:
    """NONE(창 아님)과 missing(읽음 없음)은 다른 사실이다 — 이 구분이 없으면 결측이 '이벤트 없음'이 된다."""
    holder = LatestMarketContextHolder()
    EventWindowPublisher(sink=holder.publish_event_window).publish(QUIET)

    fact = holder.latest_event_window(QUIET)
    assert fact.usable and not fact.active
    assert fact.window is EventWindow.NONE
    assert fact.label == "none"
    assert fact.fallback_reason is None


# ── ⑤ read-time window grading (codex S1) ───────────────────────────────────────


def test_a_window_that_opens_after_publication_is_seen_at_its_boundary() -> None:
    """발행 시점엔 창이 아니었어도, 창이 열리는 순간 소비자는 그 창을 본다(얼린 창 금지)."""
    holder = LatestMarketContextHolder()
    before = FOMC_AT - timedelta(hours=3, seconds=30)  # 아직 창 밖 (D-3h 직전)
    holder.publish_event_window(_publication(before))

    assert holder.latest_event_window(before).window is EventWindow.NONE
    # 같은 발행을 그대로 들고, 소비 시각만 창 안으로 넘어간다 → RELEASE.
    opened = FOMC_AT - timedelta(hours=3) + timedelta(seconds=1)
    assert holder.latest_event_window(opened).window is EventWindow.RELEASE


def test_a_window_that_closed_after_publication_is_no_longer_applied() -> None:
    """반대 방향도 잠근다 — 닫힌 창을 발행 주기 끝까지 계속 적용하면 과도 축소가 지속된다."""
    holder = LatestMarketContextHolder()
    inside = FOMC_AT + timedelta(minutes=55)  # the release window ends at D+1h
    holder.publish_event_window(_publication(inside))

    assert holder.latest_event_window(inside).window is EventWindow.RELEASE
    closed = FOMC_AT + timedelta(hours=1, seconds=1)
    # POST_VOL 로 넘어간다(=RELEASE 아님) — 경계가 발행 시각이 아니라 소비 시각으로 판정된다.
    assert holder.latest_event_window(closed).window is EventWindow.POST_VOL


def test_release_boundaries_are_exact_on_both_edges() -> None:
    """네 경계를 한 발행으로 훑는다. 신선도 상한은 '생산자가 살아있나'의 다이얼이므로, 창 경계 자체를
    보려면 상한을 넉넉히 준다(상한이 창 판정을 대신하지 않는다는 것이 read-time grading 의 요지)."""
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(FOMC_AT - timedelta(hours=4)))
    bound = 6 * 3600.0

    def _window(moment):
        return holder.latest_event_window(moment, bound).window

    assert _window(FOMC_AT - timedelta(hours=3, seconds=1)) is EventWindow.NONE
    assert _window(FOMC_AT - timedelta(hours=3)) is EventWindow.RELEASE
    assert _window(FOMC_AT + timedelta(hours=1) - timedelta(seconds=1)) is EventWindow.RELEASE
    assert _window(FOMC_AT + timedelta(hours=1)) is EventWindow.POST_VOL


# ── ② revision identity contract ────────────────────────────────────────────────


def test_two_reads_of_one_publication_agree_on_revision() -> None:
    holder = LatestMarketContextHolder()
    publisher = EventWindowPublisher(sink=holder.publish_event_window)
    publisher.publish(IN_RELEASE - timedelta(seconds=60))

    first = holder.latest_event_window(IN_RELEASE)
    second = holder.latest_event_window(IN_RELEASE)

    assert first.revision == second.revision == 1
    assert first == second


def test_republishing_identical_content_does_not_advance_the_revision() -> None:
    """revision 은 '같은 읽기냐'를 판별하는 식별자다 — 같은 상수를 재발행했다고 바뀌면 안 된다."""
    holder = LatestMarketContextHolder()
    publisher = EventWindowPublisher(sink=holder.publish_event_window)

    publisher.publish(IN_RELEASE - timedelta(seconds=120))
    publisher.publish(IN_RELEASE - timedelta(seconds=60))
    publisher.publish(IN_RELEASE)

    assert holder.revision == 1
    assert holder.latest_event_window(IN_RELEASE).revision == 1


def test_changed_content_advances_the_revision() -> None:
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(IN_RELEASE - timedelta(seconds=60)))
    extra = MacroEvent(
        kind=EventKind.CPI, label="CPI", scheduled_at=IN_RELEASE + timedelta(days=3)
    )
    merged = merge_schedule(all_events(), (extra,))

    holder.publish_event_window(
        _publication(
            IN_RELEASE,
            schedule=merged,
            schedule_digest=compute_schedule_digest(merged),
            source=SUPPLEMENTED_SCHEDULE_SOURCE,
        )
    )

    assert holder.revision == 2


def test_out_of_order_event_publication_is_refused() -> None:
    holder = LatestMarketContextHolder()
    publisher = EventWindowPublisher(sink=holder.publish_event_window)
    publisher.publish(IN_RELEASE)

    publisher.publish(IN_RELEASE - timedelta(minutes=5))  # a late/slow cycle finishing behind

    assert holder.latest_event_window(IN_RELEASE).published_at == IN_RELEASE


# ── ⑥ lane independence: the event lane cannot starve or destroy the numeric lane ──

_EVENTS_STAMP = resolve_event_context(IN_RELEASE - timedelta(minutes=30))


def _numeric_frame(resolved_at) -> MarketContext:
    field = MacroField(
        name="SPY",
        kind="etf",
        value=500.0,
        event_time=resolved_at,
        freshness=MacroFreshness.FRESH,
        change_pct=0.5,
    )
    return MarketContext(
        resolved_at=resolved_at,
        us_market=UsMarketContext(
            resolved_at=resolved_at,
            session_state=UsSessionState.REGULAR,
            fields={"SPY": field},
        ),
        events=_EVENTS_STAMP,
    )


def test_event_publication_never_refuses_a_later_numeric_frame() -> None:
    """THE STARVATION LOCK (quant S2): 이벤트 발행이 컨텍스트 시계를 전진시키면, 늦은 시계의 수치
    frame 이 영구 거부돼 fields 가 영원히 비고 news/vol 사이징 축이 조용히 죽는다."""
    holder = LatestMarketContextHolder()
    # 이벤트 축을 스캔 tick 마다 여러 번 발행한 뒤…
    for offset in (120, 90, 60, 30, 0):
        holder.publish_event_window(_publication(IN_RELEASE - timedelta(seconds=offset)))

    # …그보다 이전 시계의 수치 frame 이 도착한다(느린 collector 사이클).
    numeric_at = IN_RELEASE - timedelta(seconds=45)
    holder.publish(_numeric_frame(numeric_at))

    held = holder.latest_within(IN_RELEASE, EVENT_WINDOW_MAX_AGE_SECONDS)
    assert held is not None, "이벤트 발행이 수치 레인을 굶겼다"
    assert held.us_market.field("SPY") is not None
    assert held.resolved_at == numeric_at  # 수치 레인의 시계는 수치 레인이 소유한다
    # 이벤트 축은 그대로 최신이다.
    assert holder.latest_event_window(IN_RELEASE).window is EventWindow.RELEASE


def test_event_publication_never_destroys_the_numeric_frame() -> None:
    holder = LatestMarketContextHolder()
    frame = _numeric_frame(IN_RELEASE - timedelta(minutes=3))
    holder.publish(frame)

    holder.publish_event_window(_publication(IN_RELEASE))

    held = holder.latest_within(IN_RELEASE, EVENT_WINDOW_MAX_AGE_SECONDS)
    assert held is frame  # 통째로 살아있다(재조립조차 하지 않는다)
    assert held.us_market.field("SPY").value == 500.0


def test_no_numeric_publication_means_no_numeric_context() -> None:
    """캘린더-only 프레임을 조작해 만들지 않는다 — 키 없는 배포의 manage 는 이전처럼 None 을 본다."""
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(IN_RELEASE))

    assert holder.latest_within(IN_RELEASE, EVENT_WINDOW_MAX_AGE_SECONDS) is None
    assert holder.latest_event_window(IN_RELEASE).usable


def test_numeric_lane_ordering_is_still_enforced_within_its_own_lane() -> None:
    holder = LatestMarketContextHolder()
    newest = _numeric_frame(IN_RELEASE)
    holder.publish(newest)
    holder.publish(_numeric_frame(IN_RELEASE - timedelta(minutes=5)))

    assert holder.latest_within(IN_RELEASE, EVENT_WINDOW_MAX_AGE_SECONDS) is newest


# ── ③ six statuses ──────────────────────────────────────────────────────────────


def test_missing_status_when_nothing_was_ever_published() -> None:
    fact = LatestMarketContextHolder().latest_event_window(IN_RELEASE)
    assert fact.source_status is EventWindowSourceStatus.MISSING
    assert fact.label == "missing"
    assert not fact.usable and fact.window is EventWindow.NONE
    assert fact.fallback_reason == "no_event_schedule_published"


def test_stale_status_when_the_producer_stopped() -> None:
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(IN_RELEASE))

    later = IN_RELEASE + timedelta(seconds=EVENT_WINDOW_MAX_AGE_SECONDS + 1)
    fact = holder.latest_event_window(later)

    assert fact.source_status is EventWindowSourceStatus.STALE
    assert fact.label == "stale"
    assert fact.window is EventWindow.NONE  # 사용 불가 = 창을 통과시키지 않는다
    assert "over" in (fact.fallback_reason or "")


def test_future_status_is_refused_lookahead_guard() -> None:
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(IN_RELEASE))

    fact = holder.latest_event_window(IN_RELEASE - timedelta(seconds=30))

    assert fact.source_status is EventWindowSourceStatus.FUTURE
    assert fact.label == "future"
    assert fact.fallback_reason == "publication_stamped_after_decision_instant"


def test_error_status_on_a_malformed_publication() -> None:
    class _Broken:
        @property
        def published_at(self):
            raise RuntimeError("payload exploded")

    fact = grade_event_window(_Broken(), available_at=IN_RELEASE, revision=3)
    assert fact.source_status is EventWindowSourceStatus.ERROR
    assert fact.label == "error"
    assert fact.revision == 3


def test_error_status_on_a_malformed_event_inside_the_schedule() -> None:
    """일정 안의 이벤트 객체가 깨져 있으면 창을 통과시키지 않고 ERROR + 사유로 기록한다."""

    class _BadEvent:
        scheduled_at = FOMC_AT

        @property
        def kind(self):
            raise RuntimeError("kind exploded")

    fact = grade_event_window(
        _publication(IN_RELEASE, schedule=(_BadEvent(),), schedule_digest="x"),
        available_at=IN_RELEASE,
        revision=1,
    )
    assert fact.source_status is EventWindowSourceStatus.ERROR
    assert not fact.usable and fact.window is EventWindow.NONE
    assert (fact.fallback_reason or "").startswith(
        ("schedule_unresolvable", "incoherent_resolution")
    )


def test_error_status_when_the_producer_records_its_own_failure() -> None:
    """생산자 실패는 침묵이 아니라 발행된다 — scan 과 entry 가 같은 ERROR 를 본다."""
    holder = LatestMarketContextHolder()

    class _Boom(EventWindowPublisher):
        def schedule_for(self, now):
            raise RuntimeError("schedule exploded")

    publication = _Boom(sink=holder.publish_event_window).publish(IN_RELEASE)

    assert publication.failure_reason == "RuntimeError"
    fact = holder.latest_event_window(IN_RELEASE)
    assert fact.source_status is EventWindowSourceStatus.ERROR
    assert fact.fallback_reason == "producer_failed:RuntimeError"


def test_schedule_exhausted_status_after_the_last_scheduled_event() -> None:
    last = max(event.scheduled_at for event in all_events())
    after = last + timedelta(days=30)
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(after))

    fact = holder.latest_event_window(after)

    assert fact.source_status is EventWindowSourceStatus.SCHEDULE_EXHAUSTED
    assert fact.label == "schedule_exhausted"
    assert fact.schedule_exhausted is True
    assert "schedule_ran_out" in (fact.fallback_reason or "")


def test_exhaustion_never_suppresses_the_last_events_own_window() -> None:
    """마지막 이벤트의 창 안에서 runway 는 0으로 내려가지만 그 창은 실재한다 — 억제하면 방어가 죽는다."""
    last_event = max(all_events(), key=lambda event: event.scheduled_at)
    inside = last_event.scheduled_at - timedelta(hours=1)
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(inside))

    fact = holder.latest_event_window(inside)

    assert fact.runway_days == 0
    assert fact.usable and fact.window is EventWindow.RELEASE


def test_every_status_is_distinguishable_by_one_token() -> None:
    labels = {
        "release",
        "none",
        EventWindowSourceStatus.MISSING.value,
        EventWindowSourceStatus.STALE.value,
        EventWindowSourceStatus.FUTURE.value,
        EventWindowSourceStatus.ERROR.value,
        EventWindowSourceStatus.SCHEDULE_EXHAUSTED.value,
        EventWindowSourceStatus.BEFORE_COVERAGE.value,
    }
    assert len(labels) == 8  # 창 2종(release/none) + 사용불가 6종 = 서로 겹치지 않는다
    assert labels == {"release", "none"} | {
        status.value for status in EventWindowSourceStatus if status is not EventWindowSourceStatus.OK
    }


# ── 커버리지 앞단 = 여섯 번째 사용불가 상태 (A5 D1, 2026-08-16) ─────────────────
#
# 뒤쪽(schedule_exhausted)만 있고 앞쪽이 없어서, 표가 시작되기 전 시각은 건강한 ``none`` 으로
# 채점됐다. 5년 리플레이의 앞 ~3.4년이 "이벤트 없는 조용한 장"으로 측정된 경로가 정확히 이것이다.


def test_a_read_before_the_tables_is_before_coverage_not_a_quiet_none() -> None:
    before = datetime(2019, 6, 15, 17, 0, tzinfo=timezone.utc)
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(before))

    fact = holder.latest_event_window(before)

    assert fact.source_status is EventWindowSourceStatus.BEFORE_COVERAGE
    assert fact.label == "before_coverage"
    assert fact.usable is False and fact.active is False
    assert fact.window is EventWindow.NONE
    assert "coverage_start" in (fact.fallback_reason or "")
    assert "2021-08-01" in (fact.fallback_reason or "")
    # 뒤쪽 소진과 섞이지 않는다 — 두 결손은 서로 다른 토큰이어야 추적된다.
    assert fact.schedule_exhausted is False


def test_the_before_coverage_alert_is_loud_but_fires_only_once(caplog) -> None:
    """리플레이는 미커버 구간을 수천 틱 지난다 — 한 번은 반드시 시끄럽게, 그 뒤로는 조용히."""
    reset_before_coverage_alert()
    before = datetime(2019, 6, 15, 17, 0, tzinfo=timezone.utc)
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(before))

    with caplog.at_level(logging.WARNING, logger="auto_trade.market_data.event_window"):
        facts = [
            holder.latest_event_window(before + timedelta(minutes=i)) for i in range(5)
        ]

    warnings = [r for r in caplog.records if "PREDATES" in r.getMessage()]
    assert len(warnings) == 1, "미커버 경보는 정확히 한 번(폭주 금지, 침묵 금지)"
    assert "2021-08-01" in warnings[0].getMessage()
    # 로그는 한 번이지만 결손은 매 fact 에 남는다 — 저널이 보는 것은 이쪽이다.
    assert all(f.label == "before_coverage" for f in facts)
    reset_before_coverage_alert()


def test_a_2022_replay_instant_yields_a_usable_release_window_fact() -> None:
    """리플레이 배선 확증: 가상 시계의 2022 시각이 EVENT_WINDOW 축을 실제로 켠다.

    scan 이 가상 시계로 발행하고 소비 시각에 재판정(read-time grading)하므로, 백필된 표만 있으면
    2022 시각도 라이브와 같은 경로로 RELEASE 창을 낸다. 백필 전에는 같은 시각이 ``none`` 이었고
    ``event_size_multiplier`` 가 조용히 1.0 이었다.
    """
    fomc_2022 = datetime(2022, 6, 15, 18, 0, tzinfo=timezone.utc)  # 14:00 EDT 성명
    inside = fomc_2022 - timedelta(hours=1)
    holder = LatestMarketContextHolder()
    holder.publish_event_window(_publication(inside))

    fact = holder.latest_event_window(inside)

    assert fact.usable is True
    assert fact.window is EventWindow.RELEASE
    assert fact.active is True
    assert fact.event_kind is EventKind.FOMC
    assert fact.scheduled_at == fomc_2022
    assert fact.resolved_at == inside  # 발행 시각이 아니라 소비 시각에 재판정
    assert event_size_multiplier(fact) == pytest.approx(EVENT_RELEASE_SIZE_MULTIPLIER)

    # 대조군: 같은 리플레이 창의 조용한 시각은 여전히 usable/none 이고 배수는 1.0.
    quiet_2022 = datetime(2022, 6, 22, 3, 0, tzinfo=timezone.utc)
    holder.publish_event_window(_publication(quiet_2022))
    quiet_fact = holder.latest_event_window(quiet_2022)
    assert quiet_fact.usable is True and quiet_fact.window is EventWindow.NONE
    assert event_size_multiplier(quiet_fact) == pytest.approx(1.0)


# ── fact + publication invariants ───────────────────────────────────────────────


def test_a_usable_fact_can_never_come_from_the_future() -> None:
    with pytest.raises(ValueError, match="lookahead guard"):
        EventWindowFact(
            available_at=IN_RELEASE,
            source_status=EventWindowSourceStatus.OK,
            resolved_at=IN_RELEASE + timedelta(seconds=1),
        )


def test_an_unusable_fact_may_not_carry_a_window_or_omit_its_reason() -> None:
    with pytest.raises(ValueError, match="must not carry a window"):
        EventWindowFact(
            available_at=IN_RELEASE,
            source_status=EventWindowSourceStatus.STALE,
            window=EventWindow.RELEASE,
            fallback_reason="stale",
        )
    with pytest.raises(ValueError, match="fallback reason"):
        EventWindowFact(
            available_at=IN_RELEASE,
            source_status=EventWindowSourceStatus.MISSING,
        )


def test_a_publication_cannot_be_empty_without_a_failure_reason() -> None:
    with pytest.raises(ValueError, match="must carry a schedule"):
        EventSchedulePublication(
            published_at=IN_RELEASE, schedule=(), schedule_digest="", source="x"
        )
    with pytest.raises(ValueError, match="must not carry a schedule"):
        EventSchedulePublication(
            published_at=IN_RELEASE,
            schedule=all_events(),
            schedule_digest=SCHEDULE_DIGEST,
            source="x",
            failure_reason="boom",
        )


def test_the_holder_rejects_a_non_publication() -> None:
    with pytest.raises(ValueError):
        LatestMarketContextHolder().publish_event_window(object())


# ── ④ supplement (vendor calendar) enriches, never required ─────────────────────


def test_supplement_adds_an_unknown_release_and_stamps_its_provenance() -> None:
    extra = MacroEvent(
        kind=EventKind.CPI, label="CPI", scheduled_at=IN_RELEASE + timedelta(hours=48)
    )
    publisher = EventWindowPublisher(sink=lambda pub: None, supplement=lambda now: (extra,))

    schedule, source = publisher.schedule_for(IN_RELEASE)

    assert extra in schedule
    assert len(schedule) == len(all_events()) + 1
    assert source == SUPPLEMENTED_SCHEDULE_SOURCE
    publication = publisher.publish(IN_RELEASE)
    assert publication.source == SUPPLEMENTED_SCHEDULE_SOURCE
    assert publication.schedule_digest == compute_schedule_digest(schedule) != SCHEDULE_DIGEST


def test_supplement_reschedule_wins_but_never_deletes_a_local_date() -> None:
    local_cpi = next(e for e in all_events() if e.kind is EventKind.CPI)
    moved = MacroEvent(
        kind=EventKind.CPI,
        label="CPI",
        scheduled_at=local_cpi.scheduled_at + timedelta(minutes=30),
    )

    merged = merge_schedule(all_events(), (moved,))

    assert moved in merged
    assert local_cpi not in merged  # same (kind, date) -> the vendor instant replaces it
    assert len(merged) == len(all_events())  # nothing added, nothing lost


def test_a_cross_day_reschedule_keeps_both_dates_documented_limit() -> None:
    """알려진 한계(문서화): 날짜를 옮긴 재스케줄은 교체가 아니라 추가다 — 창이 하나 더 생기는 쪽(보수적)."""
    local_cpi = next(e for e in all_events() if e.kind is EventKind.CPI)
    moved = MacroEvent(
        kind=EventKind.CPI,
        label="CPI",
        scheduled_at=local_cpi.scheduled_at + timedelta(days=1),
    )

    merged = merge_schedule(all_events(), (moved,))

    assert local_cpi in merged and moved in merged
    assert len(merged) == len(all_events()) + 1


def test_a_supplement_fault_still_publishes_the_local_schedule() -> None:
    """벤더 장애가 hazard 축을 끌 수 없다 — 로컬 일정은 언제나 발행된다."""

    def _boom(now):
        raise RuntimeError("vendor down")

    publication = EventWindowPublisher(sink=lambda pub: None, supplement=_boom).publish(IN_RELEASE)

    assert publication.failure_reason is None
    assert publication.source == LOCAL_SCHEDULE_SOURCE
    assert publication.schedule_digest == SCHEDULE_DIGEST


def test_a_malformed_supplement_entry_is_dropped_not_fatal() -> None:
    publisher = EventWindowPublisher(sink=lambda pub: None, supplement=lambda now: ("nonsense",))
    schedule, source = publisher.schedule_for(IN_RELEASE)
    assert schedule == all_events()
    assert source == LOCAL_SCHEDULE_SOURCE


def test_an_empty_supplement_is_the_local_schedule() -> None:
    publisher = EventWindowPublisher(sink=lambda pub: None, supplement=lambda now: ())
    assert publisher.schedule_for(IN_RELEASE) == (all_events(), LOCAL_SCHEDULE_SOURCE)


def test_grading_is_pure_and_replay_deterministic() -> None:
    publication = _publication(IN_RELEASE)
    first = grade_event_window(publication, available_at=IN_RELEASE, revision=1)
    second = grade_event_window(publication, available_at=IN_RELEASE, revision=1)
    assert first == second
    # 같은 발행이라도 소비 시각이 다르면 다른 사실이다(read-time grading).
    later = grade_event_window(
        publication, available_at=IN_RELEASE + timedelta(minutes=1), revision=1
    )
    assert later != first and later.window is EventWindow.RELEASE


def test_a_stale_publication_keeps_its_provenance_visible() -> None:
    """사용 불가 상태에서도 published_at/digest 는 보존된다(무엇이 늙었는지 알 수 있어야 한다)."""
    fact = grade_event_window(
        _publication(IN_RELEASE),
        available_at=IN_RELEASE + timedelta(seconds=EVENT_WINDOW_MAX_AGE_SECONDS + 5),
        revision=9,
    )
    assert fact.published_at == IN_RELEASE
    assert fact.schedule_digest == SCHEDULE_DIGEST
    assert fact.source == LOCAL_SCHEDULE_SOURCE
    assert fact.revision == 9


def test_replace_on_a_fact_keeps_its_invariants() -> None:
    fact = grade_event_window(_publication(IN_RELEASE), available_at=IN_RELEASE, revision=1)
    with pytest.raises(ValueError):
        replace(fact, source_status=EventWindowSourceStatus.STALE, fallback_reason=None)
