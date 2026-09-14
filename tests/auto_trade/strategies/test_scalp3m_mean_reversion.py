from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.entry.lifecycle import LegRuntime, LegState, reduce_leg
from auto_trade.entry.watcher import WatchAction, watch_leg
from auto_trade.market_data.models import CandleBar, MarketOverlay, MarketRegime, OBSERVE_ONLY_OVERLAYS, Timeframe
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.mean_reversion.L4_scalp3m_mr_scalp.detectors import Scalp3mMeanReversionDetector
from auto_trade.strategies.models import AnchorKind, EvidenceGroup, Side
from auto_trade.strategies.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _bars, _book, _snapshot
from tests.auto_trade.weapon_fixtures import all_blueprints, assembly
from tests.auto_trade.strategies.warmup_support import prepend_flat_history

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


def _spec() -> StrategySpec:
    return StrategySpec(
        strategy_id="L4_scalp3m_mr_scalp",
        label="Native 3m closed-rejection mean reversion",
        family="level",
        variant="scalp3m_band_rejection",
        mechanism="테스트 픽스처 — 실 무기가 아니다.",
        style="scalp",
        detector_ids=("scalp3m_closed_band_rejection",),
        blueprint_id="L4_SCALP3M_MR_SCALP_V1",
        required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
        state=StrategyState.ACTIVE,
        allowed_regimes=frozenset({MarketRegime.RANGE}),
        candle_requirements=(
            CandleRequirement(
                Timeframe.M3, 141, 180.0, GapPolicy.REJECT,
                lookback_parameter="scalp3m_lookback_bars",
            ),
        ),
        parameters={
            "scalp3m_lookback_bars": 26.0,
            "scalp3m_bb_period": 20.0,
            "scalp3m_bb_std": 2.0,
            "scalp3m_rsi_period": 14.0,
            "scalp3m_rsi_low": 30.0,
            "scalp3m_rsi_high": 70.0,
            "scalp3m_atr_period": 14.0,
            "scalp3m_min_wick_ratio": 0.30,
            "scalp3m_max_trigger_range_atr": 2.5,
            "scalp3m_max_directional_run": 5.0,
            "scalp3m_stop_buffer_atr": 0.15,
            "scalp3m_reliability": 0.55,
            "max_frame_age_seconds": 180.0,
        },
    )


def _series(
    side: Side,
    *,
    trigger_close: float | None = None,
    persistent_walk: bool = False,
) -> tuple[CandleBar, ...]:
    long_closes = [102.0] * 10 + (
        [101.8, 101.5, 101.0, 100.5, 100.0, 99.5, 99.0, 98.5,
         98.0, 97.5, 97.0, 96.8, 96.5, 96.3, 96.2]
        if persistent_walk
        else [101.8, 101.0, 101.2, 100.2, 100.4, 99.4, 99.6, 98.6,
              98.8, 97.8, 98.0, 97.0, 97.2, 96.3, 96.5]
    )
    closes = long_closes if side is Side.LONG else [204.0 - value for value in long_closes]
    prior = tuple(
        replace(
            bar,
            open_time=bar.open_time - timedelta(minutes=3),
            close_time=bar.close_time - timedelta(minutes=3),
        )
        for bar in _bars(closes, minutes=3, volumes=[100.0] * len(closes))
    )
    if side is Side.LONG:
        trigger = CandleBar(
            open_time=NOW - timedelta(minutes=3), close_time=NOW,
            open=96.2, high=97.0, low=95.0,
            close=96.8 if trigger_close is None else trigger_close, volume=120.0,
        )
    else:
        trigger = CandleBar(
            open_time=NOW - timedelta(minutes=3), close_time=NOW,
            open=107.8, high=109.0, low=107.0,
            close=107.2 if trigger_close is None else trigger_close, volume=120.0,
        )
    return prior + (trigger,)


def _context(
    side: Side,
    *,
    trigger_close: float | None = None,
    overlay=None,
    persistent_walk: bool = False,
) -> DetectionContext:
    m15 = _bars([100.0] * 20, minutes=15)
    snapshot = _snapshot(regime=MarketRegime.RANGE, m15=m15)
    conditions = replace(
        snapshot.market_conditions,
        overlays=frozenset(() if overlay is None else {overlay}),
    )
    snapshot = replace(
        snapshot,
        candles={
            Timeframe.M3: prepend_flat_history(
                _series(
                    side,
                    trigger_close=trigger_close,
                    persistent_walk=persistent_walk,
                ),
                141,
            )
        },
        trend_facts={},
        market_conditions=conditions,
    )
    return DetectionContext(snapshot, _book(), _spec(), NOW)


