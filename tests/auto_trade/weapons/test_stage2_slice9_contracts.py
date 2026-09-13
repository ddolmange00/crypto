from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.scenario.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.entry.lifecycle import LegRuntime, LegState, reduce_leg
from auto_trade.entry.trigger import new_closed_reclaim_evaluator
from auto_trade.entry.watcher import WatchAction, watch_leg
from auto_trade.observe.models import CandleBar, MarketRegime, Timeframe
from auto_trade.scenario.structure_location import StructureLocationPolicy
from auto_trade.scenario.materializer import MaterializationAction, materialize_scenario
from auto_trade.scenario.models import LegRole, LegSpec, PriceBand, TriggerSpec
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.evaluator import StrategyEvaluator
from auto_trade.strategy.models import OpinionDisposition, Side
from tests.auto_trade.strategy.test_pilot_detectors import (
    NOW,
    _bars,
    _book,
    _book_at_mark,
    _candidate,
    _opinions,
    _snapshot,
)
from tests.auto_trade.strategy.test_fvg_reclaim import (
    _bearish_reclaim_bars,
    _bullish_reclaim_bars,
    _evaluate as _evaluate_fvg,
)
from tests.auto_trade.strategy.test_trendline_bounce import (
    _evaluate as _evaluate_trendline,
    _resistance_rejection,
    _support_bounce,
)
from tests.auto_trade.weapon_fixtures import (
    activated_spec,
    all_blueprints,
    all_detectors,
    assembly,
)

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


def _breakout_source():
    # 21 -> 138 (2026-09-04): B_breakout_day 의 M15 요구 봉수가 warmed ATR(14) warm-up 창
    # (wilder_lookback(14)+1 = 141)으로 올라갔다 — 배경만 연장하고 판정 3봉은 그대로.
    closes = [106.0] * 138 + [110.0, 112.0, 112.5]
    return _snapshot(
        regime=MarketRegime.TRANSITION,
        m15=_bars(
            closes,
            minutes=15,
            volumes=[100.0] * 138 + [100.0, 220.0, 120.0],
            lows=[105.5] * 138 + [109.5, 109.8, 110.4],
        ),
    )


def _sweep_source():
    closes = [104.0] * 22 + [103.0, 101.5]
    return _snapshot(
        regime=MarketRegime.RANGE,
        m15=_bars(
            closes,
            minutes=15,
            volumes=[100.0] * 22 + [240.0, 90.0],
            lows=[103.5] * 22 + [97.8, 100.0],
            highs=[104.5] * 22 + [103.5, 102.0],
        ),
    )


def _breakout_short_source():
    # 21 -> 138: 위 ``_breakout_source`` 와 같은 이유(M15 요구 봉수 141).
    closes = [104.0] * 138 + [100.0, 98.0, 97.5]
    return _snapshot(
        regime=MarketRegime.TRANSITION,
        m15=_bars(
            closes,
            minutes=15,
            volumes=[100.0] * 138 + [100.0, 220.0, 120.0],
            highs=[104.5] * 138 + [100.5, 100.2, 99.2],
        ),
    )


def _sweep_short_source():
    closes = [106.0] * 22 + [107.0, 108.5]
    return _snapshot(
        regime=MarketRegime.RANGE,
        m15=_bars(
            closes,
            minutes=15,
            volumes=[100.0] * 22 + [240.0, 90.0],
            lows=[105.5] * 22 + [106.5, 108.0],
            highs=[106.5] * 22 + [112.5, 109.0],
        ),
    )


def _watch_snapshot(source, *, leg, side: Side, close_count: int):
    candles = list(source.candles[Timeframe.M15])
    previous = candles[-1].close
    for index in range(1, close_count + 1):
        open_time = NOW + timedelta(minutes=15 * (index - 1))
        close_time = NOW + timedelta(minutes=15 * index)
        close = (
            leg.band.high + 0.2
            if side is Side.LONG
            else leg.band.low - 0.2
        )
        candles.append(
            CandleBar(
                open_time=open_time,
                close_time=close_time,
                open=previous,
                high=max(previous, leg.band.high),
                low=min(previous, leg.band.low),
                close=close,
                volume=100.0,
            )
        )
        previous = close
    at = NOW + timedelta(minutes=15 * close_count)
    observed = source.fields["mark"]
    return replace(
        source,
        frame_id=f"watch-{close_count}",
        captured_at=at,
        coherent_watermark=at,
        fields={
            "mark": replace(
                observed,
                value=leg.band.reference,
                meta=replace(observed.meta, event_time=at, received_time=at),
            )
        },
        candles={Timeframe.M15: tuple(candles)},
    )


