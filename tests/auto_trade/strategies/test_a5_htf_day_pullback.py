"""A5_htf_day_pullback — closed-bar HTF pullback continuation weapon.

Fixture indicator values are probed (session_20260718 slice21): on the flat-104
15m base the trigger-excluded EMA20 == 104.0, prior ATR14 == 1.0, so the long
pullback has proximity 0.0 and the 106.0 trigger breaks prev.high (104.5) by
1.5 ATR; the swing stop = min(prev.low, trigger.low) 103.5 - 0.5*ATR = 103.0.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.market_data.models import MarketOverlay, MarketRegime, OBSERVE_ONLY_OVERLAYS, Timeframe
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.setup.models import LegRole
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import AnchorKind, OpinionDisposition, Side
from auto_trade.strategies.primitives import ema_lookback
from auto_trade.strategies.trend_resume.A5_htf_day_pullback.detectors import (
    HtfDayPullbackStructureDetector,
    HtfTrendAlignmentDetector,
)
from auto_trade.strategies.trend_resume.A5_htf_day_pullback.manifest import SPEC, WEAPON
from tests.auto_trade.strategies.test_pilot_detectors import (
    H1_WARMUP_BARS,
    NOW,
    _bars,
    _book,
    _snapshot,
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
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


# EMA warm-up contract (strategy/primitives.py:94): an EMA is computed on exactly
# ``ema_lookback(period)`` observations and raises below that, so every fixture here carries the
# warmed window (1h: ema_lookback(50); 15m: ema_lookback(20) + the excluded trigger bar). Only the
# flat/ramp padding grew — slopes and the trigger geometry are unchanged, so the probed indicator
# values in the module docstring still hold (an EMA of a flat series is that series' level, and a
# Wilder ATR seeded on flat 1.0 true ranges is 1.0 at any window length).
_RISING_H1 = _bars(
    [80.0 + index for index in range(H1_WARMUP_BARS)], minutes=60
)  # ema20 > ema50
_FALLING_H1 = _bars(
    [160.0 - index for index in range(H1_WARMUP_BARS)], minutes=60
)  # ema20 < ema50
#: 15m bars the structure detector needs: the trigger-excluded EMA20 window plus the trigger.
_M15_WARMUP_BARS = SPEC.candle_requirements[0].minimum_bars


# Overlays that still GATE this weapon. VOL_SHOCK was demoted to observe-only on 2026-07-21
# (observe/models.OBSERVE_ONLY_OVERLAYS) — it is recorded on the scenario instead of vetoing it,
# so it must be excluded here or this test would assert the very behaviour that was removed.
GATING_OVERLAYS = tuple(
    overlay for overlay in MarketOverlay if overlay not in OBSERVE_ONLY_OVERLAYS
)


def _context(m15, h1, *, regime=MarketRegime.TREND, overlay=None) -> DetectionContext:
    from dataclasses import replace

    snapshot = _snapshot(regime=regime, m15=m15, h1=h1)
    conditions = replace(
        snapshot.market_conditions,
        overlays=frozenset(() if overlay is None else {overlay}),
    )
    snapshot = replace(snapshot, market_conditions=conditions)
    return DetectionContext(snapshot, _book(), activated_spec("A5_htf_day_pullback"), NOW)


def _opinions(m15, h1, *, regime=MarketRegime.TREND, evaluated_at=NOW):
    snapshot = _snapshot(regime=regime, m15=m15, h1=h1)
    return StrategyEvaluator(all_detectors()).evaluate(
        DetectionContext(snapshot, _book(), activated_spec("A5_htf_day_pullback"), evaluated_at),
        situation_hint="htf_day_pullback",
    )


def _candidate(opinions, side: Side):
    return next(item for item in opinions if item.side is side)


def _long_m15():
    # flat 104 base, bar[-2] on the EMA20 mean, trigger closes above prev.high.
    return _bars([104.0] * (_M15_WARMUP_BARS - 1) + [106.0], minutes=15)


def _short_m15():
    return _bars([104.0] * (_M15_WARMUP_BARS - 1) + [102.0], minutes=15)


# ── Structure + trend detectors ──────────────────────────────────────────────


def test_long_structure_emits_body_and_stop_anchors_after_pullback_break() -> None:
    detection = HtfDayPullbackStructureDetector().evaluate(_context(_long_m15(), _RISING_H1))

    assert detection is not None
    assert detection.side is Side.LONG
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.IMPULSE_LEG,
        AnchorKind.PRIOR_STOP,
    )
    assert detection.facts["band_window_excludes_trigger"] is True
    assert detection.facts["pullback_proximity"] == pytest.approx(0.0)
    assert detection.facts["ema20_15m"] == pytest.approx(104.0)
    # legacy SL = min(prev.low, last.low) - 0.5*ATR = 103.5 - 0.5*1.0
    stop = detection.micro_anchors[1]
    assert stop.band.mid == pytest.approx(103.5)
    assert stop.band.low == pytest.approx(103.0)


def test_short_structure_is_the_mirror() -> None:
    detection = HtfDayPullbackStructureDetector().evaluate(_context(_short_m15(), _FALLING_H1))

    assert detection is not None
    assert detection.side is Side.SHORT
    # legacy SL = max(prev.high, last.high) + 0.5*ATR = 104.5 + 0.5*1.0
    stop = detection.micro_anchors[1]
    assert stop.band.mid == pytest.approx(104.5)
    assert stop.band.high == pytest.approx(105.0)


def test_pullback_beyond_tolerance_does_not_fire() -> None:
    # bar[-2] pushed to 108 (proximity far beyond any ATR band around the ~104 EMA20).
    far = _bars([104.0] * (_M15_WARMUP_BARS - 2) + [108.0, 109.0], minutes=15)
    assert HtfDayPullbackStructureDetector().evaluate(_context(far, _RISING_H1)) is None


def test_pullback_zone_is_measured_in_atr_not_in_percent_of_price() -> None:
    # WPN-1 surgery 2. bar[-2]=104.7 sits 0.609% from the ~104.07 EMA20 — inside the
    # legacy fixed 1.00% band, which is why that band was not a filter (replayed live it
    # admitted 98.1% of break bars) — but 0.624 ATR away, outside the 0.5 ATR retrace
    # zone. The closed break of the prior extreme is intact, so the retrace zone is the
    # sole blocker.
    from auto_trade.market_data.indicators import wilder_atr
    from auto_trade.strategies.primitives import ema as _ema

    bars = _bars([104.0] * (_M15_WARMUP_BARS - 2) + [104.7, 106.0], minutes=15)
    prior, trigger = bars[:-1], bars[-1]
    mean = _ema(tuple(bar.close for bar in prior), 20)
    atr = wilder_atr(prior, 14)
    distance = abs(prior[-1].close - mean)
    assert distance / mean < 0.010  # the legacy band would have admitted it
    assert distance > 0.5 * atr  # the ATR retrace zone does not
    assert trigger.close > prior[-1].high  # and the break itself is valid

    assert HtfDayPullbackStructureDetector().evaluate(_context(bars, _RISING_H1)) is None


def test_trigger_that_does_not_break_prior_high_does_not_fire() -> None:
    # trigger close 104.2 < prev.high 104.5 — no closed break of the prior extreme.
    no_break = _bars([104.0] * (_M15_WARMUP_BARS - 1) + [104.2], minutes=15)
    assert HtfDayPullbackStructureDetector().evaluate(_context(no_break, _RISING_H1)) is None


def test_trend_detector_reads_the_1h_ema_bias() -> None:
    up = HtfTrendAlignmentDetector().evaluate(_context(_long_m15(), _RISING_H1))
    down = HtfTrendAlignmentDetector().evaluate(_context(_long_m15(), _FALLING_H1))
    assert up is not None and up.side is Side.LONG
    assert down is not None and down.side is Side.SHORT
    assert up.facts["ema_fast_1h"] > up.facts["ema_slow_1h"]
    assert up.facts["separation_atr"] >= 1.0


def test_ema_ordering_inside_one_hour_of_noise_is_not_a_trend() -> None:
    # WPN-1 surgery 1. The 1h EMA20 IS above the EMA50 (the legacy chain's entire trend
    # test), but the gap is 0.375 of a 1h ATR — a single bar swallows it. Live A5 firings
    # had a median gap of ~0.35 ATR, which is the class this gate removes.
    from auto_trade.market_data.indicators import wilder_atr
    from auto_trade.strategies.primitives import ema as _ema

    closes = [100.0 + 0.05 * index for index in range(H1_WARMUP_BARS)]
    noisy = _bars(
        closes,
        minutes=60,
        lows=[value - 1.0 for value in closes],
        highs=[value + 1.0 for value in closes],
    )
    series = tuple(bar.close for bar in noisy)
    gap = _ema(series, 20) - _ema(series, 50)
    assert gap > 0  # the legacy ordering test passes
    assert gap / wilder_atr(noisy, 14) < 1.0  # the strength floor does not

    assert HtfTrendAlignmentDetector().evaluate(_context(_long_m15(), noisy)) is None


@pytest.mark.parametrize(
    "detector",
    (HtfDayPullbackStructureDetector(), HtfTrendAlignmentDetector()),
)
def test_blocked_overlay_and_unsupported_regime_fail_closed(detector) -> None:
    for overlay in GATING_OVERLAYS:
        assert detector.evaluate(_context(_long_m15(), _RISING_H1, overlay=overlay)) is None
    assert detector.evaluate(_context(_long_m15(), _RISING_H1, regime=MarketRegime.RANGE)) is None


# ── Confluence (both evidence groups required, side must agree) ───────────────


def test_aligned_long_opinion_is_a_candidate_with_both_evidence_groups() -> None:
    opinion = _candidate(_opinions(_long_m15(), _RISING_H1), Side.LONG)

    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert opinion.blueprint_id == "A5_HTF_DAY_PULLBACK_V1"
    assert {item.detector_id for item in opinion.detections} == {
        "a5_pullback_breakout_structure",
        "a5_htf_trend_alignment",
    }


def test_15m_break_against_the_1h_bias_abstains() -> None:
    # 15m breaks long but the 1h EMA bias is bearish → the long side is missing
    # trend evidence and the short side is missing structure evidence.
    opinions = _opinions(_long_m15(), _FALLING_H1)
    long_opinion = _candidate(opinions, Side.LONG)
    assert long_opinion.disposition is OpinionDisposition.ABSTAIN
    assert "missing_required_evidence" in long_opinion.disqualifiers


def test_stale_frame_fails_closed() -> None:
    opinions = _opinions(_long_m15(), _RISING_H1, evaluated_at=NOW + timedelta(hours=2))
    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


# ── Blueprint geometry (04 owns SL/TP) ───────────────────────────────────────


def test_long_blueprint_targets_the_nearest_structure_above_entry() -> None:
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=_long_m15(), h1=_RISING_H1)
    opinion = _candidate(_opinions(_long_m15(), _RISING_H1), Side.LONG)
    result = materialize_scenario(opinion, _book(), snapshot, all_blueprints(), stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    # A5 now plans a conditional 2nd-entry ladder rung (LEG1 + ADD) on the pullback between the
    # break-leg entry and the invalidation boundary; the ADD is a pullback zone below the LEG1 entry.
    assert len(candidate.legs) == 2
    assert candidate.legs[0].role is LegRole.LEG1
    assert candidate.legs[1].role is LegRole.ADD
    assert candidate.legs[1].band.high < candidate.legs[0].band.low  # ADD below entry (LONG pullback)
    assert candidate.invalidation.boundary < candidate.legs[1].band.low  # ADD stays above invalidation
    assert candidate.invalidation.boundary == pytest.approx(103.0)
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.invalidation.noise_buffer == pytest.approx(0.5)  # 0.5*ATR
    assert candidate.legs[0].band.high < candidate.payoff.targets[0].band.low
    assert candidate.payoff.targets[0].anchor_id == "resistance-110"
    assert candidate.legs[0].trigger.timeframe == Timeframe.M15.value


def test_short_blueprint_is_the_geometric_mirror() -> None:
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=_short_m15(), h1=_FALLING_H1)
    opinion = _candidate(_opinions(_short_m15(), _FALLING_H1), Side.SHORT)
    result = materialize_scenario(opinion, _book(), snapshot, all_blueprints(), stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate.invalidation.boundary > candidate.legs[0].band.high
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low
    assert candidate.payoff.targets[0].anchor_id == "support-100"


def test_blueprint_defers_outside_supported_regimes() -> None:
    from auto_trade.setup.blueprint import BlueprintCannotMaterialize

    opinion = _candidate(_opinions(_long_m15(), _RISING_H1), Side.LONG)
    ranging = _snapshot(regime=MarketRegime.RANGE, m15=_long_m15(), h1=_RISING_H1)
    with pytest.raises(BlueprintCannotMaterialize) as exc_info:
        all_blueprints().require("A5_HTF_DAY_PULLBACK_V1").materialize(opinion, _book(), ranging)
    assert "regime" in str(exc_info.value)


# ── Arsenal wiring ───────────────────────────────────────────────────────────


def test_a5_is_a_discovered_active_weapon_with_a_registered_blueprint() -> None:
    registry = assembly().strategy_registry
    assert "A5_htf_day_pullback" in {spec.strategy_id for spec in registry.active_specs}
    spec = registry.require("A5_htf_day_pullback")
    assert spec.detector_ids == (
        "a5_pullback_breakout_structure",
        "a5_htf_trend_alignment",
    )
    assert spec.allowed_regimes == frozenset(
        {MarketRegime.TREND, MarketRegime.TRANSITION}
    )
    blueprint = assembly().blueprint_registry.require_exact(
        "A5_htf_day_pullback", spec.blueprint_id
    )
    assert blueprint.supported_sides == frozenset({Side.LONG, Side.SHORT})
    assert WEAPON.strategy_id == "A5_htf_day_pullback"
    assert SPEC.style == "day"


def test_a5_detectors_declare_factual_anchor_kinds() -> None:
    assert HtfDayPullbackStructureDetector.produced_anchor_kinds == frozenset(
        {"impulse_leg", "prior_stop"}
    )
    assert HtfTrendAlignmentDetector.produced_anchor_kinds == frozenset()


def test_confirmation_key_is_the_closed_reclaim_not_mark_inside():
    """WPN-1 lock (grok S2): pin the trigger confirmation identity to the closed-bar
    reclaim so a revert to ``mark_inside_*`` cannot pass silently (existing fixtures only
    assert timeframe/max_wait)."""
    from auto_trade.entry.trigger import new_closed_reclaim_evaluator
    from auto_trade.strategies.trend_resume.A5_htf_day_pullback import blueprint, evaluators

    assert blueprint._TRIGGER_KEY == (
        "a5_pullback_breakout_limit",
        "new_closed_15m_reclaims_pullback_breakout_leg",
    )
    assert evaluators.TRIGGER_EVALUATORS[blueprint._TRIGGER_KEY] is new_closed_reclaim_evaluator
    assert not any("mark_inside" in key[1] for key in evaluators.TRIGGER_EVALUATORS)


# ── near-miss census (PLAN #24): the blocking guard NAMES itself and states its margin ──────────


def _guard_trace(detector, context):
    from dataclasses import replace

    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def test_a5_threshold_guards_state_how_far_the_frame_was_from_the_dial() -> None:
    """The census says WHICH guard stopped the frame; the margin says HOW FAR it was.

    ``margin`` is the guard's own ratio (measured/threshold for a floor, threshold/measured for a
    cap), so "relax ``a5_pullback_tolerance_atr`` by 20% → how many frames?" is countable instead
    of guessed. A guard with no dial states no ratio.
    """
    from auto_trade.market_data.indicators import wilder_atr
    from auto_trade.strategies.primitives import ema as _ema

    # (a) retrace zone — bar[-2]=104.7 sits 0.624 ATR from the mean against the 0.5 ATR band:
    #     threshold / measured = 0.5 / 0.624 ≈ 0.80, i.e. a 20% wider band would admit it.
    bars = _bars([104.0] * (_M15_WARMUP_BARS - 2) + [104.7, 106.0], minutes=15)
    prior = bars[:-1]
    proximity_atr = abs(prior[-1].close - _ema(tuple(bar.close for bar in prior), 20)) / wilder_atr(
        prior, 14
    )
    structure = _guard_trace(
        HtfDayPullbackStructureDetector(), _context(bars, _RISING_H1)
    )
    detector_id = HtfDayPullbackStructureDetector().detector_id
    assert structure.reason_for(detector_id) == "no_pullback_to_mean"
    assert structure.margin_for(detector_id) == pytest.approx(0.5 / proximity_atr, rel=1e-9)
    assert 0.80 <= structure.margin_for(detector_id) < 0.95

    # (b) a structural comparison (the trigger never broke the prior extreme) has no dial.
    no_break = _bars([104.0] * (_M15_WARMUP_BARS - 1) + [104.2], minutes=15)
    plain = _guard_trace(HtfDayPullbackStructureDetector(), _context(no_break, _RISING_H1))
    assert plain.reason_for(detector_id) == "no_breakout_past_pullback_bar"
    assert plain.margin_for(detector_id) is None

    # (c) the 1h trend-strength floor: the EMA20/50 gap is 0.375 of a 1h ATR against the 1.0 floor,
    #     so measured / threshold == the separation itself and lands in the "<0.50" bin.
    closes = [100.0 + 0.05 * index for index in range(H1_WARMUP_BARS)]
    noisy = _bars(
        closes,
        minutes=60,
        lows=[value - 1.0 for value in closes],
        highs=[value + 1.0 for value in closes],
    )
    series = tuple(bar.close for bar in noisy)
    separation_atr = (_ema(series, 20) - _ema(series, 50)) / wilder_atr(noisy, 14)
    trend = _guard_trace(HtfTrendAlignmentDetector(), _context(_long_m15(), noisy))
    trend_id = HtfTrendAlignmentDetector().detector_id
    assert trend.reason_for(trend_id) == "htf_separation_below_min"
    assert trend.margin_for(trend_id) == pytest.approx(separation_atr, rel=1e-9)
    assert 0.0 < trend.margin_for(trend_id) < 0.50
