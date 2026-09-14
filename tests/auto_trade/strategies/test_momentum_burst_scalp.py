from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.entry.lifecycle import LegRuntime, LegState, reduce_leg
from auto_trade.entry.watcher import WatchAction, watch_leg
from auto_trade.market_data.indicators import build_trend_facts, ema_series, wilder_atr
from auto_trade.market_data.models import CandleBar, MarketOverlay, MarketRegime, OBSERVE_ONLY_OVERLAYS, Timeframe
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.breakout.BM1_momentum_burst_scalp.detectors import (
    MomentumBurstFlowDetector,
    MomentumBurstTrendDetector,
    _adx,
    _macd_histograms,
    _stochastic,
)
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import AnchorKind, EvidenceGroup, Side
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _bars, _book, _snapshot
from tests.auto_trade.weapon_fixtures import all_blueprints, assembly

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


# Overlays that still GATE this weapon. VOL_SHOCK was demoted to observe-only on 2026-07-21
# (observe/models.OBSERVE_ONLY_OVERLAYS) — it is recorded on the scenario instead of vetoing it,
# so it must be excluded here or this test would assert the very behaviour that was removed.
GATING_OVERLAYS = tuple(
    overlay for overlay in MarketOverlay if overlay not in OBSERVE_ONLY_OVERLAYS
)


def _long_m15(*, trigger_volume: float = 250.0, upper_wick: float = 0.25):
    closes = [100.0] * 101 + [
        100.1297, 100.2146, 99.7895, 99.7938, 99.8993, 99.8970, 100.0875,
        100.0457, 100.2106, 100.1813, 100.1595, 100.1302, 99.9248, 99.8082,
        99.5420, 99.2682, 99.3595, 99.2300, 98.7347, 98.6269, 98.8447,
        98.9866, 99.1628, 98.8922, 98.9916, 98.5108, 98.6498, 98.8071,
        98.4592, 98.0859, 97.7982, 97.7012, 97.5245, 97.1584, 97.0329,
        97.2197, 97.4456, 97.0519, 96.8945,
    ]
    prior = tuple(
        replace(
            bar,
            open_time=bar.open_time - timedelta(minutes=15),
            close_time=bar.close_time - timedelta(minutes=15),
        )
        for bar in _bars(closes, minutes=15, volumes=[100.0] * len(closes))
    )
    trigger = CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=96.8945,
        high=98.6838 + upper_wick,
        low=96.7945,
        close=98.6838,
        volume=trigger_volume,
    )
    return prior + (trigger,)


def _mirror(series: tuple[CandleBar, ...]) -> tuple[CandleBar, ...]:
    pivot = 200.0
    return tuple(
        CandleBar(
            open_time=bar.open_time,
            close_time=bar.close_time,
            open=pivot - bar.open,
            high=pivot - bar.low,
            low=pivot - bar.high,
            close=pivot - bar.close,
            volume=bar.volume,
        )
        for bar in series
    )


def _context(
    side: Side,
    *,
    trigger_volume: float = 250.0,
    upper_wick: float = 0.25,
    overlay: MarketOverlay | None = None,
) -> DetectionContext:
    m15 = _long_m15(trigger_volume=trigger_volume, upper_wick=upper_wick)
    if side is Side.SHORT:
        m15 = _mirror(m15)
    # EMA warm-up 계약(quant S2-1, 2026-08-01): H1 창 60→150(=ema_lookback(50)) — 선형 램프라 게이트 방향 불변.
    h1_closes = [80.0 + 0.3 * index for index in range(150)]
    if side is Side.SHORT:
        h1_closes = [200.0 - value for value in h1_closes]
    h1 = _bars(h1_closes, minutes=60)
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=m15, h1=h1)
    snapshot = replace(
        snapshot,
        market_conditions=replace(
            snapshot.market_conditions,
            overlays=frozenset(() if overlay is None else {overlay}),
        ),
    )
    spec = assembly().strategy_registry.require("BM1_momentum_burst_scalp")
    return DetectionContext(snapshot, _book(), spec, NOW)


def _detections(context: DetectionContext):
    return (
        MomentumBurstTrendDetector().evaluate(context),
        MomentumBurstFlowDetector().evaluate(context),
    )


