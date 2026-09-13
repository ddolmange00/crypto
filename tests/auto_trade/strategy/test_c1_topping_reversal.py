from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.scenario.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.observe.models import CandleBar, MarketRegime
from auto_trade.scenario.structure_location import StructureLocationPolicy
from auto_trade.scenario.materializer import MaterializationAction, materialize_scenario
from auto_trade.scenario.registry import BlueprintRegistry
from auto_trade.strategy.confluence import combine_detections
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.models import AnchorKind, EvidenceGroup, Side
from auto_trade.strategy.pattern_primitives import PatternGeometry
from auto_trade.weapons.C1_topping_reversal_swing.detectors import (
    DoubleBottomStructureDetector,
    DoubleTopStructureDetector,
    FallingWedgeStructureDetector,
    HeadShouldersStructureDetector,
    InverseHeadShouldersStructureDetector,
    RisingWedgeStructureDetector,
)
from auto_trade.weapons.C1_topping_reversal_swing.manifest import WEAPON
from tests.auto_trade.strategy.test_pilot_detectors import NOW, _book, _snapshot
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


def _bars(closes, highs=None, lows=None, volumes=None):
    highs = list(highs or [value + 0.5 for value in closes])
    lows = list(lows or [value - 0.5 for value in closes])
    volumes = list(volumes or [100.0] * len(closes))
    start = NOW - timedelta(minutes=15 * len(closes))
    return tuple(
        CandleBar(
            open_time=start + timedelta(minutes=15 * index),
            close_time=start + timedelta(minutes=15 * (index + 1)),
            open=close,
            high=highs[index],
            low=lows[index],
            close=close,
            volume=volumes[index],
        )
        for index, close in enumerate(closes)
    )


def _interpolate(start, end, count):
    if count == 1:
        return [end]
    return [start + (end - start) * index / (count - 1) for index in range(count)]


def _double_top(*, break_close=97.0, prior_uptrend=True):
    prefix = _interpolate(80.0, 99.0, 20) if prior_uptrend else [99.0] * 20
    closes = (
        prefix
        + _interpolate(100.0, 109.0, 6)
        + _interpolate(107.0, 99.0, 7)
        + _interpolate(100.0, 108.8, 8)
        + _interpolate(107.0, 99.0, 18)
        + [break_close]
    )
    highs = [value + 0.4 for value in closes]
    lows = [value - 0.4 for value in closes]
    highs[25] = 110.0
    lows[32] = 98.0
    highs[40] = 109.8
    return _bars(closes, highs, lows)


def _head_shoulders(*, break_close=99.0, prior_uptrend=True):
    prefix = _interpolate(82.0, 100.0, 20) if prior_uptrend else [100.0] * 20
    closes = prefix + [101.0] * 39 + [break_close]
    highs = [value + 0.4 for value in closes]
    lows = [value - 0.4 for value in closes]
    highs[24], highs[32], highs[40] = 108.0, 114.0, 108.5
    lows[28], lows[36] = 100.0, 101.0
    for center in (24, 32, 40):
        for distance in (1, 2, 3):
            highs[center - distance] = min(highs[center - distance], highs[center] - distance)
            highs[center + distance] = min(highs[center + distance], highs[center] - distance)
    return _bars(closes, highs, lows)


def _rising_wedge(*, break_wick_only=False):
    count = 60
    closes = [100.0 + 0.325 * index for index in range(count - 1)]
    highs = [value + 0.5 for value in closes]
    lows = [value - 0.5 for value in closes]
    for index, price in ((8, 108.0), (20, 111.0), (32, 114.0), (44, 117.0)):
        highs[index] = price
    for index, price in ((12, 98.8), (24, 103.6), (36, 108.4), (48, 113.2)):
        lows[index] = price
    fitted_support_at_break = 117.6
    break_close = fitted_support_at_break + 0.2 if break_wick_only else fitted_support_at_break - 0.3
    closes.append(break_close)
    highs.append(break_close + 0.5)
    lows.append(fitted_support_at_break - 0.6)
    return _bars(closes, highs, lows)


