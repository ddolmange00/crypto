"""P2-O6: the EVENT_WINDOW fact on the snapshot — recorded, versioned, and NON-gating.

계약 ③④ 잠금:
  * conditions 는 사실만 싣는다(정책 아님): 창이 켜지면 overlay + provenance evidence.
  * 그 overlay 는 관측-전용으로 강등돼 있어 detector 를 침묵시키거나 materialization 을 DEFER 하지
    못한다 — ×0.5 사이즈 다이얼이 조용히 전면 진입거부로 바뀌는 것을 막는 구조적 잠금.
  * hard-block 승격 채널은 아예 만들지 않는다 — 소비자 0인 차단 능력 신설 금지(검수 S0).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.market_data.conditions import classify_market_conditions
from auto_trade.market_data.event_window import (
    EventSchedulePublication,
    EventWindowSourceStatus,
    grade_event_window,
    unusable_fact,
)
from auto_trade.market_data.macro_calendar import (
    LOCAL_SCHEDULE_SOURCE,
    SCHEDULE_DIGEST,
    EventKind,
    EventWindow,
    all_events,
)
from auto_trade.market_data.models import (
    OBSERVE_ONLY_OVERLAYS,
    CandleBar,
    MarketOverlay,
    gating_overlays,
)

BASE = datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
CAPTURED_AT = BASE + timedelta(hours=1000)
FOMC_AT = datetime(2026, 7, 29, 18, 0, tzinfo=timezone.utc)
IN_RELEASE = FOMC_AT - timedelta(hours=2)
QUIET = datetime(2026, 7, 20, 0, 0, tzinfo=timezone.utc)

_CLOSES = [100.0 + i * 0.7 for i in range(130)]


def _candles():
    bars = []
    previous = _CLOSES[0]
    for index, close in enumerate(_CLOSES):
        bars.append(
            CandleBar(
                open_time=BASE + timedelta(hours=index),
                close_time=BASE + timedelta(hours=index + 1),
                open=previous,
                high=max(previous, close) + 0.4,
                low=min(previous, close) - 0.4,
                close=close,
                volume=10.0,
            )
        )
        previous = close
    return tuple(bars)


def _classify(fact, captured_at=CAPTURED_AT):
    return classify_market_conditions(
        candles_1h=_candles(),
        funding=None,
        captured_at=captured_at,
        event_window=fact,
    )


def _fact_at(moment, available_at=None):
    """A fact for ``moment``, graded at ``available_at`` (read-time resolution)."""
    return grade_event_window(
        EventSchedulePublication(
            published_at=moment,
            schedule=all_events(),
            schedule_digest=SCHEDULE_DIGEST,
            source=LOCAL_SCHEDULE_SOURCE,
        ),
        available_at=available_at or moment,
        revision=11,
    )


def _evidence(result):
    return next(item for item in result.evidence if item.startswith("event_window"))


# ── the fact lands on the snapshot ──────────────────────────────────────────────


def test_release_window_sets_the_overlay_and_records_its_provenance() -> None:
    captured = IN_RELEASE + timedelta(seconds=5)
    result = _classify(_fact_at(IN_RELEASE, available_at=captured), captured_at=captured)

    assert MarketOverlay.EVENT_WINDOW in result.overlays
    evidence = _evidence(result)
    assert "event_window=release" in evidence
    assert "revision=11" in evidence
    assert f"digest={SCHEDULE_DIGEST}" in evidence
    assert f"kind={EventKind.FOMC.value}" in evidence
    assert FOMC_AT.isoformat() in evidence


def test_no_window_records_a_usable_none_without_the_overlay() -> None:
    captured = QUIET + timedelta(seconds=5)
    result = _classify(_fact_at(QUIET, available_at=captured), captured_at=captured)

    assert MarketOverlay.EVENT_WINDOW not in result.overlays
    evidence = _evidence(result)
    assert "event_window=none" in evidence
    assert "runway_days=" in evidence


def test_absent_fact_is_coverage_not_a_measured_no_event() -> None:
    result = _classify(None)
    assert MarketOverlay.EVENT_WINDOW not in result.overlays
    assert _evidence(result) == "event_window=unpublished coverage=no_event_window_fact"
    # 과거의 거짓 부재 문구는 사라졌다(피드가 실재하므로).
    assert not any("o6_macro_calendar_unbuilt" in item for item in result.evidence)


def test_every_unusable_status_records_its_reason_and_never_sets_the_overlay() -> None:
    for status in (
        EventWindowSourceStatus.MISSING,
        EventWindowSourceStatus.STALE,
        EventWindowSourceStatus.FUTURE,
        EventWindowSourceStatus.ERROR,
        EventWindowSourceStatus.SCHEDULE_EXHAUSTED,
    ):
        fact = unusable_fact(
            available_at=CAPTURED_AT,
            source_status=status,
            fallback_reason=f"probe_{status.value}",
            revision=4,
        )
        result = _classify(fact)
        assert MarketOverlay.EVENT_WINDOW not in result.overlays
        evidence = _evidence(result)
        assert f"event_window={status.value}" in evidence
        assert f"reason=probe_{status.value}" in evidence


def test_a_fact_resolved_after_the_frame_watermark_is_demoted_to_future() -> None:
    """프레임 워터마크보다 나중에 해석된 사실은 이 프레임에 대한 증거가 아니다(방어 심층화)."""
    captured = IN_RELEASE - timedelta(minutes=5)
    fact = _fact_at(IN_RELEASE, available_at=IN_RELEASE)
    result = _classify(fact, captured_at=captured)

    assert MarketOverlay.EVENT_WINDOW not in result.overlays
    evidence = _evidence(result)
    assert f"event_window={EventWindowSourceStatus.FUTURE.value}" in evidence
    assert "resolved_after_frame_watermark" in evidence


def test_one_fact_yields_one_revision_for_every_symbol_of_the_frame() -> None:
    """같은 fact 를 넘기면 심볼이 몇 개든 같은 revision 이 스냅샷에 실린다(이원화 방지)."""
    captured = IN_RELEASE + timedelta(seconds=5)
    fact = _fact_at(IN_RELEASE, available_at=captured)
    first = _classify(fact, captured_at=captured)
    second = _classify(fact, captured_at=captured)
    assert _evidence(first) == _evidence(second)


def test_the_producer_stays_pure_and_replay_deterministic() -> None:
    captured = IN_RELEASE + timedelta(seconds=5)
    fact = _fact_at(IN_RELEASE, available_at=captured)
    assert _classify(fact, captured_at=captured) == _classify(fact, captured_at=captured)


# ── the overlay cannot become a veto (policy separation) ────────────────────────


def test_event_window_is_demoted_to_observe_only() -> None:
    """THE NON-VETO LOCK: 전 무기가 EVENT_WINDOW 를 blocked 로 선언해뒀으므로, 강등 없이 활성화하면
    발표마다 무기 전체가 침묵한다(사이즈 다이얼 -> 블랙아웃)."""
    assert MarketOverlay.EVENT_WINDOW in OBSERVE_ONLY_OVERLAYS
    assert gating_overlays(
        {MarketOverlay.EVENT_WINDOW}, frozenset(MarketOverlay)
    ) == frozenset()


def test_there_is_no_demotion_override_channel() -> None:
    """강등 우회(hard-gate 승격) API 를 만들지 않는다 — 소비자 0인 차단 능력 신설 금지(검수 S0).

    무기가 발표 창에서 완전히 서 있어야 한다는 근거가 생기면 그때 계약부터 설계한다.
    """
    import inspect

    parameters = inspect.signature(gating_overlays).parameters
    assert set(parameters) == {"active", "blocked"}


def test_an_active_window_still_shrinks_size_while_never_blocking() -> None:
    """정책 분리의 양면을 한 번에: 같은 사실이 06 사이징은 ×0.5, 03/04 게이팅은 0."""
    from auto_trade.risk.hazard_sizing_policy import (
        EVENT_RELEASE_SIZE_MULTIPLIER,
        event_size_multiplier,
    )

    fact = _fact_at(IN_RELEASE)
    assert event_size_multiplier(fact) == EVENT_RELEASE_SIZE_MULTIPLIER
    assert gating_overlays({MarketOverlay.EVENT_WINDOW}, frozenset(MarketOverlay)) == frozenset()


def test_post_vol_is_recorded_but_priced_at_one() -> None:
    from auto_trade.risk.hazard_sizing_policy import event_size_multiplier

    captured = FOMC_AT + timedelta(hours=3)
    fact = _fact_at(captured - timedelta(seconds=60), available_at=captured)
    result = _classify(fact, captured_at=captured)

    assert fact.window is EventWindow.POST_VOL
    assert MarketOverlay.EVENT_WINDOW in result.overlays  # 기록은 된다
    assert event_size_multiplier(fact) == 1.0  # 크기는 키우지 않는다(휩쏘 회귀 방지)


def test_an_unusable_fact_prices_at_one() -> None:
    from auto_trade.risk.hazard_sizing_policy import event_size_multiplier

    for status in (
        EventWindowSourceStatus.MISSING,
        EventWindowSourceStatus.STALE,
        EventWindowSourceStatus.FUTURE,
        EventWindowSourceStatus.ERROR,
        EventWindowSourceStatus.SCHEDULE_EXHAUSTED,
    ):
        fact = unusable_fact(
            available_at=CAPTURED_AT,
            source_status=status,
            fallback_reason="probe",
        )
        assert event_size_multiplier(fact) == 1.0
    assert event_size_multiplier(None) == 1.0
