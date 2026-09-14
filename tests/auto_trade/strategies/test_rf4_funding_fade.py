from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import timedelta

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
from auto_trade.market_data.sources.binance_rest import SOURCE_NAME
from auto_trade.setup.blueprint import BlueprintCannotMaterialize
from auto_trade.setup.structure_location import StructureLocationPolicy
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import AnchorKind, EvidenceGroup, OpinionDisposition, Side
from auto_trade.strategies.primitives import ema_lookback
from auto_trade.strategies.crowding.RF4_funding_fade_scalp.blueprint import FundingFadeScalpBlueprint
from auto_trade.strategies.crowding.RF4_funding_fade_scalp.detectors import FundingContrarianFadeDetector
from auto_trade.strategies.crowding.RF4_funding_fade_scalp.manifest import SPEC, WEAPON
from tests.auto_trade.strategies.warmup_support import prepend_flat_history
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _book
from tests.auto_trade.weapon_fixtures import all_blueprints, all_detectors, assembly

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


# Legacy-inherited dials under test (trade/strategy/engines/funding_contrarian_signal.py):
# |funding| >= 0.0005 fires (:40,:65), 1h ADX(14) < 25 (:41,:83-84), EMA20/50 weak/strong
# multipliers 1.005/0.995 (:99,:136), 15m RSI guards 25/75 (:42-43,:102,:139), SL = 1.2 x ATR
# (:104,:140).
# U12: 이 테스트의 주제는 **이 무기의 스톱/목표 산술**이지 진입 위치 게이트가 아니다.
# 픽스처 레벨 밴드는 가격의 2% 폭이라(``test_pilot_detectors._level`` docstring 이 스스로
# 인정하는 미산출 기하) 진입이 늘 지지 밴드 **안**에 들어가고, 게이트는 그것을 정확히
# 구조 충돌로 읽는다. 게이트 자체의 거동은 ``test_structure_location_gate.py`` 가 실좌표로
# 검증한다 — 여기서는 명시적으로 끄고 기하만 본다(조용한 우회가 아니라 선언된 비활성).
_NO_STRUCTURE_GATE = StructureLocationPolicy(room_floor_multiple=0.0)


_OVERHEATED = 0.0005
_DETECTOR_ID = "rf4_funding_contrarian_fade"
_STOP_ATR_MULT = 1.2
# The 1h EMA pair is warmed over exactly ema_lookback(rf4_ema_slow_period) bars, so every 1h
# fixture must be that long or the detector raises. ADX still reads only the last
# rf4_lookback_1h (52) bars of the series, which is why the ADX probes below moved: the gate now
# sees the TAIL of a longer drift, not the whole 52-bar fixture.
_H1_BARS = ema_lookback(int(SPEC.parameters["rf4_ema_slow_period"]))


def _bars(closes, *, minutes, wick=0.15, volumes=None):
    volumes = volumes or [100.0] * len(closes)
    start = NOW - timedelta(minutes=minutes * len(closes))
    result = []
    previous = closes[0]
    for index, close in enumerate(closes):
        open_time = start + timedelta(minutes=minutes * index)
        result.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + timedelta(minutes=minutes),
                open=previous,
                high=max(previous, close) + wick,
                low=min(previous, close) - wick,
                close=close,
                volume=volumes[index],
            )
        )
        previous = close
    return tuple(result)


def _m15_flat():
    # Mid-RSI oscillation: alternating +/-0.06 around 100 keeps RSI(14) near 50
    # (inside the 25/75 legacy guards) with a positive ATR.
    return _bars([100.0 + (0.06 if i % 2 else -0.06) for i in range(50)], minutes=15)


def _m15_falling():
    # Monotonic losses drive Wilder RSI(14) to ~0, below the short guard (25).
    return _bars([115.0 - 0.5 * i for i in range(50)], minutes=15)