def _context(series, *, parameters=None):
    spec = WEAPON.spec
    if parameters:
        merged = dict(spec.parameters)
        merged.update(parameters)
        spec = replace(spec, parameters=merged)
    return DetectionContext(
        _snapshot(
            regime=MarketRegime.TREND,
            m15=prepend_flat_history(
                series, WEAPON.spec.candle_requirements[0].minimum_bars
            ),
        ),
        _book(),
        spec,
        NOW,
    )


def _reflect(series, axis=210.0):
    return tuple(
        replace(
            bar,
            open=axis - bar.open,
            high=axis - bar.low,
            low=axis - bar.high,
            close=axis - bar.close,
        )
        for bar in series
    )


def _opinion(detection, *, side=Side.SHORT):
    return combine_detections(
        WEAPON.spec,
        (detection,),
        side=side,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="topping_reversal",
    )


@pytest.mark.parametrize(
    ("detector", "series", "pattern_type", "measured"),
    (
        (DoubleTopStructureDetector(), _double_top(), "double_top", True),
        (HeadShouldersStructureDetector(), _head_shoulders(), "head_shoulders", True),
        (RisingWedgeStructureDetector(), _rising_wedge(), "rising_wedge", False),
    ),
)
def test_c1_subtype_detectors_emit_short_closed_pattern_geometry(
    detector, series, pattern_type, measured
) -> None:
    detection = detector.evaluate(_context(series))

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.evidence_group is EvidenceGroup.STRUCTURE
    assert detection.observed_at == series[-1].close_time
    assert detection.expires_at > detection.observed_at
    assert {anchor.kind.value for anchor in detection.micro_anchors} >= {
        "pattern_neckline",
        "pattern_invalidity",
    }
    assert ("measured_move" in {anchor.kind.value for anchor in detection.micro_anchors}) is measured
    assert all(
        isinstance(anchor.geometry_payload, PatternGeometry)
        and anchor.geometry_payload.pattern_type == pattern_type
        and anchor.geometry_payload.break_bar_close_time == series[-1].close_time
        for anchor in detection.micro_anchors
    )
    forbidden = {"entry_price", "stop_loss", "take_profit", "qty", "leverage", "order_type"}
    assert forbidden.isdisjoint(detection.__dataclass_fields__)
    assert forbidden.isdisjoint(detection.facts)


@pytest.mark.parametrize(
    ("detector", "series", "pattern_type"),
    (
        (DoubleBottomStructureDetector(), _double_top(), "double_bottom"),
        (
            InverseHeadShouldersStructureDetector(),
            _head_shoulders(),
            "inverse_head_shoulders",
        ),
        (FallingWedgeStructureDetector(), _rising_wedge(), "falling_wedge"),
    ),
)
def test_c1_long_detectors_are_price_reflections_without_future_bars(
    detector, series, pattern_type
) -> None:
    reflected = _reflect(series)
    detection = detector.evaluate(_context(reflected))

    assert detection is not None
    assert detection.side is Side.LONG
    assert detection.observed_at == reflected[-1].close_time
    assert detection.facts["pattern_type"] == pattern_type
    neckline = next(
        anchor for anchor in detection.micro_anchors
        if anchor.kind is AnchorKind.PATTERN_NECKLINE
    )
    invalidation = next(
        anchor for anchor in detection.micro_anchors
        if anchor.kind.value == "pattern_invalidity"
    )
    assert neckline.role.value == "resistance"
    assert invalidation.role.value == "support"


def test_double_top_requires_strict_closed_break_and_prior_uptrend() -> None:
    detector = DoubleTopStructureDetector()
    positive = detector.evaluate(_context(_double_top()))
    assert positive is not None
    neckline = next(
        anchor for anchor in positive.micro_anchors if anchor.kind == AnchorKind.PATTERN_NECKLINE
    )

    assert detector.evaluate(_context(_double_top(break_close=neckline.band.low))) is None
    assert detector.evaluate(_context(_double_top(prior_uptrend=False))) is None


def test_head_shoulders_uses_right_shoulder_as_typed_invalidation() -> None:
    detection = HeadShouldersStructureDetector().evaluate(_context(_head_shoulders()))
    assert detection is not None
    invalidation = next(
        anchor for anchor in detection.micro_anchors if anchor.kind.value == "pattern_invalidity"
    )
    assert invalidation.band.mid == pytest.approx(108.5)


