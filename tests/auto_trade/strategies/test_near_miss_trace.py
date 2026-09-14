"""03 near-miss census (2026-09-06): WHICH guard stopped each non-firing detector.

Live read that motivated this (``scan_dispositions.sqlite3``, 24h to 09-06 04Z): 14 of 19 weapons
produced zero candidates, and their cells carried ``missing_required_evidence`` /
``no_usable_detection`` on 63–100% of observations — codes that say "looked, found nothing" but not
which guard (regime? bar count? no mean break? bounce leg too small?) stopped the detector. These
tests lock the contract that makes that measurable:

* a detector states its reason at the guard that returns ``None`` (``primitives.abstain``); the shared
  primitives (``usable`` / ``candles``) state theirs; the FIRST reason per detector wins;
* the evaluator records one reason per non-firing detector on BOTH side opinions — or the honest
  ``uninstrumented`` when the detector stated none — and never for a detector that fired;
* the reasons are census CODES, carried as read-only opinion evidence, outside the opinion identity.

2026-09-07 extension — the MARGIN channel. The census named the guard but not the distance to its
dial, so "relax ``rf3_z_threshold`` 2.0 -> 1.6 and how many frames pass?" had no answer and any
relaxation would have been an intuition edit (0-A). A threshold guard now states
``margin = measured / threshold`` (inverted on the max side; 1.0 = the edge) with its reason, on a
channel of its own so the reason stays a bare code. These tests lock that it rides with the FIRST
reason only, that non-finite is refused rather than stored, and that it reaches the opinion as
read-only evidence which the opinion identity still ignores.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.market_data.health import DataHealthState
from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import (
    UNINSTRUMENTED_ABSTENTION,
    DetectionContext,
    DetectionTrace,
)
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import OpinionDisposition, Side
from auto_trade.strategies.primitives import abstain, candles, usable
from auto_trade.strategies.failed_auction.L1_fvg_reclaim_day.detectors import (
    FVGReclaimDetector,
    _latest_reclaimed_gap,
)
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _bars, _book_at_mark, _snapshot
from tests.auto_trade.weapon_fixtures import activated_spec, all_detectors

_L1 = "L1_fvg_reclaim_day"


def _flat_m15(count: int = 150, level: float = 100.0):
    # L1 declares a 140-bar 15m window (manifest CandleRequirement) — below it the whole roster is
    # skipped by the requirement gate and no detector ever states a reason.
    return _bars([level] * count, minutes=15)


def _context(snapshot, *, evaluated_at=NOW, strategy_id=_L1, trace=None) -> DetectionContext:
    return DetectionContext(
        snapshot, _book_at_mark(snapshot), activated_spec(strategy_id), evaluated_at, trace=trace
    )


def _opinions(snapshot, *, evaluated_at=NOW):
    return StrategyEvaluator(all_detectors()).evaluate(
        _context(snapshot, evaluated_at=evaluated_at), situation_hint="fvg_reclaim"
    )


# ── the trace itself ─────────────────────────────────────────────────────────────────────────────


def test_trace_keeps_the_first_reason_per_detector_and_ignores_notes_outside_a_scope() -> None:
    trace = DetectionTrace()
    trace.note("orphan")  # no detector scoped -> dropped, never attributed to anyone
    trace.begin("d1")
    trace.note("first_guard")
    trace.note("later_guard")  # the decisive guard already spoke
    trace.end()
    trace.begin("d2")
    trace.end()  # returned None without a word
    assert trace.reasons() == {"d1": "first_guard"}
    assert trace.reason_for("d2") is None
    with pytest.raises(ValueError):
        trace.note("   ")
    with pytest.raises(ValueError):
        trace.begin("")


def test_trace_carries_the_deciding_guards_margin_and_refuses_a_non_finite_one() -> None:
    trace = DetectionTrace()
    trace.begin("d1")
    trace.note("volume_ratio_below_min", margin=0.62)
    trace.note("adx_above_max", margin=0.99)  # a guard that did not decide brings no margin either
    trace.end()
    trace.begin("d2")
    trace.note("no_gap_in_lookback")  # a pattern premise has no dial -> no margin, still a reason
    trace.end()
    assert trace.margins() == {"d1": pytest.approx(0.62)}
    assert trace.margin_for("d2") is None
    assert trace.reasons() == {"d1": "volume_ratio_below_min", "d2": "no_gap_in_lookback"}
    trace.begin("d3")
    for broken in (float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            trace.note("volume_ratio_below_min", margin=broken)
    trace.end()
    assert trace.margin_for("d3") is None


def test_abstain_is_exactly_none_without_a_trace_and_notes_with_one() -> None:
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=_flat_m15())
    assert abstain(_context(snapshot), "no_gap_in_lookback") is None
    trace = DetectionTrace()
    trace.begin("fvg_reclaim_structure")
    assert abstain(_context(snapshot, trace=trace), "no_gap_in_lookback") is None
    assert trace.reasons() == {"fvg_reclaim_structure": "no_gap_in_lookback"}


def test_shared_primitives_state_the_first_failing_condition() -> None:
    def noted(snapshot, **kwargs):
        trace = DetectionTrace()
        trace.begin("d")
        context = _context(snapshot, trace=trace, **kwargs)
        return context, trace

    healthy = _snapshot(regime=MarketRegime.TREND, m15=_flat_m15())
    context, trace = noted(healthy)
    assert usable(context, regimes=frozenset({MarketRegime.TREND}), max_age_seconds=900.0) is True
    assert trace.reasons() == {}  # a passing guard says nothing

    context, trace = noted(_snapshot(regime=MarketRegime.RANGE, m15=_flat_m15()))
    assert usable(context, regimes=frozenset({MarketRegime.TREND}), max_age_seconds=900.0) is False
    assert trace.reasons() == {"d": "regime_not_usable:range"}

    context, trace = noted(
        _snapshot(regime=MarketRegime.TREND, m15=_flat_m15(), health=DataHealthState.DEGRADED)
    )
    usable(context, regimes=frozenset({MarketRegime.TREND}), max_age_seconds=900.0)
    assert trace.reasons() == {"d": "data_health_unhealthy"}

    context, trace = noted(healthy, evaluated_at=NOW + timedelta(seconds=901))
    usable(context, regimes=frozenset({MarketRegime.TREND}), max_age_seconds=900.0)
    assert trace.reasons() == {"d": "frame_stale"}

    context, trace = noted(healthy)
    assert candles(context, Timeframe.M15, 151) is None
    assert trace.reasons() == {"d": "candles_insufficient:15m"}
    assert candles(context, Timeframe.M15, 150) is not None


# ── the evaluator records one reason per non-firing detector ─────────────────────────────────────


def test_evaluator_records_the_guard_that_stopped_each_detector_on_both_sides() -> None:
    opinions = _opinions(_snapshot(regime=MarketRegime.TREND, m15=_flat_m15()))
    assert {item.side for item in opinions} == {Side.LONG, Side.SHORT}
    for opinion in opinions:
        assert opinion.disposition is OpinionDisposition.ABSTAIN
        assert dict(opinion.detector_abstentions) == {"fvg_reclaim_structure": "no_gap_in_lookback"}
        with pytest.raises(TypeError):
            opinion.detector_abstentions["x"] = "y"  # read-only evidence

    # a frame older than the detector's own max age: the guard inside ``usable`` speaks
    stale = _opinions(
        _snapshot(regime=MarketRegime.TREND, m15=_flat_m15()),
        evaluated_at=NOW + timedelta(hours=1),
    )
    for opinion in stale:
        assert dict(opinion.detector_abstentions) == {"fvg_reclaim_structure": "frame_stale"}


def test_evaluator_carries_a_margin_only_for_the_guards_that_stated_one(monkeypatch) -> None:
    """Sparse by construction: the reason is always recorded, the margin only when the guard that
    stopped the detector compared a value against a dial."""
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=_flat_m15())
    monkeypatch.setattr(
        FVGReclaimDetector,
        "evaluate",
        lambda self, context: abstain(context, "volume_ratio_below_min", margin=0.62),
    )
    for opinion in _opinions(snapshot):
        assert dict(opinion.detector_abstentions) == {
            "fvg_reclaim_structure": "volume_ratio_below_min"
        }
        assert dict(opinion.detector_abstention_margins) == {
            "fvg_reclaim_structure": pytest.approx(0.62)
        }
        with pytest.raises(TypeError):
            opinion.detector_abstention_margins["x"] = 1.0  # read-only evidence

    monkeypatch.setattr(
        FVGReclaimDetector, "evaluate", lambda self, context: abstain(context, "no_gap_in_lookback")
    )
    for opinion in _opinions(snapshot):
        assert dict(opinion.detector_abstentions) == {
            "fvg_reclaim_structure": "no_gap_in_lookback"
        }
        assert opinion.detector_abstention_margins == {}


def test_a_detector_that_says_nothing_is_recorded_as_uninstrumented_not_guessed(monkeypatch) -> None:
    monkeypatch.setattr(FVGReclaimDetector, "evaluate", lambda self, context: None)
    for opinion in _opinions(_snapshot(regime=MarketRegime.TREND, m15=_flat_m15())):
        assert dict(opinion.detector_abstentions) == {
            "fvg_reclaim_structure": UNINSTRUMENTED_ABSTENTION
        }


def test_a_skipped_roster_records_no_abstentions_and_the_callers_context_is_untouched() -> None:
    """A failed observation requirement (here ``regime_not_allowed``: RANGE is outside the spec's
    declared regimes) skips the detectors — nothing ran, so nothing abstained, and the requirement
    code itself is the cell's reason. No ``regime_not_usable`` is invented for detectors that never
    saw the frame."""
    snapshot = _snapshot(regime=MarketRegime.RANGE, m15=_flat_m15())
    context = _context(snapshot)
    opinions = StrategyEvaluator(all_detectors()).evaluate(context, situation_hint="fvg_reclaim")
    for opinion in opinions:
        assert opinion.detector_abstentions == {}
        assert "regime_not_allowed" in opinion.disqualifiers
    assert context.trace is None  # the evaluator worked on its own replaced copy


def test_combine_detections_carries_abstentions_and_refuses_a_detector_that_did_both() -> None:
    spec = activated_spec(_L1)
    opinion = combine_detections(
        spec,
        (),
        side=Side.LONG,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="fvg_reclaim",
        detector_abstentions={"fvg_reclaim_structure": "gap_not_touched"},
    )
    assert dict(opinion.detector_abstentions) == {"fvg_reclaim_structure": "gap_not_touched"}
    # identity is unchanged by the evidence: the same abstain opinion with/without reasons has one id
    bare = combine_detections(
        spec, (), side=Side.LONG, symbol="BTCUSDT", frame_id="frame-1", evaluated_at=NOW,
        situation_hint="fvg_reclaim",
    )
    assert bare.opinion_id == opinion.opinion_id

    fired = _opinions(_reclaim_snapshot())
    candidate = next(item for item in fired if item.disposition is OpinionDisposition.CANDIDATE)
    assert candidate.detector_abstentions == {}
    with pytest.raises(ValueError, match="both detect and abstain"):
        replace(candidate, detector_abstentions={"fvg_reclaim_structure": "no_gap_in_lookback"})


def test_a_margin_needs_its_abstention_and_never_enters_the_opinion_identity() -> None:
    spec = activated_spec(_L1)

    def opinion(**evidence):
        return combine_detections(
            spec, (), side=Side.LONG, symbol="BTCUSDT", frame_id="frame-1", evaluated_at=NOW,
            situation_hint="fvg_reclaim", **evidence,
        )

    with pytest.raises(ValueError, match="abstaining detectors"):
        opinion(detector_abstention_margins={"fvg_reclaim_structure": 0.62})
    for broken in (float("inf"), float("nan"), "0.62", True):
        with pytest.raises(ValueError, match="finite number"):
            opinion(
                detector_abstentions={"fvg_reclaim_structure": "volume_ratio_below_min"},
                detector_abstention_margins={"fvg_reclaim_structure": broken},
            )
    # a fired detector carries neither reason nor margin
    fired = _opinions(_reclaim_snapshot())
    candidate = next(item for item in fired if item.disposition is OpinionDisposition.CANDIDATE)
    assert candidate.detector_abstention_margins == {}
    # identity ignores the margin exactly as it ignores the reason
    reasons = {"fvg_reclaim_structure": "volume_ratio_below_min"}
    assert (
        opinion(detector_abstentions=reasons).opinion_id
        == opinion(
            detector_abstentions=reasons,
            detector_abstention_margins={"fvg_reclaim_structure": 0.62},
        ).opinion_id
    )


# ── L1: the pattern-absent code says WHICH part of the reclaim premise failed ────────────────────


def _gap_series(*, trigger_close: float, trigger_low: float, trigger_high: float, fill: bool = False):
    """Flat bars, one bullish three-bar imbalance (gap 100.5 -> 103.5, mid 102), then a trigger bar."""
    closes = [100.0] * 138 + [100.0, 104.0, 104.0] + [104.5] * 3 + [trigger_close]
    lows = [c - 0.5 for c in closes]
    highs = [c + 0.5 for c in closes]
    if fill:
        lows[-3] = 99.0  # an intermediate bar trades through the gap floor -> not fresh
    lows[-1], highs[-1] = trigger_low, trigger_high
    return _bars(closes, minutes=15, lows=lows, highs=highs)


def _reclaim_snapshot():
    return _snapshot(
        regime=MarketRegime.TREND,
        m15=_gap_series(trigger_close=102.6, trigger_low=101.5, trigger_high=103.0),
    )


def test_l1_names_the_failed_part_of_the_reclaim_premise() -> None:
    lookback = 8
    found, reason = _latest_reclaimed_gap(_flat_m15(), lookback)
    assert found is None and reason == "no_gap_in_lookback"
    found, reason = _latest_reclaimed_gap(
        _gap_series(trigger_close=104.8, trigger_low=104.3, trigger_high=105.3), lookback
    )
    assert found is None and reason == "gap_not_touched"
    found, reason = _latest_reclaimed_gap(
        _gap_series(trigger_close=101.2, trigger_low=100.8, trigger_high=102.4), lookback
    )
    assert found is None and reason == "gap_not_reclaimed"
    found, reason = _latest_reclaimed_gap(
        _gap_series(trigger_close=102.6, trigger_low=101.5, trigger_high=103.0, fill=True), lookback
    )
    assert found is None and reason == "gap_not_fresh"
    found, reason = _latest_reclaimed_gap(
        _gap_series(trigger_close=102.6, trigger_low=101.5, trigger_high=103.0), lookback
    )
    assert found is not None and reason == "reclaimed"


def test_l1_pattern_absent_reason_reaches_the_opinion() -> None:
    opinions = _opinions(
        _snapshot(
            regime=MarketRegime.TREND,
            m15=_gap_series(trigger_close=104.8, trigger_low=104.3, trigger_high=105.3),
        )
    )
    for opinion in opinions:
        assert dict(opinion.detector_abstentions) == {"fvg_reclaim_structure": "gap_not_touched"}
