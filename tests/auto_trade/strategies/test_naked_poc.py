from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import LevelRole
from auto_trade.structure.naked_poc import NakedPocFact, NakedPocState, PocBand
from auto_trade.market_data.models import MarketRegime
from tests.auto_trade.weapon_fixtures import all_blueprints
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.mean_reversion.L2_naked_poc_magnet_scalp.detectors import NakedPocMagnetDetector
from auto_trade.strategies.models import AnchorKind, EvidenceGroup, Side
from auto_trade.strategies.spec import StrategySpec, StrategyState
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _bars, _book, _snapshot
from tests.auto_trade.strategies.warmup_support import prepend_flat_history

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


def _spec():
    return StrategySpec(
        strategy_id="L2_naked_poc_magnet_scalp",
        label="Untouched session POC magnet",
        family="level",
        variant="naked_poc_magnet",
        mechanism="테스트 픽스처 — 실 무기가 아니다.",
        style="scalp",
        detector_ids=("naked_poc_magnet_reversal",),
        blueprint_id="L2_NAKED_POC_MAGNET_SCALP_V1",
        required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
        state=StrategyState.ACTIVE,
        allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
        parameters={
            "npoc_atr_period": 14.0,
            "npoc_min_distance_atr": 0.30,
            "npoc_max_distance_atr": 1.50,
            "npoc_min_reversal_wick_ratio": 0.35,
            "npoc_reliability": 0.55,
            "max_frame_age_seconds": 900.0,
        },
    )


def _fact(
    state=NakedPocState.UNTOUCHED,
    band=PocBand(102.0, 102.1, 102.2),
    *,
    untouched_through=None,
):
    config = LevelConfig()
    touched = NOW - timedelta(hours=1) if state is NakedPocState.TOUCHED else None
    return NakedPocFact(
        profile_id="npoc-session-1",
        symbol="BTCUSDT",
        timeframe="1h",
        session_policy="UTC_DAILY",
        session_open=NOW - timedelta(days=2),
        session_close=NOW - timedelta(days=1),
        formed_at=NOW - timedelta(days=1),
        profile_config_fingerprint=config.fingerprint,
        allocation_method="range_overlap_uniform",
        poc_band=band,
        state=state,
        untouched_through=untouched_through or touched or NOW,
        first_touch_at=touched,
        age_sessions=1,
        source_frame_id="frame-1",
        source_watermark=NOW,
    )


def _context(fact, m15=None):
    m15 = m15 or _bars(
        [100.0] * 15 + [101.0], minutes=15,
        lows=[99.5] * 15 + [99.0], highs=[100.5] * 15 + [101.2],
    )
    snapshot = _snapshot(
        regime=MarketRegime.RANGE, m15=prepend_flat_history(m15, 140)
    )
    config = LevelConfig()
    book = replace(
        _book(),
        config_fingerprint=config.fingerprint,
        naked_pocs=(fact,),
    )
    return DetectionContext(snapshot, book, _spec(), NOW)


def test_closed_bullish_reversal_below_untouched_poc_emits_long_anchor() -> None:
    fact = _fact()
    detection = NakedPocMagnetDetector().evaluate(_context(fact))

    assert detection is not None
    assert detection.side is Side.LONG
    assert detection.micro_anchors[0].kind is AnchorKind.NAKED_POC
    assert detection.micro_anchors[0].anchor_id == "npoc-session-1"
    assert detection.micro_anchors[0].band.mid == 102.1
    assert detection.micro_anchors[0].role is LevelRole.NODE
    assert detection.micro_anchors[1].band.mid == 101.0
    assert detection.micro_anchors[1].source.endswith("mid=confirmation_close")
    assert detection.facts["profile_id"] == "npoc-session-1"
    assert detection.expires_at == NOW + timedelta(minutes=15)
    assert fact.state is NakedPocState.UNTOUCHED


