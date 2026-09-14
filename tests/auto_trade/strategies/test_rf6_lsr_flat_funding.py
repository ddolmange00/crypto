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
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.market_data.sources.binance_rest import SOURCE_NAME
from auto_trade.setup.blueprint import BlueprintCannotMaterialize
from auto_trade.setup.structure_location import StructureLocationPolicy
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.manifest import validate_arsenal
from auto_trade.strategies.models import AnchorKind, EvidenceGroup, OpinionDisposition, Side
from auto_trade.strategies.spec import FieldValueKind, StrategyState
from auto_trade.strategies.crowding.RF6_lsr_flat_funding_scalp.blueprint import LsrFlatFundingScalpBlueprint
from auto_trade.strategies.crowding.RF6_lsr_flat_funding_scalp.detectors import LsrFlatFundingFadeDetector
from auto_trade.strategies.crowding.RF6_lsr_flat_funding_scalp.manifest import SPEC, WEAPON
from tests.auto_trade.strategies.warmup_support import prepend_flat_history
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _book
from tests.auto_trade.weapon_fixtures import all_blueprints, assembly, manifests

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)

# Legacy-inherited dials under test (trade/strategy/engines/long_short_ratio_signal.py):
# LSR >= 2.5 short / <= 0.4 long (:36-37,:56), 1h ADX(14) < 28 (:38,:73), 15m RSI guards
# 28/72 (:39-40,:87,:121), SL = 1.0 x ATR (:89,:123). Funding-flat identity gate =
# U12: 이 테스트의 주제는 **이 무기의 스톱/목표 산술**이지 진입 위치 게이트가 아니다.
# 픽스처 레벨 밴드는 가격의 2% 폭이라(``test_pilot_detectors._level`` docstring 이 스스로
# 인정하는 미산출 기하) 진입이 늘 지지 밴드 **안**에 들어가고, 게이트는 그것을 정확히
# 구조 충돌로 읽는다. 게이트 자체의 거동은 ``test_structure_location_gate.py`` 가 실좌표로
# 검증한다 — 여기서는 명시적으로 끄고 기하만 본다(조용한 우회가 아니라 선언된 비활성).
_NO_STRUCTURE_GATE = StructureLocationPolicy(room_floor_multiple=0.0)


_DETECTOR_ID = "rf6_lsr_flat_funding_fade"
# regime_classifier funding_sign boundary +/-0.00005 inclusive
# (trade/observe/regime/regime_classifier.py:47-48,194-198).
_LSR_LONG_EXTREME = 2.5
_LSR_SHORT_EXTREME = 0.4
_FLAT_BOUND = 0.00005
_STOP_ATR_MULT = 1.0


# Overlays that still GATE this weapon. VOL_SHOCK was demoted to observe-only on 2026-07-21
# (observe/models.OBSERVE_ONLY_OVERLAYS) — it is recorded on the scenario instead of vetoing it,
# so it must be excluded here or this test would assert the very behaviour that was removed.
GATING_OVERLAYS = tuple(
    overlay for overlay in MarketOverlay if overlay not in OBSERVE_ONLY_OVERLAYS
)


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
    return _bars([100.0 + (0.06 if i % 2 else -0.06) for i in range(50)], minutes=15)


def _m15_falling():
    return _bars([115.0 - 0.5 * i for i in range(50)], minutes=15)


def _m15_rising():
    return _bars([90.0 + 0.5 * i for i in range(50)], minutes=15)


def _h1_flat():
    # Sine oscillation: ADX(14) ~7.8 (probe), far below the 28 legacy gate.
    return _bars([200.0 + 2.0 * math.sin(i * 1.3) for i in range(140)], minutes=60)


def _h1_trending():
    # Monotonic rise: one-sided directional movement pushes ADX(14) to ~100.
    return _bars([60.0 + 1.0 * i for i in range(140)], minutes=60)


def _h1_adx_just_below_28():
    # Downward drift tuned to sit just under the legacy 1h ADX(14) < 28 gate
    # (probe: ADX 27.956). RF6 has no EMA gate, so ADX is the sole 1h boundary.
    return _bars(
        [200.0 - 0.45 * i + 2.5 * math.sin(i * 1.3) for i in range(140)],
        minutes=60,
    )