def _materialize(context: DetectionContext, side: Side):
    detections = tuple(item for item in _detections(context) if item is not None)
    opinion = combine_detections(
        context.strategy,
        detections,
        side=side,
        symbol=context.snapshot.symbol,
        frame_id=context.snapshot.frame_id,
        evaluated_at=NOW,
        situation_hint="controlled_momentum_impulse",
    )
    result = materialize_scenario(
        opinion,
        context.level_book,
        context.snapshot,
        all_blueprints(),
        stop_policy=_NO_STOP_GATE)
    return detections, opinion, result


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_bm1_emits_two_groups_from_closed_h1_m15_impulse(side: Side) -> None:
    context = _context(side)
    detections = _detections(context)

    assert all(item is not None for item in detections)
    assert {item.evidence_group for item in detections} == {
        EvidenceGroup.TREND_MOMENTUM,
        EvidenceGroup.VOLUME_FLOW,
    }
    assert {item.side for item in detections} == {side}
    assert detections[1].facts["volume_baseline_excludes_trigger"] is True
    assert detections[1].facts["rvol"] == pytest.approx(2.5)
    assert {anchor.kind for anchor in detections[0].micro_anchors} == {
        AnchorKind.IMPULSE_ORIGIN,
        AnchorKind.IMPULSE_LEG,
        AnchorKind.PRIOR_STOP,
        AnchorKind.MEASURED_MOVE,
    }


def test_bm1_rejects_low_flow_climax_counter_wick_and_every_overlay() -> None:
    assert MomentumBurstFlowDetector().evaluate(
        _context(Side.LONG, trigger_volume=150.0)
    ) is None
    assert MomentumBurstFlowDetector().evaluate(
        _context(Side.LONG, trigger_volume=550.0)
    ) is None
    assert MomentumBurstTrendDetector().evaluate(
        _context(Side.LONG, upper_wick=4.0)
    ) is None
    for overlay in GATING_OVERLAYS:
        assert all(item is None for item in _detections(_context(Side.LONG, overlay=overlay)))


def test_bm1_invalid_parameter_order_fails_closed_without_env_fallback() -> None:
    context = _context(Side.LONG)
    parameters = dict(context.strategy.parameters)
    parameters["bm1_macd_fast"] = parameters["bm1_macd_slow"]
    invalid = replace(context.strategy, parameters=parameters)

    with pytest.raises(DetectorConfigurationError, match="MACD"):
        MomentumBurstTrendDetector().evaluate(replace(context, strategy=invalid))


def test_bm1_stochastic_uses_live_slow_k_and_independent_d_smoothing() -> None:
    series = _context(Side.LONG).snapshot.candles[Timeframe.M15]
    default = _stochastic(series, 14, 3, 3)
    slower_d = _stochastic(series, 14, 3, 5)

    assert default[-1][0] == pytest.approx(slower_d[-1][0])
    assert default[-1][1] != pytest.approx(slower_d[-1][1])


def test_bm1_adx_golden_vector_locks_wilder_seed_and_direction() -> None:
    series = _context(Side.LONG).snapshot.candles[Timeframe.M15]

    assert _adx(series, 14) == pytest.approx(
        (38.47883520814313, 14.665452054553816, 13.38410416421854)
    )


def test_bm1_macd_and_h1_ema_golden_vector_survives_the_shared_ema_organ() -> None:
    # Byte-identity lock for DC-4: BM1's private ``_ema_series``/``_wilder_atr`` recursions were
    # replaced by the observe organ. These literals were captured from the pre-promotion code on
    # this same fixture, so an equality (not approx) failure means the promotion moved a number.
    context = _context(Side.LONG)
    m15 = context.snapshot.candles[Timeframe.M15]
    h1_closes = tuple(bar.close for bar in context.snapshot.candles[Timeframe.H1])

    assert _macd_histograms(tuple(bar.close for bar in m15), 12, 26, 9)[-2:] == (
        -0.08316368654672157,
        0.04322300174083371,
    )
    # Re-captured 2026-08-01 on the warm-up-expanded H1 fixture (60->150 bars, quant S2-1) —
    # same organ math (identity vs the reference SMA-seed recursion stays locked in
    # tests/auto_trade/market_data/test_indicators.py), only the fixture length moved.
    assert ema_series(h1_closes, 20)[-1] == 121.85
    assert ema_series(h1_closes, 50)[-1] == 117.35000000000008
    assert wilder_atr(m15[:-1], 14) == 1.0


