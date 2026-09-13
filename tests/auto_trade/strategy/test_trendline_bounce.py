from __future__ import annotations

import math
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.scenario.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.levels.models import LevelRole
from auto_trade.observe.models import CandleBar, MarketRegime
from auto_trade.scenario.structure_location import StructureLocationPolicy
from auto_trade.scenario.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.evaluator import StrategyEvaluator
from auto_trade.weapons.L3_trendline_bounce_day.detectors import _fit, _pivots
from auto_trade.strategy.models import AnchorKind, OpinionDisposition, Side
from tests.auto_trade.strategy.test_pilot_detectors import NOW, _book, _snapshot
from tests.auto_trade.weapon_fixtures import activated_spec, all_blueprints, all_detectors
from tests.auto_trade.strategy.warmup_support import prepend_flat_history

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/scenario/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


# U12b: 이 파일의 주제는 **무기 기하**(스톱/목표/앵커)이지 진입 위치 게이트가 아니다.
# 픽스처 레벨 밴드는 가격의 2% 폭이라(``test_pilot_detectors._level`` docstring 이 인정하는
# 미산출 기하) 상대 runway 하한과 최소-스톱 하한이 늘 물린다. 게이트 거동은
# ``tests/auto_trade/scenario/test_structure_location_gate.py`` 가 실좌표로 검증한다 —
# 여기서는 선언적으로 끄고 기하만 본다(조용한 우회가 아니라 선언된 비활성).
_GEOMETRY_ONLY_GATE = StructureLocationPolicy(
    room_floor_multiple=0.0, min_stop_floor_multiple=0.0
)


def _warm(bars):
    spec = activated_spec("L3_trendline_bounce_day")
    return prepend_flat_history(bars, spec.candle_requirements[0].minimum_bars)


def _bar(index: int, open_: float, high: float, low: float, close: float, volume: float):
    open_time = NOW - timedelta(minutes=15 * (42 - index))
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=15),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )


_DETECTOR_ID = "trendline_bounce_structure"


def _support_bounce(*, touched: bool = True, bullish: bool = True):
    dips = {4, 10, 16, 22, 28, 34}
    bars = []
    for index in range(42):
        line = 96.0 + 0.10 * index
        if index in dips:
            low, open_, close, high = line + 0.02, line + 0.45, line + 0.8, line + 1.1
        else:
            low, open_, close, high = line + 1.4, line + 1.8, line + 2.1, line + 2.4
        volume = 100.0
        if index == 41:
            volume = 300.0
            if not touched:
                low, open_, close, high = line + 0.8, line + 0.9, line + 1.1, line + 1.4
            elif bullish:
                low = line + 0.02
                open_, close, high = line + 0.3, line + 0.9, line + 1.2
            else:
                low = line + 0.02
                open_, close, high = line + 0.9, line + 0.3, line + 1.2
        bars.append(_bar(index, open_, high, low, close, volume))
    return tuple(bars)


def _resistance_rejection():
    bumps = {4, 10, 16, 22, 28, 34}
    bars = []
    for index in range(42):
        line = 124.0 - 0.10 * index
        if index in bumps:
            high, open_, close, low = line - 0.02, line - 0.45, line - 0.8, line - 1.1
        else:
            high, open_, close, low = line - 1.4, line - 1.8, line - 2.1, line - 2.4
        volume = 100.0
        if index == 41:
            high, volume = line - 0.02, 300.0
            open_, close, low = line - 0.3, line - 0.9, line - 1.2
        bars.append(_bar(index, open_, high, low, close, volume))
    return tuple(bars)


def _evaluate(bars):
    spec = activated_spec("L3_trendline_bounce_day")
    snapshot = _snapshot(
        regime=MarketRegime.TREND,
        m15=prepend_flat_history(bars, spec.candle_requirements[0].minimum_bars),
    )
    return StrategyEvaluator(all_detectors()).evaluate(
        DetectionContext(snapshot, _book(), spec, NOW),
        situation_hint="trendline_bounce",
    )


def test_trendline_fit_is_an_extreme_envelope_with_right_confirmed_pivots() -> None:
    width = 3
    for bars, support in ((_support_bounce(), True), (_resistance_rejection(), False)):
        fit_bars = bars[:-1]
        prices = tuple(bar.low if support else bar.high for bar in fit_bars)
        pivots = _pivots(prices, width, support=support)

        assert pivots
        assert max(pivots) <= len(prices) - width - 1
        fitted = _fit(
            prices,
            pivots,
            support=support,
            tolerance_log=0.01,
            minimum_touches=3,
            slope_steps=41,
        )
        assert fitted is not None
        slope, intercept, _, _ = fitted
        line = tuple(math.exp(slope * index + intercept) for index in range(len(prices)))
        if support:
            assert all(
                projected <= observed or math.isclose(projected, observed, rel_tol=1e-12)
                for projected, observed in zip(line, prices)
            )
        else:
            assert all(
                projected >= observed or math.isclose(projected, observed, rel_tol=1e-12)
                for projected, observed in zip(line, prices)
            )