@pytest.mark.parametrize(
    ("strategy_id", "source_factory", "side"),
    (
        ("B_breakout_day", _breakout_source, Side.LONG),
        ("B_breakout_day", _breakout_short_source, Side.SHORT),
        ("S_sweep_reversal_swing", _sweep_source, Side.LONG),
        ("S_sweep_reversal_swing", _sweep_short_source, Side.SHORT),
    ),
)
def test_bs_4500_contract_reaches_fourth_subsequent_m15_close(
    strategy_id, source_factory, side
) -> None:
    source = source_factory()
    opinion = _candidate(_opinions(strategy_id, source), side)
    # 03 이 의견을 낸 그 책으로 04 를 돌린다. ``_opinions`` 는 이미 마크 기준 파티션
    # (``_book_at_mark``)을 쓰므로, 여기서 role 고정 ``_book()`` 을 넘기면 detector 와
    # blueprint 가 서로 다른 세계를 보게 된다 — B 의 돌파 앵커는 마크 아래(=supports)에 있는데
    # 고정 책에서는 resistances 에 남아 blueprint 가 영영 못 찾는다(2026-08-10 라이브 0건의 자리).
    # 마크가 레벨 구간 안에 있는 S 계열은 같은 파티션이 나와 거동이 바뀌지 않는다.
    materialized = materialize_scenario(
        opinion, _book_at_mark(source), source, all_blueprints(),
        stop_policy=_NO_STOP_GATE, structure_policy=_GEOMETRY_ONLY_GATE,
    )

    assert materialized.action is MaterializationAction.MATERIALIZED
    scenario = materialized.candidate
    assert scenario is not None
    leg = scenario.legs[0]
    assert leg.trigger.timeframe == "15m"
    assert leg.trigger.max_wait_seconds == 4500
    assert leg.trigger.not_before == NOW
    assert {item.expires_at for item in opinion.detections} == {
        NOW + timedelta(seconds=4500)
    }
    # 셋업은 시계가 아니라 가격이 죽인다 (대표님 2026-07-22). detection 의 TTL 은 여전히 leg 의
    # 트리거 대기 상한(max_wait_seconds=4500)을 정하지만, 그것이 시나리오 수명이 되지는 않는다.
    assert scenario.expires_at is None

    runtime = LegRuntime(
        scenario.scenario_id,
        leg.leg_id,
        LegState.WAITING,
        0,
        scenario.created_at,
        frozenset(),
    )
    source_assessment = new_closed_reclaim_evaluator(leg, side, source)
    assert source_assessment.confirmed is False

    for close_count in range(1, 5):
        subsequent_close = watch_leg(
            scenario,
            leg,
            runtime,
            _watch_snapshot(
                source,
                leg=leg,
                side=side,
                close_count=close_count,
            ),
            assembly().trigger_evaluator_registry,
            assembly().invalidation_evaluator_registry,
        )
        assert subsequent_close.action is WatchAction.EVENT
        assert subsequent_close.code == "leg_approached"
        approaching = reduce_leg(runtime, subsequent_close.event)
        armed = watch_leg(
            scenario,
            leg,
            approaching,
            _watch_snapshot(
                source,
                leg=leg,
                side=side,
                close_count=close_count,
            ),
            assembly().trigger_evaluator_registry,
            assembly().invalidation_evaluator_registry,
        )
        assert armed.action is WatchAction.EVENT
        assert armed.code == "leg_armed"

    exact_expiry = replace(
        _watch_snapshot(source, leg=leg, side=side, close_count=4),
        frame_id="watch-exact-expiry",
        captured_at=NOW + timedelta(seconds=4500),
        coherent_watermark=NOW + timedelta(seconds=4500),
        fields={
            "mark": replace(
                source.fields["mark"],
                value=leg.band.reference,
                meta=replace(
                    source.fields["mark"].meta,
                    event_time=NOW + timedelta(seconds=4500),
                    received_time=NOW + timedelta(seconds=4500),
                ),
            )
        },
    )
    expired = watch_leg(
        scenario,
        leg,
        runtime,
        exact_expiry,
        assembly().trigger_evaluator_registry,
        assembly().invalidation_evaluator_registry,
    )
    assert expired.action is WatchAction.EVENT
    assert expired.code == "scenario_expired"


