"""A6_breakdown_short_swing — dead-cat breakdown short weapon + its two organs.

Fixture indicator values are probed (this slice) and annotated inline. The firing
15m base is a flat ±0.5 oscillation (keeps Wilder RSI(14) mid-range ~47, not the
oversold <30 floor) whose bar[-2] sits on the trigger-included 15m EMA20 and whose
trigger closes just below it; the 1h/4h fixtures are gentle declines so the 1h
downtrend and non-bullish-4h gates pass. H4 is a first-class requirement: with no
4h candles the requirement gate emits ``required_candles_insufficient:4h`` and the
detector fails closed (Stage 3 wires the producer).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.structure.models import LevelRole
from auto_trade.setup.models import LegRole
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.indicators import build_trend_facts
from auto_trade.market_data.models import (
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    OBSERVE_ONLY_OVERLAYS,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.market_data.sources.binance_rest import SOURCE_NAME
from auto_trade.setup.blueprint import BlueprintCannotMaterialize
from auto_trade.setup.structure_location import StructureLocationPolicy
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import AnchorKind, EvidenceGroup, OpinionDisposition, Side
from auto_trade.strategies.pattern_primitives import (
    classify_approach_character,
    short_bounce_vol_state,
    wilder_rsi,
)
from auto_trade.strategies.primitives import ema, ema_lookback
from auto_trade.strategies.requirements import requirement_disqualifiers
from auto_trade.strategies.trend_resume.A6_breakdown_short_swing.blueprint import BreakdownShortSwingBlueprint
from auto_trade.strategies.trend_resume.A6_breakdown_short_swing.detectors import (
    BreakdownShortStructureDetector,
    BreakoutLongStructureDetector,
)
from auto_trade.strategies.trend_resume.A6_breakdown_short_swing.manifest import SPEC, WEAPON
from tests.auto_trade.strategies.warmup_support import prepend_flat_history
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _bars, _book, _level
from tests.auto_trade.weapon_fixtures import all_blueprints, all_detectors, assembly

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


# U12: 이 테스트의 주제는 **이 무기의 스톱/목표 산술**이지 진입 위치 게이트가 아니다.
# 픽스처 레벨 밴드는 가격의 2% 폭이라(``test_pilot_detectors._level`` docstring 이 스스로
# 인정하는 미산출 기하) 진입이 늘 지지 밴드 **안**에 들어가고, 게이트는 그것을 정확히
# 구조 충돌로 읽는다. 게이트 자체의 거동은 ``test_structure_location_gate.py`` 가 실좌표로
# 검증한다 — 여기서는 명시적으로 끄고 기하만 본다(조용한 우회가 아니라 선언된 비활성).
_NO_STRUCTURE_GATE = StructureLocationPolicy(room_floor_multiple=0.0)


_CROWDED_FUNDING = 0.0005  # a6_funding_crowded_rate — a LABEL boundary since 2026-09-05
_SL_MULT = 1.50  # tier_thresholds.yaml:59,105 btc.{scalp,swing}.neutral.atr_sl_mult
_STRUCTURE_BUFFER = 0.25  # a6_structure_stop_buffer_atr (= a6_ema_touch_atr)


def _stop_candidates(detection):
    """The two stop prices the detector combines, recomputed from its own facts."""
    atr = detection.facts["atr_15m"]
    atr_stop = detection.facts["ema20_15m"] + _SL_MULT * atr
    structural = detection.facts["prior_bar_high"] + _STRUCTURE_BUFFER * atr
    return atr_stop, structural


# ── Fixtures ─────────────────────────────────────────────────────────────────
# Overlays that still GATE this weapon. VOL_SHOCK was demoted to observe-only on 2026-07-21
# (observe/models.OBSERVE_ONLY_OVERLAYS) — it is recorded on the scenario instead of vetoing it,
# so it must be excluded here or this test would assert the very behaviour that was removed.
GATING_OVERLAYS = tuple(
    overlay for overlay in MarketOverlay if overlay not in OBSERVE_ONLY_OVERLAYS
)


def _osc_base() -> list[float]:
    # ±0.5 oscillation keeps Wilder RSI(14) mid-range while the EMA20 stays ~100.
    # EMA warm-up contract (2026-08-01): ema(period) now consumes exactly 3x period bars,
    # so the 15m EMA20 needs 60 — the negative start prepends 10 warm-up bars while leaving
    # the analysed 50-bar window (ATR/RSI/bounce/volume) byte-identical to the old fixture.
    return [100.0 + (0.5 if i % 2 else -0.5) for i in range(-10, 45)]


# WPN-1 (2026-07-27) reshaped every firing fixture. The old ones had bar[-2] closing
# ABOVE the 15m EMA20 (100.0 vs ~99.88) and no bounce leg at all — they passed only
# because the legacy gate was an undirected abs() proximity with no bounce premise. The
# firing shape now has to be an actual dead cat: a dip (98.5 -> 97.8), a rally back into
# the mean (99.0 -> 99.5, whose high 100.0 touches the ~99.52 EMA20), a close back UNDER
# the mean, and then the breakdown bar. Probed on this fixture: ATR14(prior) 1.459,
# EMA20 99.517, bounce leg 1.85 ATR, RSI 47.6, vol_pct -14.1%.
_DECAYING_VOLUMES = [100.0] * 55 + [100.0, 100.0, 70.0, 70.0, 70.0]


def _m15_fire():
    return _bars(
        _osc_base() + [98.5, 97.8, 99.0, 99.5, 99.0],
        minutes=15,
        volumes=_DECAYING_VOLUMES,
    )


def _m15_pullback_far():
    # bar[-2]=96.0 is under the mean and its high still reaches it, but the close sits
    # ~2.9 (>1.0 ATR) below the ~98.88 EMA20: a straight collapse, not a rejection at
    # the mean. This is the WPN-1 ATR body bound, replacing the old fixed 1.00% band.
    return _bars(
        _osc_base() + [98.5, 97.8, 99.0, 96.0, 95.5],
        minutes=15,
        volumes=_DECAYING_VOLUMES,
    )


def _m15_bounce_above_mean():
    # WPN-1: bar[-2]=100.6 closes ABOVE the ~99.61 EMA20 — the bounce was never rejected
    # there, so the dead-cat premise is absent. Every other gate in the chain passes,
    # which makes this the isolated test of the "from below" direction the legacy abs()
    # threw away (and the shape the old _m15_fire fixture actually had).
    return _bars(
        _osc_base() + [98.5, 97.8, 99.0, 100.6, 99.0],
        minutes=15,
        volumes=_DECAYING_VOLUMES,
    )


def _m15_no_bounce():
    # WPN-1: a quiet monotone grind down into the mean — bar[-2] closes just under the
    # EMA20 and its high touches it, but there is no rally leg at all (probed 0.019 ATR
    # << the 1.0 ATR existence bar), so there is no dead cat to reject. Every other gate
    # in the chain passes (probed EMA20 99.95, ATR 4.14, RSI 50.0, vol_pct -14.1%), so
    # the bounce premise is the sole blocker. (The leg was 0.024 ATR before the EMA
    # warm-up bars were prepended: the old first bar's open is now a real prior close,
    # which widens that one bar's true range and so the window's Wilder ATR.)
    #
    # The wide-wicked head is load-bearing, not decoration: with the default ±0.5 wicks
    # the leg (bar[-2].high - recent swing low) always carries +2 wicks while the ATR is
    # ~2 wicks, so leg/ATR can never drop below 1 and the gate could not be exercised.
    # A volatile head keeps Wilder ATR14 elevated while the quiet tail supplies a bounce
    # leg near zero.
    # Negative start = 10 prepended warm-up bars for the 60-bar EMA20 window; the analysed
    # last 50 bars are byte-identical to the pre-warm-up fixture.
    head = [100.0 + (3.0 if i % 2 else -3.0) for i in range(-10, 38)]
    tail = [100.0 - 0.02 * i for i in range(12)]
    return _bars(
        head + tail,
        minutes=15,
        volumes=_DECAYING_VOLUMES,
        lows=[value - 3.0 for value in head] + [value - 0.05 for value in tail],
        highs=[value + 3.0 for value in head] + [value + 0.05 for value in tail],
    )


def _m15_structural_stop():
    # 2026-09-05 게이트 감사: the rejection bar leaves a long UPPER WICK — it rallies well
    # past the 15m EMA20 before closing back under it — so the coordinate that actually
    # invalidates the thesis (that wick's extreme + 0.25 ATR) sits BEYOND the 1.50*ATR
    # buffer. This is exactly the class the ATR-only stop armed too tight: the stop sat
    # inside the very bounce whose rejection IS the thesis. Only the one high differs from
    # `_m15_fire`; every other gate in the chain sees the identical series.
    closes = _osc_base() + [98.5, 97.8, 99.0, 99.5, 99.0]
    highs = [value + 0.5 for value in closes]
    highs[-2] = 102.0  # the rejection wick
    return _bars(closes, minutes=15, volumes=_DECAYING_VOLUMES, highs=highs)


def _m15_no_breakdown():
    # trigger 100.8 closes above the EMA20 — no closed breakdown.
    return _bars(
        _osc_base() + [98.5, 97.8, 99.0, 99.5, 100.8],
        minutes=15,
        volumes=_DECAYING_VOLUMES,
    )


def _m15_deep_break():
    # Deep dead-cat breakdown (grok's reproduction) on the WPN-1 firing shape: bar[-2]
    # closes 99.0 under the ~99.09 EMA20 after touching it, and the trigger 95.0 breaks
    # ~2.8 ATR below. Under the old trigger-close stop anchor this pushed the stop
    # (95.0 + 1.50*ATR) at/below entry.high (the EMA20), so the blueprint silently
    # rejected the strongest breakdown class (a6_short_stop_invalid).
    return _bars(
        _osc_base() + [98.5, 97.8, 99.0, 99.0, 95.0],
        minutes=15,
        volumes=_DECAYING_VOLUMES,
    )


def _m15_rsi_block():
    # Enough 15m bars for the M15 candle requirement (the old 47-bar fixture
    # blocked on required_candles_insufficient:15m before the RSI gate ever ran). A
    # steady decline with a shallow dead-cat: bar[-2]=97.0 on the ~97.21 EMA20
    # (probed proximity ~0.22%), trigger 96.2 breaks below, but Wilder RSI(14) ~28.6
    # < 30 floor — so the RSI gate is the genuine blocker.
    # The negative start prepends the 10 warm-up bars the 60-bar EMA20 window needs; the
    # analysed 50-bar tail (and so the probed RSI) is unchanged.
    return _bars([104.0 - 0.18 * i for i in range(-10, 47)] + [96.6, 97.0, 96.2], minutes=15)


def _m15_setup_block():
    # A deep dip then a benign descending tail: bar[-2] on the EMA20, trigger 99.3
    # below it, RSI ~47, but the bounce carries high recent volume (vol_pct ~+72% >
    # -10% -> not healthy) and the trigger candle is not a bearish reversal pattern.
    # 50 flat head bars (was 40) = the 10 warm-up bars the 60-bar EMA20 window needs; the
    # analysed 50-bar tail is unchanged.
    closes = [100.0] * 50 + [100.0, 99.0, 96.0, 98.6, 99.6, 99.7, 99.6, 99.5, 99.4, 99.3]
    return _bars(
        closes,
        minutes=15,
        volumes=[100.0] * 55 + [100.0, 100.0, 300.0, 320.0, 310.0],
        lows=[c - 0.2 for c in closes],
        highs=[c + 0.2 for c in closes],
    )


# EMA warm-up contract (2026-08-01): the 1h EMA20 obliges 60 bars and the 4h EMA50 obliges
# 150, so both series start earlier (negative range start). Every fixture keeps its old
# closing value at every non-prepended index, so the trend each one asserts is unchanged.
def _h1_down():
    return _bars([110.0 - 0.3 * i for i in range(-10, 50)], minutes=60)  # last close << EMA20


def _h1_up():
    return _bars([80.0 + 0.3 * i for i in range(-10, 50)], minutes=60)  # last close > EMA20


def _h4_bear():
    return _bars([120.0 - 0.5 * i for i in range(-100, 50)], minutes=240)  # EMA20 < EMA50


def _h4_bull_block():
    # Rising 4h where the 15m trigger (99.3) sits above the 4h EMA20 (~97.9) and
    # EMA20 > EMA50 — the clear-uptrend block.
    return _bars([90.0 + 0.2 * i for i in range(-100, 50)], minutes=240)


def _observed(value, *, source=SOURCE_NAME, quality=FieldQuality.VALID, age=0.0):
    return Observed(
        value,
        FieldMeta(
            source=source,
            event_time=NOW - timedelta(seconds=age),
            received_time=NOW - timedelta(seconds=age),
            received_monotonic=1.0,
            sequence=None,
            quality=quality,
        ),
    )


def _snapshot(
    *,
    m15=None,
    h1=None,
    h4=_h4_bear,
    funding=0.0003,
    regime=MarketRegime.TREND,
    overlay=None,
    fields=None,
    drop_h4=False,
):
    m15 = m15() if m15 is not None else _m15_fire()
    h1 = h1() if h1 is not None else _h1_down()
    m15_requirement = next(
        item.minimum_bars for item in SPEC.candle_requirements if item.timeframe is Timeframe.M15
    )
    candles = {
        Timeframe.M15: prepend_flat_history(m15, m15_requirement),
        Timeframe.H1: h1,
    }
    if not drop_h4:
        candles[Timeframe.H4] = h4()
    if fields is None:
        fields = {
            "mark": _observed(m15[-1].close, source="binance_public"),
            "funding_rate": _observed(funding),
        }
    overlays = frozenset() if overlay is None else frozenset({overlay})
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields=fields,
        candles=candles,
        trend_facts={
            timeframe: build_trend_facts(series, tf=timeframe)
            for timeframe, series in candles.items()
        },
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(regime, overlays, ("fixture",), NOW, 1),
    )


def _h4_ema_pair(bars):
    closes = tuple(bar.close for bar in bars)
    return ema(closes, 20), ema(closes, 50)


def _context(snapshot):
    return DetectionContext(snapshot, _book(), SPEC, NOW)


def _reflect_snapshot(snapshot, axis=200.0):
    candles = {
        timeframe: tuple(
            replace(
                bar,
                open=axis - bar.open,
                high=axis - bar.low,
                low=axis - bar.high,
                close=axis - bar.close,
            )
            for bar in series
        )
        for timeframe, series in snapshot.candles.items()
    }
    fields = dict(snapshot.fields)
    fields["mark"] = replace(fields["mark"], value=axis - float(fields["mark"].value))
    return replace(
        snapshot,
        candles=candles,
        fields=fields,
        trend_facts={
            timeframe: build_trend_facts(series, tf=timeframe)
            for timeframe, series in candles.items()
        },
    )


def _detect(**kwargs):
    return BreakdownShortStructureDetector().evaluate(_context(_snapshot(**kwargs)))


def _evaluate_with(detector, snapshot):
    return StrategyEvaluator(
        {
            "a6_breakdown_short_structure": detector,
            "a6_breakout_long_structure": BreakoutLongStructureDetector(),
        }
    ).evaluate(
        DetectionContext(snapshot, _book(), SPEC, NOW),
        situation_hint="breakdown_short",
    )


@dataclass
class _Probe:
    detector_id: str = "a6_breakdown_short_structure"
    strategy_id: str = "A6_breakdown_short_swing"
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE
    calls: int = 0

    def evaluate(self, context):
        self.calls += 1
        return None


# ── Organ 1: approach-character classification ───────────────────────────────
def _org_bars(closes, *, volumes=None, warm=True):
    bars = _bars(closes, minutes=15, volumes=volumes)
    return prepend_flat_history(bars, 140) if warm else bars


def _wiggling(count: int) -> list[float]:
    """Minimal non-flat closes: the organ needs SOME dispersion to read an RSI at all.

    P9 (2026-09-05): a perfectly flat window is now an RSI ABSTAIN (0/0 is undefined, not
    "maximum overbought"), so a window-length probe must not be flat or it would measure the
    new abstain instead of the 140-bar floor it exists to lock."""
    return [100.0 + 0.1 * (index % 2) for index in range(count)]


def test_approach_organ_needs_the_minimum_window() -> None:
    assert classify_approach_character(_org_bars(_wiggling(139), warm=False), Side.SHORT) is None
    assert classify_approach_character(_org_bars(_wiggling(140), warm=False), Side.SHORT) is not None


def test_approach_organ_abstains_on_a_flat_window_even_at_full_length() -> None:
    # P9: 140봉이 있어도 종가가 전혀 움직이지 않으면 RSI 판독이 없다 → 성격 판정도 없다.
    # 구 코드는 이 창에서 RSI=100(최대 과매수)을 받아 panic/orderly 분기를 태웠다.
    assert classify_approach_character(_org_bars([100.0] * 140, warm=False), Side.SHORT) is None


def test_approach_organ_flags_a_panic_support_capitulation_as_aligned_for_a_short() -> None:
    # Sharp fall (~-4%/6bar), RSI 0 < 30, last-bar volume 2.5x -> support panic that
    # predicts a break down: a short is *aligned* (the capitulation short is kept).
    ac = classify_approach_character(
        _org_bars([100.0 - 0.6 * i for i in range(24)], volumes=[100.0] * 23 + [250.0]),
        Side.SHORT,
    )
    assert ac.character == "panic"
    assert ac.approaching == "support"
    assert ac.thesis_aligned is True


def test_approach_organ_flags_a_panic_resistance_breakout_as_misaligned_for_a_short() -> None:
    # Sharp rally (~+4%/6bar), RSI 100 >= 70, last-bar volume 2.5x -> resistance panic
    # predicting a break up: a short is *misaligned* (the exact predicate the A6
    # orderly gate blocks) while a long agrees.
    rally = _org_bars([90.0 + 0.7 * i for i in range(24)], volumes=[100.0] * 23 + [250.0])
    short = classify_approach_character(rally, Side.SHORT)
    long = classify_approach_character(rally, Side.LONG)
    assert short.character == "panic" and short.approaching == "resistance"
    assert short.thesis_aligned is False
    assert long.thesis_aligned is True


def test_approach_organ_volume_ratio_keeps_zero_volume_bars_in_the_mean() -> None:
    # The denominator is the plain mean of the 20 pre-trigger bars (zero-volume bars
    # kept): a single zero-volume bar halves a 2-bar-equivalent mean, unlike the
    # zero-dropping prior_window_mean_volume. Probe: 19 bars of volume 100 and one 0
    # give mean 95, so a last-bar volume of 190 reads as ratio 2.0.
    volumes = [100.0] * 19 + [0.0] + [190.0]  # last is the trigger bar
    # Closes wiggle by 0.1 only so the RSI organ has dispersion to read (P9: a flat window
    # abstains); the volume denominator this probe measures is untouched by the price path.
    ac = classify_approach_character(_org_bars(_wiggling(21), volumes=volumes), Side.SHORT)
    assert ac.vol_ratio == pytest.approx(190.0 / 95.0)


# ── Organ 2: short dead-cat volume-decay judgment ────────────────────────────
def test_vol_decay_organ_needs_ten_bars() -> None:
    assert short_bounce_vol_state(_org_bars([100.0] * 9, warm=False), 100.0) is None
    assert short_bounce_vol_state(_org_bars([100.0] * 10), 100.0) is not None


def test_vol_decay_bounce_is_healthy_only_when_volume_decays() -> None:
    # A bounce (price 2%+ above the 10-bar low) on decayed volume is a healthy
    # dead-cat; the same bounce on rising volume is not.
    closes = [100.0] * 18 + [96.0, 100.5]
    # avg5 vs avg20: decayed to 70 (vol_pct ~-24% <= -10%) vs surged to 300 (+100%).
    decay = short_bounce_vol_state(
        _org_bars(closes, volumes=[100.0] * 15 + [70.0] * 5), 100.5
    )
    rising = short_bounce_vol_state(
        _org_bars(closes, volumes=[100.0] * 15 + [300.0] * 5), 100.5
    )
    assert decay.bouncing is True and decay.healthy is True
    assert rising.bouncing is True and rising.healthy is False


def test_vol_decay_non_bounce_is_unconditionally_healthy() -> None:
    state = short_bounce_vol_state(_org_bars([100.0 - 0.4 * i for i in range(22)]), 91.0)
    assert state.bouncing is False and state.healthy is True


# ── Detector gate chain ──────────────────────────────────────────────────────
def test_dead_cat_breakdown_fires_a_short_structure_detection() -> None:
    detection = _detect()

    assert detection is not None
    assert detection.side is Side.SHORT
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.IMPULSE_LEG,
        AnchorKind.PRIOR_STOP,
    )
    leg = detection.micro_anchors[0]
    stop = detection.micro_anchors[1]
    # Full break leg: trigger close -> rejected EMA20 (not the BM3 upper half).
    assert leg.band.low == pytest.approx(detection.facts["trigger_close"])
    assert leg.band.high == pytest.approx(detection.facts["ema20_15m"])
    # Breakdown stop = the FARTHER of the re-anchored ATR buffer (rejected EMA20 = the
    # broken level = entry.high, + 1.50 * prior-window ATR) and the structural line (the
    # rejected bounce high + 0.25 ATR). On this fixture the ATR buffer is the farther of
    # the two, so it is the hard boundary and the structural line is the judgment edge.
    atr_stop, structural = _stop_candidates(detection)
    assert atr_stop > structural  # the shallow-wick class
    assert stop.band.high == pytest.approx(atr_stop)
    assert stop.band.mid == pytest.approx(structural)
    assert detection.facts["stop_price"] == pytest.approx(atr_stop)
    assert detection.facts["stop_is_structural"] is False
    assert detection.facts["prior_window_excludes_trigger"] is True


def test_stop_takes_the_rejected_bounce_extreme_when_it_sits_beyond_the_atr_buffer() -> None:
    # 2026-09-05 게이트 감사: the stop is the FARTHER of the ATR buffer and the structural
    # coordinate. On a long rejection wick the structure binds — under the ATR-only stop
    # this position was armed to be knocked out INSIDE the very bounce whose rejection is
    # the thesis, by a move that had not yet contradicted anything.
    detection = _detect(m15=_m15_structural_stop)

    assert detection is not None
    atr_stop, structural = _stop_candidates(detection)
    assert structural > atr_stop  # the fixture's whole point
    stop = detection.micro_anchors[1]
    assert stop.band.high == pytest.approx(structural)
    assert detection.facts["stop_price"] == pytest.approx(structural)
    assert detection.facts["stop_is_structural"] is True
    # The legacy ATR distance is a FLOOR: the structure only ever widens the stop.
    assert stop.band.high >= atr_stop


def test_structural_stop_materializes_with_a_zero_noise_buffer() -> None:
    # When the structure IS the boundary the judgment line and the hard line coincide, so
    # the noise buffer is 0 — admitted here (unlike A5, whose cushion must exist) because
    # that is the strongest case, not a malformed one.
    snapshot = _snapshot(m15=_m15_structural_stop)
    detection = BreakdownShortStructureDetector().evaluate(_context(snapshot))
    result = _materialize(detection, snapshot)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    _atr_stop, structural = _stop_candidates(detection)
    assert candidate.invalidation.boundary == pytest.approx(structural)
    assert candidate.invalidation.noise_buffer == pytest.approx(0.0)
    assert candidate.invalidation.boundary > candidate.legs[0].band.high


def test_h4_requirement_fails_closed_when_the_producer_is_absent() -> None:
    # Detector: no 4h candles -> the candle read returns None (no silent fallback).
    assert BreakdownShortStructureDetector().evaluate(
        _context(_snapshot(drop_h4=True))
    ) is None
    # Requirement gate: the declared H4 requirement is reported explicitly.
    reasons = requirement_disqualifiers(_context(_snapshot(drop_h4=True)))
    assert "required_candles_insufficient:4h" in reasons


def test_overheated_long_funding_no_longer_blocks_the_short() -> None:
    # 2026-09-05 게이트 감사: the legacy gate killed the SHORT above the threshold. A
    # crowded long side is the short's fuel AND pays it to hold, so the block fired in
    # precisely the state the thesis wants. Blocking is now 0 at every magnitude.
    for funding in (_CROWDED_FUNDING, _CROWDED_FUNDING + 1e-6, _CROWDED_FUNDING * 20.0):
        detection = _detect(funding=funding)
        assert detection is not None, funding
        assert detection.side is Side.SHORT


def test_funding_is_recorded_as_evidence_on_both_sides() -> None:
    # Demotion, not reversal: the reading is kept in full (raw rate, crowd label, and
    # whether the carry pays this side) so realised R can be split by funding sign later.
    crowded = _detect(funding=_CROWDED_FUNDING * 20.0)
    assert crowded.facts["funding_rate"] == pytest.approx(_CROWDED_FUNDING * 20.0)
    assert crowded.facts["funding_crowded_rate"] == pytest.approx(_CROWDED_FUNDING)
    assert crowded.facts["funding_crowd"] == "long_crowded"
    assert crowded.facts["funding_carry_favors_side"] is True  # longs pay this short

    balanced = _detect(funding=0.0)
    assert balanced.facts["funding_crowd"] == "balanced"
    assert balanced.facts["funding_carry_favors_side"] is False

    inverted = _detect(funding=-_CROWDED_FUNDING * 20.0)
    assert inverted.facts["funding_crowd"] == "short_crowded"
    assert inverted.facts["funding_carry_favors_side"] is False


def test_funding_evidence_is_symmetric_across_the_two_sides() -> None:
    # The legacy asymmetry (a gate on SHORT, nothing on LONG) is gone: both detectors
    # record the same three reads, with the carry direction mirrored.
    short = BreakdownShortStructureDetector().evaluate(
        _context(_snapshot(funding=_CROWDED_FUNDING * 20.0))
    )
    long = BreakoutLongStructureDetector().evaluate(
        _context(_reflect_snapshot(_snapshot(funding=_CROWDED_FUNDING * 20.0)))
    )

    assert short is not None and long is not None
    for detection in (short, long):
        assert detection.facts["funding_crowd"] == "long_crowded"
    assert short.facts["funding_carry_favors_side"] is True
    assert long.facts["funding_carry_favors_side"] is False


def test_one_hour_uptrend_blocks_the_breakdown_short() -> None:
    assert _detect(h1=_h1_up) is None


def test_pullback_beyond_tolerance_does_not_fire() -> None:
    # WPN-1: the tolerance is now `a6_pullback_tolerance_atr` ATR, not 1.00% of price.
    assert _detect(m15=_m15_pullback_far) is None


def test_bounce_that_closes_above_the_mean_was_never_rejected() -> None:
    # WPN-1 surgery 3: the legacy abs() proximity had no direction, so a bounce closing
    # ABOVE the 15m EMA20 counted as "near the EMA20 from below". It no longer does.
    assert _detect(m15=_m15_bounce_above_mean) is None


def test_breakdown_without_a_bounce_leg_does_not_fire() -> None:
    # WPN-1 surgery 1: a dead-cat breakdown requires a dead cat. The legacy chain had no
    # bounce premise at all — short_bounce_vol_state reports healthy=True unconditionally
    # when nothing bounced, so a plain grind-down passed the setup gate.
    assert _detect(m15=_m15_no_bounce) is None


def test_trigger_that_does_not_close_below_the_ema20_does_not_fire() -> None:
    assert _detect(m15=_m15_no_breakdown) is None


def test_oversold_rsi_blocks_the_short() -> None:
    # The RSI floor — not a bars shortfall — is the blocker. The fixture supplies the
    # full declared 15m window (the EMA20 warm-up, so no required_candles_insufficient
    # short-circuit) and a probed Wilder RSI(14) below the 30 short floor.
    bars = _m15_rsi_block()
    assert len(bars) >= ema_lookback(20)
    assert wilder_rsi(tuple(bar.close for bar in bars), 14) < 30.0
    assert "required_candles_insufficient:15m" not in requirement_disqualifiers(
        _context(_snapshot(m15=_m15_rsi_block))
    )
    assert _detect(m15=_m15_rsi_block) is None


def test_clear_four_hour_uptrend_blocks_the_short() -> None:
    assert _detect(h4=_h4_bull_block) is None


def test_four_hour_downtrend_alignment_is_required_not_merely_no_uptrend() -> None:
    # WPN-1 surgery 4: legacy blocked only a *clear 4h uptrend* (price above EMA20 AND
    # EMA20 above EMA50), so a 4h rally that has since stalled passed whenever the 15m
    # trigger happened to sit under the 4h EMA20. The gate is now a downtrend
    # requirement (close < EMA20 AND EMA20 < EMA50).
    def _h4_stalled_rally():
        # Negative start = the warm-up bars the 4h EMA50 (150) obliges; the rally/stall
        # shape at every original index is unchanged.
        return _bars([90.0 + 0.4 * i for i in range(-100, 40)] + [105.5] * 10, minutes=240)

    ema20, ema50 = _h4_ema_pair(_h4_stalled_rally())
    trigger_close = _m15_fire()[-1].close
    assert ema20 > ema50  # a 4h uptrend structure — not a downtrend alignment
    assert trigger_close < ema20  # so the legacy "clear uptrend" block did NOT fire
    assert _detect(h4=_h4_stalled_rally) is None


def test_setup_without_volume_decay_or_bearish_pattern_does_not_fire() -> None:
    # WPN-1 surgery 1 (volume half): the gate reads the organ's measured vol_pct instead
    # of ShortBounceVolState.healthy, which is unconditionally True whenever the organ's
    # own `bouncing` test fails — and on a breakdown bar it essentially always fails.
    assert _detect(m15=_m15_setup_block) is None


@pytest.mark.parametrize("overlay", GATING_OVERLAYS)
def test_blocked_overlay_fails_closed(overlay) -> None:
    assert _detect(overlay=overlay) is None


def test_range_and_unknown_regimes_fail_closed() -> None:
    for regime in (MarketRegime.RANGE, MarketRegime.UNKNOWN):
        assert _detect(regime=regime) is None


def test_stale_frame_fails_closed() -> None:
    snapshot = _snapshot()
    assert BreakdownShortStructureDetector().evaluate(
        DetectionContext(snapshot, _book(), SPEC, NOW + timedelta(hours=2))
    ) is None


# ── Requirement gate (field runs before the detector) ────────────────────────
def test_missing_funding_field_abstains_without_running_detector() -> None:
    probe = _Probe()
    opinions = _evaluate_with(probe, _snapshot(fields={}))

    assert probe.calls == 0
    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)
    assert all(
        "required_field_missing:funding_rate" in item.disqualifiers for item in opinions
    )


def test_directional_roster_emits_each_side_from_its_mirrored_structure() -> None:
    short = BreakdownShortStructureDetector().evaluate(_context(_snapshot()))
    long_snapshot = _reflect_snapshot(_snapshot(funding=_CROWDED_FUNDING * 20.0))
    long = BreakoutLongStructureDetector().evaluate(_context(long_snapshot))

    assert short is not None and short.side is Side.SHORT
    assert long is not None and long.side is Side.LONG
    # Funding is raw evidence on both sides, never a sign-reflected hard gate.
    assert long.facts["funding_rate"] == pytest.approx(_CROWDED_FUNDING * 20.0)


# ── Blueprint geometry (04 owns SL/TP) ───────────────────────────────────────
def _materialize(detection, snapshot, book=None, *, side=Side.SHORT):
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=side,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="breakdown_short",
    )
    return materialize_scenario(opinion, book or _book(), snapshot, all_blueprints(), structure_policy=_NO_STRUCTURE_GATE, stop_policy=_NO_STOP_GATE)


def test_short_blueprint_places_stop_above_entry_and_a_support_target_below() -> None:
    snapshot = _snapshot()
    detection = BreakdownShortStructureDetector().evaluate(_context(snapshot))
    result = _materialize(detection, snapshot)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    # 조건부 2차 진입 사다리 (2026-07-22): leg1 + add1. 이전에는 leg1 하나에 자본 100% 를 몰아
    # 2차를 살 돈이 없었고, 그것이 라이브 진입 전부가 1차만이었던 직접 원인이었다.
    assert [item.leg_id for item in candidate.legs] == ["leg1", "add1"]
    add_leg = candidate.legs[1]
    assert add_leg.role is LegRole.ADD
    # rung 은 진입~무효화 갭 ANE 안에 있어야 한다 — 무효화 너머로 물타면 마틴게일이다.
    assert candidate.legs[0].band.high < add_leg.band.low
    assert add_leg.band.high < candidate.invalidation.boundary
    # 자본은 두 leg 로 쪼개지고 예산 불변식을 넘지 않는다.
    assert 0 < candidate.legs[0].allocation_frac < 1.0
    assert 0 < add_leg.allocation_frac < 1.0
    assert sum(item.allocation_frac for item in candidate.legs) <= 1.0 + 1e-12

    atr_stop, structural = _stop_candidates(detection)
    assert candidate.invalidation.boundary == pytest.approx(max(atr_stop, structural))
    assert candidate.invalidation.boundary > candidate.legs[0].band.high
    # The noise buffer is now the gap between the hard boundary and the structural
    # judgment line, so 08 starts judging the thesis when price reclaims the rejected
    # bounce high — before the hard stop, instead of not at all (it was pinned to 0).
    assert candidate.invalidation.noise_buffer == pytest.approx(
        max(atr_stop, structural) - structural
    )
    assert candidate.invalidation.noise_buffer > 0.0
    judgment = candidate.invalidation.boundary - candidate.invalidation.noise_buffer
    assert candidate.legs[0].band.high <= judgment < candidate.invalidation.boundary
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low
    assert candidate.legs[0].trigger.timeframe == Timeframe.M15.value
    assert candidate.legs[0].trigger.max_wait_seconds == 4500  # swing patience


def test_long_blueprint_places_stop_below_entry_and_resistance_target_above() -> None:
    snapshot = _reflect_snapshot(_snapshot(funding=_CROWDED_FUNDING * 20.0))
    detection = BreakoutLongStructureDetector().evaluate(_context(snapshot))
    assert detection is not None

    result = _materialize(detection, snapshot, side=Side.LONG)

    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate is not None
    candidate = result.candidate
    assert candidate.side is Side.LONG
    assert candidate.legs[0].trigger.event == "a6_breakout_retest_limit"
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.payoff.targets[0].band.low > candidate.legs[0].band.high
    # LONG mirror of the stop combination: the FARTHER of the two candidates, measured
    # downward, with the structural line taken from the rejected pullback LOW.
    atr = detection.facts["atr_15m"]
    atr_stop = detection.facts["ema20_15m"] - _SL_MULT * atr
    structural = detection.facts["prior_bar_low"] - _STRUCTURE_BUFFER * atr
    assert candidate.invalidation.boundary == pytest.approx(min(atr_stop, structural))
    assert candidate.invalidation.noise_buffer == pytest.approx(
        structural - min(atr_stop, structural)
    )


def test_deep_breakdown_materializes_after_stop_reanchor() -> None:
    # Regression (grok): a deep breakdown whose depth_atr > 1.50 put the old
    # trigger-close stop (trigger + 1.50*ATR) at/below entry.high (the broken EMA20),
    # so the blueprint silently rejected it with a6_short_stop_invalid. The EMA20-
    # anchored stop keeps stop > entry.high for any ATR > 0, so the strongest
    # breakdown class now materializes.
    snapshot = _snapshot(m15=_m15_deep_break)
    detection = BreakdownShortStructureDetector().evaluate(_context(snapshot))

    assert detection is not None
    # depth_atr > 1.50 is exactly the band the old trigger-close anchor rejected.
    assert detection.facts["breakdown_depth_atr"] > 1.50
    # A support below the deep trigger close (95.0) so a target exists.
    book = replace(
        _book(),
        supports=_book().supports
        + (_level("support-deeper", LevelRole.SUPPORT, 92.0, 93.0, 94.0),),
    )
    result = _materialize(detection, snapshot, book)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    atr_stop, structural = _stop_candidates(detection)
    assert candidate.invalidation.boundary == pytest.approx(max(atr_stop, structural))
    assert candidate.invalidation.boundary > candidate.legs[0].band.high
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low


def test_blueprint_fails_closed_without_a_support_target() -> None:
    snapshot = _snapshot()
    detection = BreakdownShortStructureDetector().evaluate(_context(snapshot))
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=Side.SHORT,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="breakdown_short",
    )
    book = replace(_book(), supports=())

    with pytest.raises(BlueprintCannotMaterialize) as exc_info:
        BreakdownShortSwingBlueprint().materialize(opinion, book, snapshot)
    assert exc_info.value.code == "a6_no_valid_target"


def test_blueprint_defers_outside_its_regimes() -> None:
    snapshot = _snapshot()
    detection = BreakdownShortStructureDetector().evaluate(_context(snapshot))
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=Side.SHORT,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="breakdown_short",
    )
    ranging = _snapshot(regime=MarketRegime.RANGE)

    with pytest.raises(BlueprintCannotMaterialize) as exc_info:
        BreakdownShortSwingBlueprint().materialize(opinion, _book(), ranging)
    assert "regime" in exc_info.value.code


# ── Arsenal wiring ───────────────────────────────────────────────────────────
def test_a6_is_a_discovered_active_direction_symmetric_weapon() -> None:
    registry = assembly().strategy_registry
    active = {spec.strategy_id for spec in registry.active_specs}
    assert "A6_breakdown_short_swing" in active
    assert len(active) == 19  # active roster including R_gex_reversal_scalp

    spec = registry.require("A6_breakdown_short_swing")
    assert spec.style == "swing"
    assert spec.detector_ids == (
        "a6_breakdown_short_structure",
        "a6_breakout_long_structure",
    )
    assert spec.supported_sides == frozenset({Side.LONG, Side.SHORT})
    assert spec.allowed_regimes == frozenset(
        {MarketRegime.TREND, MarketRegime.TRANSITION}
    )
    assert [item.name for item in spec.field_requirements] == ["funding_rate"]
    assert WEAPON.strategy_id == "A6_breakdown_short_swing"
    assert "a6_breakdown_short_structure" in all_detectors()
    assert "a6_breakout_long_structure" in all_detectors()
    assert all_blueprints().require("A6_BREAKDOWN_SHORT_SWING_V1") is not None


def test_a6_declares_the_first_h4_candle_requirement() -> None:
    spec = assembly().strategy_registry.require("A6_breakdown_short_swing")
    timeframes = {req.timeframe for req in spec.candle_requirements}
    assert Timeframe.H4 in timeframes
    h4 = next(req for req in spec.candle_requirements if req.timeframe is Timeframe.H4)
    # EMA warm-up contract (2026-08-01): the 4h EMA50 consumes exactly 3x50 observations,
    # so the declared window is the warm-up one (was the legacy 50-bar minimum).
    assert h4.minimum_bars == ema_lookback(50)
    assert h4.max_close_age_seconds == pytest.approx(14400.0)  # one 4h bar


def test_a6_detector_declares_factual_anchor_kinds() -> None:
    assert BreakdownShortStructureDetector.produced_anchor_kinds == frozenset(
        {"impulse_leg", "prior_stop"}
    )


def test_confirmation_key_is_the_closed_reclaim_not_mark_inside():
    """WPN-1 lock (grok S2): the trigger's confirmation identity must stay the closed-bar
    reclaim. A revert to ``mark_inside_*`` (or any registry drift) would silently restore
    the unconfirmed chase entry this surgery removed, and the existing fixtures only assert
    timeframe/max_wait — so the key itself is pinned here."""
    from auto_trade.entry.trigger import new_closed_reclaim_evaluator
    from auto_trade.strategies.trend_resume.A6_breakdown_short_swing import blueprint, evaluators

    assert blueprint._TRIGGER_KEY == (
        "a6_breakdown_retest_limit",
        "new_closed_15m_reclaims_breakdown_leg",
    )
    assert evaluators.TRIGGER_EVALUATORS[blueprint._TRIGGER_KEY] is new_closed_reclaim_evaluator
    assert not any("mark_inside" in key[1] for key in evaluators.TRIGGER_EVALUATORS)


# ── near-miss census (2026-09-06): each fixture's blocking guard is NAMED on the trace ──────────


def _guard_trace(**kwargs):
    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin("a6_breakdown_short_structure")
    context = DetectionContext(_snapshot(**kwargs), _book(), SPEC, NOW, trace=trace)
    assert BreakdownShortStructureDetector().evaluate(context) is None
    return trace


def _guard(**kwargs) -> str | None:
    return _guard_trace(**kwargs).reason_for("a6_breakdown_short_structure")


def test_a6_names_the_guard_that_stopped_the_short() -> None:
    """The live census could only say ``missing_required_evidence`` — now each stand-down names the
    premise that failed, so a dial (bounce ATR, RSI floor, 4h alignment) can be read from data."""
    assert _guard(m15=_m15_no_breakdown) == "no_mean_break"
    assert _guard(m15=_m15_no_bounce) == "bounce_leg_too_small"
    assert _guard(m15=_m15_rsi_block) == "rsi_too_extended"
    assert _guard(h1=_h1_up) == "h1_trend_against"
    # 4h 정렬은 AND 두 항 — 첫 실패 항이 이름이 된다(이 픽스처는 종가가 EMA20 아래로 못 내려간 쪽)
    assert _guard(h4=_h4_bull_block) == "h4_close_not_beyond_ema20"
    assert _guard(regime=MarketRegime.RANGE) == "regime_not_usable:range"


def test_a6_threshold_guards_state_how_far_the_frame_was_from_the_dial() -> None:
    """PLAN #24: the census named the guard; the margin says how far the dial was.

    ``margin`` is the guard's own ratio (measured/threshold for a floor, threshold/measured for a
    cap), so "relax ``a6_rsi_short_min`` by 5%" becomes a countable question instead of a guess.
    A guard with no dial (a structural comparison) states no ratio — never a fabricated 1.0.
    """
    detector_id = "a6_breakdown_short_structure"
    bounce = _guard_trace(m15=_m15_no_bounce)
    assert bounce.reason_for(detector_id) == "bounce_leg_too_small"
    # probed leg 0.01989 ATR / the 1.0 ATR floor -> deep inside the "<0.50" bin
    assert bounce.margin_for(detector_id) == pytest.approx(0.0198873 / 1.0, rel=1e-4)
    assert 0.0 < bounce.margin_for(detector_id) < 0.10

    rsi = _guard_trace(m15=_m15_rsi_block)
    assert rsi.reason_for(detector_id) == "rsi_too_extended"
    # probed Wilder RSI(14) 28.861 / the 30.0 floor: a ~4% relaxation would admit this frame
    assert rsi.margin_for(detector_id) == pytest.approx(28.8608 / 30.0, rel=1e-5)
    assert 0.90 < rsi.margin_for(detector_id) < 1.0

    structural = _guard_trace(m15=_m15_no_breakdown)
    assert structural.reason_for(detector_id) == "no_mean_break"
    assert structural.margin_for(detector_id) is None  # close vs mean carries no dial