def _h1_adx_at_28():
    # One drift step stronger: ADX(14) crosses to 28.599 (probe) — legacy :73
    # (detectors.py:161) blocks inclusively at adx >= 28.
    return _bars(
        [200.0 - 0.46 * i + 2.5 * math.sin(i * 1.3) for i in range(140)],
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


def _fields(*, lsr=3.0, funding=0.0, lsr_observed=None, funding_observed=None):
    return {
        "long_short_ratio": lsr_observed or _observed(lsr),
        "funding_rate": funding_observed or _observed(funding),
    }


def _snapshot(*, fields, m15=None, h1=None, regime=MarketRegime.RANGE):
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields=fields,
        candles={
            Timeframe.M15: prepend_flat_history(
                m15 if m15 is not None else _m15_flat(),
                next(r.minimum_bars for r in SPEC.candle_requirements if r.timeframe is Timeframe.M15),
            ),
            Timeframe.H1: prepend_flat_history(
                h1 if h1 is not None else _h1_flat(),
                next(r.minimum_bars for r in SPEC.candle_requirements if r.timeframe is Timeframe.H1),
            ),
        },
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(regime, frozenset(), ("fixture",), NOW, 1),
    )


def _context(snapshot):
    return DetectionContext(snapshot, _book(), SPEC, NOW)


def _detect(*, lsr, funding, **kwargs):
    return LsrFlatFundingFadeDetector().evaluate(
        _context(_snapshot(fields=_fields(lsr=lsr, funding=funding), **kwargs))
    )


@dataclass
class _Probe:
    detector_id: str = "rf6_lsr_flat_funding_fade"
    strategy_id: str = "RF6_lsr_flat_funding_scalp"
    evidence_group: EvidenceGroup = EvidenceGroup.POSITIONING_SENTIMENT
    calls: int = 0

    def evaluate(self, context):
        self.calls += 1
        return None


def _evaluate_with(detector, snapshot):
    return StrategyEvaluator({"rf6_lsr_flat_funding_fade": detector}).evaluate(
        DetectionContext(snapshot, _book(), SPEC, NOW),
        situation_hint="lsr_flat_funding_fade",
    )


# ── First-use field gate: both fields must pass requirements.py ──────────────


def test_missing_lsr_field_abstains_without_running_detector() -> None:
    probe = _Probe()
    fields = {"funding_rate": _observed(0.0)}
    opinions = _evaluate_with(probe, _snapshot(fields=fields))

    assert probe.calls == 0
    assert all(
        "required_field_missing:long_short_ratio" in item.disqualifiers
        for item in opinions
    )


def test_missing_funding_field_abstains_even_with_a_valid_lsr() -> None:
    probe = _Probe()
    fields = {"long_short_ratio": _observed(3.0)}
    opinions = _evaluate_with(probe, _snapshot(fields=fields))

    assert probe.calls == 0
    assert all(
        "required_field_missing:funding_rate" in item.disqualifiers for item in opinions
    )


def test_invalid_quality_lsr_abstains_without_running_detector() -> None:
    probe = _Probe()
    fields = _fields(lsr_observed=_observed(3.0, quality=FieldQuality.INVALID))
    opinions = _evaluate_with(probe, _snapshot(fields=fields))

    assert probe.calls == 0
    assert all(
        "required_field_quality:long_short_ratio:invalid" in item.disqualifiers
        for item in opinions
    )


def test_stale_lsr_bucket_abstains_without_running_detector() -> None:
    # The 5m-bucket event tolerance is 660s (04-7): a 661s-old bucket is stale.
    probe = _Probe()
    fields = _fields(lsr_observed=_observed(3.0, event_age=661.0, receive_age=100.0))
    opinions = _evaluate_with(probe, _snapshot(fields=fields))

    assert probe.calls == 0
    assert all(
        "required_field_event_stale:long_short_ratio" in item.disqualifiers
        for item in opinions
    )