def test_bm1_identity_binds_configuration_and_ttl_does_not_slide() -> None:
    context = _context(Side.LONG)
    first = MomentumBurstTrendDetector().evaluate(context)
    repeated = MomentumBurstTrendDetector().evaluate(context)
    assert first is not None and first == repeated

    parameters = dict(context.strategy.parameters)
    parameters["bm1_stop_buffer_atr"] = 0.20
    revised = replace(context.strategy, parameters=parameters)
    changed = MomentumBurstTrendDetector().evaluate(replace(context, strategy=revised))
    assert changed is not None
    assert first.facts["config_fingerprint"] != changed.facts["config_fingerprint"]
    assert first.micro_anchors != changed.micro_anchors

    delayed_parameters = dict(context.strategy.parameters)
    delayed_parameters["max_frame_age_seconds"] = 3600.0
    delayed = replace(
        context,
        strategy=replace(context.strategy, parameters=delayed_parameters),
        evaluated_at=NOW + timedelta(minutes=31),
    )
    assert MomentumBurstTrendDetector().evaluate(delayed) is None
    assert MomentumBurstFlowDetector().evaluate(delayed) is None


def test_bm1_declared_history_window_ignores_older_prefix() -> None:
    context = _context(Side.LONG)
    baseline = _detections(context)
    old_m15 = _bars([70.0] * 5, minutes=15)
    old_h1 = _bars([60.0] * 5, minutes=60)
    shifted_m15 = tuple(
        replace(
            bar,
            open_time=bar.open_time - timedelta(days=5),
            close_time=bar.close_time - timedelta(days=5),
        )
        for bar in old_m15
    )
    shifted_h1 = tuple(
        replace(
            bar,
            open_time=bar.open_time - timedelta(days=20),
            close_time=bar.close_time - timedelta(days=20),
        )
        for bar in old_h1
    )
    prefixed = replace(
        context.snapshot,
        candles={
            Timeframe.M15: shifted_m15 + context.snapshot.candles[Timeframe.M15],
            Timeframe.H1: shifted_h1 + context.snapshot.candles[Timeframe.H1],
        },
    )

    assert _detections(replace(context, snapshot=prefixed)) == baseline


def test_bm1_nontrend_and_parameter_bound_history_fail_closed() -> None:
    context = _context(Side.LONG)
    ranged = replace(
        context.snapshot,
        market_conditions=replace(
            context.snapshot.market_conditions,
            primary_regime=MarketRegime.RANGE,
        ),
    )
    assert all(item is None for item in _detections(replace(context, snapshot=ranged)))

    parameters = dict(context.strategy.parameters)
    # 200 > the 150-bar fixture supply: insufficient candles -> abstain(None), not a raise.
    # (100 moved to the raise class when the guard became ema_lookback(slow)=150, quant S2-1.)
    parameters["bm1_h1_history"] = 200.0
    expanded = replace(context.strategy, parameters=parameters)
    assert MomentumBurstTrendDetector().evaluate(
        replace(context, strategy=expanded)
    ) is None

    parameters = dict(context.strategy.parameters)
    parameters["bm1_h1_history"] = 20.0
    too_short = replace(context.strategy, parameters=parameters)
    with pytest.raises(DetectorConfigurationError, match="H1 history"):
        MomentumBurstTrendDetector().evaluate(replace(context, strategy=too_short))


def test_bm1_default_evaluator_runs_requirement_gate_and_exact_detectors() -> None:
    context = _context(Side.LONG)
    opinions = StrategyEvaluator(assembly().detectors).evaluate(
        context,
        situation_hint="controlled_momentum_impulse",
    )
    long = next(item for item in opinions if item.side is Side.LONG)

    assert {item.detector_id for item in long.detections} == {
        "bm1_m15_trend_momentum",
        "bm1_m15_volume_flow",
    }


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_bm1_exact_s6_blueprint_is_single_leg_retrace_not_close_chase(side: Side) -> None:
    context = _context(side)
    _, opinion, result = _materialize(context, side)

    assert result.action is MaterializationAction.MATERIALIZED
    assert opinion.blueprint_id == "BM1_MOMENTUM_BURST_SCALP_V1"
    scenario = result.candidate
    assert len(scenario.legs) == 1
    leg = scenario.legs[0]
    trigger_close = context.snapshot.candles[Timeframe.M15][-1].close
    if side is Side.LONG:
        assert scenario.invalidation.boundary < leg.band.low < leg.band.high < trigger_close
        assert scenario.payoff.targets[0].band.low > trigger_close
    else:
        assert trigger_close < leg.band.low < leg.band.high < scenario.invalidation.boundary
        assert scenario.payoff.targets[0].band.high < trigger_close
    assert scenario.allocation.leg_fractions[leg.role] == 1.0
    assert scenario.allocation.add_reserve_frac == 0.0