def _materialize(context: DetectionContext, side: Side):
    detected = Scalp3mMeanReversionDetector().evaluate(context)
    assert detected is not None
    opinion = combine_detections(
        context.strategy, (detected,), side=side,
        symbol=context.snapshot.symbol, frame_id=context.snapshot.frame_id,
        evaluated_at=NOW, situation_hint="range_mean_reversion",
    )
    return detected, materialize_scenario(
        opinion, context.level_book, context.snapshot, all_blueprints(),
        stop_policy=_NO_STOP_GATE)


def test_long_uses_trigger_excluded_band_and_closed_three_minute_rejection() -> None:
    detection = Scalp3mMeanReversionDetector().evaluate(_context(Side.LONG))

    assert detection is not None
    assert detection.side is Side.LONG
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.BOLLINGER_ENVELOPE,
        AnchorKind.REJECTION_BODY,
        AnchorKind.PRIOR_STOP,
    )
    assert detection.facts["band_window_excludes_trigger"] is True
    assert detection.expires_at == NOW + timedelta(minutes=6)


def test_trigger_close_cannot_move_the_precomputed_bollinger_envelope() -> None:
    first = Scalp3mMeanReversionDetector().evaluate(_context(Side.LONG, trigger_close=96.6))
    second = Scalp3mMeanReversionDetector().evaluate(_context(Side.LONG, trigger_close=96.9))

    assert first is not None and second is not None
    assert first.micro_anchors[0].band == second.micro_anchors[0].band


def test_long_blueprint_builds_body_then_deeper_pocket_with_mean_target() -> None:
    detection, result = _materialize(_context(Side.LONG), Side.LONG)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert len(candidate.legs) == 2
    assert candidate.invalidation.boundary < candidate.legs[1].band.low
    assert candidate.legs[1].band.high <= candidate.legs[0].band.low
    assert candidate.payoff.targets[0].band.reference == pytest.approx(
        detection.micro_anchors[0].band.mid
    )
    assert candidate.legs[0].band.high < candidate.payoff.targets[0].band.low


def test_leg1_confirmation_names_its_actual_mark_window_semantics() -> None:
    _, result = _materialize(_context(Side.LONG), Side.LONG)

    assert result.action is MaterializationAction.MATERIALIZED
    assert (
        result.candidate.legs[0].trigger.confirmation
        == "mark_inside_rejection_body_window"
    )


def test_short_is_exact_geometric_mirror() -> None:
    detection, result = _materialize(_context(Side.SHORT), Side.SHORT)

    assert detection.side is Side.SHORT
    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate.invalidation.boundary > candidate.legs[1].band.high
    assert candidate.legs[1].band.low >= candidate.legs[0].band.high
    assert candidate.legs[0].band.low > candidate.payoff.targets[0].band.high


def test_shock_overlay_and_non_range_regime_fail_closed() -> None:
    for overlay in GATING_OVERLAYS:
        assert Scalp3mMeanReversionDetector().evaluate(
            _context(Side.LONG, overlay=overlay)
        ) is None
    context = _context(Side.LONG)
    transition = replace(
        context.snapshot,
        market_conditions=replace(
            context.snapshot.market_conditions,
            primary_regime=MarketRegime.TRANSITION,
        ),
    )
    assert Scalp3mMeanReversionDetector().evaluate(
        replace(context, snapshot=transition)
    ) is None


def test_touch_without_closed_reclaim_is_not_a_signal() -> None:
    assert Scalp3mMeanReversionDetector().evaluate(
        _context(Side.LONG, trigger_close=95.2)
    ) is None


def test_persistent_directional_band_walk_is_not_faded() -> None:
    assert Scalp3mMeanReversionDetector().evaluate(
        _context(Side.LONG, persistent_walk=True)
    ) is None


def test_same_closed_m3_frame_produces_the_same_detection_identity() -> None:
    context = _context(Side.LONG)
    first = Scalp3mMeanReversionDetector().evaluate(context)
    second = Scalp3mMeanReversionDetector().evaluate(context)

    assert first is not None and second is not None
    assert first == second


def test_late_evaluation_does_not_extend_setup_past_trigger_close_ttl() -> None:
    context = _context(Side.LONG)
    delayed = replace(context, evaluated_at=NOW + timedelta(minutes=3))
    detection = Scalp3mMeanReversionDetector().evaluate(delayed)

    assert detection is not None
    assert detection.expires_at == NOW + timedelta(minutes=6)


