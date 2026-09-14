from dataclasses import replace

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.market_data.models import CandleBar, MarketRegime
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.setup.registry import BlueprintRegistry
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.models import EvidenceGroup, Side
from auto_trade.strategies.pattern_primitives import PatternGeometry
from auto_trade.strategies.trend_resume.C2_bear_continuation_swing.detectors import (
    AscendingTriangleStructureDetector,
    BearFlagStructureDetector,
    BullFlagStructureDetector,
    DescendingTriangleStructureDetector,
    _wilder_adx,
)
from auto_trade.strategies.trend_resume.C2_bear_continuation_swing.manifest import WEAPON
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _book, _snapshot
from tests.auto_trade.strategies.warmup_support import prepend_flat_history

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


def _bars(closes, highs=None, lows=None, volumes=None):
    from datetime import timedelta

    highs = list(highs or [value + 0.5 for value in closes])
    lows = list(lows or [value - 0.5 for value in closes])
    volumes = list(volumes or [100.0] * len(closes))
    start = NOW - timedelta(minutes=15 * len(closes))
    return tuple(
        CandleBar(
            open_time=start + timedelta(minutes=15 * index),
            close_time=start + timedelta(minutes=15 * (index + 1)),
            open=close,
            high=max(highs[index], close),
            low=min(lows[index], close),
            close=close,
            volume=volumes[index],
        )
        for index, close in enumerate(closes)
    )


def _bear_flag(*, break_close=102.0, flag_down=False, prior_downtrend=True):
    prefix = [140.0 - 0.6 * index for index in range(40)] if prior_downtrend else [116.6] * 40
    pole = [116.0, 114.0, 112.0, 110.0, 108.0, 106.0, 104.0, 102.0]
    if flag_down:
        flag = [104.5, 104.0, 103.5, 103.0, 102.5, 102.0]
    else:
        flag = [103.0, 103.2, 103.4, 103.6, 103.8, 104.0]
    closes = prefix + pole + flag + [break_close]
    highs = [value + 0.45 for value in closes]
    lows = [value - 0.45 for value in closes]
    return _bars(closes, highs, lows)


def _descending_triangle(*, break_close=94.0, equal_recent_high=False, prior_downtrend=True):
    prefix = [135.0 - 0.5 * index for index in range(15)] if prior_downtrend else [128.0] * 15
    formation = [110.0 - 12.5 * index / 43 for index in range(44)]
    closes = prefix + formation + [break_close]
    highs = [value + 0.4 for value in closes]
    lows = [value - 0.4 for value in closes]
    for index, price in ((20, 114.0), (30, 110.0), (40, 106.0), (50, 102.0)):
        closes[index] = price - 0.4
        highs[index] = price
    if equal_recent_high:
        highs[50] = highs[40]
    for index, price in ((24, 95.0), (34, 95.1), (44, 94.9), (53, 95.0)):
        lows[index] = price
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
        situation_hint="bear_continuation",
    )


@pytest.mark.parametrize(
    ("detector", "series", "pattern_type"),
    (
        (BearFlagStructureDetector(), _bear_flag(), "bear_flag"),
        (DescendingTriangleStructureDetector(), _descending_triangle(), "descending_triangle"),
    ),
)
def test_c2_subtype_detectors_emit_short_closed_pattern_geometry(
    detector, series, pattern_type
) -> None:
    detection = detector.evaluate(_context(series))

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.evidence_group is EvidenceGroup.STRUCTURE
    assert {anchor.kind.value for anchor in detection.micro_anchors} == {
        "pattern_neckline",
        "pattern_invalidity",
        "measured_move",
    }
    assert all(
        isinstance(anchor.geometry_payload, PatternGeometry)
        and anchor.geometry_payload.pattern_type == pattern_type
        for anchor in detection.micro_anchors
    )


