"""B_breakout_day 의 **리테스트 스캔 창** 계약 (2026-09-05 무기 감사 accepted).

종전 ``_setup`` 은 ``before, broken, retest = series[-3:]`` 로 판정 3봉이 고정이라, "돌파 **바로
다음 봉**이 곧 수용봉"인 한 가지 배열에서만 발화했다. 실제 수용 리테스트는 돌파 후 2~8봉 뒤에
오는 것이 정상이므로 이 무기의 셋업 대부분이 구조적으로 안 보였다. 지금은 돌파봉 이후
``_RETEST_SCAN_BARS`` 봉 안에서 **최초 수용봉**을 찾는다.

이 파일이 잠그는 것:
  ① 종전 3봉 배열(수용봉 = 최신 확정봉)은 그대로 발화한다 — 넓힌 것이지 옮긴 것이 아니다.
  ② 돌파 4봉 뒤에 온 수용봉도 발화한다 — 종전 술어로는 거짓인 배열이다.
  ③ 두 detector(구조·볼륨)가 **같은 돌파봉**을 본다 — 볼륨 분모가 3봉 고정에 묶여 있지 않다.
  ④ 스캔 창 밖(돌파가 너무 오래됨)은 여전히 미발화 — fail-closed.
"""

from __future__ import annotations

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.models import MarketRegime
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.breakout.B_breakout_day.detectors import (
    _RETEST_SCAN_BARS,
    BreakoutAcceptanceDetector,
    BreakoutFlowQualityDetector,
)
from tests.auto_trade.strategies.test_revived_swing_weapons import (
    NOW,
    _bars,
    _book,
    _level,
    _snapshot,
)
from tests.auto_trade.weapon_fixtures import activated_spec


#: 돌파된(=뒤집힌) SWING 레벨. mark 아래이므로 production book 은 ``supports`` 에 넣는다.
LEVEL = ("broken-resistance", LevelRole.SUPPORT, 100.2, 100.6, 101.0)
BOUNDARY = 101.0
#: 평탄 배경 — detector 최소창(``_MINIMUM_BARS`` = 29)을 채우고 "레벨이 머리 위였다"를 만든다.
_BACKGROUND = 26


def _context(closes, lows, highs, volumes):
    m15 = _bars(closes, minutes=15, lows=lows, highs=highs, volumes=volumes)
    snapshot = _snapshot(regime=MarketRegime.TRANSITION, m15=m15, mark=closes[-1])
    return DetectionContext(
        snapshot,
        _book(supports=(_level(*LEVEL),)),
        activated_spec("B_breakout_day"),
        NOW,
    )


def _immediate_retest():
    """종전 3봉 배열: 돌파봉 바로 다음 봉이 수용봉(= 최신 확정봉)."""
    return (
        [100.0] * _BACKGROUND + [100.5, 102.0, 101.5],
        [99.5] * _BACKGROUND + [100.0, 101.0, 100.8],
        [100.5] * _BACKGROUND + [101.0, 102.5, 102.0],
        [100.0] * _BACKGROUND + [100.0, 400.0, 150.0],
    )


def _delayed_retest():
    """돌파 후 4봉 동안 레벨에 닿지 않다가 5번째 봉에서 수용 리테스트.

    중간 3봉은 레벨에서 멀리(저가 102 이상) 거래되므로 수용 술어가 거짓이고, 종가가 모두
    경계 위라 **그 봉들 자신은 돌파봉이 될 수 없다**(돌파는 경계 아래→위 전환이다).
    """
    return (
        [100.0] * _BACKGROUND + [100.5, 102.0, 103.0, 103.2, 102.8, 101.5],
        [99.5] * _BACKGROUND + [100.0, 101.0, 102.5, 102.6, 102.0, 100.9],
        [100.5] * _BACKGROUND + [101.0, 102.5, 103.5, 103.6, 103.3, 102.9],
        [100.0] * _BACKGROUND + [100.0, 400.0, 120.0, 110.0, 115.0, 130.0],
    )