def test_fresh_bucket_with_stale_receive_clock_abstains() -> None:
    # A 300s-old bucket is inside the event tolerance, but a fetch older than
    # the 180s receive tolerance must still be rejected.
    probe = _Probe()
    fields = _fields(lsr_observed=_observed(3.0, event_age=300.0, receive_age=181.0))
    opinions = _evaluate_with(probe, _snapshot(fields=fields))

    assert probe.calls == 0
    assert all(
        "required_field_receive_stale:long_short_ratio" in item.disqualifiers
        for item in opinions
    )


def test_valid_fields_pass_the_gate_and_run_the_detector() -> None:
    probe = _Probe()
    opinions = _evaluate_with(probe, _snapshot(fields=_fields(lsr=3.0, funding=0.0)))

    assert probe.calls == 1
    assert all(
        not any(reason.startswith("required_field") for reason in item.disqualifiers)
        for item in opinions
    )


def test_full_gate_plus_real_detector_yields_a_short_candidate() -> None:
    opinions = _evaluate_with(
        LsrFlatFundingFadeDetector(), _snapshot(fields=_fields(lsr=3.0, funding=0.0))
    )
    by_side = {item.side: item for item in opinions}

    short = by_side[Side.SHORT]
    assert short.disposition is OpinionDisposition.CANDIDATE
    assert {item.detector_id for item in short.detections} == {
        "rf6_lsr_flat_funding_fade"
    }
    assert by_side[Side.LONG].disposition is OpinionDisposition.ABSTAIN


# ── Legacy firing conditions (long_short_ratio_signal.py:45-186) ─────────────


def test_crowded_long_extreme_with_flat_funding_fires_short() -> None:
    detection = _detect(lsr=3.0, funding=0.0)

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.facts["long_short_ratio"] == pytest.approx(3.0)
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.REJECTION_BODY,
        AnchorKind.PRIOR_STOP,
    )


def test_crowded_short_extreme_with_flat_funding_fires_long() -> None:
    detection = _detect(lsr=0.3, funding=0.0)

    assert detection is not None
    assert detection.side is Side.LONG


def test_lsr_boundaries_are_inclusive_exactly_at_the_legacy_extremes() -> None:
    # Legacy :56 fires on lsr >= 2.5 or lsr <= 0.4 (both inclusive).
    short = _detect(lsr=_LSR_LONG_EXTREME, funding=0.0)
    long = _detect(lsr=_LSR_SHORT_EXTREME, funding=0.0)

    assert short is not None and short.side is Side.SHORT
    assert long is not None and long.side is Side.LONG
    assert _detect(lsr=_LSR_LONG_EXTREME - 1e-4, funding=0.0) is None
    assert _detect(lsr=_LSR_SHORT_EXTREME + 1e-4, funding=0.0) is None


def test_funding_flat_gate_is_the_weapon_identity() -> None:
    # funding_sign is flat only for -0.00005 <= funding <= +0.00005 (inclusive,
    # regime_classifier.py:194-198); anything beyond must not fire.
    assert _detect(lsr=3.0, funding=_FLAT_BOUND) is not None
    assert _detect(lsr=3.0, funding=-_FLAT_BOUND) is not None
    assert _detect(lsr=3.0, funding=_FLAT_BOUND + 1e-6) is None
    assert _detect(lsr=3.0, funding=-_FLAT_BOUND - 1e-6) is None


def test_strong_1h_trend_blocks_the_crowd_fade() -> None:
    # Legacy :73 blocks when ADX(14) >= 28.
    assert _detect(lsr=3.0, funding=0.0, h1=_h1_trending()) is None


def test_adx_boundary_fires_just_below_and_blocks_inclusively_at_28() -> None:
    # Legacy :73 (and detectors.py:161) block inclusively at ADX(14) >= 28. Two
    # downward-drift 1h fixtures differ only in ADX (probe 27.956 vs 28.599); RF6
    # has no EMA gate, so the fire -> block flip isolates the inclusive-block ADX
    # boundary.
    fires = _detect(lsr=3.0, funding=0.0, h1=_h1_adx_just_below_28())
    assert fires is not None and fires.side is Side.SHORT
    assert _detect(lsr=3.0, funding=0.0, h1=_h1_adx_at_28()) is None