@pytest.mark.parametrize(
    ("strategy_id", "source_factory", "parameter_name"),
    (
        (
            "B_breakout_day",
            _breakout_source,
            "breakout_detection_ttl_seconds",
        ),
        (
            "S_sweep_reversal_swing",
            _sweep_source,
            "sweep_detection_ttl_seconds",
        ),
    ),
)
def test_bs_rejects_ttl_that_cannot_reach_fourth_m15_close(
    strategy_id, source_factory, parameter_name
) -> None:
    source = source_factory()
    spec = activated_spec(strategy_id)
    unsafe = replace(
        spec,
        parameters={**spec.parameters, parameter_name: 3600.0},
    )

    # 이 테스트의 뜻 = "TTL 다이얼이 4번째 M15 종가에 못 닿으면 설정 오류로 기권한다". 그 오류는
    # 셋업이 **성립한 뒤** TTL 을 읽을 때만 발생하므로, 셋업이 성립할 수 있는 책 — 즉 마크 기준
    # 파티션 — 을 줘야 한다. 고정 role 책에서는 B 의 돌파 앵커가 잘못된 파티션에 있어 셋업 자체가
    # 안 서고, 테스트는 "기권했다"만 보고 통과해 다이얼 가드를 전혀 시험하지 못한다.
    opinions = StrategyEvaluator(all_detectors()).evaluate(
        DetectionContext(source, _book_at_mark(source), unsafe, NOW),
        situation_hint=(
            "breakout_retest"
            if strategy_id == "B_breakout_day"
            else "liquidity_sweep_reclaim"
        ),
    )

    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)
    assert any(
        disqualifier.startswith("detector_configuration_error:")
        for item in opinions
        for disqualifier in item.disqualifiers
    )


def test_l3_closed_rejection_includes_bar_closing_exactly_at_not_before() -> None:
    source = _breakout_source()
    prior = source.candles[Timeframe.M15][-1]
    not_before = NOW + timedelta(minutes=15)
    target = CandleBar(
        open_time=NOW,
        close_time=not_before,
        open=112.0,
        high=112.5,
        low=109.5,
        close=111.5,
        volume=100.0,
    )
    leg = LegSpec(
        leg_id="leg1",
        role=LegRole.LEG1,
        anchor_id="resistance-110",
        band=PriceBand(109.0, 111.0, 110.0),
        trigger=TriggerSpec(
            "trendline_retest_hold",
            "closed_bar_rejects_projected_trendline_band",
            900,
            "15m",
            not_before,
        ),
        allocation_frac=1.0,
        on_fail="cancel_leg",
    )
    snapshot = replace(
        source,
        frame_id="exact-not-before",
        captured_at=not_before,
        coherent_watermark=not_before,
        fields={
            "mark": replace(
                source.fields["mark"],
                value=110.0,
                meta=replace(
                    source.fields["mark"].meta,
                    event_time=not_before,
                    received_time=not_before,
                ),
            )
        },
        candles={Timeframe.M15: (prior, target)},
    )

    assessment = assembly().trigger_evaluator_registry.evaluate(
        leg,
        Side.LONG,
        snapshot,
    )

    assert assessment.confirmed is True
    assert assessment.facts["bar_close_time"] == not_before.isoformat()