def test_rising_wedge_requires_fitted_support_close_break_not_wick_only() -> None:
    detector = RisingWedgeStructureDetector()
    assert detector.evaluate(_context(_rising_wedge())) is not None
    assert detector.evaluate(_context(_rising_wedge(break_wick_only=True))) is None


def test_rising_wedge_invalidation_is_upper_line_not_broken_support() -> None:
    detection = RisingWedgeStructureDetector().evaluate(_context(_rising_wedge()))
    assert detection is not None
    neckline = next(
        anchor for anchor in detection.micro_anchors if anchor.kind.value == "pattern_neckline"
    )
    invalidation = next(
        anchor for anchor in detection.micro_anchors if anchor.kind.value == "pattern_invalidity"
    )
    # SHORT invalidation must sit on the upper wedge line (reaction high),
    # strictly above the broken support — not equal to the neckline (grok S1).
    assert invalidation.band.mid > neckline.band.mid


def test_c1_anchor_identity_binds_configuration_and_replay_is_deterministic() -> None:
    detector = DoubleTopStructureDetector()
    context = _context(_double_top())
    first = detector.evaluate(context)
    second = detector.evaluate(context)
    changed = detector.evaluate(
        _context(_double_top(), parameters={"pattern_neckline_tolerance_atr": 0.08})
    )

    assert first is not None and first == second
    assert changed is not None
    assert first.micro_anchors != changed.micro_anchors


def test_c1_blueprint_revalidates_breakdown_and_uses_levelbook_target() -> None:
    series = _double_top()
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=series)
    detection = DoubleTopStructureDetector().evaluate(_context(series))
    assert detection is not None

    result = materialize_scenario(
        _opinion(detection),
        _book(),
        snapshot,
        BlueprintRegistry((WEAPON.blueprint,)),
        stop_policy=_NO_STOP_GATE)
        BlueprintRegistry((WEAPON.blueprint,)), structure_policy=_GEOMETRY_ONLY_GATE
    )

    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate is not None
    candidate = result.candidate
    assert candidate.side is Side.SHORT
    assert candidate.legs[0].trigger.not_before == series[-1].close_time
    assert candidate.legs[0].trigger.max_wait_seconds == 4500
    assert candidate.legs[0].trigger.timeframe == "15m"
    assert candidate.payoff.targets[0].anchor_id == "support-deep"
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low
    assert candidate.invalidation.boundary > candidate.legs[0].band.high


def test_c1_blueprint_rejects_when_source_breakdown_no_longer_confirms() -> None:
    series = _double_top()
    detection = DoubleTopStructureDetector().evaluate(_context(series))
    assert detection is not None
    neckline = next(
        anchor for anchor in detection.micro_anchors if anchor.kind == AnchorKind.PATTERN_NECKLINE
    )
    last = replace(
        series[-1],
        high=max(series[-1].high, neckline.band.low),
        close=neckline.band.low,
    )
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=series[:-1] + (last,))

    result = materialize_scenario(
        _opinion(detection),
        _book(),
        snapshot,
        BlueprintRegistry((WEAPON.blueprint,)),
        stop_policy=_NO_STOP_GATE)
        BlueprintRegistry((WEAPON.blueprint,)), structure_policy=_GEOMETRY_ONLY_GATE
    )

    assert result.action is MaterializationAction.REJECT
    assert result.code == "pattern_breakdown_not_confirmed"


def test_c1_long_blueprint_has_mirrored_stop_target_and_trigger_geometry() -> None:
    series = _reflect(_double_top())
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=series)
    detection = DoubleBottomStructureDetector().evaluate(_context(series))
    assert detection is not None

    result = materialize_scenario(
        _opinion(detection, side=Side.LONG),
        _book(),
        snapshot,
        BlueprintRegistry((WEAPON.blueprint,)),
        stop_policy=_NO_STOP_GATE)
        BlueprintRegistry((WEAPON.blueprint,)), structure_policy=_GEOMETRY_ONLY_GATE
    )

    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate is not None
    candidate = result.candidate
    assert candidate.side is Side.LONG
    assert candidate.legs[0].trigger.event == "c1_bottoming_neckline_retest"
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.payoff.targets[0].band.low > candidate.legs[0].band.high