def test_oversold_rsi_blocks_short_and_overbought_rsi_blocks_long() -> None:
    # Legacy :87/:121 guards (short at RSI <= 28, long at RSI >= 72).
    assert _detect(lsr=3.0, funding=0.0, m15=_m15_falling()) is None
    assert _detect(lsr=0.3, funding=0.0, m15=_m15_rising()) is None


def test_trend_and_unknown_regimes_fail_closed() -> None:
    for regime in (MarketRegime.TREND, MarketRegime.UNKNOWN):
        assert _detect(lsr=3.0, funding=0.0, regime=regime) is None


@pytest.mark.parametrize("overlay", GATING_OVERLAYS)
def test_blocked_overlay_fails_closed(overlay) -> None:
    # detectors.py:57-68 _BLOCKED_OVERLAYS is consumed at :124 — mirrors RF4's
    # overlay veto. Every MarketOverlay member is blocked, so a stressed regime
    # vetoes the crowd fade regardless of the LSR/funding/trend evidence.
    snapshot = _snapshot(fields=_fields(lsr=3.0, funding=0.0))
    snapshot = replace(
        snapshot,
        market_conditions=replace(
            snapshot.market_conditions, overlays=frozenset({overlay})
        ),
    )
    assert LsrFlatFundingFadeDetector().evaluate(_context(snapshot)) is None


# ── Blueprint geometry (04 owns SL/TP) ───────────────────────────────────────


def test_short_blueprint_uses_the_one_atr_legacy_stop_distance() -> None:
    snapshot = _snapshot(fields=_fields(lsr=3.0, funding=0.0))
    detection = LsrFlatFundingFadeDetector().evaluate(_context(snapshot))
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=Side.SHORT,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="lsr_flat_funding_fade",
    )
    result = materialize_scenario(opinion, _book(), snapshot, all_blueprints(), structure_policy=_NO_STRUCTURE_GATE, stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    atr = detection.facts["atr_15m"]
    trigger_close = detection.facts["trigger_close"]
    assert candidate.invalidation.boundary == pytest.approx(
        trigger_close + _STOP_ATR_MULT * atr
    )
    assert candidate.invalidation.noise_buffer == pytest.approx(_STOP_ATR_MULT * atr)
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low
    assert candidate.legs[0].trigger.timeframe == Timeframe.M15.value


def test_blueprint_fails_closed_without_a_fade_direction_level() -> None:
    snapshot = _snapshot(fields=_fields(lsr=0.3, funding=0.0))
    detection = LsrFlatFundingFadeDetector().evaluate(_context(snapshot))
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=Side.LONG,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="lsr_flat_funding_fade",
    )
    book = replace(_book(), resistances=())

    with pytest.raises(BlueprintCannotMaterialize) as exc_info:
        LsrFlatFundingScalpBlueprint().materialize(opinion, book, snapshot)
    assert exc_info.value.code == "rf6_no_valid_target"


# ── Arsenal wiring: full ACTIVE roster with the first field-based weapons ────


def test_arsenal_validates_active_weapons_including_rf4_and_rf6() -> None:
    active = tuple(
        manifest
        for manifest in manifests()
        if manifest.spec.state.runs_detectors
    )
    validate_arsenal(active)

    registry = assembly().strategy_registry
    observed_ids = {spec.strategy_id for spec in registry.active_specs}
    assert len(observed_ids) == 19
    assert {"RF4_funding_fade_scalp", "RF6_lsr_flat_funding_scalp"} <= observed_ids
    # 2026-09-05 로스터: 둘 다 관측 전용 — 관측은 계속하되 진입 후보는 만들지 않는다.
    assert {"RF4_funding_fade_scalp", "RF6_lsr_flat_funding_scalp"} <= {
        spec.strategy_id for spec in registry.passive_specs
    }