def test_indicator_periods_cannot_exceed_declared_lookback() -> None:
    context = _context(Side.LONG)
    parameters = dict(context.strategy.parameters)
    parameters["scalp3m_atr_period"] = 30.0
    invalid = replace(context.strategy, parameters=parameters)

    with pytest.raises(DetectorConfigurationError, match="lookback"):
        Scalp3mMeanReversionDetector().evaluate(replace(context, strategy=invalid))


def test_parameter_only_revision_changes_detection_identity_and_impossible_rsi_rejects() -> None:
    context = _context(Side.LONG)
    first = Scalp3mMeanReversionDetector().evaluate(context)
    parameters = dict(context.strategy.parameters)
    parameters["scalp3m_rsi_low"] = 29.0
    revised = replace(context.strategy, parameters=parameters)
    second = Scalp3mMeanReversionDetector().evaluate(replace(context, strategy=revised))

    assert first is not None and second is not None
    assert first.facts["config_fingerprint"] != second.facts["config_fingerprint"]
    assert first.facts["identity_fingerprint"] != second.facts["identity_fingerprint"]
    assert first.facts["behavior_fingerprint"] != second.facts["behavior_fingerprint"]
    assert first != second

    parameters["scalp3m_rsi_high"] = 100.0
    impossible = replace(context.strategy, parameters=parameters)
    with pytest.raises(DetectorConfigurationError, match="RSI"):
        Scalp3mMeanReversionDetector().evaluate(replace(context, strategy=impossible))


def test_score_ttl_revision_preserves_identity_but_changes_behavior_fingerprint() -> None:
    context = _context(Side.LONG)
    first = Scalp3mMeanReversionDetector().evaluate(context)
    parameters = dict(context.strategy.parameters)
    parameters["scalp3m_detection_ttl_seconds"] = 720.0
    revised = replace(context.strategy, parameters=parameters)
    second = Scalp3mMeanReversionDetector().evaluate(replace(context, strategy=revised))

    assert first is not None and second is not None
    assert first.facts["identity_fingerprint"] == second.facts["identity_fingerprint"]
    assert first.facts["behavior_fingerprint"] != second.facts["behavior_fingerprint"]
    assert first.expires_at != second.expires_at


def _watch_snapshot(snapshot, *, mark: float, at, candles) -> object:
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
                meta=replace(
                    observed.meta,
                    event_time=at,
                    received_time=at,
                ),
            )
        },
        candles={Timeframe.M3: candles},
        trend_facts={},
    )


def test_l4_default_watchers_register_both_legs_and_require_new_bar_for_leg2() -> None:
    context = _context(Side.LONG)
    _, result = _materialize(context, Side.LONG)
    scenario = result.candidate
    registry = assembly().trigger_evaluator_registry
    invalidations = assembly().invalidation_evaluator_registry

    leg1 = scenario.legs[0]
    source = _watch_snapshot(
        context.snapshot,
        mark=leg1.band.reference,
        at=NOW,
        candles=context.snapshot.candles[Timeframe.M3],
    )
    runtime = LegRuntime(
        scenario.scenario_id, leg1.leg_id, LegState.WAITING, 0,
        scenario.created_at, frozenset(),
    )
    approached = watch_leg(scenario, leg1, runtime, source, registry, invalidations)
    assert approached.action is WatchAction.EVENT
    runtime = reduce_leg(runtime, approached.event)
    armed = watch_leg(scenario, leg1, runtime, source, registry, invalidations)
    assert armed.code == "leg_armed"

    leg2 = scenario.legs[1]
    source = _watch_snapshot(
        context.snapshot,
        mark=leg2.band.reference,
        at=NOW,
        candles=context.snapshot.candles[Timeframe.M3],
    )
    runtime = LegRuntime(
        scenario.scenario_id, leg2.leg_id, LegState.WAITING, 0,
        scenario.created_at, frozenset(),
    )
    approached = watch_leg(scenario, leg2, runtime, source, registry, invalidations)
    runtime = reduce_leg(runtime, approached.event)
    same_source = watch_leg(scenario, leg2, runtime, source, registry, invalidations)
    assert same_source.action is WatchAction.NOOP
    assert same_source.code == "waiting_for_confirmation"

    close_time = NOW + timedelta(minutes=3)
    reclaim = CandleBar(
        open_time=NOW,
        close_time=close_time,
        open=leg2.band.reference,
        high=leg2.band.high + 0.3,
        low=leg2.band.low,
        close=leg2.band.high + 0.2,
        volume=100.0,
    )
    future = _watch_snapshot(
        context.snapshot,
        mark=leg2.band.reference,
        at=close_time,
        candles=context.snapshot.candles[Timeframe.M3] + (reclaim,),
    )
    armed = watch_leg(scenario, leg2, runtime, future, registry, invalidations)
    assert armed.action is WatchAction.EVENT
    assert armed.code == "leg_armed"


