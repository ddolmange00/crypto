"""이벤트 축 — FOMC/CPI/NFP RELEASE 윈도우가 진입 사이징을 실제로 줄이는지 (2026-07-22).

프로젝트 목적서(CLAUDE.md)는 "미국 지수 관계성 + **이벤트 기반** 롱·숏 방향성 매매"인데, V3 에는
이벤트가 어떤 판정에도 닿지 않았다(전수 grep 0건 — 건의사항 2026-07-21-07). 이 파일은 그 축이
실제로 주문 크기를 바꾼다는 것을 잠근다: 표시만 하는 게 아니라 **영향을 준다**.

적용 방식도 함께 잠근다(2026-07-26 독립검수 S0 봉합): 명목가만 반감하면 06 이 검사하는
``risk_fraction / target_notional_fraction`` 비율이 2배가 되어 legal 한 설정에서도
``notional_policy_unusable`` DENY 로 변신한다 — 사이즈 다이얼이 차단으로 바뀌는 것. 그래서 배수는
명목가와 리스크 쪽에 **동시** 적용해 비율을 보존한다(진입 가능성 판정 불변, 크기만 절반).

리스크-증가 소비자는 진입만이 아니다: manage ADD 도 같은 정책을 경유한다(test_event_window_wiring).
"""

from __future__ import annotations

import pytest
from datetime import datetime, timedelta, timezone

from auto_trade.app.entry_execution import (
    _EVENT_CONTEXT_MAX_AGE_SECONDS,
    EntryExecutionPipeline,
)
from auto_trade.market_data.event_window import (
    EVENT_WINDOW_MAX_AGE_SECONDS,
    EventSchedulePublication,
    grade_event_window,
)
from auto_trade.market_data.macro_calendar import (
    EventKind,
    EventWindow,
    MacroEvent,
)
from auto_trade.risk.hazard_sizing_policy import EVENT_RELEASE_SIZE_MULTIPLIER
from auto_trade.risk.models import RiskLimits

NOW = datetime(2026, 7, 22, 12, 0, tzinfo=timezone.utc)
_STAND_IN_REVISION = 7
# A one-event schedule so the desired window is produced by the REAL read-time resolver:
# NOW sits at D-1h (inside RELEASE) / D+2h (inside POST_VOL) / D-9h (outside any window).
_SCHEDULED_AT = {
    EventWindow.RELEASE: NOW + timedelta(hours=1),
    EventWindow.POST_VOL: NOW - timedelta(hours=2),
    EventWindow.NONE: NOW + timedelta(hours=9),
}


class _Ctx:
    """Minimal MarketContext stand-in for the NUMERIC lane (news / volatility axes)."""

    def __init__(self, window: EventWindow) -> None:
        self.window = window
        self.resolved_at = NOW


class _Holder:
    """Holder stand-in whose event axis runs the REAL publisher-grader path (P2-O6 contract).

    Deliberately not a hand-rolled fact: the lane must consume what
    ``LatestMarketContextHolder.latest_event_window`` produces, so the stand-in feeds a real
    ``EventSchedulePublication`` through the real grader — including the read-time window resolution.
    """

    def __init__(self, context=None, *, stale=False) -> None:
        self._context = context
        self._stale = stale
        self.calls: list = []
        self.event_calls: list = []

    def latest_within(self, now, max_age_seconds):
        self.calls.append((now, max_age_seconds))
        if self._stale:
            return None
        return self._context

    def latest_event_window(self, now, max_age_seconds=EVENT_WINDOW_MAX_AGE_SECONDS):
        self.event_calls.append((now, max_age_seconds))
        if self._context is None:
            return grade_event_window(
                None, available_at=now, revision=_STAND_IN_REVISION,
                max_age_seconds=max_age_seconds,
            )
        event = MacroEvent(
            kind=EventKind.FOMC,
            label="FOMC",
            scheduled_at=_SCHEDULED_AT[self._context.window],
        )
        published_at = (
            now - timedelta(seconds=max_age_seconds * 2) if self._stale else now
        )
        return grade_event_window(
            EventSchedulePublication(
                published_at=published_at,
                schedule=(event,),
                schedule_digest="deadbeefdeadbeef",
                source="local_schedule",
            ),
            available_at=now,
            revision=_STAND_IN_REVISION,
            max_age_seconds=max_age_seconds,
        )


