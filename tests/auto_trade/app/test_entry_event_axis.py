"""이벤트 축 — FOMC/CPI/NFP RELEASE 윈도우가 진입 사이징을 실제로 줄이는지 (2026-07-22).

프로젝트 목적서(CLAUDE.md)는 "미국 지수 관계성 + **이벤트 기반** 롱·숏 방향성 매매"인데, V3 에는
이벤트가 어떤 판정에도 닿지 않았다(전수 grep 0건 — 건의사항 2026-07-21-07). 이 파일은 그 축이
실제로 주문 크기를 바꾼다는 것을 잠근다: 표시만 하는 게 아니라 **영향을 준다**.

배율 레버가 ``target_notional_fraction`` 인 이유도 함께 잠근다 — 뒤집힌 사이징에서
``risk_fraction`` 을 줄이면 스톱만 좁아지고 크기는 그대로라 의도와 반대가 된다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.app.entry_execution import (
    _EVENT_CONTEXT_MAX_AGE_SECONDS,
    _EVENT_RELEASE_SIZE_MULTIPLIER,
    EntryExecutionPipeline,
)
from auto_trade.observe.macro_calendar import (
    EventContext,
    EventKind,
    EventWindow,
    MacroEvent,
)
from auto_trade.risk.models import RiskLimits

NOW = datetime(2026, 7, 22, 12, 0, tzinfo=timezone.utc)


class _Ctx:
    """Minimal MarketContext stand-in — the lane reads only ``events.window``."""

    def __init__(self, window: EventWindow) -> None:
        event = MacroEvent(
            kind=EventKind.FOMC, label="FOMC", scheduled_at=NOW + timedelta(hours=1)
        )
        self.events = EventContext(
            resolved_at=NOW,
            window=window,
            active_event=event if window is not EventWindow.NONE else None,
            next_event=event,
            runway_days=60,
            exhausting=False,
        )
        self.resolved_at = NOW


class _Holder:
    def __init__(self, context=None, *, stale=False) -> None:
        self._context = context
        self._stale = stale
        self.calls: list = []

    def latest_within(self, now, max_age_seconds):
        self.calls.append((now, max_age_seconds))
        if self._stale:
            return None
        return self._context


class _BoomHolder:
    def latest_within(self, now, max_age_seconds):
        raise RuntimeError("holder exploded")


def _pipeline(holder) -> EntryExecutionPipeline:
    """Only ``_event_scaled_limits`` is exercised, so the other ports stay unbuilt."""
    pipeline = EntryExecutionPipeline.__new__(EntryExecutionPipeline)
    pipeline._limits = RiskLimits()
    pipeline._market_context_holder = holder
    return pipeline


def test_release_window_halves_the_notional_policy() -> None:
    """THE EVENT-AXIS LOCK: a release window must actually shrink the order, not just display."""
    base = RiskLimits()
    scaled = _pipeline(_Holder(_Ctx(EventWindow.RELEASE)))._event_scaled_limits(NOW)

    assert scaled.target_notional_fraction == (
        base.target_notional_fraction * _EVENT_RELEASE_SIZE_MULTIPLIER
    )
    # 스톱은 그만큼 넓어진다(stop = risk_fraction / target_notional_fraction) — 고변동 구간에 정합.
    assert scaled.target_notional_fraction < base.target_notional_fraction
    # 리스크 예산 자체는 건드리지 않는다: 줄이는 것은 크기이지 스톱 폭이 아니다.
    assert scaled.style_base_r == base.style_base_r
    assert scaled.max_trade_risk_fraction == base.max_trade_risk_fraction


def test_post_vol_window_is_deliberately_neutral() -> None:
    """문서상 x1.3 이지만 활성화하지 않는다 — 크기를 키우면 이 사이징에선 스톱이 좁아져
    2026-07-21 휩쏘 실패모드로 되돌아간다. 근거 생길 때까지 1.0."""
    scaled = _pipeline(_Holder(_Ctx(EventWindow.POST_VOL)))._event_scaled_limits(NOW)
    assert scaled == RiskLimits()


def test_no_event_window_is_byte_identical() -> None:
    scaled = _pipeline(_Holder(_Ctx(EventWindow.NONE)))._event_scaled_limits(NOW)
    assert scaled == RiskLimits()


def test_missing_or_stale_context_does_not_scale() -> None:
    """매크로 워커 미가동/오래된 컨텍스트 = 지금에 대한 증거 아님 → 기존 거동."""
    assert _pipeline(_Holder(None))._event_scaled_limits(NOW) == RiskLimits()
    assert _pipeline(_Holder(_Ctx(EventWindow.RELEASE), stale=True))._event_scaled_limits(
        NOW
    ) == RiskLimits()


def test_unwired_holder_is_byte_identical() -> None:
    """홀더 미주입(키 없는 배포·기존 테스트) = 이벤트 축 이전과 완전히 동일."""
    assert _pipeline(None)._event_scaled_limits(NOW) == RiskLimits()


def test_holder_fault_never_denies_an_entry() -> None:
    """FAIL-SOFT LOCK: 이벤트 읽기 실패가 정상 진입을 막을 수 없다."""
    assert _pipeline(_BoomHolder())._event_scaled_limits(NOW) == RiskLimits()


def test_staleness_bound_is_passed_to_the_holder() -> None:
    holder = _Holder(_Ctx(EventWindow.NONE))
    _pipeline(holder)._event_scaled_limits(NOW)
    assert holder.calls == [(NOW, _EVENT_CONTEXT_MAX_AGE_SECONDS)]