def _m15_rising():
    # Monotonic gains drive Wilder RSI(14) to ~100, above the long guard (75).
    return _bars([90.0 + 0.5 * i for i in range(50)], minutes=15)


def _h1_flat():
    # Sine oscillation around 100: two-sided directional movement keeps ADX(14)
    # far below 25 (probe: 8.797) and EMA20 ~= EMA50 (probe ratio 0.9990 — inside
    # both the 1.005 and 0.995 multipliers).
    return _bars([100.0 + 2.0 * math.sin(i * 1.3) for i in range(_H1_BARS)], minutes=60)


def _h1_trending():
    # Monotonic rise: one-sided directional movement pushes ADX(14) to ~100.
    return _bars([60.0 + 1.0 * i for i in range(_H1_BARS)], minutes=60)


def _h1_drift_up():
    # Two-sided oscillation on a persistent upward drift: ADX(14) stays below 25
    # (probe: 7.771) while EMA20 rises above EMA50 x 1.005 (probe ratio 1.0180) —
    # isolates the legacy weak-trend EMA gate for shorts.
    return _bars(
        [100.0 + 0.15 * i + 2.5 * math.sin(i * 1.3) for i in range(_H1_BARS)],
        minutes=60,
    )


def _h1_drift_down():
    # Geometric mirror of _h1_drift_up: two-sided oscillation on a persistent
    # downward drift keeps ADX(14) below 25 (probe: 15.492) while EMA20 falls
    # below EMA50 x 0.995 (probe ratio 0.9708) — isolates the legacy strong-trend
    # EMA gate for longs.
    return _bars(
        [100.0 - 0.15 * i + 2.5 * math.sin(i * 1.3) for i in range(_H1_BARS)],
        minutes=60,
    )


def _h1_adx_just_below_25():
    # Downward drift tuned to sit just under the legacy 1h ADX(14) < 25 gate
    # (probe: ADX 24.721, ema20/ema50 0.9222). Drift retuned 0.44 -> 0.31 for the
    # warm-up-length series: ADX reads the tail 52 bars of 150, and at the old
    # slope that tail scores 32.2 (both boundary fixtures would have blocked).
    # The short EMA gate (<= 1.005) is satisfied here and in _h1_adx_at_25, so
    # ADX is the sole boundary under test.
    return _bars(
        [100.0 - 0.36 * i + 2.5 * math.sin(i * 1.3) for i in range(_H1_BARS)],
        minutes=60,
    )


def _h1_adx_at_25():
    # One drift step stronger: ADX(14) crosses to 25.300 (probe) — legacy :84
    # blocks inclusively at adx >= 25 while the EMA gate (ema20/ema50 0.9181) is
    # unchanged in kind from _h1_adx_just_below_25.
    return _bars(
        [100.0 - 0.37 * i + 2.5 * math.sin(i * 1.3) for i in range(_H1_BARS)],
        minutes=60,
    )


def _observed(
    value,
    *,
    source=SOURCE_NAME,
    quality=FieldQuality.VALID,
    event_age=0.0,
    receive_age=0.0,
):
    return Observed(
        value,
        FieldMeta(
            source=source,
            event_time=NOW - timedelta(seconds=event_age),
            received_time=NOW - timedelta(seconds=receive_age),
            received_monotonic=1.0,
            sequence=None,
            quality=quality,
        ),
    )


def _snapshot(*, funding, m15=None, h1=None, fields=None, regime=MarketRegime.RANGE):
    if fields is None:
        fields = {"funding_rate": _observed(funding)}
    candles = {
        Timeframe.M15: prepend_flat_history(
            m15 if m15 is not None else _m15_flat(),
            next(r.minimum_bars for r in SPEC.candle_requirements if r.timeframe is Timeframe.M15),
        ),
        Timeframe.H1: prepend_flat_history(
            h1 if h1 is not None else _h1_flat(),
            next(r.minimum_bars for r in SPEC.candle_requirements if r.timeframe is Timeframe.H1),
        ),
    }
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
        market_conditions=MarketConditionSet(regime, frozenset(), ("fixture",), NOW, 1),
    )