def test_bear_flag_requires_prior_decline_up_or_flat_parallel_channel_and_strict_break() -> None:
    detector = BearFlagStructureDetector()
    positive = detector.evaluate(_context(_bear_flag()))
    assert positive is not None
    neckline = next(anchor for anchor in positive.micro_anchors if anchor.kind.value == "pattern_neckline")

    assert detector.evaluate(_context(_bear_flag(break_close=neckline.band.low))) is None
    assert detector.evaluate(_context(_bear_flag(flag_down=True))) is None
    assert detector.evaluate(_context(_bear_flag(prior_downtrend=False))) is None


def test_c2_adx_threshold_is_inclusive_and_parameter_owned() -> None:
    series = _bear_flag()
    adx = _wilder_adx(
        prepend_flat_history(series[:-1], 140), 14
    )
    assert adx is not None
    detector = BearFlagStructureDetector()

    assert detector.evaluate(_context(series, parameters={"c2_adx_min": adx})) is not None
    assert detector.evaluate(
        _context(series, parameters={"c2_adx_min": adx + 0.001})
    ) is None


@pytest.mark.parametrize(
    ("detector", "series", "pattern_type"),
    (
        (BullFlagStructureDetector(), _bear_flag(), "bull_flag"),
        (
            AscendingTriangleStructureDetector(),
            _descending_triangle(),
            "ascending_triangle",
        ),
    ),
)
def test_c2_long_detectors_are_price_reflections_without_future_bars(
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
        if anchor.kind.value == "pattern_neckline"
    )
    invalidation = next(
        anchor for anchor in detection.micro_anchors
        if anchor.kind.value == "pattern_invalidity"
    )
    assert neckline.role.value == "resistance"
    assert invalidation.role.value == "support"


def test_descending_triangle_requires_strictly_lower_highs_and_close_break() -> None:
    detector = DescendingTriangleStructureDetector()
    positive = detector.evaluate(_context(_descending_triangle()))
    assert positive is not None
    neckline = next(anchor for anchor in positive.micro_anchors if anchor.kind.value == "pattern_neckline")

    assert detector.evaluate(_context(_descending_triangle(break_close=neckline.band.low))) is None
    assert detector.evaluate(_context(_descending_triangle(equal_recent_high=True))) is None
    assert detector.evaluate(_context(_descending_triangle(prior_downtrend=False))) is None


def test_bear_flag_volume_is_advisory_not_a_required_gate() -> None:
    detector = BearFlagStructureDetector()
    baseline = detector.evaluate(_context(_bear_flag()))
    zero_volume = tuple(replace(bar, volume=0.0) for bar in _bear_flag())
    changed = detector.evaluate(_context(zero_volume))

    assert baseline is not None and changed is not None
    assert "volume_ratio" in baseline.facts
    assert "volume_ratio" in changed.facts