def test_support_bounce_emits_replayable_causal_trendline_anchor() -> None:
    bars = _support_bounce()
    opinion = next(item for item in _evaluate(bars) if item.side is Side.LONG)

    assert opinion.disposition is OpinionDisposition.CANDIDATE
    anchor = opinion.micro_anchors[0]
    assert anchor.kind is AnchorKind.TRENDLINE
    assert anchor.role is LevelRole.SUPPORT
    assert anchor.geometry_payload is not None
    assert anchor.geometry_payload.slope_log_per_bar > 0
    assert anchor.geometry_payload.touch_count >= 3
    assert anchor.confirmed_at < opinion.detections[0].observed_at
    assert opinion.detections[0].facts["fit_horizon_close_time"] == bars[-2].close_time.isoformat()
    assert opinion.detections[0].facts["bounce_bar_close_time"] == bars[-1].close_time.isoformat()


def test_trendline_bounce_requires_actual_touch_and_directional_rejection() -> None:
    deep_penetration = list(_support_bounce())
    deep_penetration[-1] = replace(
        deep_penetration[-1],
        low=deep_penetration[-1].low - 2.0,
    )
    for bars in (
        _support_bounce(touched=False),
        _support_bounce(bullish=False),
        tuple(deep_penetration),
    ):
        assert all(
            item.disposition is OpinionDisposition.ABSTAIN for item in _evaluate(bars)
        )


def test_resistance_rejection_is_causal_short_mirror() -> None:
    bars = _resistance_rejection()
    opinion = next(item for item in _evaluate(bars) if item.side is Side.SHORT)

    assert opinion.disposition is OpinionDisposition.CANDIDATE
    anchor = opinion.micro_anchors[0]
    assert anchor.role is LevelRole.RESISTANCE
    assert anchor.geometry_payload is not None
    assert anchor.geometry_payload.slope_log_per_bar < 0
    assert anchor.confirmed_at == bars[-2].close_time

    result = materialize_scenario(
        opinion,
        _book(),
        _snapshot(regime=MarketRegime.TREND, m15=_warm(bars)),
        all_blueprints(),
        stop_policy=_NO_STOP_GATE)
        all_blueprints(), structure_policy=_GEOMETRY_ONLY_GATE
    )
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate.invalidation.boundary > result.candidate.legs[0].band.high
    assert result.candidate.payoff.targets[0].band.high < result.candidate.legs[0].band.low


def test_trendline_blueprint_projects_next_retest_without_chasing_trigger_close() -> None:
    bars = _support_bounce()
    opinion = next(item for item in _evaluate(bars) if item.side is Side.LONG)
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=_warm(bars))

    result = materialize_scenario(
        opinion,
        _book(),
        snapshot,
        all_blueprints(),
        stop_policy=_NO_STOP_GATE)
        all_blueprints(), structure_policy=_GEOMETRY_ONLY_GATE
    )

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate is not None
    anchor = opinion.micro_anchors[0]
    geometry = anchor.geometry_payload
    next_value = geometry.value_at(geometry.projected_bar_index + 1)
    assert candidate.legs[0].anchor_id == anchor.anchor_id
    assert candidate.legs[0].band.reference == next_value
    assert candidate.legs[0].band.high < bars[-1].close
    assert candidate.legs[0].trigger.event == "trendline_retest_hold"
    assert candidate.legs[0].trigger.max_wait_seconds == 900
    assert candidate.legs[0].trigger.timeframe == "15m"
    assert candidate.legs[0].trigger.not_before == bars[-1].close_time + timedelta(
        minutes=15
    )
    assert opinion.detections[0].expires_at == NOW + timedelta(seconds=1800)
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.payoff.targets[0].band.low > candidate.legs[0].band.high


def test_trigger_bar_cannot_move_the_fitted_trendline_geometry() -> None:
    first_bars = _support_bounce()
    changed = list(first_bars)
    changed[-1] = replace(
        changed[-1],
        high=changed[-1].high + 0.4,
        close=changed[-1].close + 0.3,
    )

    first = next(item for item in _evaluate(first_bars) if item.side is Side.LONG)
    second = next(item for item in _evaluate(tuple(changed)) if item.side is Side.LONG)

    assert first.micro_anchors[0] == second.micro_anchors[0]


def test_trendline_anchor_identity_binds_fit_configuration() -> None:
    original = activated_spec("L3_trendline_bounce_day")
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=_warm(_support_bounce()))

    anchor_ids = []
    for width in (2.0, 3.0):
        configured = replace(
            original,
            parameters={**original.parameters, "trendline_swing_width": width},
        )
        opinions = StrategyEvaluator(all_detectors()).evaluate(
            DetectionContext(snapshot, _book(), configured, NOW),
            situation_hint="trendline_bounce",
        )
        opinion = next(item for item in opinions if item.side is Side.LONG)
        anchor_ids.append(opinion.micro_anchors[0].anchor_id)

    assert anchor_ids[0] != anchor_ids[1]