def _context(snapshot):
    return DetectionContext(snapshot, _book(), SPEC, NOW)


def _detect(funding, **kwargs):
    return FundingContrarianFadeDetector().evaluate(
        _context(_snapshot(funding=funding, **kwargs))
    )


@dataclass
class _Probe:
    detector_id: str = "rf4_funding_contrarian_fade"
    strategy_id: str = "RF4_funding_fade_scalp"
    evidence_group: EvidenceGroup = EvidenceGroup.POSITIONING_SENTIMENT
    calls: int = 0

    def evaluate(self, context):
        self.calls += 1
        return None


def _evaluate_with(detector, snapshot):
    return StrategyEvaluator({"rf4_funding_contrarian_fade": detector}).evaluate(
        DetectionContext(snapshot, _book(), SPEC, NOW),
        situation_hint="funding_contrarian_fade",
    )


# ── First-use field gate: requirements.py must block the detector ────────────


def test_missing_funding_field_abstains_without_running_detector() -> None:
    probe = _Probe()
    opinions = _evaluate_with(probe, _snapshot(funding=0.0008, fields={}))

    assert probe.calls == 0
    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)
    assert all(
        "required_field_missing:funding_rate" in item.disqualifiers for item in opinions
    )


def test_invalid_quality_funding_field_abstains_without_running_detector() -> None:
    probe = _Probe()
    fields = {"funding_rate": _observed(0.0008, quality=FieldQuality.INVALID)}
    opinions = _evaluate_with(probe, _snapshot(funding=0.0008, fields=fields))

    assert probe.calls == 0
    assert all(
        "required_field_quality:funding_rate:invalid" in item.disqualifiers
        for item in opinions
    )


def test_stale_funding_event_time_abstains_without_running_detector() -> None:
    probe = _Probe()
    fields = {"funding_rate": _observed(0.0008, event_age=200.0, receive_age=200.0)}
    opinions = _evaluate_with(probe, _snapshot(funding=0.0008, fields=fields))

    assert probe.calls == 0
    assert all(
        "required_field_event_stale:funding_rate" in item.disqualifiers
        for item in opinions
    )


def test_wrong_source_funding_field_abstains_without_running_detector() -> None:
    probe = _Probe()
    fields = {"funding_rate": _observed(0.0008, source="legacy_client")}
    opinions = _evaluate_with(probe, _snapshot(funding=0.0008, fields=fields))

    assert probe.calls == 0
    assert all(
        "required_field_source:funding_rate" in item.disqualifiers for item in opinions
    )


def test_valid_funding_field_passes_the_gate_and_runs_the_detector() -> None:
    probe = _Probe()
    opinions = _evaluate_with(probe, _snapshot(funding=0.0008))

    assert probe.calls == 1
    assert all(
        not any(reason.startswith("required_field") for reason in item.disqualifiers)
        for item in opinions
    )


def test_full_gate_plus_real_detector_yields_a_short_candidate() -> None:
    opinions = _evaluate_with(FundingContrarianFadeDetector(), _snapshot(funding=0.0008))
    by_side = {item.side: item for item in opinions}

    short = by_side[Side.SHORT]
    assert short.disposition is OpinionDisposition.CANDIDATE
    assert {item.detector_id for item in short.detections} == {
        "rf4_funding_contrarian_fade"
    }
    assert by_side[Side.LONG].disposition is OpinionDisposition.ABSTAIN


# ── Legacy firing conditions (funding_contrarian_signal.py:51-170) ───────────


def test_positive_overheated_funding_with_weak_trend_fires_short() -> None:
    detection = _detect(0.0008)

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.facts["funding_rate"] == pytest.approx(0.0008)
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.REJECTION_BODY,
        AnchorKind.PRIOR_STOP,
    )