class _BoomHolder:
    def latest_within(self, now, max_age_seconds):
        raise RuntimeError("holder exploded")

    def latest_event_window(self, now, max_age_seconds=EVENT_WINDOW_MAX_AGE_SECONDS):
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
        base.target_notional_fraction * EVENT_RELEASE_SIZE_MULTIPLIER
    )
    # RATIO-PRESERVING (검수 S0 봉합): 리스크 쪽도 같은 배수로 줄어 06 이 검사하는
    # ``risk_fraction / target_notional_fraction`` 비율이 불변이다 — 명목가만 줄이면 그 비율이 2배가
    # 되어 legal 한 설정에서도 ``notional_policy_unusable`` DENY 로 변신했다(사이즈 다이얼→차단).
    assert scaled.max_trade_risk_fraction == (
        base.max_trade_risk_fraction * EVENT_RELEASE_SIZE_MULTIPLIER
    )
    assert scaled.style_base_r == {
        style: value * EVENT_RELEASE_SIZE_MULTIPLIER
        for style, value in base.style_base_r.items()
    }
    ratio = scaled.max_trade_risk_fraction / scaled.target_notional_fraction
    assert ratio == base.max_trade_risk_fraction / base.target_notional_fraction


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
    # 이벤트 축도 같은 상한을 쓴다 — 두 축이 서로 다른 "현재"를 쓰면 한 축만 유효한 조합이 생긴다.
    assert holder.event_calls == [(NOW, _EVENT_CONTEXT_MAX_AGE_SECONDS)]
    assert _EVENT_CONTEXT_MAX_AGE_SECONDS == EVENT_WINDOW_MAX_AGE_SECONDS


# -- 뉴스 hazard 축 (2026-07-22) -------------------------------------------------
# 대표님 요구: 뉴스가 "그냥 참고"가 아니라 실제 주문 크기에 영향을 줘야 한다. 아래가 그 잠금이다.

from auto_trade.risk.hazard_sizing_policy import NEWS_SIZE_MULTIPLIERS  # noqa: E402
from auto_trade.market_data.news_severity import NewsAssessment, NewsSeverity  # noqa: E402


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
        base.target_notional_fraction * NEWS_SIZE_MULTIPLIERS[NewsSeverity.CRITICAL]
    )
    # 방향·게이트는 그대로, 크기만 절반 — 비율 보존이므로 스톱 기하와 진입 가능성 판정은 불변이다.
    assert scaled.max_trade_risk_fraction / scaled.target_notional_fraction == (
        base.max_trade_risk_fraction / base.target_notional_fraction
    )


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
        * EVENT_RELEASE_SIZE_MULTIPLIER
        * NEWS_SIZE_MULTIPLIERS[NewsSeverity.CRITICAL]
    )
    assert _scaled(EventWindow.RELEASE, NewsSeverity.CRITICAL).target_notional_fraction == expected


def test_a_news_side_fault_cannot_disable_the_event_axis() -> None:
    """축 독립 잠금: 뉴스 필드가 없는(구) 컨텍스트여도 이벤트 축은 정상 작동해야 한다.

    공유 try/except 안에서 뉴스 필드를 직접 읽으면 뉴스 결함이 이벤트 스케일링까지 조용히
    꺼버린다 — 실제로 첫 배선에서 그렇게 됐다.
    """
    scaled = _pipeline(_Holder(_Ctx(EventWindow.RELEASE)))._event_scaled_limits(NOW)
    assert scaled.target_notional_fraction == (
        RiskLimits().target_notional_fraction * EVENT_RELEASE_SIZE_MULTIPLIER
    )


# ── 변동성 레벨 축 (2026-07-22) ────────────────────────────────────────────────