def test_c1_long_apex_pattern_fails_closed_when_boundary_geometry_is_missing() -> None:
    series = _reflect(_rising_wedge())
    detection = FallingWedgeStructureDetector().evaluate(_context(series))
    assert detection is not None
    geometry = detection.micro_anchors[0].geometry_payload
    assert isinstance(geometry, PatternGeometry)
    malformed = replace(geometry, apex_index=None)
    detection = replace(
        detection,
        micro_anchors=tuple(
            replace(anchor, geometry_payload=malformed)
            for anchor in detection.micro_anchors
        ),
    )

    result = materialize_scenario(
        _opinion(detection, side=Side.LONG),
        _book(),
        _snapshot(regime=MarketRegime.TREND, m15=series),
        BlueprintRegistry((WEAPON.blueprint,)),
        stop_policy=_NO_STOP_GATE)
        BlueprintRegistry((WEAPON.blueprint,)), structure_policy=_GEOMETRY_ONLY_GATE
    )

    assert result.action is MaterializationAction.REJECT
    assert result.code == "pattern_boundary_geometry_missing"


def test_c1_manifest_is_direction_symmetric_with_exact_six_subtype_detectors() -> None:
    assert WEAPON.spec.supported_sides == frozenset({Side.LONG, Side.SHORT})
    assert WEAPON.spec.required_evidence == frozenset({EvidenceGroup.STRUCTURE})
    assert WEAPON.spec.detector_ids == (
        "c1_double_top_structure",
        "c1_head_shoulders_structure",
        "c1_rising_wedge_structure",
        "c1_double_bottom_structure",
        "c1_inverse_head_shoulders_structure",
        "c1_falling_wedge_structure",
    )


# ── 근접-실패 census (2026-09-06): the stand-down names its guard ─────────────────


def _guard_trace(detector, context):
    from auto_trade.strategy.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(detector, context) -> str | None:
    return _guard_trace(detector, context).reason_for(detector.detector_id)


def test_c1_names_the_guard_that_stopped_the_pattern() -> None:
    """여섯 하위형이 각자 어디서 멈췄는지 원장에 남긴다 — 패턴 부재와 확인 실패는 다른 병이다."""
    detector = DoubleTopStructureDetector()
    positive = detector.evaluate(_context(_double_top()))
    assert positive is not None
    neckline = next(
        anchor for anchor in positive.micro_anchors if anchor.kind == AnchorKind.PATTERN_NECKLINE
    )

    # ① 패턴은 완성됐지만 확인 종가가 넥라인을 못 깼다.
    assert (
        _guard(detector, _context(_double_top(break_close=neckline.band.low)))
        == "no_neckline_breakdown"
    )
    # ② 기하는 같은데 그 앞의 상승 구간이 없다 = 천장이 아니다.
    assert _guard(detector, _context(_double_top(prior_uptrend=False))) == "no_prior_uptrend"
    # ③ 두 가드가 동시에 실패하면 **앞선** 가드가 사유다(첫 사유가 이긴다).
    assert (
        _guard(
            detector,
            _context(_double_top(break_close=neckline.band.low, prior_uptrend=False)),
        )
        == "no_prior_uptrend"
    )
    # ④ 쐐기는 같은 부재를 자기 기하(적합 지지선)로 이름 붙인다 — 꼬리만 뚫은 봉.
    assert (
        _guard(RisingWedgeStructureDetector(), _context(_rising_wedge(break_wick_only=True)))
        == "no_neckline_breakdown"
    )
    # ⑤ 이 무기가 매매하지 않는 레짐은 공통 primitive 가 먼저 이름 붙인다.
    context = _context(_double_top())
    ranging = replace(
        context,
        snapshot=replace(
            context.snapshot,
            market_conditions=replace(
                context.snapshot.market_conditions, primary_regime=MarketRegime.RANGE
            ),
        ),
    )
    assert _guard(detector, ranging) == "regime_not_usable:range"


# ── 근접-실패 margin (PLAN #24): 문턱 가드는 **다이얼까지의 거리**도 남긴다 ─────────────