def test_negative_overheated_funding_with_intact_trend_fires_long() -> None:
    detection = _detect(-0.0008)

    assert detection is not None
    assert detection.side is Side.LONG


def test_funding_boundary_is_inclusive_exactly_at_the_legacy_threshold() -> None:
    # Legacy :65 skips only abs(funding) < threshold, so exactly 0.0005 fires.
    assert _detect(_OVERHEATED) is not None
    assert _detect(-_OVERHEATED) is not None
    assert _detect(_OVERHEATED - 1e-6) is None
    assert _detect(-_OVERHEATED + 1e-6) is None


def test_strong_1h_trend_blocks_the_contrarian_fade() -> None:
    # Legacy :84 blocks when ADX(14) >= 25.
    assert _detect(0.0008, h1=_h1_trending()) is None


def test_adx_boundary_fires_just_below_and_blocks_inclusively_at_25() -> None:
    # Legacy :84 (and detectors.py:156) block inclusively at ADX(14) >= 25. Two
    # downward-drift 1h fixtures differ only in ADX (probe 24.721 vs 25.300);
    # both keep the short EMA gate satisfied (ema20/ema50 ~0.92 <= 1.005), so the
    # fire -> block flip isolates the inclusive-block ADX boundary.
    fires = _detect(0.0008, h1=_h1_adx_just_below_25())
    assert fires is not None and fires.side is Side.SHORT
    assert _detect(0.0008, h1=_h1_adx_at_25()) is None


def test_short_requires_the_weak_trend_ema_condition() -> None:
    # Legacy :99 requires ema20_1h <= ema50_1h * 1.005 for shorts; a persistent
    # upward drift (low ADX, EMA20 above the multiplier) must not fire.
    assert _detect(0.0008, h1=_h1_drift_up()) is None


def test_long_requires_the_intact_trend_ema_condition() -> None:
    # Legacy :136 (detectors.py:181) allows longs only while ema20_1h >=
    # ema50_1h * 0.995; a persistent downward drift (low ADX 15.5, so ADX does not
    # block, but EMA20 below the 0.995 multiplier at probe ratio 0.9708) must not
    # fire the long fade — the mirror of the short EMA gate above.
    assert _detect(-0.0008, h1=_h1_drift_down()) is None


def test_oversold_rsi_blocks_short_and_overbought_rsi_blocks_long() -> None:
    # Legacy :102/:139 guards (short at RSI <= 25, long at RSI >= 75).
    assert _detect(0.0008, m15=_m15_falling()) is None
    assert _detect(-0.0008, m15=_m15_rising()) is None


def _with_overlay(snapshot, overlay):
    return replace(
        snapshot,
        market_conditions=replace(
            snapshot.market_conditions, overlays=frozenset({overlay})
        ),
    )


@pytest.mark.parametrize(
    "overlay",
    tuple(
        overlay
        for overlay in MarketOverlay
        if overlay is not MarketOverlay.DERIVATIVE_DISLOCATION
        # VOL_SHOCK et al. are demoted to observe-only (recorded, not vetoed) since 2026-07-21.
        and overlay not in OBSERVE_ONLY_OVERLAYS
    ),
)
def test_blocked_overlay_fails_closed(overlay) -> None:
    snapshot = _with_overlay(_snapshot(funding=0.0008), overlay)
    assert FundingContrarianFadeDetector().evaluate(_context(snapshot)) is None