def test_the_legacy_three_bar_arrangement_still_fires() -> None:
    assert BreakoutAcceptanceDetector().evaluate(_context(*_immediate_retest())) is not None


def test_a_retest_four_bars_after_the_break_fires() -> None:
    closes, lows, highs, volumes = _delayed_retest()

    # 픽스처의 뜻을 못박는다: 고정 3봉 술어(``series[-3:]``)로는 이 배열이 거짓이다 —
    # 그 자리의 ``before`` 봉이 이미 경계 위에서 마감했기 때문이다.
    assert closes[-3] > BOUNDARY

    detection = BreakoutAcceptanceDetector().evaluate(_context(closes, lows, highs, volumes))

    assert detection is not None
    assert detection.facts["level_id"] == LEVEL[0]
    assert detection.facts["event"] == "closed_break_retest_acceptance"


def test_both_detectors_read_the_same_break_bar() -> None:
    """볼륨 분모가 돌파봉을 따라간다 — 두 증거가 서로 다른 봉을 근거로 실리지 않는다."""
    context = _context(*_delayed_retest())

    structure = BreakoutAcceptanceDetector().evaluate(context)
    flow = BreakoutFlowQualityDetector().evaluate(context)

    assert structure is not None and flow is not None
    assert structure.side is flow.side
    assert flow.facts["level_id"] == structure.facts["level_id"]
    # 돌파봉 거래량 400 / 그 앞 20봉 중앙값 100.
    assert flow.facts["volume_ratio"] == 400.0 / 100.0


def test_a_break_older_than_the_scan_window_no_longer_fires() -> None:
    """fail-closed — 창을 넓힌 것이지 무한정 과거를 인정한 것이 아니다."""
    closes, lows, highs, volumes = _delayed_retest()
    filler = _RETEST_SCAN_BARS + 1
    # 수용봉 뒤에 레벨과 무관한 봉을 채워 돌파봉을 스캔 창 밖으로 밀어낸다.
    closes = closes + [101.6] * filler
    lows = lows + [101.4] * filler
    highs = highs + [101.9] * filler
    volumes = volumes + [100.0] * filler

    assert BreakoutAcceptanceDetector().evaluate(_context(closes, lows, highs, volumes)) is None


def _after_acceptance(latest_close: float, latest_low: float, latest_high: float):
    """종전 3봉 배열 뒤에 레벨과 무관한 2봉을 붙인다 — 수용봉은 과거에 박제되고 최신봉만 달라진다.

    두 봉 모두 경계 위에서 마감하므로 그 봉들 자신은 돌파봉이 될 수 없고(돌파 = 아래→위 전환),
    돌파봉은 여전히 ``_RETEST_SCAN_BARS`` 창 안이다.
    """
    closes, lows, highs, volumes = _immediate_retest()
    return (
        closes + [101.4, latest_close],
        lows + [101.2, latest_low],
        highs + [101.7, latest_high],
        volumes + [100.0, 100.0],
    )


def test_a_setup_whose_latest_bar_has_run_past_the_extension_cap_no_longer_fires() -> None:
    """수용은 과거 봉이 증명하되 **지금** 쫓을 만한지는 최신봉이 말한다(2026-09-05 quant REFUTE
    S2-5). 최신 종가 104.0 = 경계 대비 +2.97% > ``breakout_max_close_extension_fraction`` 2%."""
    assert (
        BreakoutAcceptanceDetector().evaluate(_context(*_after_acceptance(104.0, 103.5, 104.5)))
        is None
    )


def test_a_setup_whose_latest_bar_closed_back_through_the_boundary_no_longer_fires() -> None:
    """수용 뒤 경계 아래로 되돌아 마감 = 수용 실패. 과거 수용봉이 그 사실을 덮지 못한다."""
    assert (
        BreakoutAcceptanceDetector().evaluate(_context(*_after_acceptance(100.5, 100.2, 101.3)))
        is None
    )