def test_c1_reports_how_far_the_pivot_geometry_was_from_the_dial() -> None:
    """"쌍봉이 아니었다" 는 카운트만으로는 분리·나이 다이얼을 얼마나 풀어야 하는지 말하지 못한다.
    봉 수 다이얼은 무차원 비율(measured / threshold)로 남아 "다이얼 N 으로 풀면 몇 프레임" 이 된다.

    손계산: fixture 의 두 고점 피벗은 **15 봉**(index 25 -> 40) 떨어져 있다 — 분리 다이얼을 30 으로
    두면 거리는 정확히 0.5, 상한(100)으로 두면 0.15 다.
    """
    detector = DoubleTopStructureDetector()
    half = _guard_trace(
        detector,
        _context(_double_top(), parameters={"c1_double_min_separation": 30}),
    )
    assert half.reason_for(detector.detector_id) == "pivot_separation_below_min"
    assert half.margin_for(detector.detector_id) == pytest.approx(15 / 30)

    ceiling = _guard_trace(
        detector,
        _context(_double_top(), parameters={"c1_double_min_separation": 100}),
    )
    assert ceiling.margin_for(detector.detector_id) == pytest.approx(15 / 100)

    # 최대측(피벗 나이) 가드는 threshold / measured 로 뒤집힌다
    aged = _guard_trace(
        detector, _context(_double_top(), parameters={"c1_double_max_age": 1})
    )
    assert aged.reason_for(detector.detector_id) == "pivot_age_above_max"
    assert 0.0 < aged.margin_for(detector.detector_id) < 1.0

    # 선행 상승 구간의 부재는 문턱 미달이 아니다 — 거리가 없다
    absent = _guard_trace(detector, _context(_double_top(prior_uptrend=False)))
    assert absent.reason_for(detector.detector_id) == "no_prior_uptrend"
    assert absent.margin_for(detector.detector_id) is None


# ── 미러 병합 계약 (S09) ─────────────────────────────────────────────────────────
def test_every_mirror_guard_map_covers_the_shared_kernel_reject_vocabulary() -> None:
    """공용 커널의 중립 reject key 전량이 이 무기의 census 코드로 옮겨지는지 — 전수성.

    누락은 런타임 ``KeyError`` 가 되므로(그 프레임이 사유 없이 죽는다) 계약을 여기서 잠근다.
    반대로 남는 키는 죽은 매핑이라 실제 커널 어휘와 갈라진 것이다.
    """
    from auto_trade.weapons.C1_topping_reversal_swing.detectors import MIRROR_GUARD_MAPS

    declared = {row[0] for row in MIRROR_GUARD_MAPS}
    assert declared == {detector.detector_id for detector in WEAPON.detectors}
    for detector_id, guards, kernel_keys in MIRROR_GUARD_MAPS:
        assert set(guards) == set(kernel_keys), detector_id
        assert all(code and code.strip() == code for code in guards.values()), detector_id


@pytest.mark.parametrize(
    ("detector", "series"),
    (
        (DoubleTopStructureDetector(), _double_top()),
        (DoubleBottomStructureDetector(), _reflect(_double_top())),
        (HeadShouldersStructureDetector(), _head_shoulders()),
        (InverseHeadShouldersStructureDetector(), _reflect(_head_shoulders())),
        (RisingWedgeStructureDetector(), _rising_wedge()),
        (FallingWedgeStructureDetector(), _reflect(_rising_wedge())),
    ),
)
def test_emission_dials_are_read_after_the_guards_not_before(detector, series) -> None:
    """``pattern_strength`` 판독은 **가드 뒤**여야 한다 — 병합이 그 순서를 앞당기지 않았음.

    반례 계약(S08 Codex S2 회귀): 범위 밖 다이얼을 얹은 채 **기권하는** 프레임은 여전히
    기권해야 한다(설정 오류로 죽지 않는다). 같은 다이얼로 **발화하는** 프레임은 죽어야
    한다 — 그래야 이 테스트가 공허하지 않다(다이얼이 실제로 읽힌다는 증거).
    """
    from auto_trade.strategy.detector import DetectorConfigurationError

    out_of_bounds = {"pattern_strength": 1.5}
    flat = _bars([100.0] * 64)

    assert detector.evaluate(_context(flat, parameters=out_of_bounds)) is None
    with pytest.raises(DetectorConfigurationError):
        detector.evaluate(_context(series, parameters=out_of_bounds))