from auto_trade.risk.hazard_sizing_policy import (  # noqa: E402
    VOLATILITY_MAX_REDUCTION as _VOLATILITY_MAX_REDUCTION,
    volatility_regime_multiplier as _volatility_regime_multiplier,
)
from auto_trade.market_data.level_regime import LevelRegime  # noqa: E402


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
        * EVENT_RELEASE_SIZE_MULTIPLIER
        * NEWS_SIZE_MULTIPLIERS[NewsSeverity.CRITICAL]
        * (1.0 - _VOLATILITY_MAX_REDUCTION)
    )
    assert scaled.target_notional_fraction == pytest.approx(expected)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -0.1, 1.5, "0.5", None])
def test_the_type_refuses_a_percentile_outside_zero_to_one(bad) -> None:
    """HF-3: 분위수는 [0,1] — 타입 경계에서 막는다.

    소비자의 선형 매핑(``1 - 2*max(0, p-0.5)*0.5``)은 p=1.5 에서 배수 0.0, 그 위에서 음수를 만든다.
    사이즈 축소 다이얼이 "주문 불가"나 음수 사이즈로 변신하는 경로라 생산 시점에 거부한다.
    """
    with pytest.raises(ValueError):
        LevelRegime(symbol="^VIX", level=30.0, percentile=bad, score=0.0, sample_count=40)


def test_a_malformed_percentile_is_ignored() -> None:
    """소비자는 ``getattr`` 로 duck-typed 객체를 읽으므로(LevelRegime 강제 아님) 방어는 유지된다."""

    class _ForeignRegime:
        percentile = float("nan")  # 이 축이 생기기 전 컨텍스트 / 손상된 외부 객체

    class _Bad(_VolCtx):
        def level_regime(self, symbol):
            return _ForeignRegime()

    assert _volatility_regime_multiplier(_Bad(EventWindow.NONE, NewsSeverity.NONE, 1.0)) == 1.0


# ── S0 회귀 (2026-07-26 독립검수): 사이즈 다이얼이 DENY 로 변신하지 못한다 ──────────────
#
# 06 은 ``policy_stop_fraction = risk_fraction / target_notional_fraction`` 이 (0,1) 밖이면
# ``notional_policy_unusable`` 로 거부한다. 명목가만 반감하던 이전 형태는 그 비율을 2배로 만들어,
# 평시에 통과하던 설정이 RELEASE 창에서 통째로 거부되는 경로가 있었다 — 크기 조절 축이 진입 차단으로
# 변신하는 것(정책 위반). 아래는 그 재현 케이스를 실제 엔진으로 잠근다.

from auto_trade.risk.engine import evaluate_entry_intent  # noqa: E402
from auto_trade.risk.hazard_sizing_policy import apply_size_multiplier  # noqa: E402
from tests.auto_trade.risk.test_engine import (  # noqa: E402
    _bracket,
    _edge,
    _feasibility,
    _intent,
    _portfolio,
)

_ENGINE_NOW = datetime(2026, 7, 16, 12, 2, tzinfo=timezone.utc)
# risk_fraction(=style_base_r day 0.01) / target 0.02 = 0.5 → 평시 stop 50%, 정상 통과.
# 이전 형태(명목가만 ×0.5)면 0.01/0.01 = 1.0 → (0,1) 이탈 → notional_policy_unusable.
# 2026-09-05: 06 에 RR 하한(기본 1.2)이 생겼다. 이 픽스처는 명목가 2% (스톱 50% = 50.0) 대 보상
# 8.0(불리한 진입가 101 → 목표 109) = RR 8/51 = 0.157 로 hazard 배수 계약만 잠그므로, RR 축은
# 명시적으로 그 아래로 낮춰 둔다(기하 불변). 같은 날 quant S1-2 로 집행 tail 이 **무장 스톱**(50.0)
# 기준으로 환산되면서 픽스처 tail 0.18R = 9.0 이 불리한 진입가를 목표 위(109)로 밀어 보상이 0 이
# 된다 — hazard 배수와 무관한 픽스처 잡음이므로 tail 은 0 으로 고정한다(밴드 상단 101 이 좌표).
_DENY_BOUND_LIMITS = RiskLimits(target_notional_fraction=0.02, min_reward_to_risk=0.1)


def _decide(limits: RiskLimits):
    return evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(
            spread_r=0.0, impact_tail_r=0.0, adverse_selection_r=0.0, gap_through_r=0.0
        ),
        _portfolio(),
        _bracket(),
        limits,
        _ENGINE_NOW,
    )