def test_a_setup_whose_latest_bar_still_sits_inside_the_extension_cap_fires() -> None:
    """대조군 — 가드는 과차단이 아니다: 최신 종가 101.8(+0.79%) 이면 그대로 발화한다."""
    assert (
        BreakoutAcceptanceDetector().evaluate(_context(*_after_acceptance(101.8, 101.5, 102.0)))
        is not None
    )


# ── near-miss census (2026-09-06): the stand-down names its guard ─────────────────────────────────


def _guard_trace(detector, context):
    from dataclasses import replace

    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(detector, context) -> str | None:
    return _guard_trace(detector, context).reason_for(detector.detector_id)


def test_b_names_no_accepted_break_when_the_setup_premise_is_absent() -> None:
    closes, lows, highs, volumes = _delayed_retest()
    filler = _RETEST_SCAN_BARS + 1
    context = _context(
        closes + [101.6] * filler, lows + [101.4] * filler, highs + [101.9] * filler,
        volumes + [100.0] * filler,
    )
    assert _guard(BreakoutAcceptanceDetector(), context) == "no_accepted_break"
    assert _guard(BreakoutFlowQualityDetector(), context) == "no_accepted_break"
    # a setup that ran past the extension cap is the same absence, seen by the latest bar
    assert (
        _guard(BreakoutAcceptanceDetector(), _context(*_after_acceptance(104.0, 103.5, 104.5)))
        == "no_accepted_break"
    )


def test_b_flow_detector_names_the_volume_ratio_when_the_break_bar_was_quiet() -> None:
    closes, lows, highs, volumes = _immediate_retest()
    quiet = list(volumes)
    quiet[-2] = 100.0  # the break bar at baseline volume -> ratio 1.0 < 1.5
    assert (
        _guard(BreakoutFlowQualityDetector(), _context(closes, lows, highs, quiet))
        == "volume_ratio_below_min"
    )


def test_b_volume_guard_states_how_far_the_break_bar_was_from_the_ratio_dial() -> None:
    """PLAN #24 — 근접-실패에 **거리**를 붙인다: 라이브 census 에서 B 의 44% 가 이 가드에서
    멈췄지만 "얼마나 모자랐나"가 없어 ``breakout_volume_ratio`` 완화 효과를 셀 수 없었다.

    margin = 측정/임계(하한 가드): 돌파봉 볼륨 100 / (중앙값 100 x 1.5) = 0.667 — 1.5배 완화가
    필요하다는 뜻이고 ``0.50-0.80`` 빈에 들어간다. 다이얼이 없는 가드는 비율을 지어내지 않는다.
    """
    import pytest

    closes, lows, highs, volumes = _immediate_retest()
    quiet = list(volumes)
    quiet[-2] = 100.0  # 돌파봉이 baseline 볼륨 -> ratio 1.0 < 1.5
    flow = BreakoutFlowQualityDetector()
    trace = _guard_trace(flow, _context(closes, lows, highs, quiet))
    assert trace.reason_for(flow.detector_id) == "volume_ratio_below_min"
    assert trace.margin_for(flow.detector_id) == pytest.approx(1.0 / 1.5)

    # 셋업 전제 자체의 부재(기하 탐색)는 다이얼 비교가 아니다 -> margin 없음.
    filler = _RETEST_SCAN_BARS + 1
    absent = _context(
        closes + [101.6] * filler, lows + [101.4] * filler, highs + [101.9] * filler,
        volumes + [100.0] * filler,
    )
    structure = BreakoutAcceptanceDetector()
    premise = _guard_trace(structure, absent)
    assert premise.reason_for(structure.detector_id) == "no_accepted_break"
    assert premise.margin_for(structure.detector_id) is None
