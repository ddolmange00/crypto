from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta

import pytest

from auto_trade.observe.models import CandleBar, MarketRegime, Timeframe
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.evaluator import StrategyEvaluator
from auto_trade.strategy.models import EvidenceGroup, OpinionDisposition, Side
from auto_trade.strategy.requirements import effective_candle_bars, requirement_disqualifiers
from auto_trade.strategy.spec import (
    CandleRequirement,
    FieldValueKind,
    GapPolicy,
    StrategyFieldRequirement,
    StrategySpec,
    StrategyState,
)
from tests.auto_trade.scenario.test_materializer import NOW, _book, _snapshot
from tests.auto_trade.weapon_fixtures import assembly


def _spec(**overrides) -> StrategySpec:
    values = {
        "strategy_id": "requirements",
        "label": "Requirements",
        "family": "test",
        "style": "day",
        "detector_ids": ("probe",),
        "blueprint_id": "REQUIREMENTS_V1",
        "required_evidence": frozenset({EvidenceGroup.STRUCTURE}),
        "state": StrategyState.ACTIVE,
        "supported_sides": frozenset({Side.LONG}),
        "allowed_regimes": frozenset({MarketRegime.TREND}),
        "field_requirements": (
            StrategyFieldRequirement(
                name="mark",
                allowed_sources=frozenset({"test"}),
                max_event_age_seconds=5.0,
                max_receive_age_seconds=5.0,
                value_kind=FieldValueKind.NUMBER,
            ),
        ),
        "candle_requirements": (
            CandleRequirement(
                timeframe=Timeframe.M15,
                minimum_bars=1,
                max_close_age_seconds=900.0,
                gap_policy=GapPolicy.REJECT,
            ),
        ),
    }
    values.update(overrides)
    return StrategySpec(**values)


def _valid_snapshot(*, regime: MarketRegime = MarketRegime.TREND):
    snapshot = _snapshot(regime=regime)
    mark = snapshot.fields["mark"]
    bar = CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=100.0,
        high=102.0,
        low=99.0,
        close=101.0,
        volume=100.0,
    )
    return replace(
        snapshot,
        fields={"mark": replace(mark, meta=replace(mark.meta, source="test"))},
        candles={Timeframe.M15: (bar,)},
    )


@dataclass
class ProbeDetector:
    detector_id: str = "probe"
    strategy_id: str = "requirements"
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE
    calls: int = 0

    def evaluate(self, context: DetectionContext):
        self.calls += 1
        return None


def test_invalid_strategy_requirement_configuration_is_rejected() -> None:
    with pytest.raises(ValueError, match="supported_sides"):
        _spec(supported_sides=frozenset())
    with pytest.raises(ValueError, match="allowed_regimes"):
        _spec(allowed_regimes=frozenset())
    with pytest.raises(ValueError, match="freshness"):
        StrategyFieldRequirement(
            name="mark",
            allowed_sources=frozenset({"test"}),
            max_event_age_seconds=-1.0,
            max_receive_age_seconds=1.0,
            value_kind=FieldValueKind.NUMBER,
        )
    with pytest.raises(ValueError, match="minimum_bars"):
        CandleRequirement(Timeframe.M15, 0, 1.0, GapPolicy.REJECT)
    with pytest.raises(ValueError, match="timeframe"):
        CandleRequirement("15m", 1, 1.0, GapPolicy.REJECT)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="value_kind"):
        StrategyFieldRequirement(
            name="mark",
            allowed_sources=frozenset({"test"}),
            max_event_age_seconds=1.0,
            max_receive_age_seconds=1.0,
            value_kind="number",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="supported_sides"):
        _spec(supported_sides=frozenset({"long"}))
    with pytest.raises(ValueError, match="allowed_regimes"):
        _spec(allowed_regimes=frozenset({"trend"}))
    bound = CandleRequirement(
        Timeframe.M15,
        4,
        900.0,
        GapPolicy.REJECT,
        lookback_parameter="lookback",
        lookback_offset=4,
    )
    with pytest.raises(ValueError, match="not declared"):
        _spec(candle_requirements=(bound,))
    with pytest.raises(ValueError, match="positive integer"):
        _spec(parameters={"lookback": 2.5}, candle_requirements=(bound,))
    with pytest.raises(ValueError, match="unsupported recursive"):
        CandleRequirement(
            Timeframe.M15,
            4,
            900.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("mystery_period",),
        )


