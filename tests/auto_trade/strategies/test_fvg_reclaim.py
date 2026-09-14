from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.market_data.models import CandleBar, MarketRegime, Timeframe
from auto_trade.setup.structure_location import StructureLocationPolicy
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import AnchorKind, OpinionDisposition, Side
from auto_trade.structure.models import LevelRole
from tests.auto_trade.setup.test_materializer import _book
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _snapshot
from tests.auto_trade.weapon_fixtures import activated_spec, all_blueprints, all_detectors

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


# ATR(14) needs period+1 closed bars, and the L1 blueprint now requires a real ATR to enforce its
# gap noise floor — so these fixtures carry a full ATR window with the signal pattern at the END.
# U12: 이 테스트의 주제는 **이 무기의 스톱/목표 산술**이지 진입 위치 게이트가 아니다.
# 픽스처 레벨 밴드는 가격의 2% 폭이라(``test_pilot_detectors._level`` docstring 이 스스로
# 인정하는 미산출 기하) 진입이 늘 지지 밴드 **안**에 들어가고, 게이트는 그것을 정확히
# 구조 충돌로 읽는다. 게이트 자체의 거동은 ``test_structure_location_gate.py`` 가 실좌표로
# 검증한다 — 여기서는 명시적으로 끄고 기하만 본다(조용한 우회가 아니라 선언된 비활성).
_NO_STRUCTURE_GATE = StructureLocationPolicy(room_floor_multiple=0.0)


_TOTAL_BARS = 140
_SIGNAL_OFFSET = _TOTAL_BARS - 6  # the six pattern bars stay the most recent six


def _bar(index: int, *, open_: float, high: float, low: float, close: float) -> CandleBar:
    open_time = NOW - timedelta(minutes=15 * (_TOTAL_BARS - index))
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=15),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=100.0,
    )


def _bullish_reclaim_bars() -> tuple[CandleBar, ...]:
    bars = [
        _bar(index, open_=100.0, high=100.5, low=99.5, close=100.0)
        for index in range(_TOTAL_BARS)
    ]
    o = _SIGNAL_OFFSET
    bars[o + 0] = _bar(o + 0, open_=100.0, high=101.0, low=99.5, close=100.5)
    bars[o + 1] = _bar(o + 1, open_=100.5, high=104.0, low=100.2, close=103.5)
    bars[o + 2] = _bar(o + 2, open_=103.5, high=104.5, low=103.0, close=104.0)
    bars[o + 3] = _bar(o + 3, open_=104.0, high=104.2, low=103.2, close=103.8)
    bars[o + 4] = _bar(o + 4, open_=103.8, high=104.0, low=103.1, close=103.4)
    bars[o + 5] = _bar(o + 5, open_=103.4, high=103.6, low=101.8, close=102.5)
    return tuple(bars)


def _bearish_reclaim_bars() -> tuple[CandleBar, ...]:
    bars = [
        _bar(index, open_=104.0, high=104.5, low=103.5, close=104.0)
        for index in range(_TOTAL_BARS)
    ]
    o = _SIGNAL_OFFSET
    bars[o + 0] = _bar(o + 0, open_=104.0, high=104.5, low=103.0, close=103.5)
    bars[o + 1] = _bar(o + 1, open_=103.5, high=103.8, low=99.5, close=100.0)
    bars[o + 2] = _bar(o + 2, open_=100.0, high=101.0, low=99.0, close=99.5)
    bars[o + 3] = _bar(o + 3, open_=99.5, high=100.8, low=99.2, close=100.0)
    bars[o + 4] = _bar(o + 4, open_=100.0, high=101.0, low=99.5, close=100.5)
    bars[o + 5] = _bar(o + 5, open_=100.5, high=102.2, low=100.2, close=101.5)
    return tuple(bars)


def _evaluate(bars: tuple[CandleBar, ...]):
    spec = activated_spec("L1_fvg_reclaim_day")
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=bars)
    return StrategyEvaluator(all_detectors()).evaluate(
        DetectionContext(snapshot, _book(), spec, NOW),
        situation_hint="fvg_reclaim",
    )


def test_bullish_fvg_reclaim_emits_causal_strategy_owned_micro_anchor() -> None:
    opinions = _evaluate(_bullish_reclaim_bars())
    opinion = next(item for item in opinions if item.side is Side.LONG)

    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert len(opinion.micro_anchors) == 1
    anchor = opinion.micro_anchors[0]
    assert anchor.kind is AnchorKind.FVG
    assert (anchor.band.low, anchor.band.mid, anchor.band.high) == (101.0, 102.0, 103.0)
    assert anchor.owner_strategy_id == "L1_fvg_reclaim_day"
    assert anchor.confirmed_at == _bullish_reclaim_bars()[_SIGNAL_OFFSET + 2].close_time
    assert anchor.confirmed_at < opinion.detections[0].observed_at


def test_fvg_reclaim_rejects_gap_already_closed_through_before_trigger() -> None:
    bars = list(_bullish_reclaim_bars())
    idx = _SIGNAL_OFFSET + 4
    bars[idx] = replace(bars[idx], open=100.8, high=101.2, low=99.8, close=100.5)

    opinions = _evaluate(tuple(bars))

    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


