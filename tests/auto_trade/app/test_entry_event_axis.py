"""이벤트 축 — FOMC/CPI/NFP RELEASE 윈도우가 진입 사이징을 실제로 줄이는지 (2026-07-22).

프로젝트 목적서(CLAUDE.md)는 "미국 지수 관계성 + **이벤트 기반** 롱·숏 방향성 매매"인데, V3 에는
이벤트가 어떤 판정에도 닿지 않았다(전수 grep 0건 — 건의사항 2026-07-21-07). 이 파일은 그 축이
실제로 주문 크기를 바꾼다는 것을 잠근다: 표시만 하는 게 아니라 **영향을 준다**.

배율 레버가 ``target_notional_fraction`` 인 이유도 함께 잠근다 — 뒤집힌 사이징에서
``risk_fraction`` 을 줄이면 스톱만 좁아지고 크기는 그대로라 의도와 반대가 된다.
"""

from __future__ import annotations

import pytest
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


# -- 뉴스 hazard 축 (2026-07-22) -------------------------------------------------
# 대표님 요구: 뉴스가 "그냥 참고"가 아니라 실제 주문 크기에 영향을 줘야 한다. 아래가 그 잠금이다.

from auto_trade.app.entry_execution import _NEWS_SIZE_MULTIPLIERS  # noqa: E402
from auto_trade.observe.news_severity import NewsAssessment, NewsSeverity  # noqa: E402


class _NewsCtx(_Ctx):
    def __init__(self, window: EventWindow, severity: NewsSeverity) -> None:
        super().__init__(window)
        self.news = (
            None
            if severity is NewsSeverity.NONE
            else NewsAssessment(
                resolved_at=NOW,
                severity=severity,
                driver_headline="Major exchange hacked",
                driver_source="CoinDesk",
                matched_terms=("hacked",),
                considered_count=1,
            )
        )

    @property
    def news_severity(self) -> NewsSeverity:
        return NewsSeverity.NONE if self.news is None else self.news.severity


def _scaled(window: EventWindow, severity: NewsSeverity) -> RiskLimits:
    return _pipeline(_Holder(_NewsCtx(window, severity)))._event_scaled_limits(NOW)


def test_critical_news_actually_shrinks_the_order() -> None:
    """THE NEWS-INFLUENCE LOCK: 헤드라인이 표시만 되는 게 아니라 명목가를 실제로 줄인다."""
    base = RiskLimits()
    scaled = _scaled(EventWindow.NONE, NewsSeverity.CRITICAL)

    assert scaled.target_notional_fraction == (
        base.target_notional_fraction * _NEWS_SIZE_MULTIPLIERS[NewsSeverity.CRITICAL]
    )
    # 리스크 예산은 그대로 — hazard 는 크기를 줄일 뿐 방향도 예산도 바꾸지 않는다.
    assert scaled.max_trade_risk_fraction == base.max_trade_risk_fraction


def test_elevated_news_shrinks_less_than_critical() -> None:
    base = RiskLimits().target_notional_fraction
    elevated = _scaled(EventWindow.NONE, NewsSeverity.ELEVATED).target_notional_fraction
    critical = _scaled(EventWindow.NONE, NewsSeverity.CRITICAL).target_notional_fraction
    assert critical < elevated < base


def test_quiet_news_tape_is_byte_identical() -> None:
    """FAIL-QUIET: 뉴스가 조용하거나 레인이 없으면 사이징은 이전과 완전히 동일하다."""
    assert _scaled(EventWindow.NONE, NewsSeverity.NONE) == RiskLimits()


def test_event_and_news_hazards_compound() -> None:
    """두 축은 독립 — 겹치면 테이프는 각각보다 나쁘므로 배수가 곱해진다(둘 다 줄이기만 한다)."""
    expected = (
        RiskLimits().target_notional_fraction
        * _EVENT_RELEASE_SIZE_MULTIPLIER
        * _NEWS_SIZE_MULTIPLIERS[NewsSeverity.CRITICAL]
    )
    assert _scaled(EventWindow.RELEASE, NewsSeverity.CRITICAL).target_notional_fraction == expected