def _watch_snapshot(snapshot, *, at, candles, mark: float):
    observed = snapshot.fields["mark"]
    return replace(
        snapshot,
        frame_id=f"watch-{at.isoformat()}",
        captured_at=at,
        coherent_watermark=at,
        fields={
            "mark": replace(
                observed,
                value=mark,
                meta=replace(observed.meta, event_time=at, received_time=at),
            )
        },
        candles={Timeframe.M15: candles},
        trend_facts={Timeframe.M15: build_trend_facts(candles, tf=Timeframe.M15)},
    )


def test_bm1_watcher_requires_new_closed_retrace_reclaim() -> None:
    context = _context(Side.LONG)
    _, _, result = _materialize(context, Side.LONG)
    scenario = result.candidate
    leg = scenario.legs[0]
    registry = assembly().trigger_evaluator_registry
    invalidations = assembly().invalidation_evaluator_registry
    source = _watch_snapshot(
        context.snapshot,
        at=NOW,
        candles=context.snapshot.candles[Timeframe.M15],
        mark=leg.band.reference,
    )
    runtime = LegRuntime(
        scenario.scenario_id,
        leg.leg_id,
        LegState.WAITING,
        0,
        scenario.created_at,
        frozenset(),
    )
    approached = watch_leg(scenario, leg, runtime, source, registry, invalidations)
    assert approached.action is WatchAction.EVENT
    runtime = reduce_leg(runtime, approached.event)
    same_bar = watch_leg(scenario, leg, runtime, source, registry, invalidations)
    assert same_bar.code == "waiting_for_confirmation"

    close_time = NOW + timedelta(minutes=15)
    reclaim = CandleBar(
        open_time=NOW,
        close_time=close_time,
        open=leg.band.high,
        high=leg.band.high + 0.3,
        low=leg.band.low,
        close=leg.band.high + 0.2,
        volume=100.0,
    )
    future = _watch_snapshot(
        context.snapshot,
        at=close_time,
        candles=context.snapshot.candles[Timeframe.M15] + (reclaim,),
        mark=leg.band.reference,
    )
    armed = watch_leg(scenario, leg, runtime, future, registry, invalidations)
    assert armed.action is WatchAction.EVENT
    assert armed.code == "leg_armed"


@pytest.mark.parametrize(
    ("open_offset", "close_offset"),
    [(0, 5), (1, 16), (30, 45)],
)
def test_bm1_watcher_rejects_wrong_duration_alignment_and_gap(
    open_offset: int, close_offset: int
) -> None:
    context = _context(Side.LONG)
    _, _, result = _materialize(context, Side.LONG)
    scenario = result.candidate
    leg = scenario.legs[0]
    if open_offset == 30:
        leg = replace(
            leg,
            trigger=replace(leg.trigger, max_wait_seconds=3600),
        )
        scenario = replace(
            scenario,
            legs=(leg,),
            expires_at=scenario.created_at + timedelta(hours=2),
        )
    malformed = CandleBar(
        open_time=NOW + timedelta(minutes=open_offset),
        close_time=NOW + timedelta(minutes=close_offset),
        open=leg.band.high,
        high=leg.band.high + 0.3,
        low=leg.band.low,
        close=leg.band.high + 0.2,
        volume=100.0,
    )
    snapshot = _watch_snapshot(
        context.snapshot,
        at=malformed.close_time,
        candles=context.snapshot.candles[Timeframe.M15] + (malformed,),
        mark=leg.band.reference,
    )
    runtime = LegRuntime(
        scenario.scenario_id,
        leg.leg_id,
        LegState.APPROACHING,
        1,
        scenario.created_at,
        frozenset(),
    )

    result = watch_leg(
        scenario,
        leg,
        runtime,
        snapshot,
        assembly().trigger_evaluator_registry,
        assembly().invalidation_evaluator_registry,
    )
    assert result.action is WatchAction.DEFER
    assert result.code == "trigger_unavailable"


def test_bm1_trigger_max_wait_is_enforced_when_detector_ttl_is_longer() -> None:
    context = _context(Side.LONG)
    parameters = dict(context.strategy.parameters)
    parameters["bm1_ttl_seconds"] = 3600.0
    context = replace(context, strategy=replace(context.strategy, parameters=parameters))
    _, _, result = _materialize(context, Side.LONG)
    scenario = result.candidate
    leg = scenario.legs[0]
    at = NOW + timedelta(minutes=31)
    snapshot = _watch_snapshot(
        context.snapshot,
        at=at,
        candles=context.snapshot.candles[Timeframe.M15],
        mark=leg.band.reference,
    )
    runtime = LegRuntime(
        scenario.scenario_id,
        leg.leg_id,
        LegState.WAITING,
        0,
        scenario.created_at,
        frozenset(),
    )

    expired = watch_leg(
        scenario,
        leg,
        runtime,
        snapshot,
        assembly().trigger_evaluator_registry,
        assembly().invalidation_evaluator_registry,
    )
    assert expired.action is WatchAction.EVENT
    assert expired.code == "scenario_expired"