def test_the_release_multiplier_never_turns_an_allow_into_a_deny() -> None:
    """평시 allow ⇒ RELEASE 창에서도 allow + 크기 절반(차단 0)."""
    baseline = _decide(_DENY_BOUND_LIMITS)
    assert baseline.allowed, baseline.reasons

    scaled = _decide(apply_size_multiplier(_DENY_BOUND_LIMITS, EVENT_RELEASE_SIZE_MULTIPLIER))

    assert scaled.allowed, scaled.reasons
    assert "notional_policy_unusable" not in scaled.reasons
    assert scaled.approval.notional == pytest.approx(
        baseline.approval.notional * EVENT_RELEASE_SIZE_MULTIPLIER
    )
    # 스톱 가격은 그대로 — 비율 보존이 곧 기하 보존이다(스톱을 넓히는 것은 별개의 다이얼).
    assert scaled.approval.stop_price == pytest.approx(baseline.approval.stop_price)


@pytest.mark.parametrize("multiplier", [0.5, 0.25, 0.125])
def test_compounded_hazard_multipliers_stay_inside_the_gate_bounds(multiplier) -> None:
    """세 축이 동시에 물려 배수가 깊어져도(0.5·0.5·0.5) 게이트 경계를 벗어나지 않는다."""
    decision = _decide(apply_size_multiplier(_DENY_BOUND_LIMITS, multiplier))
    assert decision.allowed, decision.reasons
    assert decision.approval.notional > 0


def test_a_pathological_multiplier_is_ignored_rather_than_denying() -> None:
    """0·음수·NaN·>=1 은 무효 → 원본 한도(축 미참여). 사이징 축은 어떤 값으로도 거부를 만들 수 없다."""
    for bad in (0.0, -0.5, float("nan"), float("inf"), 1.0, 2.0):
        assert apply_size_multiplier(_DENY_BOUND_LIMITS, bad) == _DENY_BOUND_LIMITS


# ── HF-3 S3-1: 배수 클램프는 생산자(정책 SSOT)에 있다 ──────────────────────────────
#
# 두 소비자의 실패 모드가 반대라서(ADD 게이트는 비양수 배수를 raise, 진입은 원본 한도로 no-op)
# 범위 밖 값을 소비자마다 다르게 해석하면 정책이 갈라진다. 생산자에서 한 번 클램프한다.

from auto_trade.risk.hazard_sizing_policy import (  # noqa: E402
    HAZARD_MULTIPLIER_FLOOR,
    hazard_size_multiplier,
)


class _BrokenAxisCtx:
    """한 축이 범위 밖 값을 만드는 컨텍스트(손상된 분위수를 그대로 흘리는 duck-typed 객체)."""

    def __init__(self, percentile: float) -> None:
        self._percentile = percentile
        self.news_severity = NewsSeverity.NONE

    def level_regime(self, symbol):
        class _R:
            percentile = self._percentile

        return _R()


@pytest.mark.parametrize(
    "percentile,expected",
    [
        (1.0, 0.5),  # 정상 최대 축소 — 클램프가 정상값을 건드리지 않는다
        (1.5, HAZARD_MULTIPLIER_FLOOR),  # 선형 매핑상 0.0 → 바닥으로
        (3.0, HAZARD_MULTIPLIER_FLOOR),  # 음수(-1.0) → 바닥으로 (음수 사이즈 불가)
    ],
)
def test_the_composed_multiplier_is_clamped_by_the_producer(percentile, expected) -> None:
    multiplier = hazard_size_multiplier(macro_context=_BrokenAxisCtx(percentile))
    assert multiplier == pytest.approx(expected)
    # 항상 (0, 1] — 두 소비자의 계약(축소 전용, 거부 불가)이 이 범위에 의존한다.
    assert 0.0 < multiplier <= 1.0


def test_a_non_finite_composition_is_an_unusable_reading_not_a_shrink() -> None:
    """NaN 은 축소가 아니라 '판독 불가' — 이 모듈의 표준 규칙대로 1.0(축 미참여)."""
    assert hazard_size_multiplier(macro_context=_BrokenAxisCtx(float("nan"))) == 1.0