def test_closed_bearish_reversal_above_untouched_poc_emits_short_anchor() -> None:
    m15 = _bars(
        [104.0] * 15 + [103.0], minutes=15,
        lows=[103.5] * 15 + [102.8], highs=[104.5] * 15 + [105.0],
    )
    context = _context(_fact(), m15)
    detection = NakedPocMagnetDetector().evaluate(context)

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.micro_anchors[0].band.mid == 102.1
    opinion = combine_detections(
        context.strategy, (detection,), side=Side.SHORT,
        symbol=context.snapshot.symbol, frame_id=context.snapshot.frame_id,
        evaluated_at=NOW, situation_hint="untouched_poc_magnet",
    )
    result = materialize_scenario(
        opinion, context.level_book, context.snapshot, all_blueprints(),
        stop_policy=_NO_STOP_GATE)
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate.payoff.targets[0].band.high < result.candidate.legs[0].band.low
    assert result.candidate.invalidation.boundary > result.candidate.legs[0].band.high


def test_l2_blueprint_uses_reversal_body_stop_extreme_and_exact_poc_target() -> None:
    context = _context(_fact())
    detection = NakedPocMagnetDetector().evaluate(context)
    opinion = combine_detections(
        context.strategy,
        (detection,),
        side=Side.LONG,
        symbol=context.snapshot.symbol,
        frame_id=context.snapshot.frame_id,
        evaluated_at=NOW,
        situation_hint="untouched_poc_magnet",
    )

    result = materialize_scenario(
        opinion,
        context.level_book,
        context.snapshot,
        all_blueprints(),
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate.legs[0].band.high < candidate.payoff.targets[0].band.low
    assert candidate.payoff.targets[0].anchor_id == "npoc-session-1"
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert candidate.payoff.targets[0].exit_frac == 0.90


def test_touched_or_already_reached_poc_never_emits_magnet_evidence() -> None:
    for state in (
        NakedPocState.TOUCHED,
        NakedPocState.UNKNOWN,
        NakedPocState.EXPIRED,
    ):
        assert NakedPocMagnetDetector().evaluate(_context(_fact(state))) is None
    assert NakedPocMagnetDetector().evaluate(
        _context(_fact(band=PocBand(100.9, 101.0, 101.1)))
    ) is None


# ── Sub-hourly pre-touch gap: the (untouched_through, trigger] window ───────────

_PRETOUCH_UNTOUCHED_THROUGH = NOW - timedelta(minutes=30)


def test_trigger_wick_that_grazes_poc_does_not_fire_magnet() -> None:
    # grok reproduction: the trigger bar closes below the POC band [102.0, 102.2]
    # (a valid distant bullish reversal) but its own high wick (102.1) already
    # grazed the still-"naked" POC — the fact only observed touches through the
    # hourly untouched_through, so without the detector window this fires and
    # survives. It must now be rejected before firing.
    fact = _fact(untouched_through=_PRETOUCH_UNTOUCHED_THROUGH)
    m15 = _bars(
        [101.5] * 15 + [101.8],
        minutes=15,
        lows=[101.25] * 15 + [101.0],
        highs=[101.75] * 15 + [102.1],
    )
    assert m15[-1].high == 102.1  # trigger wick pokes into the POC band
    assert NakedPocMagnetDetector().evaluate(_context(fact, m15)) is None


def test_intermediate_window_bar_touching_poc_does_not_fire_magnet() -> None:
    # A closed M15 bar right after untouched_through touches the POC while the
    # later trigger bar is a clean reversal below it: the POC is consumed in the
    # window, so no magnet may fire even though the trigger itself never grazes.
    fact = _fact(untouched_through=_PRETOUCH_UNTOUCHED_THROUGH)
    m15 = _bars(
        [101.5] * 15 + [101.8],
        minutes=15,
        lows=[101.25] * 15 + [101.0],
        highs=[101.75] * 14 + [102.1, 101.9],
    )
    assert m15[-2].high == 102.1  # intermediate window bar pokes the POC band
    assert m15[-1].high < 102.0  # trigger bar itself is clean
    assert NakedPocMagnetDetector().evaluate(_context(fact, m15)) is None


def test_untouched_window_still_emits_magnet_when_no_bar_grazes_poc() -> None:
    # Positive control: untouched_through precedes the trigger (a non-empty window)
    # yet no window bar reaches the POC band, so the detector must still fire — the
    # window check closes the gap without over-rejecting healthy magnets.
    fact = _fact(untouched_through=_PRETOUCH_UNTOUCHED_THROUGH)
    m15 = _bars(
        [101.5] * 15 + [101.8],
        minutes=15,
        lows=[101.25] * 15 + [101.0],
        highs=[101.75] * 15 + [101.9],
    )
    detection = NakedPocMagnetDetector().evaluate(_context(fact, m15))
    assert detection is not None
    assert detection.side is Side.LONG
    assert detection.micro_anchors[0].kind is AnchorKind.NAKED_POC


# ── 근접-실패 census (2026-09-06): the stand-down names its guard ─────────────────


_DETECTOR_ID = "naked_poc_magnet_reversal"


def _guard_trace(context):
    from auto_trade.strategies.detector import DetectionTrace

    detector = NakedPocMagnetDetector()
    trace = DetectionTrace()
    trace.begin(detector.detector_id)
    assert detector.evaluate(replace(context, trace=trace)) is None
    return trace


def _guard(context) -> str | None:
    return _guard_trace(context).reason_for(_DETECTOR_ID)


def test_l2_names_the_guard_that_stopped_the_magnet() -> None:
    """L2 의 침묵을 사유별로 센다: 자석 부재 vs 이 무기가 매매하지 않는 레짐.

    같은 프레임에서 레짐만 바꾸면 사유가 앞선 가드로 바뀐다 = 첫 사유가 이긴다.
    """
    consumed = _context(_fact(NakedPocState.TOUCHED))
    assert _guard(consumed) == "no_naked_poc_reversal"
    # 가격이 이미 밴드 안이면(끌어당길 거리 0) 같은 부재를 다른 원인으로 만난다.
    assert _guard(_context(_fact(band=PocBand(100.9, 101.0, 101.1)))) == "no_naked_poc_reversal"

    trending = replace(
        consumed,
        snapshot=replace(
            consumed.snapshot,
            market_conditions=replace(
                consumed.snapshot.market_conditions, primary_regime=MarketRegime.TREND
            ),
        ),
    )
    assert _guard(trending) == "regime_not_usable:trend"


# ── 근접-실패 margin (PLAN #24): L2 의 가드는 문턱이 아니라 **후보의 부재**다 ─────────────


def test_l2_carries_no_threshold_margin_because_its_guard_is_a_candidate_absence() -> None:
    """L2 의 유일한 기권 사유(``no_naked_poc_reversal``)는 거리 다이얼이 아니라 **후보 루프의 결과**다:
    거리 밴드([0.30, 1.50] ATR)와 반전 형상은 POC 별로 루프 안에서 판정되고, 가드에 도달한 시점에는
    비교된 값이 스코프에 없다. 없는 거리를 지어내지 않는다(0-A) — margin 은 ``None`` 이고, 원장은
    "몇 프레임이 여기서 멈췄나"만 정직하게 센다. 거리를 재고 싶으면 루프가 최근접 후보를 남겨야 하며
    그것은 가드가 아니라 검출기 계약의 변경이다.
    """
    consumed = _guard_trace(_context(_fact(NakedPocState.TOUCHED)))
    assert consumed.reason_for(_DETECTOR_ID) == "no_naked_poc_reversal"
    assert consumed.margin_for(_DETECTOR_ID) is None

    inside_band = _guard_trace(_context(_fact(band=PocBand(100.9, 101.0, 101.1))))
    assert inside_band.reason_for(_DETECTOR_ID) == "no_naked_poc_reversal"
    assert inside_band.margin_for(_DETECTOR_ID) is None