# ── near-miss census (2026-09-06): each stand-down names the guard that stopped it ─────────────


def _guard_trace(detector, context):
    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(detector, context) -> str | None:
    return _guard_trace(detector, context).reason_for(detector.detector_id)


def test_bm1_names_the_guard_that_stopped_it() -> None:
    """The census could only say ``uninstrumented`` for BM1 — now the impulse-shape premise, the
    RVOL band, the overlay gate and the TTL are each readable as a dial from the daily counts."""
    trend, flow = MomentumBurstTrendDetector(), MomentumBurstFlowDetector()

    # the setup premise: a widened upper wick pushes the trigger bar out of the controlled-impulse
    # body/range band, so neither detector ever reaches its own evidence
    assert _guard(trend, _context(Side.LONG, upper_wick=4.0)) == "impulse_body_below_min"
    # the first threshold the flow detector owns: relative volume outside the bounded band
    assert _guard(flow, _context(Side.LONG, trigger_volume=150.0)) == "rvol_out_of_band"
    assert _guard(flow, _context(Side.LONG, trigger_volume=550.0)) == "rvol_out_of_band"
    assert (
        _guard(trend, _context(Side.LONG, overlay=MarketOverlay.CONTAGION)) == "blocked_overlay"
    )

    # FIRST reason wins: the overlay gate runs before the impulse shape is ever computed
    assert (
        _guard(trend, _context(Side.LONG, upper_wick=4.0, overlay=MarketOverlay.CONTAGION))
        == "blocked_overlay"
    )


def test_bm1_names_the_expired_trigger_bar() -> None:
    context = _context(Side.LONG)
    parameters = dict(context.strategy.parameters)
    parameters["max_frame_age_seconds"] = 3600.0
    stale = replace(
        context,
        strategy=replace(context.strategy, parameters=parameters),
        evaluated_at=NOW + timedelta(minutes=31),
    )

    assert _guard(MomentumBurstTrendDetector(), stale) == "trigger_bar_expired"
    assert _guard(MomentumBurstFlowDetector(), stale) == "trigger_bar_expired"


# ── near-miss margin (PLAN #24): a threshold guard also records its distance to the dial ───────


def test_bm1_reports_how_far_the_rvol_read_was_from_its_band() -> None:
    """The live census was 92% ``impulse_shape_out_of_band`` for BM1 without saying whether the
    bars were near the band or nowhere near it. A two-sided band reports the ratio toward the edge
    the reading must cross back over, so both ends are comparable on one 1.0-is-the-edge scale.

    Hand-computed: every baseline bar carries volume 100.0, so the median baseline is 100.0 and
    RVOL is ``trigger_volume / 100``. The band is [2.0, 5.0] — a 150.0 bar is RVOL 1.5 (=0.75 of
    the floor) and a 550.0 bar is RVOL 5.5 (the ceiling is 5.0/5.5 = 0.909... of it).
    """
    flow = MomentumBurstFlowDetector()
    thin = _guard_trace(flow, _context(Side.LONG, trigger_volume=150.0))
    fat = _guard_trace(flow, _context(Side.LONG, trigger_volume=550.0))

    assert thin.reason_for(flow.detector_id) == "rvol_out_of_band"
    assert fat.reason_for(flow.detector_id) == "rvol_out_of_band"
    assert thin.margin_for(flow.detector_id) == pytest.approx(1.5 / 2.0)
    assert fat.margin_for(flow.detector_id) == pytest.approx(5.0 / 5.5)

    # the compound shape band reports its BINDING (smallest) sub-ratio, never above the edge
    trend = MomentumBurstTrendDetector()
    shape = _guard_trace(trend, _context(Side.LONG, upper_wick=4.0))
    assert shape.reason_for(trend.detector_id) == "impulse_body_below_min"
    assert 0.0 < shape.margin_for(trend.detector_id) <= 1.0

    # the overlay veto is an absence, not a distance
    blocked = _guard_trace(trend, _context(Side.LONG, overlay=MarketOverlay.CONTAGION))
    assert blocked.reason_for(trend.detector_id) == "blocked_overlay"
    assert blocked.margin_for(trend.detector_id) is None
