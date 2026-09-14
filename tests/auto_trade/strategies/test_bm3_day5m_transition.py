"""BM3_day5m_transition_day — 5m Supertrend flip weapon + Supertrend organ.

Fixture indicator values are probed (session_20260718 slice22) and cross-checked
against a hand computation of the legacy final-band-lock Supertrend:

* Organ: on the 5-bar (period=2, mult=1.0) series the Wilder ATR series is
  [2.0, 2.0, 6.0] and the Supertrend points are (line=105.0, short),
  (line=103.0, long), (line=107.0, short) — a long->short flip on the last bar
  (hand computed below; see test_supertrend_matches_the_hand_computed_final_band_lock).
* Detector: the LONG fixture is a gentle 5m downtrend (108.0 stepping -0.2 to
  100.4 over 39 bars) then a 105.0 up-close that flips the Supertrend short->long;
  the prior 5m ATR10 == 1.0 and the flip Supertrend line == 99.6, so the legacy SL
  min(99.6, 105-0.5) == 99.6 and the upper-half flip leg starts at (99.6+105)/2 ==
  102.3. The SHORT fixture mirrors it (100.4 stepping +0.2 to 108.0 then a 103.0
  down-close), Supertrend line 108.8, SL max(108.8, 103.5) == 108.8, leg high
  (108.8+103)/2 == 105.9. The 1h rising/falling ramps give a 15.0 EMA20/50
  separation vs a 0.75 chop threshold (0.5 * ATR14 1.5), so chop never fires.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    OBSERVE_ONLY_OVERLAYS,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.indicators import build_trend_facts
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.setup.blueprint import BlueprintCannotMaterialize
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import AnchorKind, OpinionDisposition, Side
from auto_trade.strategies.pattern_primitives import SuperTrendPoint, supertrend
from auto_trade.strategies.breakout.BM3_day5m_transition_day.detectors import (
    SupertrendFlipStructureDetector,
    SupertrendFlipVolumeDetector,
)
from auto_trade.strategies.breakout.BM3_day5m_transition_day.manifest import SPEC, WEAPON
from tests.auto_trade.strategies.warmup_support import prepend_flat_history
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _bars, _book, _snapshot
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


# 160 H1 bars: ema() computes on exactly ema_lookback(50) == 150 observations and raises below
# that (strategy/primitives.py:100-118), so the old 60-bar ramps can no longer feed EMA50. The
# +/-1 per-bar ramps still give |ema20 - ema50| == 15.0 and ATR14 == 1.5 — the fixed-window
# truncation makes both depth-independent — so the chop-gate arithmetic below is unchanged.
_RISING_H1 = _bars([80.0 + index for index in range(160)], minutes=60)  # ema20 > ema50
_FALLING_H1 = _bars([240.0 - index for index in range(160)], minutes=60)  # ema20 < ema50
_FLAT_H1 = _bars([100.0] * 160, minutes=60)  # ema20 == ema50 → flat, fail-closed


# Overlays that still GATE this weapon. VOL_SHOCK was demoted to observe-only on 2026-07-21
# (observe/models.OBSERVE_ONLY_OVERLAYS) — it is recorded on the scenario instead of vetoing it,
# so it must be excluded here or this test would assert the very behaviour that was removed.
GATING_OVERLAYS = tuple(
    overlay for overlay in MarketOverlay if overlay not in OBSERVE_ONLY_OVERLAYS
)


def _long_m5(trigger_volume: float = 200.0):
    closes = [108.0 - 0.2 * index for index in range(39)] + [105.0]
    volumes = [100.0] * 39 + [trigger_volume]
    return _bars(closes, minutes=5, volumes=volumes)


def _short_m5(trigger_volume: float = 200.0):
    closes = [100.4 + 0.2 * index for index in range(39)] + [103.0]
    volumes = [100.0] * 39 + [trigger_volume]
    return _bars(closes, minutes=5, volumes=volumes)


def _no_flip_m5():
    # A steady 5m uptrend never flips the Supertrend (trend stays long throughout).
    return _bars([80.0 + index for index in range(40)], minutes=5)


def _spec(**overrides):
    base = activated_spec("BM3_day5m_transition_day")
    if not overrides:
        return base
    return replace(base, parameters={**base.parameters, **overrides})


def _snapshot_5m(*, regime, m5, h1, overlay=None):
    mark = Observed(
        m5[-1].close,
        FieldMeta(
            source="binance_public",
            event_time=NOW,
            received_time=NOW,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    candles = {
        Timeframe.M5: prepend_flat_history(
            m5, SPEC.candle_requirements[0].minimum_bars
        ),
        Timeframe.H1: h1,
    }
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields={"mark": mark},
        candles=candles,
        trend_facts={
            timeframe: build_trend_facts(series, tf=timeframe)
            for timeframe, series in candles.items()
        },
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            regime, frozenset(() if overlay is None else {overlay}), ("fixture",), NOW, 1
        ),
    )


def _context(m5, h1, *, regime=MarketRegime.TRANSITION, overlay=None, spec=None):
    snapshot = _snapshot_5m(regime=regime, m5=m5, h1=h1, overlay=overlay)
    return DetectionContext(snapshot, _book(), spec or _spec(), NOW)


def _opinions(m5, h1, *, regime=MarketRegime.TRANSITION, evaluated_at=NOW):
    snapshot = _snapshot_5m(regime=regime, m5=m5, h1=h1)
    return StrategyEvaluator(all_detectors()).evaluate(
        DetectionContext(snapshot, _book(), _spec(), evaluated_at),
        situation_hint="day5m_transition",
    )


def _candidate(opinions, side: Side):
    return next(item for item in opinions if item.side is side)


# ── Supertrend organ (hand-computed final-band lock) ─────────────────────────


def _ohlc(index: int, open_: float, high: float, low: float, close: float):
    open_time = NOW - timedelta(minutes=5 * (5 - index))
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=5),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=100.0,
    )


def test_supertrend_matches_the_hand_computed_final_band_lock() -> None:
    # 5 bars, period=2, mult=1.0. TRs (bars 1..4) = [2, 2, 2, 10]; Wilder ATR2 series
    # = [2.0, 2.0, 6.0] aligned with bars[2:]. Hand-computed Supertrend:
    #   bar2 hl2=103 -> upper 105 lower 101; bootstrap close 104 < 105 -> SHORT, line=105
    #   bar3 hl2=105 -> upper locks 105 (prev close 104 !> 105) lower 103; close 106 > 105
    #        -> LONG, line=lower=103
    #   bar4 hl2=101 -> upper basic 107 (prev close 106 > 105 -> takes basic 107) lower
    #        locks 103; close 97 < 103 -> SHORT, line=upper=107
    series = (
        _ohlc(0, 100, 101, 99, 100),
        _ohlc(1, 100, 102, 100, 102),
        _ohlc(2, 102, 104, 102, 104),
        _ohlc(3, 104, 106, 104, 106),
        _ohlc(4, 106, 106, 96, 97),
    )
    points = supertrend(series, 2, 1.0)
    assert points == (
        SuperTrendPoint(line=105.0, direction=Side.SHORT),
        SuperTrendPoint(line=103.0, direction=Side.LONG),
        SuperTrendPoint(line=107.0, direction=Side.SHORT),
    )
    assert points[-1].direction is not points[-2].direction  # long -> short flip


def test_supertrend_fail_closed_and_configuration_errors() -> None:
    series = (
        _ohlc(0, 100, 101, 99, 100),
        _ohlc(1, 100, 102, 100, 102),
        _ohlc(2, 102, 104, 102, 104),
    )
    # period + 2 == 4 bars needed for two points; 3 bars -> None (no fabricated point).
    assert supertrend(series, 2, 1.0) is None
    with pytest.raises(ValueError):
        supertrend(series, 1, 1.0)  # period must be >= 2
    with pytest.raises(ValueError):
        supertrend(series, 2, 0.0)  # multiplier must be positive


# ── Structure detector (flip + HTF alignment + chop) ─────────────────────────


def test_long_structure_emits_leg_and_stop_on_a_supertrend_flip() -> None:
    detection = SupertrendFlipStructureDetector().evaluate(_context(_long_m5(), _RISING_H1))

    assert detection is not None
    assert detection.side is Side.LONG
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.IMPULSE_LEG,
        AnchorKind.PRIOR_STOP,
    )
    assert detection.facts["flip_from"] == "short"
    assert detection.facts["timeframe"] == Timeframe.M5.value
    assert detection.facts["supertrend_line"] == pytest.approx(98.76434264882431)
    assert detection.facts["prior_atr_5m"] == pytest.approx(0.9835767967317393)
    # legacy SL = min(ST line 99.6, entry 105 - 0.5*ATR 1.0 = 104.5) = 99.6.
    assert detection.facts["structural_stop"] == pytest.approx(98.76434264882431)
    # upper-half flip leg keeps the entry strictly above the ST-line stop.
    leg, stop = detection.micro_anchors
    assert leg.band.low == pytest.approx(101.88217132441216)
    assert leg.band.high == pytest.approx(105.0)
    assert stop.band.mid == pytest.approx(98.76434264882431)
    assert stop.band.mid < leg.band.low


def test_short_structure_is_the_mirror() -> None:
    detection = SupertrendFlipStructureDetector().evaluate(_context(_short_m5(), _FALLING_H1))

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.facts["flip_from"] == "long"
    assert detection.facts["supertrend_line"] == pytest.approx(109.5556573511757)
    # legacy SL = max(ST line 108.8, entry 103 + 0.5*ATR 1.0 = 103.5) = 108.8.
    assert detection.facts["structural_stop"] == pytest.approx(109.5556573511757)
    leg, stop = detection.micro_anchors
    assert leg.band.high == pytest.approx(106.27782867558784)
    assert stop.band.mid > leg.band.high


def test_no_flip_does_not_fire() -> None:
    # A steady 5m uptrend keeps the Supertrend long the whole way — no flip.
    assert SupertrendFlipStructureDetector().evaluate(
        _context(_no_flip_m5(), _RISING_H1)
    ) is None


def test_flip_against_the_1h_ema_bias_does_not_fire() -> None:
    # A long flip but a bearish 1h EMA bias — the HTF alignment gate blocks it.
    assert SupertrendFlipStructureDetector().evaluate(
        _context(_long_m5(), _FALLING_H1)
    ) is None


def test_flat_1h_ema_fails_closed() -> None:
    # A flat 1h (EMA20 == EMA50) gives no clear bias — V3 fail-closed (legacy
    # fail-open is unreachable under the 1h>=150 candle requirement).
    assert SupertrendFlipStructureDetector().evaluate(
        _context(_long_m5(), _FLAT_H1)
    ) is None


def test_chop_gate_blocks_when_ema_separation_is_below_the_atr_threshold() -> None:
    # Fixture 1h separation == 15.0 vs a 1.5 ATR14; raising the chop threshold to
    # 20.0 (20 * 1.5 = 30 > 15) reproduces the legacy chop suppression.
    chop_spec = _spec(bm3_chop_min_sep_atr=20.0)
    assert SupertrendFlipStructureDetector().evaluate(
        _context(_long_m5(), _RISING_H1, spec=chop_spec)
    ) is None
    # The same setup fires at the default 0.5 threshold (chop gate is the only change).
    assert SupertrendFlipStructureDetector().evaluate(
        _context(_long_m5(), _RISING_H1)
    ) is not None


# ── Volume flow detector (prior-window relative volume) ──────────────────────


def test_flow_requires_prior_window_volume_expansion() -> None:
    strong = SupertrendFlipVolumeDetector().evaluate(_context(_long_m5(200.0), _RISING_H1))
    assert strong is not None
    assert strong.side is Side.LONG
    assert strong.facts["volume_baseline_excludes_trigger"] is True
    assert strong.facts["volume_baseline_statistic"] == "prior_window_mean"
    assert strong.facts["rvol"] == pytest.approx(2.0)

    # 110 < 1.2 * 100 baseline → no expansion.
    assert SupertrendFlipVolumeDetector().evaluate(
        _context(_long_m5(110.0), _RISING_H1)
    ) is None


@pytest.mark.parametrize(
    "detector",
    (SupertrendFlipStructureDetector(), SupertrendFlipVolumeDetector()),
)
def test_blocked_overlay_and_unsupported_regime_fail_closed(detector) -> None:
    for overlay in GATING_OVERLAYS:
        assert detector.evaluate(_context(_long_m5(), _RISING_H1, overlay=overlay)) is None
    # RANGE/UNKNOWN stay fail-closed; TREND is allowed like TRANSITION.
    assert detector.evaluate(_context(_long_m5(), _RISING_H1, regime=MarketRegime.RANGE)) is None
    assert detector.evaluate(_context(_long_m5(), _RISING_H1, regime=MarketRegime.UNKNOWN)) is None
    assert detector.evaluate(_context(_long_m5(), _RISING_H1, regime=MarketRegime.TREND)) is not None


# ── M5 first-class requirement (no legacy 15m silent fallback) ───────────────


def test_missing_5m_series_is_fail_closed_no_15m_fallback() -> None:
    # A snapshot with 1h + 15m but no 5m must not fall back to 15m (legacy
    # day_5m_signal.py:187-191) — the detector and the evaluator both fail closed.
    m15 = _bars([104.0] * 40, minutes=15)
    snapshot = _snapshot(regime=MarketRegime.TRANSITION, m15=m15, h1=_RISING_H1)
    context = DetectionContext(snapshot, _book(), _spec(), NOW)
    assert SupertrendFlipStructureDetector().evaluate(context) is None
    assert SupertrendFlipVolumeDetector().evaluate(context) is None

    opinions = StrategyEvaluator(all_detectors()).evaluate(
        context, situation_hint="day5m_transition"
    )
    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)
    assert "required_candles_insufficient:5m" in _candidate(opinions, Side.LONG).disqualifiers


def test_insufficient_5m_bars_is_fail_closed() -> None:
    short_m5 = _bars([108.0 - 0.2 * index for index in range(30)] + [105.0], minutes=5)
    assert SupertrendFlipStructureDetector().evaluate(_context(short_m5, _RISING_H1)) is None


# ── Confluence + blueprint geometry ──────────────────────────────────────────


def test_long_opinion_requires_flip_and_volume_and_materializes() -> None:
    opinion = _candidate(_opinions(_long_m5(), _RISING_H1), Side.LONG)
    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert opinion.blueprint_id == "BM3_DAY5M_TRANSITION_DAY_V1"
    assert {item.detector_id for item in opinion.detections} == {
        "bm3_supertrend_flip_structure",
        "bm3_flip_volume_expansion",
    }

    snapshot = _snapshot_5m(regime=MarketRegime.TRANSITION, m5=_long_m5(), h1=_RISING_H1)
    result = materialize_scenario(opinion, _book(), snapshot, all_blueprints(), stop_policy=_NO_STOP_GATE)
    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate.invalidation.boundary == pytest.approx(98.76434264882431)
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.invalidation.noise_buffer == 0.0
    assert candidate.legs[0].band.high < candidate.payoff.targets[0].band.low
    assert candidate.payoff.targets[0].anchor_id == "resistance-110"
    assert candidate.legs[0].trigger.timeframe == Timeframe.M5.value


def test_weak_volume_flip_abstains() -> None:
    opinion = _candidate(_opinions(_long_m5(110.0), _RISING_H1), Side.LONG)
    assert opinion.disposition is OpinionDisposition.ABSTAIN
    assert "missing_required_evidence" in opinion.disqualifiers


def test_short_blueprint_is_the_geometric_mirror() -> None:
    opinion = _candidate(_opinions(_short_m5(), _FALLING_H1), Side.SHORT)
    snapshot = _snapshot_5m(regime=MarketRegime.TRANSITION, m5=_short_m5(), h1=_FALLING_H1)
    result = materialize_scenario(opinion, _book(), snapshot, all_blueprints(), stop_policy=_NO_STOP_GATE)
    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate.invalidation.boundary == pytest.approx(109.5556573511757)
    assert candidate.invalidation.boundary > candidate.legs[0].band.high
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low
    assert candidate.payoff.targets[0].anchor_id == "support-100"


def test_blueprint_defers_outside_supported_regimes() -> None:
    opinion = _candidate(_opinions(_long_m5(), _RISING_H1), Side.LONG)
    ranging = _snapshot_5m(regime=MarketRegime.RANGE, m5=_long_m5(), h1=_RISING_H1)
    with pytest.raises(BlueprintCannotMaterialize) as exc_info:
        all_blueprints().require("BM3_DAY5M_TRANSITION_DAY_V1").materialize(
            opinion, _book(), ranging
        )
    assert "regime" in str(exc_info.value)


def test_stale_frame_fails_closed() -> None:
    opinions = _opinions(_long_m5(), _RISING_H1, evaluated_at=NOW + timedelta(hours=2))
    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


# ── Arsenal wiring ───────────────────────────────────────────────────────────


def test_bm3_is_a_discovered_active_weapon_with_a_registered_blueprint() -> None:
    registry = assembly().strategy_registry
    # 2026-09-05 로스터: 관측 전용(PASSIVE_OBSERVE) — 탐지·원장은 남고 진입 후보만 안 만든다.
    assert "BM3_day5m_transition_day" in {spec.strategy_id for spec in registry.active_specs}
    assert "BM3_day5m_transition_day" in {spec.strategy_id for spec in registry.passive_specs}
    spec = registry.require("BM3_day5m_transition_day")
    assert spec.detector_ids == (
        "bm3_supertrend_flip_structure",
        "bm3_flip_volume_expansion",
    )
    assert spec.allowed_regimes == frozenset(
        {MarketRegime.TREND, MarketRegime.TRANSITION}
    )
    assert {req.timeframe for req in spec.candle_requirements} == {Timeframe.M5, Timeframe.H1}
    blueprint = assembly().blueprint_registry.require_exact(
        "BM3_day5m_transition_day", spec.blueprint_id
    )
    assert blueprint.supported_sides == frozenset({Side.LONG, Side.SHORT})
    assert WEAPON.strategy_id == "BM3_day5m_transition_day"
    assert SPEC.style == "day"


def test_bm3_detectors_declare_factual_anchor_kinds() -> None:
    assert SupertrendFlipStructureDetector.produced_anchor_kinds == frozenset(
        {"impulse_leg", "prior_stop"}
    )
    assert SupertrendFlipVolumeDetector.produced_anchor_kinds == frozenset()


# ── near-miss census (2026-09-06): each stand-down names the guard that stopped it ─────────────


def _guard_trace(detector, context):
    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(detector, context) -> str | None:
    return _guard_trace(detector, context).reason_for(detector.detector_id)


def test_bm3_names_the_guard_that_stopped_it() -> None:
    """BM3 stood down thousands of frames a day as ``uninstrumented``: the flip premise, the 1h
    bias, the chop band and the volume expansion are now separable in the daily census."""
    structure, volume = SupertrendFlipStructureDetector(), SupertrendFlipVolumeDetector()

    # the setup premise — a steady 5m uptrend never flips the Supertrend
    assert _guard(structure, _context(_no_flip_m5(), _RISING_H1)) == "no_supertrend_flip"
    # the HTF gates, told apart: bias against the flip vs no bias at all vs a chop-narrow bias
    assert _guard(structure, _context(_long_m5(), _FALLING_H1)) == "h1_trend_against"
    assert _guard(structure, _context(_long_m5(), _FLAT_H1)) == "htf_flat"
    assert (
        _guard(
            structure,
            _context(_long_m5(), _RISING_H1, spec=_spec(bm3_chop_min_sep_atr=20.0)),
        )
        == "htf_separation_below_min"
    )
    # the flow detector's own threshold (110 < 1.2 x the 100 baseline)
    assert (
        _guard(volume, _context(_long_m5(110.0), _RISING_H1)) == "volume_expansion_below_min"
    )
    assert (
        _guard(structure, _context(_long_m5(), _RISING_H1, overlay=MarketOverlay.CONTAGION))
        == "blocked_overlay"
    )

    # FIRST reason wins: the flip premise is judged before the 1h bias is read
    assert _guard(structure, _context(_no_flip_m5(), _FALLING_H1)) == "no_supertrend_flip"


# ── near-miss margin (PLAN #24): a threshold guard also records its distance to the dial ───────


def test_bm3_reports_how_far_the_volume_expansion_was_from_the_dial() -> None:
    """A count of ``volume_expansion_below_min`` cannot say whether the flips were starved of
    volume or one tick short of the 1.2x dial; the ratio can, and it is what a dial change is
    argued from instead of intuition.

    Hand-computed: the 39 prior 5m bars all carry volume 100.0, so the prior-window mean is 100.0
    and the floor is ``1.2 x 100 = 120``. A 110.0 trigger sits at 110/120 = 0.916... and a 60.0 one
    at exactly 0.50.
    """
    volume = SupertrendFlipVolumeDetector()
    near = _guard_trace(volume, _context(_long_m5(110.0), _RISING_H1))
    far = _guard_trace(volume, _context(_long_m5(60.0), _RISING_H1))

    assert near.reason_for(volume.detector_id) == "volume_expansion_below_min"
    assert far.reason_for(volume.detector_id) == "volume_expansion_below_min"
    assert near.margin_for(volume.detector_id) == pytest.approx(110.0 / 120.0)
    assert far.margin_for(volume.detector_id) == pytest.approx(0.50)

    # the chop band is a dial too — the 1h EMA separation against ``chop_min_sep_atr x ATR``
    structure = SupertrendFlipStructureDetector()
    chop = _guard_trace(
        structure,
        _context(_long_m5(), _RISING_H1, spec=_spec(bm3_chop_min_sep_atr=20.0)),
    )
    assert chop.reason_for(structure.detector_id) == "htf_separation_below_min"
    assert 0.0 < chop.margin_for(structure.detector_id) < 1.0

    # the missing flip is the absence of a setup, not a threshold miss
    absent = _guard_trace(structure, _context(_no_flip_m5(), _RISING_H1))
    assert absent.reason_for(structure.detector_id) == "no_supertrend_flip"
    assert absent.margin_for(structure.detector_id) is None


def test_bm3_volume_gate_is_judged_before_the_strength_dials_are_read() -> None:
    """Codex S08 review (S2): same contract as BM2 — the shared VOLUME_FLOW organ reads the
    strength dials only after the volume floor, so a 110 < 1.2 x 100 frame abstains even when
    ``bm3_flow_strength_base`` is out of range, and the dial is refused once the gate passes."""
    from auto_trade.strategies.detector import DetectorConfigurationError

    volume = SupertrendFlipVolumeDetector()
    bad_dial = _spec(bm3_flow_strength_base=0.0)
    assert (
        _guard(volume, _context(_long_m5(110.0), _RISING_H1, spec=bad_dial))
        == "volume_expansion_below_min"
    )
    with pytest.raises(DetectorConfigurationError):
        volume.evaluate(_context(_long_m5(), _RISING_H1, spec=bad_dial))