def test_invalid_trendline_window_relationship_abstains_with_typed_config_error() -> None:
    original = activated_spec("L3_trendline_bounce_day")
    invalid = replace(
        original,
        parameters={**original.parameters, "trendline_volume_lookback": 50.0},
    )
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=_warm(_support_bounce()))

    opinions = StrategyEvaluator(all_detectors()).evaluate(
        DetectionContext(snapshot, _book(), invalid, NOW),
        situation_hint="trendline_bounce",
    )

    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)
    assert any(
        "detector_configuration_error:trendline_bounce_structure" in item.disqualifiers
        for item in opinions
    )


def test_trendline_ttl_cannot_expire_at_the_exact_target_close() -> None:
    original = activated_spec("L3_trendline_bounce_day")
    unsafe = replace(
        original,
        parameters={**original.parameters, "trendline_detection_ttl_seconds": 900.0},
    )
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=_warm(_support_bounce()))

    opinions = StrategyEvaluator(all_detectors()).evaluate(
        DetectionContext(snapshot, _book(), unsafe, NOW),
        situation_hint="trendline_bounce",
    )

    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)
    assert any(
        "detector_configuration_error:trendline_bounce_structure" in item.disqualifiers
        for item in opinions
    )


# -- near-miss census (2026-09-06): the stand-down names its guard --------------------------------


def _guard_trace(bars, *, regime: MarketRegime = MarketRegime.TREND):
    from auto_trade.strategy.detector import DetectionTrace
    from auto_trade.weapons.L3_trendline_bounce_day.detectors import (
        TrendlineBounceDetector,
    )

    detector = TrendlineBounceDetector()
    spec = activated_spec("L3_trendline_bounce_day")
    snapshot = _snapshot(
        regime=regime,
        m15=prepend_flat_history(bars, spec.candle_requirements[0].minimum_bars),
    )
    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    context = DetectionContext(snapshot, _book(), spec, NOW, trace=trace)
    assert detector.evaluate(context) is None
    return trace


def _guard(bars, *, regime: MarketRegime = MarketRegime.TREND) -> str | None:
    return _guard_trace(bars, regime=regime).reason_for(_DETECTOR_ID)


def test_l3_names_the_guard_that_stopped_it() -> None:
    """``missing_required_evidence`` could not say whether the line never fitted or the bounce bar
    was too quiet; the guard name can, and it is the only way to tune the volume dial from data."""
    # pattern absence - no fitted line was both touched and reclaimed by the trigger bar
    assert _guard(_support_bounce(touched=False)) == "trendline_not_touched"
    quiet = list(_support_bounce())
    quiet[-1] = replace(quiet[-1], volume=100.0)  # ratio 1.0 < the 1.2 dial
    assert _guard(tuple(quiet)) == "volume_ratio_below_min"
    # FIRST reason wins: the volume screen runs before the trendline fit
    untouched_and_quiet = list(_support_bounce(touched=False))
    untouched_and_quiet[-1] = replace(untouched_and_quiet[-1], volume=100.0)
    assert _guard(tuple(untouched_and_quiet)) == "volume_ratio_below_min"
    assert _guard(_support_bounce(), regime=MarketRegime.RANGE) == "regime_not_usable:range"


# -- near-miss margin (PLAN #24): the volume dial records its distance, not just its name ---------


def test_l3_reports_how_far_the_bounce_volume_was_from_the_dial() -> None:
    """62% of L3's live stand-downs were ``volume_ratio_below_min`` — a count that cannot say how
    much of a relaxation would admit them. The ratio ``measured / (baseline x dial)`` now rides
    with the reason.

    Hand-computed: the fixture's bars all carry volume 100.0, so the 20-bar baseline is 100.0 and
    the floor is ``1.2 x 100 = 120``. A 100.0 bounce bar is 100/120 = 0.833... of it and a 114.0
    bar is 0.95 — the "a 5% softer dial admits it" bin.
    """
    quiet = list(_support_bounce())
    quiet[-1] = replace(quiet[-1], volume=100.0)
    near = list(_support_bounce())
    near[-1] = replace(near[-1], volume=114.0)

    quiet_trace = _guard_trace(tuple(quiet))
    near_trace = _guard_trace(tuple(near))
    assert quiet_trace.reason_for(_DETECTOR_ID) == "volume_ratio_below_min"
    assert near_trace.reason_for(_DETECTOR_ID) == "volume_ratio_below_min"
    assert quiet_trace.margin_for(_DETECTOR_ID) == pytest.approx(100.0 / 120.0)
    assert near_trace.margin_for(_DETECTOR_ID) == pytest.approx(0.95)

    # the geometric absence is not a threshold miss — no line was touched at all
    untouched = _guard_trace(_support_bounce(touched=False))
    assert untouched.reason_for(_DETECTOR_ID) == "trendline_not_touched"
    assert untouched.margin_for(_DETECTOR_ID) is None