def test_recursive_indicator_period_is_bound_to_the_effective_candle_window() -> None:
    requirement = CandleRequirement(
        Timeframe.M15,
        30,
        900.0,
        GapPolicy.REJECT,
        indicator_period_parameters=("probe_atr_period",),
        trigger_excluded_indicator_parameters=("probe_atr_period",),
    )
    spec = _spec(
        parameters={"probe_atr_period": 20.0},
        candle_requirements=(requirement,),
    )

    # 10×period warmed suffix + one trigger-exclusion guard bar.  A period edit can no
    # longer leave the fetch and execution gate pinned to the old literal minimum.
    assert effective_candle_bars(spec, requirement) == 201

    supertrend = CandleRequirement(
        Timeframe.M5,
        40,
        300.0,
        GapPolicy.REJECT,
        indicator_period_parameters=("probe_st_period",),
        trigger_excluded_indicator_parameters=("probe_st_period",),
    )
    supertrend_spec = _spec(
        parameters={"probe_st_period": 100.0},
        candle_requirements=(supertrend,),
    )
    assert effective_candle_bars(supertrend_spec, supertrend) == 1001

    included_adx = CandleRequirement(
        Timeframe.H1,
        52,
        3600.0,
        GapPolicy.REJECT,
        indicator_period_parameters=("probe_adx_period",),
    )
    adx_spec = _spec(
        parameters={"probe_adx_period": 14.0},
        candle_requirements=(included_adx,),
    )
    assert effective_candle_bars(adx_spec, included_adx) == 140


def test_missing_required_field_abstains_without_running_detector() -> None:
    detector = ProbeDetector()
    snapshot = replace(_valid_snapshot(), fields={})

    opinions = StrategyEvaluator({"probe": detector}).evaluate(
        DetectionContext(snapshot, _book(), _spec(), NOW),
        situation_hint="requirements",
    )

    assert detector.calls == 0
    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)
    assert all("required_field_missing:mark" in item.disqualifiers for item in opinions)


def test_wrong_source_or_stale_field_abstains_before_detector_execution() -> None:
    base = _valid_snapshot()
    mark = base.fields["mark"]
    cases = (
        replace(mark, meta=replace(mark.meta, source="wrong")),
        replace(
            mark,
            meta=replace(
                mark.meta,
                source="test",
                event_time=NOW - timedelta(seconds=6),
                received_time=NOW - timedelta(seconds=6),
            ),
        ),
    )

    for observed in cases:
        detector = ProbeDetector()
        snapshot = replace(base, fields={"mark": observed})
        opinions = StrategyEvaluator({"probe": detector}).evaluate(
            DetectionContext(snapshot, _book(), _spec(), NOW),
            situation_hint="requirements",
        )
        assert detector.calls == 0
        assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


def test_missing_candle_or_wrong_regime_abstains_before_detector_execution() -> None:
    for snapshot in (
        replace(_valid_snapshot(), candles={}),
        _valid_snapshot(regime=MarketRegime.RANGE),
    ):
        detector = ProbeDetector()
        opinions = StrategyEvaluator({"probe": detector}).evaluate(
            DetectionContext(snapshot, _book(), _spec(), NOW),
            situation_hint="requirements",
        )
        assert detector.calls == 0
        assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


def test_unsupported_side_is_explicit_abstain_while_supported_side_evaluates() -> None:
    detector = ProbeDetector()
    snapshot = _valid_snapshot()

    opinions = StrategyEvaluator({"probe": detector}).evaluate(
        DetectionContext(snapshot, _book(), _spec(), NOW),
        situation_hint="requirements",
    )
    by_side = {item.side: item for item in opinions}

    assert detector.calls == 1
    assert "unsupported_side" in by_side[Side.SHORT].disqualifiers
    assert by_side[Side.SHORT].disposition is OpinionDisposition.ABSTAIN


def test_pilot_specs_declare_exact_regime_and_closed_candle_requirements() -> None:
    registry = assembly().strategy_registry
    expected = {
        "A_pullback_swing": (
            frozenset({MarketRegime.TREND}),
            # H1 = ema_lookback(trend_slow_ema=50): the EMA organ computes on exactly that
            # warmed window and raises below it, so the old 50-bar (= period-length, i.e. an
            # SMA) declaration no longer covers what the trend detector asks for.
            {Timeframe.M15: 3, Timeframe.H1: 150},
        ),
        "B_breakout_day": (
            frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            {Timeframe.M15: 23},
        ),
        "S_sweep_reversal_swing": (
            frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
            {Timeframe.M15: 22},
        ),
        "L1_fvg_reclaim_day": (
            frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
                {Timeframe.M15: 140},
        ),
        "L3_trendline_bounce_day": (
            frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
                {Timeframe.M15: 141},
        ),
        "L2_naked_poc_magnet_scalp": (
            frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
                {Timeframe.H1: 264, Timeframe.M15: 140},
        ),
        "L4_scalp3m_mr_scalp": (
            frozenset({MarketRegime.RANGE}),
                {Timeframe.M3: 141},
        ),
        "BM1_momentum_burst_scalp": (
            frozenset({MarketRegime.TREND}),
            # H1 60 -> 150: EMA warm-up 계약 (ema_lookback(50), quant S2-1 2026-08-01)
                {Timeframe.M15: 141, Timeframe.H1: 150},
        ),
    }

    for strategy_id, (regimes, candle_minimums) in expected.items():
        spec = registry.require(strategy_id)
        assert spec.supported_sides == frozenset({Side.LONG, Side.SHORT})
        assert spec.allowed_regimes == regimes
        assert {
            requirement.timeframe: requirement.minimum_bars
            for requirement in spec.candle_requirements
            } == candle_minimums