def test_derivative_dislocation_is_this_weapon_s_own_thesis_not_a_blocker() -> None:
    """DERIVATIVE_DISLOCATION fires at |funding| >= 0.003 (observe/conditions.py:106), a strict
    SUBSET of RF4's own firing window |funding| >= rf4_funding_overheated (0.0005 default,
    detectors.py:150-152). Blocking it made the weapon stand down on exactly the extreme-funding
    bars it exists to fade — and the strength term scales with that excess (detectors.py:200)."""
    snapshot = _with_overlay(_snapshot(funding=0.004), MarketOverlay.DERIVATIVE_DISLOCATION)
    detection = FundingContrarianFadeDetector().evaluate(_context(snapshot))

    assert detection is not None
    assert detection.side is Side.SHORT  # crowded longs -> fade short

    # The rest of the overlay contract is untouched: a GATING overlay that is not RF4's thesis
    # still fails closed even when funding is simultaneously extreme. LIQUIDITY_DROUGHT (not
    # VOL_SHOCK) is the counterexample now — VOL_SHOCK is observe-only since 2026-07-21 and would
    # test the removed behaviour.
    both = replace(
        snapshot,
        market_conditions=replace(
            snapshot.market_conditions,
            overlays=frozenset(
                {MarketOverlay.DERIVATIVE_DISLOCATION, MarketOverlay.LIQUIDITY_DROUGHT}
            ),
        ),
    )
    assert FundingContrarianFadeDetector().evaluate(_context(both)) is None

    # ...and the demoted one does NOT: the detector still fires, and the overlay is preserved as a
    # recorded fact on the resulting scenario rather than being thrown away.
    demoted = replace(
        snapshot,
        market_conditions=replace(
            snapshot.market_conditions,
            overlays=frozenset(
                {MarketOverlay.DERIVATIVE_DISLOCATION, MarketOverlay.VOL_SHOCK}
            ),
        ),
    )
    demoted_detection = FundingContrarianFadeDetector().evaluate(_context(demoted))
    assert demoted_detection is not None
    demoted_result = _materialize(demoted_detection, demoted)
    assert demoted_result.action is MaterializationAction.MATERIALIZED
    assert demoted_result.candidate.market_overlays == (
        "derivative_dislocation",
        "vol_shock",
    )


def test_blueprint_declares_only_the_overlay_the_detector_now_trades() -> None:
    """The 03 detector allowance and the 04 blueprint declaration must name the same overlay —
    a declaration the detector still blocks would be unreachable, and an allowance the blueprint
    does not declare would DEFER at materialization (scenario/materializer._unsupported_overlays)."""
    declared = FundingFadeScalpBlueprint().allowed_overlays

    assert declared == frozenset({MarketOverlay.DERIVATIVE_DISLOCATION})
    assert isinstance(declared, frozenset)  # materializer fails closed on a non-set


def test_declared_overlay_survives_detector_and_materializer_end_to_end() -> None:
    """03 -> 04 must agree: the scenario is actually recorded under the live overlay, and an
    undeclared overlay still DEFERs the same weapon."""
    snapshot = _with_overlay(_snapshot(funding=0.004), MarketOverlay.DERIVATIVE_DISLOCATION)
    detection = FundingContrarianFadeDetector().evaluate(_context(snapshot))
    assert detection is not None

    result = _materialize(detection, snapshot)
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate is not None

    # Same detection, a DIFFERENT (undeclared, still-gating) overlay active at materialization
    # time. VOL_SHOCK cannot serve here any more — it is observe-only and no longer DEFERs.
    undeclared = replace(
        snapshot,
        market_conditions=replace(
            snapshot.market_conditions,
            overlays=frozenset({MarketOverlay.LIQUIDITY_DROUGHT}),
        ),
    )
    blocked = _materialize(detection, undeclared)
    assert blocked.action is MaterializationAction.DEFER
    assert blocked.code == "market_state_unsupported"


def test_trend_and_unknown_regimes_fail_closed() -> None:
    for regime in (MarketRegime.TREND, MarketRegime.UNKNOWN):
        assert _detect(0.0008, regime=regime) is None


# ── Blueprint geometry (04 owns SL/TP) ───────────────────────────────────────


def _materialize(detection, snapshot, book=None):
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=detection.side,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="funding_contrarian_fade",
    )
    return materialize_scenario(opinion, book or _book(), snapshot, all_blueprints(), structure_policy=_NO_STRUCTURE_GATE, stop_policy=_NO_STOP_GATE)