def test_rf6_declares_both_typed_field_requirements() -> None:
    spec = assembly().strategy_registry.require("RF6_lsr_flat_funding_scalp")
    by_name = {item.name: item for item in spec.field_requirements}

    assert set(by_name) == {"funding_rate", "long_short_ratio"}
    for requirement in by_name.values():
        assert requirement.allowed_sources == frozenset({SOURCE_NAME})
        assert requirement.value_kind is FieldValueKind.NUMBER
    assert WEAPON.strategy_id == "RF6_lsr_flat_funding_scalp"
    assert all_blueprints().require("RF6_LSR_FLAT_FUNDING_SCALP_V1") is not None


# ── near-miss census (2026-09-06): the stand-down names its guard ─────────────────────────────────


def _guard_trace(*, lsr=3.0, funding=0.0, **kwargs):
    from auto_trade.strategies.detector import DetectionTrace

    detector = LsrFlatFundingFadeDetector()
    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    context = replace(
        _context(_snapshot(fields=_fields(lsr=lsr, funding=funding), **kwargs)),
        trace=trace,
    )
    assert detector.evaluate(context) is None
    return trace


def _guard(*, lsr=3.0, funding=0.0, **kwargs) -> str | None:
    return _guard_trace(lsr=lsr, funding=funding, **kwargs).reason_for(_DETECTOR_ID)


def test_rf6_names_the_guard_that_stopped_it() -> None:
    """RF6 는 PASSIVE 로스터에서 하루 수천 프레임을 ``uninstrumented`` 로 흘렸다 — 이제 어느 전제가
    빠졌는지(펀딩 비평탄 / 군중 미극단 / 1h 추세 / RSI 소진) 이름으로 남는다."""
    assert _guard(funding=0.001) == "funding_not_flat"
    assert _guard(lsr=1.0) == "lsr_not_extreme"
    assert _guard(h1=_h1_trending()) == "h1_adx_above_max"
    assert _guard(m15=_m15_falling()) == "rsi_too_extended"

    # first reason wins: funding flatness is read before the crowd extreme
    assert _guard(lsr=1.0, funding=0.001) == "funding_not_flat"


# ── 근접-실패 margin (PLAN #24): 문턱 가드는 **다이얼까지의 거리**도 남긴다 ─────────────


def test_rf6_reports_how_far_the_crowd_read_was_from_the_dial() -> None:
    """RF6 의 50분 라이브 근접-실패는 100% ``lsr_not_extreme`` 이었다 — 군중이 다이얼 코앞(2.4)이었는지
    한복판(1.0)이었는지 원장이 구분하지 못했다. 양측 밴드는 **넘어야 하는 가장 가까운 가장자리**로
    거리를 잰다(1.0 = 가장자리)."""
    crowded = _guard_trace(lsr=2.0)
    assert crowded.reason_for(_DETECTOR_ID) == "lsr_not_extreme"
    # 2.0 / 2.5 = 0.8 (long 쪽 가장자리) vs 0.4 / 2.0 = 0.2 (short 쪽) → 가까운 쪽이 남는다
    assert crowded.margin_for(_DETECTOR_ID) == pytest.approx(0.8)

    mirrored = _guard_trace(lsr=0.5)
    assert mirrored.reason_for(_DETECTOR_ID) == "lsr_not_extreme"
    assert mirrored.margin_for(_DETECTOR_ID) == pytest.approx(0.4 / 0.5)

    # 최대측(평탄 펀딩) 가드는 threshold / measured 로 뒤집힌다
    not_flat = _guard_trace(funding=0.001)
    assert not_flat.reason_for(_DETECTOR_ID) == "funding_not_flat"
    assert not_flat.margin_for(_DETECTOR_ID) == pytest.approx(0.00005 / 0.001)

    # 문턱이 아닌 가드(레짐 부적합)는 거리를 만들지 않는다
    wrong_regime = _guard_trace(regime=MarketRegime.TREND)
    assert wrong_regime.reason_for(_DETECTOR_ID) == "regime_not_usable:trend"
    assert wrong_regime.margin_for(_DETECTOR_ID) is None