def test_fvg_reclaim_rejects_a_gap_pierced_by_a_wick_that_closed_back_outside() -> None:
    """관통 = 소진. 종가만 보던 신선도 판정이 갭을 이미 다 먹은 봉을 통과시켰다(2026-09-05 감사).

    이 픽스처의 중간봉은 갭 하단(101.0)을 **저가로 뚫고** 갭 위(103.0)에서 마감한다 — 종가
    기준으로는 "갭 밖에 머물렀다"로 보이지만, 실제로는 갭 안의 유동성이 전부 거래됐다.
    FVG 의 신선함은 거래된 **범위**의 문제이므로 low/high 로 판정해야 한다.
    """
    bars = list(_bullish_reclaim_bars())
    idx = _SIGNAL_OFFSET + 4
    bars[idx] = _bar(idx, open_=103.4, high=103.8, low=100.5, close=103.0)

    # 픽스처의 뜻을 못박는다: 구식(종가) 술어로는 신선, 신식(관통) 술어로는 소진.
    assert bars[idx].close >= 101.0
    assert bars[idx].low < 101.0

    opinions = _evaluate(tuple(bars))

    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


def test_fvg_reclaim_does_not_use_trigger_bar_as_gap_confirmation() -> None:
    bars = list(_bullish_reclaim_bars())
    o = _SIGNAL_OFFSET
    for index in (o + 0, o + 1, o + 2):
        bars[index] = _bar(index, open_=100.0, high=100.5, low=99.5, close=100.0)
    bars[o + 3] = _bar(o + 3, open_=100.0, high=101.0, low=99.5, close=100.5)
    bars[o + 4] = _bar(o + 4, open_=100.5, high=104.0, low=100.2, close=103.5)
    bars[o + 5] = _bar(o + 5, open_=103.5, high=104.5, low=103.0, close=104.0)

    opinions = _evaluate(tuple(bars))

    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


def test_fvg_blueprint_materializes_exact_micro_anchor_band() -> None:
    bars = _bullish_reclaim_bars()
    opinion = next(item for item in _evaluate(bars) if item.side is Side.LONG)
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=bars)
    result = materialize_scenario(
        opinion,
        _book(),
        snapshot,
        all_blueprints(), structure_policy=_NO_STRUCTURE_GATE,
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate is not None
    assert candidate.second_entry == candidate.charter_spec.second_entry == "NONE"
    assert len(candidate.legs) == 1
    assert candidate.legs[0].anchor_id == opinion.micro_anchors[0].anchor_id
    assert candidate.legs[0].band.low == 101.0
    assert candidate.legs[0].band.high == 103.0
    assert candidate.invalidation.boundary < 101.0
    assert candidate.payoff.targets[0].band.low > 103.0


def test_bearish_fvg_uses_nonoverlapping_support_target_and_mirrored_invalidation() -> None:
    bars = _bearish_reclaim_bars()
    opinion = next(item for item in _evaluate(bars) if item.side is Side.SHORT)
    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert len(opinion.micro_anchors) == 1
    anchor = opinion.micro_anchors[0]
    assert anchor.kind is AnchorKind.FVG
    assert anchor.role is LevelRole.RESISTANCE
    assert (anchor.band.low, anchor.band.mid, anchor.band.high) == (101.0, 102.0, 103.0)
    assert anchor.owner_strategy_id == "L1_fvg_reclaim_day"
    assert anchor.confirmed_at == bars[_SIGNAL_OFFSET + 2].close_time
    assert anchor.confirmed_at < opinion.detections[0].observed_at
    result = materialize_scenario(
        opinion,
        _book(),
        _snapshot(regime=MarketRegime.TREND, m15=bars),
        all_blueprints(), structure_policy=_NO_STRUCTURE_GATE,
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate is not None
    assert candidate.second_entry == candidate.charter_spec.second_entry == "NONE"
    assert len(candidate.legs) == 1
    assert candidate.legs[0].band.low == 101.0
    assert candidate.legs[0].band.high == 103.0
    assert candidate.invalidation.boundary > 103.0
    assert candidate.payoff.targets[0].band.high < 101.0
    assert candidate.legs[0].trigger.event == "fvg_reclaim_entry_window"
    assert candidate.legs[0].trigger.confirmation == "anchor_fresh_and_mark_inside_fvg_band"


# ── 근접-실패 margin (PLAN #24): L1 의 가드는 전부 기하 술어 — 지어낸 비율을 싣지 않는다 ─────


def test_l1_guards_carry_no_threshold_margin() -> None:
    """L1 의 기권 사유 4종(``no_gap_in_lookback`` / ``gap_not_fresh`` / ``gap_not_touched`` /
    ``gap_not_reclaimed``)은 **다이얼과의 비교가 아니라 3봉 불균형 기하**다 — 되찾을 갭이 있었나,
    중간봉이 관통했나, 트리거가 중값에 닿아 되찾았나. 완화할 문턱이 없으므로 margin 은 없다
    (없는 다이얼에 1.0 같은 값을 붙이면 census 의 relax 추정이 오염된다)."""
    from auto_trade.strategies.detector import DetectionTrace
    from auto_trade.strategies.failed_auction.L1_fvg_reclaim_day.detectors import FVGReclaimDetector

    detector = FVGReclaimDetector()
    bars = list(_bullish_reclaim_bars())
    idx = _SIGNAL_OFFSET + 4
    # 중간봉이 갭을 관통한 배열 — 가장 최근 후보 갭은 되찾기에서 먼저 무너진다.
    bars[idx] = replace(bars[idx], open=100.8, high=101.2, low=99.8, close=100.5)
    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    context = DetectionContext(
        _snapshot(regime=MarketRegime.TREND, m15=tuple(bars)),
        _book(),
        activated_spec("L1_fvg_reclaim_day"),
        NOW,
        trace=trace,
    )

    assert detector.evaluate(context) is None
    assert trace.reason_for(detector.detector_id) == "gap_not_reclaimed"
    assert trace.margin_for(detector.detector_id) is None