def test_short_blueprint_places_stop_and_structural_target_legacy_distances() -> None:
    snapshot = _snapshot(funding=0.0008)
    detection = FundingContrarianFadeDetector().evaluate(_context(snapshot))
    result = _materialize(detection, snapshot)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    atr = detection.facts["atr_15m"]
    trigger_close = detection.facts["trigger_close"]
    assert candidate.invalidation.boundary == pytest.approx(
        trigger_close + _STOP_ATR_MULT * atr
    )
    assert candidate.invalidation.noise_buffer == pytest.approx(_STOP_ATR_MULT * atr)
    assert candidate.invalidation.boundary > candidate.legs[0].band.high
    # Fade-direction structural target: nearest support below the entry body.
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low
    assert candidate.legs[0].trigger.timeframe == Timeframe.M15.value


def test_long_blueprint_is_the_geometric_mirror() -> None:
    snapshot = _snapshot(funding=-0.0008)
    detection = FundingContrarianFadeDetector().evaluate(_context(snapshot))
    result = _materialize(detection, snapshot)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    atr = detection.facts["atr_15m"]
    trigger_close = detection.facts["trigger_close"]
    assert candidate.invalidation.boundary == pytest.approx(
        trigger_close - _STOP_ATR_MULT * atr
    )
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.payoff.targets[0].band.low > candidate.legs[0].band.high


def test_blueprint_fails_closed_without_a_fade_direction_level() -> None:
    snapshot = _snapshot(funding=-0.0008)
    detection = FundingContrarianFadeDetector().evaluate(_context(snapshot))
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=Side.LONG,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="funding_contrarian_fade",
    )
    book = replace(_book(), resistances=())

    with pytest.raises(BlueprintCannotMaterialize) as exc_info:
        FundingFadeScalpBlueprint().materialize(opinion, book, snapshot)
    assert exc_info.value.code == "rf4_no_valid_target"


def test_blueprint_defers_outside_its_regimes() -> None:
    snapshot = _snapshot(funding=0.0008)
    detection = FundingContrarianFadeDetector().evaluate(_context(snapshot))
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=Side.SHORT,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="funding_contrarian_fade",
    )
    trending = _snapshot(funding=0.0008, regime=MarketRegime.TREND)

    with pytest.raises(BlueprintCannotMaterialize) as exc_info:
        FundingFadeScalpBlueprint().materialize(opinion, _book(), trending)
    assert "regime" in exc_info.value.code


# ── Arsenal wiring ───────────────────────────────────────────────────────────


def test_rf4_is_a_discovered_active_weapon_with_typed_field_requirements() -> None:
    registry = assembly().strategy_registry
    # 2026-09-05 로스터: 관측 전용(PASSIVE_OBSERVE) — 탐지·원장은 남고 진입 후보만 안 만든다.
    assert "RF4_funding_fade_scalp" in {
        spec.strategy_id for spec in registry.active_specs
    }
    assert "RF4_funding_fade_scalp" in {
        spec.strategy_id for spec in registry.passive_specs
    }
    spec = registry.require("RF4_funding_fade_scalp")
    assert [item.name for item in spec.field_requirements] == ["funding_rate"]
    assert spec.field_requirements[0].allowed_sources == frozenset({SOURCE_NAME})
    assert WEAPON.strategy_id == "RF4_funding_fade_scalp"
    assert "rf4_funding_contrarian_fade" in all_detectors()
    assert all_blueprints().require("RF4_FUNDING_FADE_SCALP_V1") is not None
    assert FundingContrarianFadeDetector.produced_anchor_kinds == frozenset(
        {"rejection_body", "prior_stop"}
    )


# ── near-miss census (2026-09-06): each stand-down names the guard that stopped it ─────────────