def test_c2_blueprint_revalidates_breakdown_and_uses_retest_only_entry() -> None:
    series = _bear_flag()
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=series)
    detection = BearFlagStructureDetector().evaluate(_context(series))
    assert detection is not None

    result = materialize_scenario(
        _opinion(detection),
        _book(),
        snapshot,
        BlueprintRegistry((WEAPON.blueprint,)),
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate is not None
    candidate = result.candidate
    assert candidate.legs[0].trigger.event == "c2_bear_cont_retest"
    assert candidate.legs[0].trigger.not_before == series[-1].close_time
    assert candidate.legs[0].trigger.max_wait_seconds == 4500
    assert candidate.payoff.targets[0].anchor_id == "support-100"
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low


def test_c2_blueprint_rejects_levelbook_structure_beyond_measured_cap() -> None:
    series = _bear_flag()
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=series)
    detection = BearFlagStructureDetector().evaluate(_context(series))
    assert detection is not None
    book = _book()
    beyond = replace(
        book.supports[0],
        id="support-beyond-measured",
        lo=80.0,
        mid=81.0,
        hi=82.0,
    )
    book = replace(book, supports=(beyond,))

    result = materialize_scenario(
        _opinion(detection),
        book,
        snapshot,
        BlueprintRegistry((WEAPON.blueprint,)),
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.REJECT
    assert result.code == "pattern_target_missing"


def test_c2_long_blueprint_has_mirrored_stop_target_and_trigger_geometry() -> None:
    series = _reflect(_bear_flag())
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=series)
    detection = BullFlagStructureDetector().evaluate(_context(series))
    assert detection is not None

    result = materialize_scenario(
        _opinion(detection, side=Side.LONG),
        _book(),
        snapshot,
        BlueprintRegistry((WEAPON.blueprint,)),
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate is not None
    candidate = result.candidate
    assert candidate.side is Side.LONG
    assert candidate.legs[0].trigger.event == "c2_bull_cont_retest"
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.payoff.targets[0].band.low > candidate.legs[0].band.high


def test_c2_long_opinion_rejects_a_short_only_pattern_subtype() -> None:
    series = _reflect(_bear_flag())
    detection = BullFlagStructureDetector().evaluate(_context(series))
    assert detection is not None
    geometry = detection.micro_anchors[0].geometry_payload
    assert isinstance(geometry, PatternGeometry)
    mismatched = replace(geometry, pattern_type="bear_flag")
    detection = replace(
        detection,
        micro_anchors=tuple(
            replace(anchor, geometry_payload=mismatched)
            for anchor in detection.micro_anchors
        ),
    )

    result = materialize_scenario(
        _opinion(detection, side=Side.LONG),
        _book(),
        _snapshot(regime=MarketRegime.TREND, m15=series),
        BlueprintRegistry((WEAPON.blueprint,)),
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.REJECT
    assert result.code == "pattern_subtype_unsupported"


def test_c2_manifest_is_direction_symmetric_with_exact_four_subtype_detectors() -> None:
    assert WEAPON.spec.supported_sides == frozenset({Side.LONG, Side.SHORT})
    assert WEAPON.spec.required_evidence == frozenset({EvidenceGroup.STRUCTURE})
    assert WEAPON.spec.detector_ids == (
        "c2_bear_flag_structure",
        "c2_descending_triangle_structure",
        "c2_bull_flag_structure",
        "c2_ascending_triangle_structure",
    )


# ── near-miss census (2026-09-06): the stand-down names its guard ─────────────────────────────────


def _guard_trace(detector, context: DetectionContext):
    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(detector, context: DetectionContext):
    return _guard_trace(detector, context).reason_for(detector.detector_id)


def test_c2_names_the_guard_that_stopped_it() -> None:
    """C2 는 PASSIVE 로스터에서 하루 수천 프레임을 ``uninstrumented`` 로 흘렸다 — 이제 4개 하위패턴이
    각각 어느 전제에서 멈췄는지(선행추세 / 피벗 기울기 / 넥라인 미돌파 / ADX) 이름으로 남는다."""
    bear = BearFlagStructureDetector()
    positive = bear.evaluate(_context(_bear_flag()))
    assert positive is not None
    neckline = next(
        anchor for anchor in positive.micro_anchors if anchor.kind.value == "pattern_neckline"
    )

    assert _guard(bear, _context(_bear_flag(break_close=neckline.band.low))) == "no_neckline_break"
    assert _guard(bear, _context(_bear_flag(prior_downtrend=False))) == "no_prior_downtrend"
    assert _guard(
        DescendingTriangleStructureDetector(),
        _context(_descending_triangle(equal_recent_high=True)),
    ) == "highs_not_descending"
    assert _guard(BullFlagStructureDetector(), _context(_bear_flag())) == "no_prior_uptrend"
    assert _guard(
        AscendingTriangleStructureDetector(), _context(_descending_triangle())
    ) == "lows_not_ascending"

    # the shared ``_common`` premise is named once per detector: a trend too weak to continue
    adx = _wilder_adx(prepend_flat_history(_bear_flag()[:-1], 140), 14)
    assert adx is not None
    assert _guard(
        bear, _context(_bear_flag(), parameters={"c2_adx_min": adx + 0.001})
    ) == "adx_below_min"


# ── 근접-실패 margin (PLAN #24): 문턱 가드는 **다이얼까지의 거리**도 남긴다 ─────────────


def test_c2_reports_how_far_the_trend_strength_was_from_the_dial() -> None:
    """"ADX 가 모자랐다" 는 카운트만으로는 ``c2_adx_min`` 을 얼마나 풀어야 하는지 말하지 못한다.
    같은 프레임에 ``measured / threshold`` 를 남기면 "20% 풀면 몇 프레임" 이 계산이 된다."""
    bear = BearFlagStructureDetector()
    adx = _wilder_adx(prepend_flat_history(_bear_flag()[:-1], 140), 14)
    assert adx is not None

    # 다이얼을 상한(100)에 두면 거리는 실측 ADX / 100 그대로다 — fixture 는 92.52...
    ceiling = _guard_trace(
        bear, _context(_bear_flag(), parameters={"c2_adx_min": 100.0})
    )
    assert ceiling.reason_for(bear.detector_id) == "adx_below_min"
    assert ceiling.margin_for(bear.detector_id) == pytest.approx(adx / 100.0)
    assert 0.80 <= ceiling.margin_for(bear.detector_id) < 0.95

    # 가장자리 바로 아래 = 1.0 직전(">1.00" 이 아니다 — 계약 위반 신호를 오염시키지 않는다)
    edge = _guard_trace(
        bear, _context(_bear_flag(), parameters={"c2_adx_min": adx + 0.001})
    )
    assert edge.reason_for(bear.detector_id) == "adx_below_min"
    assert edge.margin_for(bear.detector_id) == pytest.approx(adx / (adx + 0.001))
    assert 0.95 <= edge.margin_for(bear.detector_id) < 1.0

    # 선행추세의 부재는 문턱 미달이 아니라 형상의 부재다 — 거리가 없다
    absent = _guard_trace(bear, _context(_bear_flag(prior_downtrend=False)))
    assert absent.reason_for(bear.detector_id) == "no_prior_downtrend"
    assert absent.margin_for(bear.detector_id) is None


# ── 미러 병합 계약 (S09) ─────────────────────────────────────────────────────────
def test_every_mirror_guard_map_covers_the_shared_kernel_reject_vocabulary() -> None:
    """공용 커널의 중립 reject key 전량이 이 무기의 census 코드로 옮겨지는지 — 전수성."""
    from auto_trade.strategies.trend_resume.C2_bear_continuation_swing.detectors import (
        MIRROR_GUARD_MAPS,
    )

    declared = {row[0] for row in MIRROR_GUARD_MAPS}
    assert declared == {detector.detector_id for detector in WEAPON.detectors}
    for detector_id, guards, kernel_keys in MIRROR_GUARD_MAPS:
        assert set(guards) == set(kernel_keys), detector_id
        assert all(code and code.strip() == code for code in guards.values()), detector_id


@pytest.mark.parametrize(
    ("detector", "series"),
    (
        (BearFlagStructureDetector(), _bear_flag()),
        (BullFlagStructureDetector(), _reflect(_bear_flag())),
        (DescendingTriangleStructureDetector(), _descending_triangle()),
        (AscendingTriangleStructureDetector(), _reflect(_descending_triangle())),
    ),
)
def test_emission_dials_are_read_after_the_guards_not_before(detector, series) -> None:
    """``pattern_strength`` 판독은 **가드 뒤**여야 한다 — 병합이 그 순서를 앞당기지 않았음.

    범위 밖 다이얼로도 **기권 프레임은 기권**해야 하고(설정 오류로 죽지 않는다), **발화
    프레임은 죽어야** 한다(다이얼이 실제로 읽힌다는 증거 = 이 테스트가 공허하지 않다).
    """
    from auto_trade.strategies.detector import DetectorConfigurationError

    out_of_bounds = {"pattern_strength": 1.5}
    flat = _bars([100.0] * 64)

    assert detector.evaluate(_context(flat, parameters=out_of_bounds)) is None
    with pytest.raises(DetectorConfigurationError):
        detector.evaluate(_context(series, parameters=out_of_bounds))