def test_a_news_side_fault_cannot_disable_the_event_axis() -> None:
    """축 독립 잠금: 뉴스 필드가 없는(구) 컨텍스트여도 이벤트 축은 정상 작동해야 한다.

    공유 try/except 안에서 뉴스 필드를 직접 읽으면 뉴스 결함이 이벤트 스케일링까지 조용히
    꺼버린다 — 실제로 첫 배선에서 그렇게 됐다.
    """
    scaled = _pipeline(_Holder(_Ctx(EventWindow.RELEASE)))._event_scaled_limits(NOW)
    assert scaled.target_notional_fraction == (
        RiskLimits().target_notional_fraction * _EVENT_RELEASE_SIZE_MULTIPLIER
    )


# ── 변동성 레벨 축 (2026-07-22) ────────────────────────────────────────────────

from auto_trade.app.entry_execution import (  # noqa: E402
    _VOLATILITY_MAX_REDUCTION,
    _volatility_regime_multiplier,
)
from auto_trade.observe.level_regime import LevelRegime  # noqa: E402


class _VolCtx(_NewsCtx):
    """이벤트 · 뉴스 · 변동성 레벨 세 축을 함께 세팅."""

    def __init__(self, window, severity, percentile) -> None:
        super().__init__(window, severity)
        self._regimes = (
            {}
            if percentile is None
            else {
                "^VIX": LevelRegime(
                    symbol="^VIX", level=30.0, percentile=percentile,
                    score=percentile * 2 - 1, sample_count=40,
                )
            }
        )

    def level_regime(self, symbol):
        return self._regimes.get(symbol)


def test_no_reading_means_the_axis_does_not_participate() -> None:
    """이력이 부족하면(분위수 None) 사이징은 이전과 완전히 동일 — 측정된 중립이 아니라 무반응."""
    assert _volatility_regime_multiplier(_VolCtx(EventWindow.NONE, NewsSeverity.NONE, None)) == 1.0
    # level_regime 자체가 없는 구 컨텍스트도 안전하다.
    assert _volatility_regime_multiplier(_Ctx(EventWindow.NONE)) == 1.0


@pytest.mark.parametrize(
    "percentile,expected",
    [
        (0.0, 1.0),    # 역대 최저 변동성 — 키우지 않는다(축소 전용)
        (0.5, 1.0),    # 중앙값 — 무변화
        (0.75, 0.75),
        (1.0, 1.0 - _VOLATILITY_MAX_REDUCTION),  # 역대 최고 = 뉴스 CRITICAL 과 같은 최대 축소
    ],
)
def test_the_percentile_maps_continuously_with_no_threshold(percentile, expected) -> None:
    """임계가 없다 — 분위수가 연속적으로 배수를 만든다(cut-point 도입 시 이 테스트가 깨진다)."""
    ctx = _VolCtx(EventWindow.NONE, NewsSeverity.NONE, percentile)
    assert _volatility_regime_multiplier(ctx) == pytest.approx(expected)


def test_low_volatility_never_increases_size() -> None:
    """축소 전용 잠금: 사이즈를 키우면 뒤집힌 사이징에서 스톱이 좁아져 휩쏘 실패모드로 회귀한다."""
    for percentile in (0.0, 0.1, 0.3, 0.49):
        ctx = _VolCtx(EventWindow.NONE, NewsSeverity.NONE, percentile)
        assert _volatility_regime_multiplier(ctx) == 1.0


def test_all_three_hazard_axes_compound() -> None:
    """이벤트·뉴스·변동성은 독립 축이라 함께 발생하면 곱해진다(전부 축소 방향)."""
    scaled = _pipeline(
        _Holder(_VolCtx(EventWindow.RELEASE, NewsSeverity.CRITICAL, 1.0))
    )._event_scaled_limits(NOW)

    expected = (
        RiskLimits().target_notional_fraction
        * _EVENT_RELEASE_SIZE_MULTIPLIER
        * _NEWS_SIZE_MULTIPLIERS[NewsSeverity.CRITICAL]
        * (1.0 - _VOLATILITY_MAX_REDUCTION)
    )
    assert scaled.target_notional_fraction == pytest.approx(expected)


def test_a_malformed_percentile_is_ignored() -> None:
    class _Bad(_VolCtx):
        def level_regime(self, symbol):
            return LevelRegime("^VIX", 30.0, float("nan"), 0.0, 40)

    assert _volatility_regime_multiplier(_Bad(EventWindow.NONE, NewsSeverity.NONE, 1.0)) == 1.0
