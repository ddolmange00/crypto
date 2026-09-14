"""BM2_vol_contraction_scalp — Bollinger squeeze breakout weapon + organs.

Fixture indicator values are probed (session_20260718 slice21): 24 volatile bars
(+/-1.6 around 100) then 20 tight bars (+/-0.03) give a prior-window band of
lower 99.94 / mid 100.0 / upper 100.06 with current bandwidth 0.0012 vs a 0.044
history mean (squeeze < 0.55x), RSI14 == 55.9, prior ATR14 == 1.633; the 101.2
long trigger breaks the upper band.

The stop this fixture produces is the point of the 2026-09-05 게이트 감사 change: the
legacy tightest-of-three pick resolved to the band mid (100.0) — the SMA20 at the centre
of the squeeze, i.e. inside the noise the break is escaping, roughly 1.2 below the
101.2 trigger close while the ATR buffer sat 2.45 below it. The stop is now the FARTHER
of the recent 5-bar swing and that ATR buffer, with the band mid removed from the
candidates entirely; the assertions below recompute both candidates from the detection's
own facts rather than pinning the resulting number.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.market_data.indicators import (
    build_bar_flow_facts,
    build_range_vol_facts,
    build_trend_facts,
)
from auto_trade.market_data.models import MarketOverlay, MarketRegime, OBSERVE_ONLY_OVERLAYS, Timeframe
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import AnchorKind, OpinionDisposition, Side
from auto_trade.strategies.spec import DerivedOrgan
from auto_trade.strategies.pattern_primitives import (
    bollinger_bands,
    bollinger_bandwidth_series,
    prior_window_mean_volume,
)
from auto_trade.strategies.primitives import median_volume
from auto_trade.strategies.breakout.BM2_vol_contraction_scalp.detectors import (
    VolatilityContractionFlowDetector,
    VolatilityContractionStructureDetector,
)
from auto_trade.strategies.breakout.BM2_vol_contraction_scalp.manifest import SPEC, WEAPON
from auto_trade.strategies.mean_reversion.L4_scalp3m_mr_scalp.detectors import _bollinger as _l4_bollinger
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _bars, _book, _snapshot
from tests.auto_trade.weapon_fixtures import (
    activated_spec,
    all_blueprints,
    all_detectors,
    assembly,
)
from tests.auto_trade.strategies.warmup_support import prepend_flat_history

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


# 160 H1 bars: ema() computes on exactly ema_lookback(50) == 150 observations and raises below
# that (strategy/primitives.py:100-118), so the old 60-bar ramps can no longer feed EMA50. The
# extra 10 bars are deliberate slack over the 150 floor — the fixed-window truncation makes the
# EMA depth-independent (a +/-1 slope ramp gives ema20-ema50 == 15.0 at 150, 160 or 264 bars).
_RISING_H1 = _bars([80.0 + index for index in range(160)], minutes=60)
_FALLING_H1 = _bars([240.0 - index for index in range(160)], minutes=60)
_VOLATILE = [100.0 + (1.6 if index % 2 else -1.6) for index in range(24)]
_TIGHT = [100.0 + (0.03 if index % 2 else -0.03) for index in range(20)]
_SL_MULT = 1.5  # bm2_atr_sl_mult


def _stop_candidates(detection, closes, volumes):
    """The two stop candidates the detector combines, from its own facts + the fixture.

    The recent-swing candidate needs the bar series (the detector does not report it), so
    it is rebuilt with the same ``_bars`` call the context used.
    """
    bars = _bars(closes, minutes=15, volumes=volumes)
    trigger = bars[-1]
    atr = detection.facts["atr"]
    if detection.side is Side.LONG:
        return (
            trigger.close - _SL_MULT * atr,
            min(bar.low for bar in bars[-5:]),
        )
    return (
        trigger.close + _SL_MULT * atr,
        max(bar.high for bar in bars[-5:]),
    )


# Overlays that still GATE this weapon. VOL_SHOCK was demoted to observe-only on 2026-07-21
# (observe/models.OBSERVE_ONLY_OVERLAYS) — it is recorded on the scenario instead of vetoing it,
# so it must be excluded here or this test would assert the very behaviour that was removed.
GATING_OVERLAYS = tuple(
    overlay for overlay in MarketOverlay if overlay not in OBSERVE_ONLY_OVERLAYS
)


def _spec(**overrides):
    base = activated_spec("BM2_vol_contraction_scalp")
    if not overrides:
        return base
    return replace(base, parameters={**base.parameters, **overrides})


def _context(closes, volumes, h1, *, regime=MarketRegime.RANGE, overlay=None, spec=None):
    buy_share = 0.60 if closes[-1] > closes[-2] else 0.40
    m15 = prepend_flat_history(
        tuple(
            replace(bar, taker_buy_volume=bar.volume * buy_share)
            for bar in _bars(closes, minutes=15, volumes=volumes)
        ),
        SPEC.candle_requirements[0].minimum_bars,
    )
    snapshot = _snapshot(regime=regime, m15=m15, h1=h1)
    conditions = replace(
        snapshot.market_conditions,
        overlays=frozenset(() if overlay is None else {overlay}),
    )
    snapshot = replace(
        snapshot,
        market_conditions=conditions,
        trend_facts={
            Timeframe.M15: build_trend_facts(m15, tf=Timeframe.M15),
            Timeframe.H1: build_trend_facts(h1, tf=Timeframe.H1),
        },
        bar_flow_facts={Timeframe.M15: build_bar_flow_facts(m15, tf=Timeframe.M15)},
        range_vol_facts={Timeframe.M15: build_range_vol_facts(m15)},
    )
    return DetectionContext(snapshot, _book(), spec or _spec(), NOW)


def _long_closes():
    return _VOLATILE + _TIGHT + [101.2]


def _short_closes():
    return _VOLATILE + _TIGHT + [98.8]


def _vols(trigger=320.0):
    return [100.0] * 44 + [trigger]


def _opinions(closes, volumes, h1, *, regime=MarketRegime.RANGE, evaluated_at=NOW):
    context = _context(closes, volumes, h1, regime=regime)
    return StrategyEvaluator(all_detectors()).evaluate(
        replace(context, evaluated_at=evaluated_at),
        situation_hint="volatility_contraction",
    )


def _candidate(opinions, side: Side):
    return next(item for item in opinions if item.side is side)


# ── Structure detector (squeeze + band break + 1h EMA + RSI) ─────────────────


def test_long_structure_emits_three_anchors_on_a_squeeze_break() -> None:
    context = _context(_long_closes(), _vols(), _RISING_H1)
    detection = VolatilityContractionStructureDetector().evaluate(context)

    assert detection is not None
    assert detection.side is Side.LONG
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.BOLLINGER_ENVELOPE,
        AnchorKind.IMPULSE_LEG,
        AnchorKind.PRIOR_STOP,
    )
    assert detection.facts["band_window_excludes_trigger"] is True
    assert detection.facts["current_bandwidth"] < 0.55 * detection.facts["avg_bandwidth"]
    assert detection.facts["trigger_close"] > detection.facts["bb_upper"]
    # 2026-09-05 게이트 감사: SL = the FARTHER of the recent 5-bar swing low and the ATR
    # buffer. The band mid is no longer a candidate — being the SMA20 at the centre of the
    # squeeze it always won the legacy tightest-of-three pick and armed the stop inside the
    # noise band the break is escaping.
    atr_stop, recent_swing = _stop_candidates(detection, _long_closes(), _vols())
    assert detection.facts["structural_stop"] == pytest.approx(min(atr_stop, recent_swing))
    assert detection.facts["structural_stop"] < detection.facts["bb_middle"]
    assert detection.facts["ema_fast_1h"] == context.snapshot.trend_facts[Timeframe.H1].ema(20)


def test_long_stop_is_never_tighter_than_the_legacy_atr_floor() -> None:
    # The change only ever WIDENS the stop: the legacy ATR buffer is a floor and the recent
    # swing extends it. Locked on both sides so a future "tightest" regression is visible.
    long = VolatilityContractionStructureDetector().evaluate(
        _context(_long_closes(), _vols(), _RISING_H1)
    )
    atr_stop, recent_swing = _stop_candidates(long, _long_closes(), _vols())
    assert long.facts["structural_stop"] <= atr_stop
    assert long.facts["structural_stop"] <= recent_swing

    short = VolatilityContractionStructureDetector().evaluate(
        _context(_short_closes(), _vols(), _FALLING_H1)
    )
    atr_stop, recent_swing = _stop_candidates(short, _short_closes(), _vols())
    assert short.facts["structural_stop"] == pytest.approx(max(atr_stop, recent_swing))
    assert short.facts["structural_stop"] > short.facts["bb_middle"]


def test_short_structure_is_the_mirror() -> None:
    detection = VolatilityContractionStructureDetector().evaluate(
        _context(_short_closes(), _vols(), _FALLING_H1)
    )

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.facts["trigger_close"] < detection.facts["bb_lower"]


def test_without_a_squeeze_the_structure_does_not_fire() -> None:
    # Persistently volatile closes never contract below 0.55x the history mean.
    volatile_only = [100.0 + (1.6 if index % 2 else -1.6) for index in range(44)] + [104.0]
    assert VolatilityContractionStructureDetector().evaluate(
        _context(volatile_only, _vols(), _RISING_H1)
    ) is None


def test_break_that_stays_inside_the_band_does_not_fire() -> None:
    # trigger close 100.02 < band upper (~100.06): no closed band break.
    inside = _VOLATILE + _TIGHT + [100.02]
    assert VolatilityContractionStructureDetector().evaluate(
        _context(inside, _vols(), _RISING_H1)
    ) is None


def test_break_against_the_1h_ema_bias_does_not_fire() -> None:
    # Upward band break but a bearish 1h EMA bias — legacy trend_bull gate fails.
    assert VolatilityContractionStructureDetector().evaluate(
        _context(_long_closes(), _vols(), _FALLING_H1)
    ) is None


def test_exhausted_rsi_rejects_the_long_break() -> None:
    # Fixture RSI14 == 55.9; a 40 ceiling reproduces the legacy overbought veto.
    tight_spec = _spec(bm2_rsi_long_max=40.0)
    assert VolatilityContractionStructureDetector().evaluate(
        _context(_long_closes(), _vols(), _RISING_H1, spec=tight_spec)
    ) is None


# ── Flow detector (prior-window relative volume) ─────────────────────────────


def test_flow_requires_prior_window_volume_expansion() -> None:
    strong = VolatilityContractionFlowDetector().evaluate(
        _context(_long_closes(), _vols(320.0), _RISING_H1)
    )
    assert strong is not None
    assert strong.side is Side.LONG
    assert strong.facts["volume_baseline_excludes_trigger"] is True
    assert strong.facts["rvol"] == pytest.approx(3.2)

    # 120 < 1.5 * 100 baseline → no expansion.
    assert VolatilityContractionFlowDetector().evaluate(
        _context(_long_closes(), _vols(120.0), _RISING_H1)
    ) is None


@pytest.mark.parametrize(
    "detector",
    (VolatilityContractionStructureDetector(), VolatilityContractionFlowDetector()),
)
def test_blocked_overlay_and_unsupported_regime_fail_closed(detector) -> None:
    for overlay in GATING_OVERLAYS:
        assert detector.evaluate(
            _context(_long_closes(), _vols(), _RISING_H1, overlay=overlay)
        ) is None
    # UNKNOWN stays fail-closed; TREND is now allowed — direction is owned by the
    # 1h EMA alignment, so the same long setup fires there (session_20260718 s21).
    assert detector.evaluate(
        _context(_long_closes(), _vols(), _RISING_H1, regime=MarketRegime.UNKNOWN)
    ) is None
    assert detector.evaluate(
        _context(_long_closes(), _vols(), _RISING_H1, regime=MarketRegime.TREND)
    ) is not None


# ── Confluence + blueprint geometry ──────────────────────────────────────────


def test_long_opinion_requires_both_squeeze_and_volume_and_materializes() -> None:
    opinion = _candidate(_opinions(_long_closes(), _vols(), _RISING_H1), Side.LONG)
    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert {item.detector_id for item in opinion.detections} == {
        "bm2_squeeze_breakout_structure",
        "bm2_squeeze_volume_expansion",
    }

    snapshot = _snapshot(regime=MarketRegime.RANGE, m15=_bars(_long_closes(), minutes=15, volumes=_vols()), h1=_RISING_H1)
    result = materialize_scenario(opinion, _book(), snapshot, all_blueprints(), stop_policy=_NO_STOP_GATE)
    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    structure = next(
        item for item in opinion.detections
        if item.detector_id == "bm2_squeeze_breakout_structure"
    )
    atr_stop, recent_swing = _stop_candidates(structure, _long_closes(), _vols())
    assert candidate.invalidation.boundary == pytest.approx(min(atr_stop, recent_swing))
    # The stop the legacy pick armed (the band mid) is now strictly INSIDE the live one.
    assert candidate.invalidation.boundary < structure.facts["bb_middle"]
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.invalidation.noise_buffer == 0.0
    assert candidate.legs[0].band.high < candidate.payoff.targets[0].band.low
    assert candidate.payoff.targets[0].anchor_id == "resistance-110"
    assert candidate.legs[0].trigger.timeframe == Timeframe.M15.value


def test_weak_volume_break_abstains() -> None:
    opinion = _candidate(_opinions(_long_closes(), _vols(120.0), _RISING_H1), Side.LONG)
    assert opinion.disposition is OpinionDisposition.ABSTAIN
    assert "missing_required_evidence" in opinion.disqualifiers


def test_short_blueprint_is_the_geometric_mirror() -> None:
    opinion = _candidate(_opinions(_short_closes(), _vols(), _FALLING_H1), Side.SHORT)
    snapshot = _snapshot(regime=MarketRegime.RANGE, m15=_bars(_short_closes(), minutes=15, volumes=_vols()), h1=_FALLING_H1)
    result = materialize_scenario(opinion, _book(), snapshot, all_blueprints(), stop_policy=_NO_STOP_GATE)
    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate.invalidation.boundary > candidate.legs[0].band.high
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low
    # entry.low is the 98.8 break close, so the only support below it is the deep one.
    assert candidate.payoff.targets[0].anchor_id == "support-deep"


def test_stale_frame_fails_closed() -> None:
    opinions = _opinions(_long_closes(), _vols(), _RISING_H1, evaluated_at=NOW + timedelta(hours=2))
    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


# ── Shared organ math (pattern_primitives) ───────────────────────────────────


def test_bollinger_bands_uses_population_std_like_the_legacy_engine() -> None:
    closes = [100.0 + (0.06 if index % 2 else -0.06) for index in range(28)] + [98.6, 101.2]
    band = bollinger_bands(closes, 20, 2.0)
    window = closes[-20:]
    middle = sum(window) / 20
    variance = sum((value - middle) ** 2 for value in window) / 20  # population (÷N)
    std = math.sqrt(variance)
    assert band.middle == pytest.approx(middle)
    assert band.lower == pytest.approx(middle - 2.0 * std)
    assert band.upper == pytest.approx(middle + 2.0 * std)
    assert band.bandwidth == pytest.approx((band.upper - band.lower) / middle)


def test_bollinger_bands_matches_the_l4_local_single_point_copy() -> None:
    closes = [100.0 + math.sin(index * 0.3) for index in range(40)]
    band = bollinger_bands(closes, 20, 2.0)
    l4 = _l4_bollinger(closes, 20, 2.0)  # unchanged local copy (population std)
    assert band.lower == pytest.approx(l4.low)
    assert band.middle == pytest.approx(l4.mid)
    assert band.upper == pytest.approx(l4.high)


def test_bandwidth_series_last_equals_the_full_window_band() -> None:
    closes = [100.0 + math.sin(index * 0.4) for index in range(60)]
    series = bollinger_bandwidth_series(closes, 20, 2.0, 6)
    assert len(series) == 6
    assert series[-1] == pytest.approx(bollinger_bands(closes, 20, 2.0).bandwidth)
    assert bollinger_bandwidth_series(closes, 20, 2.0, 42) is None  # needs period+count-1


def test_prior_window_mean_volume_excludes_the_trigger_and_skips_zero_bars() -> None:
    series = _bars([100.0] * 6, minutes=15, volumes=[10.0, 20.0, 30.0, 0.0, 40.0, 999.0])
    # window = last 3 before trigger = [30, 0, 40] → skip 0 → (30+40)/2
    assert prior_window_mean_volume(series, 3) == pytest.approx(35.0)
    assert prior_window_mean_volume(series, 6) is None  # needs period+1 bars
    # Distinct from median_volume (whole window incl. trigger).
    assert median_volume(series) != prior_window_mean_volume(series, 3)


# ── Arsenal wiring ───────────────────────────────────────────────────────────


def test_bm2_is_a_discovered_active_weapon_with_a_registered_blueprint() -> None:
    registry = assembly().strategy_registry
    assert "BM2_vol_contraction_scalp" in {spec.strategy_id for spec in registry.active_specs}
    spec = registry.require("BM2_vol_contraction_scalp")
    assert spec.detector_ids == (
        "bm2_squeeze_breakout_structure",
        "bm2_squeeze_volume_expansion",
    )
    assert spec.allowed_regimes == frozenset(
        {MarketRegime.RANGE, MarketRegime.TRANSITION, MarketRegime.TREND}
    )
    blueprint = assembly().blueprint_registry.require_exact(
        "BM2_vol_contraction_scalp", spec.blueprint_id
    )
    assert blueprint.supported_sides == frozenset({Side.LONG, Side.SHORT})
    assert WEAPON.strategy_id == "BM2_vol_contraction_scalp"
    assert SPEC.style == "scalp"
    assert {(item.organ, item.timeframe) for item in spec.organ_requirements} == {
        (DerivedOrgan.TREND, Timeframe.H1),
    }


def test_bm2_detectors_declare_factual_anchor_kinds() -> None:
    assert VolatilityContractionStructureDetector.produced_anchor_kinds == frozenset(
        {"bollinger_envelope", "impulse_leg", "prior_stop"}
    )
    assert VolatilityContractionFlowDetector.produced_anchor_kinds == frozenset()


# ── near-miss census (PLAN #24): the blocking guard states its distance to the dial ─────────────


def _guard_trace(detector, context):
    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def test_bm2_threshold_guards_state_how_far_the_frame_was_from_the_dial() -> None:
    """Each threshold guard carries its own ratio (1.0 = exactly at the dial), so the census can
    answer "a 20% wider dial admits how many frames?" without keeping the frame. Guards that
    compare two measured prices (the band break) carry none — no ratio is invented."""
    structure = VolatilityContractionStructureDetector()
    flow = VolatilityContractionFlowDetector()

    # (a) volume floor: trigger 120 against 1.5 x the 100 prior-window mean -> 120/150 = 0.80,
    #     i.e. a 25% relaxation of ``bm2_volume_mult`` would admit it ("0.80-0.95" bin).
    volume = _guard_trace(flow, _context(_long_closes(), _vols(120.0), _RISING_H1))
    assert volume.reason_for(flow.detector_id) == "volume_expansion_below_min"
    assert volume.margin_for(flow.detector_id) == pytest.approx(120.0 / (1.5 * 100.0))

    # (b) RSI cap (two-sided dial, one code): the ratio runs toward the violated bound,
    #     40.0 ceiling / the fixture's Wilder RSI(14) 56.335.
    rsi = _guard_trace(
        structure,
        _context(_long_closes(), _vols(), _RISING_H1, spec=_spec(bm2_rsi_long_max=40.0)),
    )
    assert rsi.reason_for(structure.detector_id) == "rsi_too_extended"
    assert rsi.margin_for(structure.detector_id) == pytest.approx(40.0 / 56.3352, rel=1e-5)

    # (c) squeeze cap: a persistently volatile series holds its bandwidth AT the window mean, so
    #     threshold/measured collapses to ``bm2_squeeze_ratio`` itself.
    volatile_only = [100.0 + (1.6 if index % 2 else -1.6) for index in range(44)] + [104.0]
    squeeze = _guard_trace(structure, _context(volatile_only, _vols(), _RISING_H1))
    assert squeeze.reason_for(structure.detector_id) == "no_squeeze"
    assert squeeze.margin_for(structure.detector_id) == pytest.approx(0.55)

    # (d) close vs band edge + EMA ordering: AND 두 항 중 첫 실패 항(여기선 종가가 밴드 안) — 가격 레벨
    #     비교라 다이얼이 없고 마진도 없다.
    inside = _VOLATILE + _TIGHT + [100.02]
    band = _guard_trace(structure, _context(inside, _vols(), _RISING_H1))
    assert band.reason_for(structure.detector_id) == "no_band_close_beyond_edge"
    assert band.margin_for(structure.detector_id) is None


def test_bm2_volume_gate_is_judged_before_the_strength_dials_are_read() -> None:
    """Codex S08 review (S2): the merged VOLUME_FLOW organ must keep the pre-merge evaluation
    order — a trigger bar below the volume floor abstains with ``volume_expansion_below_min``
    even when the strength dial is out of range (0.0 is excluded by the open lower bound).
    Reading the dial first would raise ``DetectorConfigurationError`` instead of abstaining,
    changing the census and the detector's contract for the same frame."""
    from auto_trade.strategies.detector import DetectorConfigurationError

    flow = VolatilityContractionFlowDetector()
    bad_dial = _spec(bm2_flow_strength_base=0.0)
    below_floor = _guard_trace(flow, _context(_long_closes(), _vols(110.0), _RISING_H1, spec=bad_dial))
    assert below_floor.reason_for(flow.detector_id) == "volume_expansion_below_min"
    assert below_floor.margin_for(flow.detector_id) == pytest.approx(110.0 / (1.5 * 100.0))

    # once the gate passes, the same out-of-range dial is still refused — the order changed, not
    # the validation
    with pytest.raises(DetectorConfigurationError):
        flow.evaluate(_context(_long_closes(), _vols(320.0), _RISING_H1, spec=bad_dial))
