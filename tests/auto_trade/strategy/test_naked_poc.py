from dataclasses import replace
from datetime import timedelta

from auto_trade.levels.config import LevelConfig
from auto_trade.levels.models import LevelRole
from auto_trade.levels.naked_poc import NakedPocFact, NakedPocState, PocBand
from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.defaults import build_default_blueprint_registry
from auto_trade.scenario.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategy.confluence import combine_detections
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.families.naked_poc import NakedPocMagnetDetector
from auto_trade.strategy.models import AnchorKind, EvidenceGroup, Side
from auto_trade.strategy.spec import StrategySpec, StrategyState
from tests.auto_trade.strategy.test_pilot_detectors import NOW, _bars, _book, _snapshot


def _spec():
    return StrategySpec(
        strategy_id="L2_naked_poc_magnet_scalp",
        label="Untouched session POC magnet",
        family="level",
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


def _fact(state=NakedPocState.UNTOUCHED, band=PocBand(102.0, 102.1, 102.2)):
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
        untouched_through=touched or NOW,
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
    snapshot = _snapshot(regime=MarketRegime.RANGE, m15=m15)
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
        opinion, context.level_book, context.snapshot, build_default_blueprint_registry()
    )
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
        build_default_blueprint_registry(),
    )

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