@pytest.mark.parametrize(
    ("bars_factory", "side"),
    (
        (_support_bounce, Side.LONG),
        (_resistance_rejection, Side.SHORT),
    ),
)
def test_l3_watcher_skips_before_target_includes_exact_close_and_expires_exactly(
    bars_factory, side
) -> None:
    bars = bars_factory()
    source = _snapshot(regime=MarketRegime.TREND, m15=bars)
    opinion = next(item for item in _evaluate_trendline(bars) if item.side is side)
    # 두 관문을 **한 호출에서** 모두 명시한다. 병합(54f74707) 때 두 줄로 갈라지면서 둘째 줄이
    # 첫째를 덮어써 ``stop_policy`` 가 사라졌고, 그 결과 U13 관문이 기본값으로 돌아 이 픽스처가
    # ``structural_stop:no_atr`` 로 DEFER 했다(이 테스트의 대상은 L3 watcher 이지 관문이 아니다).
    materialized = materialize_scenario(
        opinion, _book(), source, all_blueprints(),
        stop_policy=_NO_STOP_GATE, structure_policy=_GEOMETRY_ONLY_GATE,
    )
    assert materialized.action is MaterializationAction.MATERIALIZED
    scenario = materialized.candidate
    assert scenario is not None
    leg = scenario.legs[0]
    runtime = LegRuntime(
        scenario.scenario_id,
        leg.leg_id,
        LegState.WAITING,
        0,
        scenario.created_at,
        frozenset(),
    )

    before = watch_leg(
        scenario,
        leg,
        runtime,
        source,
        assembly().trigger_evaluator_registry,
        assembly().invalidation_evaluator_registry,
    )
    assert before.action is WatchAction.DEFER
    assert before.code == "trigger_not_before_pending"

    exact_target = _watch_snapshot(source, leg=leg, side=side, close_count=1)
    included = watch_leg(
        scenario,
        leg,
        runtime,
        exact_target,
        assembly().trigger_evaluator_registry,
        assembly().invalidation_evaluator_registry,
    )
    assert exact_target.captured_at == leg.trigger.not_before
    assert included.action is WatchAction.EVENT
    assert included.code == "leg_approached"
    approaching = reduce_leg(runtime, included.event)
    armed = watch_leg(
        scenario,
        leg,
        approaching,
        exact_target,
        assembly().trigger_evaluator_registry,
        assembly().invalidation_evaluator_registry,
    )
    assert armed.action is WatchAction.EVENT
    assert armed.code == "leg_armed"

    exact_expiry_at = NOW + timedelta(seconds=1800)
    exact_expiry = replace(
        exact_target,
        frame_id=f"l3-expiry-{side.value}",
        captured_at=exact_expiry_at,
        coherent_watermark=exact_expiry_at,
        fields={
            "mark": replace(
                exact_target.fields["mark"],
                meta=replace(
                    exact_target.fields["mark"].meta,
                    event_time=exact_expiry_at,
                    received_time=exact_expiry_at,
                ),
            )
        },
    )
    expired = watch_leg(
        scenario,
        leg,
        runtime,
        exact_expiry,
        assembly().trigger_evaluator_registry,
        assembly().invalidation_evaluator_registry,
    )
    assert expired.action is WatchAction.EVENT
    assert expired.code == "scenario_expired"


@pytest.mark.parametrize(
    ("bars_factory", "side"),
    (
        (_bullish_reclaim_bars, Side.LONG),
        (_bearish_reclaim_bars, Side.SHORT),
    ),
)
def test_l1_mark_window_reaches_intent_through_production_assembly(
    bars_factory, side
) -> None:
    bars = bars_factory()
    source = _snapshot(regime=MarketRegime.TREND, m15=bars)
    opinion = next(item for item in _evaluate_fvg(bars) if item.side is side)
    # U12: 이 테스트의 주제는 **마크 창 -> 인텐트 경로**이지 진입 위치 게이트가 아니다.
    # ``_book()`` 의 레벨 밴드는 가격의 2% 폭이라(그 픽스처 docstring 이 인정하는 미산출
    # 기하) SHORT 진입이 지지 밴드 **안**에 들어가고 게이트가 정확히 그것을 잡는다.
    # 게이트 거동은 ``tests/auto_trade/scenario/test_structure_location_gate.py`` 가 실좌표로
    # 검증한다 — 여기서는 선언적으로 끄고 배선만 본다.
    materialized = materialize_scenario(
        opinion,
        _book(),
        source,
        all_blueprints(),
        structure_policy=StructureLocationPolicy(room_floor_multiple=0.0),
        stop_policy=_NO_STOP_GATE)
    assert materialized.action is MaterializationAction.MATERIALIZED
    scenario = materialized.candidate
    assert scenario is not None
    leg = scenario.legs[0]
    assert leg.trigger.confirmation == "anchor_fresh_and_mark_inside_fvg_band"
    runtime = LegRuntime(
        scenario.scenario_id,
        leg.leg_id,
        LegState.WAITING,
        0,
        scenario.created_at,
        frozenset(),
    )

    for expected_code in ("leg_approached", "leg_armed"):
        result = watch_leg(
            scenario,
            leg,
            runtime,
            source,
            assembly().trigger_evaluator_registry,
            assembly().invalidation_evaluator_registry,
        )
        assert result.action is WatchAction.EVENT
        assert result.code == expected_code
        runtime = reduce_leg(runtime, result.event)

    fired = watch_leg(
        scenario,
        leg,
        runtime,
        source,
        assembly().trigger_evaluator_registry,
        assembly().invalidation_evaluator_registry,
    )
    assert fired.action is WatchAction.INTENT
    assert fired.code == "entry_intent_emitted"
    assert fired.intent is not None
    runtime = reduce_leg(runtime, fired.event)
    assert runtime.state is LegState.INTENT_EMITTED