def test_l4_atr_golden_vector_survives_the_shared_atr_organ() -> None:
    """DC-4 scope extension: L4's private ``_wilder_atr`` recursion was the last byte-identical
    ATR duplicate outside the observe organ. The literal was captured from the pre-removal code
    on this fixture, so an exact (not approx) mismatch means the promotion moved a number.
    ``scalp3m_atr_period`` is bounded ``lower=5`` (detectors.py:131), so the organ's ``period < 2``
    raise is unreachable from this weapon — the two contracts differ only on impossible inputs.
    """
    from auto_trade.market_data.indicators import warmed_wilder_atr
    from auto_trade.strategies.mean_reversion.L4_scalp3m_mr_scalp import detectors as l4

    assert not hasattr(l4, "_wilder_atr")
    assert l4.warmed_wilder_atr is warmed_wilder_atr

    for side in (Side.LONG, Side.SHORT):
        context = _context(side)
        prior = context.snapshot.candles[Timeframe.M3][:-1]  # trigger-excluded, as the detector slices
        assert warmed_wilder_atr(prior, 14) == 0.9865405224164466

        detection = Scalp3mMeanReversionDetector().evaluate(context)
        assert detection is not None
        assert detection.facts["atr"] == 0.9865405224164466
        assert detection.facts["trigger_range_atr"] == 2.0272862133439498


# ── near-miss census (2026-09-06): the stand-down names its guard ─────────────────────────────────


_DETECTOR_ID = "scalp3m_closed_band_rejection"


def _guard_trace(context: DetectionContext):
    from auto_trade.strategies.detector import DetectionTrace

    detector = Scalp3mMeanReversionDetector()
    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(context: DetectionContext) -> str | None:
    return _guard_trace(context).reason_for(_DETECTOR_ID)


def test_l4_names_the_guard_that_stopped_it() -> None:
    """L4 는 PASSIVE 로스터에서 하루 수천 프레임을 ``uninstrumented`` 로 흘렸다 — 이제 각 기권이
    막힌 전제를 이름으로 남긴다(밴드 거절 부재 / 방향성 연속 / 오버레이)."""
    assert _guard(_context(Side.LONG, trigger_close=95.2)) == "no_band_rejection"
    assert _guard(_context(Side.LONG, persistent_walk=True)) == "directional_run_above_max"
    assert _guard(_context(Side.LONG, overlay=MarketOverlay.LIQUIDITY_DROUGHT)) == "blocked_overlay"

    # first reason wins: ``usable`` runs before the overlay gate, so the regime is what is recorded
    blocked = _context(Side.LONG, overlay=MarketOverlay.LIQUIDITY_DROUGHT)
    off_regime = replace(
        blocked,
        snapshot=replace(
            blocked.snapshot,
            market_conditions=replace(
                blocked.snapshot.market_conditions,
                primary_regime=MarketRegime.TRANSITION,
            ),
        ),
    )
    assert _guard(off_regime) == "regime_not_usable:transition"


# ── 근접-실패 margin (PLAN #24): 문턱 가드는 **다이얼까지의 거리**도 남긴다 ─────────────


def test_l4_reports_how_far_the_directional_run_was_from_the_dial() -> None:
    """"연속 방향 봉이 너무 많다" 는 카운트만으로는 ``scalp3m_max_directional_run`` 을 얼마나 조여야
    /풀어야 하는지 말하지 못한다. 최대측 가드는 ``threshold / measured`` 로 남는다(1.0 = 가장자리).

    손계산: ``persistent_walk`` fixture 는 같은 방향 15 봉을 걷고 다이얼은 5 봉이므로 5/15 다 —
    "다이얼을 3배로 풀어야 들어온다" 가 카운트가 아니라 숫자로 남는다."""
    run = _guard_trace(_context(Side.LONG, persistent_walk=True))
    assert run.reason_for(_DETECTOR_ID) == "directional_run_above_max"
    assert run.margin_for(_DETECTOR_ID) == pytest.approx(5 / 15)
    assert 0.0 < run.margin_for(_DETECTOR_ID) < 1.0

    # 오버레이 거부권은 문턱이 아니다 — 거리가 없다
    blocked = _guard_trace(_context(Side.LONG, overlay=MarketOverlay.LIQUIDITY_DROUGHT))
    assert blocked.reason_for(_DETECTOR_ID) == "blocked_overlay"
    assert blocked.margin_for(_DETECTOR_ID) is None