def _guard_trace(context):
    from auto_trade.strategies.detector import DetectionTrace

    detector = FundingContrarianFadeDetector()
    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(context) -> str | None:
    return _guard_trace(context).reason_for(_DETECTOR_ID)


def _guard_for(funding, **kwargs) -> str | None:
    return _guard(_context(_snapshot(funding=funding, **kwargs)))


def test_rf4_names_the_guard_that_stopped_the_fade() -> None:
    """RF4's silence was indistinguishable from an absent funding feed. Each premise now has a
    census key: funding not extreme, 1h trend too strong, RSI already extended, EMA not aligned."""
    assert _guard_for(_OVERHEATED - 1e-6) == "funding_below_threshold"
    assert _guard_for(0.0008, h1=_h1_trending()) == "h1_adx_above_max"
    assert _guard_for(0.0008, m15=_m15_falling()) == "rsi_too_extended"
    assert _guard_for(-0.0008, m15=_m15_rising()) == "rsi_too_extended"
    # extreme funding, but the 1h EMA pair does not support fading that side
    assert _guard_for(0.0008, h1=_h1_drift_up()) == "h1_ema_not_aligned_with_funding"
    assert _guard_for(-0.0008, h1=_h1_drift_down()) == "h1_ema_not_aligned_with_funding"
    assert _guard_for(0.0008, regime=MarketRegime.TREND) == "regime_not_usable:trend"
    assert (
        _guard(_context(_with_overlay(_snapshot(funding=0.0008), MarketOverlay.LIQUIDITY_DROUGHT)))
        == "blocked_overlay"
    )

    # FIRST reason wins: the funding threshold is read before the 1h ADX gate
    assert _guard_for(_OVERHEATED - 1e-6, h1=_h1_trending()) == "funding_below_threshold"


# ── 근접-실패 margin (PLAN #24): 문턱 가드는 **다이얼까지의 거리**도 남긴다 ─────────────


def test_rf4_reports_how_far_the_funding_read_was_from_the_dial() -> None:
    """"발화하지 않았다" 는 100% ``funding_below_threshold`` 였지만, 그 프레임들이 다이얼 코앞이었는지
    한참 아래였는지는 원장에 없었다. 이제 ``measured / threshold`` 가 같이 남아 "0.0005 를 0.0004 로
    풀면 몇 프레임이 통과하는가" 를 추정 없이 셀 수 있다(0-A)."""
    near = _guard_trace(_context(_snapshot(funding=0.0004)))
    assert near.reason_for(_DETECTOR_ID) == "funding_below_threshold"
    assert near.margin_for(_DETECTOR_ID) == pytest.approx(0.0004 / _OVERHEATED)
    assert 0.80 <= near.margin_for(_DETECTOR_ID) < 0.95

    far = _guard_trace(_context(_snapshot(funding=-0.0001)))
    assert far.reason_for(_DETECTOR_ID) == "funding_below_threshold"
    # 부호가 아니라 크기가 문턱과 비교된다 — 반대 부호도 같은 거리로 읽힌다
    assert far.margin_for(_DETECTOR_ID) == pytest.approx(0.2)

    # 최대측 가드는 threshold / measured 로 뒤집힌다(1.0 = 가장자리)
    trending = _guard_trace(_context(_snapshot(funding=0.0008, h1=_h1_trending())))
    assert trending.reason_for(_DETECTOR_ID) == "h1_adx_above_max"
    assert 0.0 < trending.margin_for(_DETECTOR_ID) <= 1.0

    # 문턱이 아닌 가드(오버레이 거부권)는 거리를 만들지 않는다 — 없음이지 근접이 아니다
    blocked = _guard_trace(
        _context(_with_overlay(_snapshot(funding=0.0008), MarketOverlay.LIQUIDITY_DROUGHT))
    )
    assert blocked.reason_for(_DETECTOR_ID) == "blocked_overlay"
    assert blocked.margin_for(_DETECTOR_ID) is None
