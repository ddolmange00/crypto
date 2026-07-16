from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from auto_trade.observe.models import CandleBar, MarketRegime, Timeframe
from auto_trade.scenario.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.evaluator import StrategyEvaluator
from auto_trade.strategy.families import build_default_detectors
from auto_trade.strategy.models import AnchorKind, OpinionDisposition, Side
from auto_trade.levels.models import LevelRole
from tests.auto_trade.scenario.test_materializer import _book
from tests.auto_trade.strategy.test_pilot_detectors import NOW, _snapshot


def _bar(index: int, *, open_: float, high: float, low: float, close: float) -> CandleBar:
    open_time = NOW - timedelta(minutes=15 * (12 - index))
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
        for index in range(12)
    ]
    bars[6] = _bar(6, open_=100.0, high=101.0, low=99.5, close=100.5)
    bars[7] = _bar(7, open_=100.5, high=104.0, low=100.2, close=103.5)
    bars[8] = _bar(8, open_=103.5, high=104.5, low=103.0, close=104.0)
    bars[9] = _bar(9, open_=104.0, high=104.2, low=103.2, close=103.8)
    bars[10] = _bar(10, open_=103.8, high=104.0, low=103.1, close=103.4)
    bars[11] = _bar(11, open_=103.4, high=103.6, low=101.8, close=102.5)
    return tuple(bars)


def _bearish_reclaim_bars() -> tuple[CandleBar, ...]:
    bars = [
        _bar(index, open_=104.0, high=104.5, low=103.5, close=104.0)
        for index in range(12)
    ]
    bars[6] = _bar(6, open_=104.0, high=104.5, low=103.0, close=103.5)
    bars[7] = _bar(7, open_=103.5, high=103.8, low=99.5, close=100.0)
    bars[8] = _bar(8, open_=100.0, high=101.0, low=99.0, close=99.5)
    bars[9] = _bar(9, open_=99.5, high=100.8, low=99.2, close=100.0)
    bars[10] = _bar(10, open_=100.0, high=101.0, low=99.5, close=100.5)
    bars[11] = _bar(11, open_=100.5, high=102.2, low=100.2, close=101.5)
    return tuple(bars)


def _evaluate(bars: tuple[CandleBar, ...]):
    registry = __import__(
        "auto_trade.strategy.defaults", fromlist=["build_default_strategy_registry"]
    ).build_default_strategy_registry()
    spec = registry.require("L1_fvg_reclaim_day")
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=bars)
    return StrategyEvaluator(build_default_detectors()).evaluate(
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
    assert anchor.confirmed_at == _bullish_reclaim_bars()[8].close_time
    assert anchor.confirmed_at < opinion.detections[0].observed_at


def test_fvg_reclaim_rejects_gap_already_closed_through_before_trigger() -> None:
    bars = list(_bullish_reclaim_bars())
    bars[10] = replace(bars[10], open=100.8, high=101.2, low=99.8, close=100.5)

    opinions = _evaluate(tuple(bars))

    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


def test_fvg_reclaim_does_not_use_trigger_bar_as_gap_confirmation() -> None:
    bars = list(_bullish_reclaim_bars())
    for index in (6, 7, 8):
        bars[index] = _bar(index, open_=100.0, high=100.5, low=99.5, close=100.0)
    bars[9] = _bar(9, open_=100.0, high=101.0, low=99.5, close=100.5)
    bars[10] = _bar(10, open_=100.5, high=104.0, low=100.2, close=103.5)
    bars[11] = _bar(11, open_=103.5, high=104.5, low=103.0, close=104.0)

    opinions = _evaluate(tuple(bars))

    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


def test_fvg_blueprint_materializes_exact_micro_anchor_band() -> None:
    from auto_trade.scenario.defaults import build_default_blueprint_registry

    bars = _bullish_reclaim_bars()
    opinion = next(item for item in _evaluate(bars) if item.side is Side.LONG)
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=bars)
    result = materialize_scenario(
        opinion,
        _book(),
        snapshot,
        build_default_blueprint_registry(),
    )

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate is not None
    assert candidate.legs[0].anchor_id == opinion.micro_anchors[0].anchor_id
    assert candidate.legs[0].band.low == 101.0
    assert candidate.legs[0].band.high == 103.0
    assert candidate.invalidation.boundary < 101.0
    assert candidate.payoff.targets[0].band.low > 103.0


def test_bearish_fvg_uses_nonoverlapping_support_target_and_mirrored_invalidation() -> None:
    from auto_trade.scenario.defaults import build_default_blueprint_registry

    bars = _bearish_reclaim_bars()
    opinion = next(item for item in _evaluate(bars) if item.side is Side.SHORT)
    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert len(opinion.micro_anchors) == 1
    anchor = opinion.micro_anchors[0]
    assert anchor.kind is AnchorKind.FVG
    assert anchor.role is LevelRole.RESISTANCE
    assert (anchor.band.low, anchor.band.mid, anchor.band.high) == (101.0, 102.0, 103.0)
    assert anchor.owner_strategy_id == "L1_fvg_reclaim_day"
    assert anchor.confirmed_at == bars[8].close_time
    assert anchor.confirmed_at < opinion.detections[0].observed_at
    result = materialize_scenario(
        opinion,
        _book(),
        _snapshot(regime=MarketRegime.TREND, m15=bars),
        build_default_blueprint_registry(),
    )

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate is not None
    assert candidate.legs[0].band.low == 101.0
    assert candidate.legs[0].band.high == 103.0
    assert candidate.invalidation.boundary > 103.0
    assert candidate.payoff.targets[0].band.high < 101.0
    assert candidate.legs[0].trigger.event == "fvg_reclaim_entry_window"
    assert candidate.legs[0].trigger.confirmation == "anchor_fresh_and_mark_inside_fvg_band"