def test_recursive_indicator_weapons_declare_default_warmup_requirements() -> None:
    registry = assembly().strategy_registry
    expected = {
        "A5_htf_day_pullback": {Timeframe.M15: 141},
        "A6_breakdown_short_swing": {Timeframe.M15: 141},
        "BM1_momentum_burst_scalp": {Timeframe.M15: 141},
        "BM2_vol_contraction_scalp": {Timeframe.M15: 141},
        "BM3_day5m_transition_day": {Timeframe.M5: 140},
        "C1_topping_reversal_swing": {Timeframe.M15: 141},
        "C2_bear_continuation_swing": {Timeframe.M15: 141},
        "L1_fvg_reclaim_day": {Timeframe.M15: 140},
        "L2_naked_poc_magnet_scalp": {Timeframe.M15: 140},
        "L3_trendline_bounce_day": {Timeframe.M15: 141},
        "L4_scalp3m_mr_scalp": {Timeframe.M3: 141},
        "RF1_band_fade_scalp": {Timeframe.M15: 141},
        "RF3_crowd_fade_scalp": {Timeframe.M15: 141},
        "RF4_funding_fade_scalp": {Timeframe.M15: 141, Timeframe.H1: 150},
        "RF6_lsr_flat_funding_scalp": {Timeframe.M15: 141, Timeframe.H1: 140},
        "R_gex_reversal_scalp": {Timeframe.M15: 141},
    }

    for strategy_id, required in expected.items():
        actual = {
            item.timeframe: item.minimum_bars
            for item in registry.require(strategy_id).candle_requirements
        }
        for timeframe, minimum in required.items():
            assert actual[timeframe] >= minimum, (strategy_id, timeframe, actual)

    fvg = registry.require("L1_fvg_reclaim_day").candle_requirements[0]
    assert fvg.lookback_parameter == "fvg_lookback"
    assert fvg.lookback_offset == 4
    trendline = registry.require("L3_trendline_bounce_day").candle_requirements[0]
    assert trendline.lookback_parameter == "trendline_lookback"
    assert trendline.lookback_offset == 1

    tokens = ("_rsi_period", "_atr_period", "_adx_period", "_st_period")
    for spec in registry.active_specs:
        recursive_parameters = {
            name for name in spec.parameters if any(token in name for token in tokens)
        }
        declared_parameters = {
            name
            for requirement in spec.candle_requirements
            for name in requirement.indicator_period_parameters
        }
        assert recursive_parameters == declared_parameters, spec.strategy_id


def test_parameter_bound_candle_requirement_expands_with_configured_lookback() -> None:
    requirement = CandleRequirement(
        Timeframe.M15,
        minimum_bars=4,
        max_close_age_seconds=900.0,
        gap_policy=GapPolicy.REJECT,
        lookback_parameter="lookback",
        lookback_offset=4,
    )
    spec = _spec(
        parameters={"lookback": 6.0},
        candle_requirements=(requirement,),
    )
    detector = ProbeDetector()
    bars = tuple(
        CandleBar(
            open_time=NOW - timedelta(minutes=15 * (4 - index)),
            close_time=NOW - timedelta(minutes=15 * (3 - index)),
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.0,
            volume=100.0,
        )
        for index in range(4)
    )
    snapshot = replace(
        _valid_snapshot(),
        candles={Timeframe.M15: bars},
    )

    opinions = StrategyEvaluator({"probe": detector}).evaluate(
        DetectionContext(snapshot, _book(), spec, NOW),
        situation_hint="requirements",
    )

    assert detector.calls == 0
    assert all("required_candles_insufficient:15m" in item.disqualifiers for item in opinions)


def test_timeframe_label_cannot_hide_wrong_candle_duration() -> None:
    bars = tuple(
        CandleBar(
            open_time=NOW - timedelta(minutes=141 - index),
            close_time=NOW - timedelta(minutes=140 - index),
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.0,
            volume=100.0,
        )
        for index in range(141)
    )
    snapshot = replace(
        _valid_snapshot(regime=MarketRegime.RANGE),
        candles={Timeframe.M3: bars},
    )
    spec = assembly().strategy_registry.require("L4_scalp3m_mr_scalp")

    reasons = requirement_disqualifiers(DetectionContext(snapshot, _book(), spec, NOW))

    assert "required_candles_wrong_duration:3m" in reasons

    native_duration_wrong_bucket = tuple(
        CandleBar(
            open_time=NOW - timedelta(minutes=1 + 3 * (141 - index)),
            close_time=NOW - timedelta(minutes=1 + 3 * (140 - index)),
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.0,
            volume=100.0,
        )
        for index in range(141)
    )
    misaligned = replace(snapshot, candles={Timeframe.M3: native_duration_wrong_bucket})
    reasons = requirement_disqualifiers(DetectionContext(misaligned, _book(), spec, NOW))
    assert "required_candles_misaligned:3m" in reasons
