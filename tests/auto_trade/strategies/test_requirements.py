from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta

import pytest

from auto_trade.market_data.models import (
    TREND_FACT_VERSION,
    CandleBar,
    MarketRegime,
    Timeframe,
    TrendFacts,
)
from auto_trade.market_data.macro_alignment import from_market_context
from auto_trade.market_data.macro_calendar import resolve_event_context
from auto_trade.market_data.market_context import MacroField, MarketContext, UsMarketContext
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import EvidenceGroup, OpinionDisposition, Side
from auto_trade.strategies.requirements import effective_candle_bars, requirement_disqualifiers
from auto_trade.strategies.spec import (
    CandleRequirement,
    DerivedOrgan,
    FieldValueKind,
    GapPolicy,
    MacroRequirement,
    OrganCutoffPolicy,
    OrganRequirement,
    StrategyFieldRequirement,
    StrategySpec,
    StrategyState,
)
from tests.auto_trade.setup.test_materializer import NOW, _book, _snapshot
from tests.auto_trade.weapon_fixtures import assembly


def _spec(**overrides) -> StrategySpec:
    values = {
        "strategy_id": "requirements",
        "label": "Requirements",
        "family": "test",
        "variant": "test_variant",
        "mechanism": "테스트 픽스처 — 실 무기가 아니다.",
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
    with pytest.raises(ValueError, match="required_fields"):
        MacroRequirement(
            name="us_equity",
            required_fields=frozenset(),
            minimum_coverage=1.0,
            accept_session_closed=False,
            max_context_age_seconds=600.0,
        )
    with pytest.raises(ValueError, match="minimum_coverage"):
        MacroRequirement(
            name="us_equity",
            required_fields=frozenset({"SPY"}),
            minimum_coverage=0.0,
            accept_session_closed=False,
            max_context_age_seconds=600.0,
        )
    with pytest.raises(ValueError, match="declared together"):
        _spec(macro_requirements=(_macro_requirement(),))
    with pytest.raises(ValueError, match="declared together"):
        _spec(
            required_evidence=frozenset(
                {EvidenceGroup.STRUCTURE, EvidenceGroup.CROSS_ASSET_MACRO}
            )
        )
    with pytest.raises(ValueError, match="share a declared candle timeframe"):
        _spec(
            organ_requirements=(
                OrganRequirement(
                    DerivedOrgan.TREND,
                    Timeframe.H1,
                    frozenset({"ema:20"}),
                    TREND_FACT_VERSION,
                ),
            )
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


def test_clock_step_availability_is_accepted_but_real_future_is_rejected() -> None:
    base = _valid_snapshot()
    mark = base.fields["mark"]
    clock_step = replace(
        base,
        fields={
            "mark": replace(
                mark,
                meta=replace(
                    mark.meta,
                    received_time=NOW + timedelta(milliseconds=100),
                    available_at=NOW + timedelta(milliseconds=200),
                ),
            )
        },
    )
    clock_step_reasons = requirement_disqualifiers(
        DetectionContext(clock_step, _book(), _spec(), NOW)
    )
    assert "required_field_available_time_invalid:mark" not in clock_step_reasons

    snapshot = replace(
        clock_step,
        fields={
            "mark": replace(
                clock_step.fields["mark"],
                meta=replace(
                    clock_step.fields["mark"].meta,
                    available_at=NOW + timedelta(seconds=60),
                ),
            )
        },
    )
    detector = ProbeDetector()

    opinions = StrategyEvaluator({"probe": detector}).evaluate(
        DetectionContext(snapshot, _book(), _spec(), NOW),
        situation_hint="requirements",
    )

    assert detector.calls == 0
    assert all(
        "required_field_available_time_invalid:mark" in item.disqualifiers
        for item in opinions
    )


def test_measured_no_event_is_a_valid_required_field_reception() -> None:
    base = _valid_snapshot()
    mark = base.fields["mark"]
    snapshot = replace(
        base,
        fields={
            "mark": replace(
                mark,
                value=0.0,
                meta=replace(mark.meta, reception_status="no_event"),
            )
        },
    )

    reasons = requirement_disqualifiers(
        DetectionContext(snapshot, _book(), _spec(), NOW)
    )

    assert not any(reason.startswith("required_field_reception") for reason in reasons)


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


def test_organ_requirement_checks_presence_version_cutoff_and_members() -> None:
    requirement = OrganRequirement(
        DerivedOrgan.TREND,
        Timeframe.M15,
        frozenset({"ema:20"}),
        TREND_FACT_VERSION,
    )
    spec = _spec(organ_requirements=(requirement,))
    base = _valid_snapshot()

    assert "required_organ_missing:trend:15m" in requirement_disqualifiers(
        DetectionContext(base, _book(), spec, NOW)
    )

    def reasons(fact: TrendFacts):
        snapshot = replace(base, trend_facts={Timeframe.M15: fact})
        return requirement_disqualifiers(DetectionContext(snapshot, _book(), spec, NOW))

    assert not any(
        item.startswith("required_organ_")
        for item in reasons(TrendFacts((20,), (100.0,), 14, None))
    )
    assert "required_organ_version:trend:15m" in reasons(
        TrendFacts((20,), (100.0,), 14, None, formula_version="old")
    )
    assert "required_organ_member_missing:trend:15m:ema:20" in reasons(
        TrendFacts((20,), (None,), 14, None)
    )

    prior_requirement = replace(
        requirement,
        cutoff_policy=OrganCutoffPolicy.PRIOR_PREFIX,
    )
    prior_spec = _spec(organ_requirements=(prior_requirement,))
    prior_snapshot = replace(
        base,
        trend_facts={
            Timeframe.M15: TrendFacts(
                (20,),
                (101.0,),
                14,
                None,
                prior_ema_values=(100.0,),
            )
        },
    )
    assert not any(
        item.startswith("required_organ_")
        for item in requirement_disqualifiers(
            DetectionContext(prior_snapshot, _book(), prior_spec, NOW)
        )
    )


def test_parameter_bound_ema_requirement_fails_closed_without_raising() -> None:
    requirement = OrganRequirement(
        DerivedOrgan.TREND,
        Timeframe.M15,
        frozenset(),
        TREND_FACT_VERSION,
        ema_period_parameters=("probe_ema_period",),
    )
    spec = _spec(
        parameters={"probe_ema_period": 30.0},
        organ_requirements=(requirement,),
    )
    snapshot = replace(
        _valid_snapshot(),
        trend_facts={
            Timeframe.M15: TrendFacts((20,), (100.0,), 14, None)
        },
    )

    assert requirement.resolved_members(spec.parameters) == frozenset({"ema:30"})
    assert requirement_disqualifiers(
        DetectionContext(snapshot, _book(), spec, NOW)
    ) == ("required_organ_member_missing:trend:15m:ema:30",)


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


def _macro_fact(
    *,
    freshness: MacroFreshness = MacroFreshness.FRESH,
    resolved_at=NOW,
):
    context = MarketContext(
        resolved_at=resolved_at,
        us_market=UsMarketContext(
            resolved_at=resolved_at,
            session_state=(
                UsSessionState.REGULAR
                if freshness is MacroFreshness.FRESH
                else UsSessionState.CLOSED_WEEKEND
            ),
            fields={
                "SPY": MacroField(
                    name="SPY",
                    kind="etf",
                    value=650.0,
                    change_pct=0.4,
                    prev_close=647.4,
                    event_time=resolved_at - timedelta(seconds=30),
                    freshness=freshness,
                ),
                "QQQ": MacroField(
                    name="QQQ",
                    kind="etf",
                    value=None,
                    event_time=None,
                    freshness=MacroFreshness.DEAD,
                ),
            },
        ),
        events=resolve_event_context(resolved_at),
    )
    return from_market_context(context)


def _macro_requirement(*, accept_session_closed=False, minimum_coverage=0.5):
    return MacroRequirement(
        name="us_equity",
        required_fields=frozenset({"SPY", "QQQ"}),
        minimum_coverage=minimum_coverage,
        accept_session_closed=accept_session_closed,
        max_context_age_seconds=600.0,
    )


def test_macro_requirement_is_scoped_to_declaring_strategy_and_coverage() -> None:
    base = DetectionContext(_valid_snapshot(), _book(), _spec(), NOW)
    assert not any(reason.startswith("macro_") for reason in requirement_disqualifiers(base))

    macro_evidence = frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.CROSS_ASSET_MACRO}
    )
    spec = _spec(
        required_evidence=macro_evidence,
        macro_requirements=(_macro_requirement(),),
    )
    valid = DetectionContext(
        _valid_snapshot(), _book(), spec, NOW, macro_alignment=_macro_fact()
    )
    assert not any(reason.startswith("macro_") for reason in requirement_disqualifiers(valid))

    too_strict = _spec(
        required_evidence=macro_evidence,
        macro_requirements=(_macro_requirement(minimum_coverage=1.0),)
    )
    reasons = requirement_disqualifiers(
        DetectionContext(
            _valid_snapshot(), _book(), too_strict, NOW, macro_alignment=_macro_fact()
        )
    )
    assert "macro_feed_unavailable:us_equity" in reasons


def test_macro_requirement_distinguishes_closed_session_from_dead_or_stale() -> None:
    closed_fact = _macro_fact(freshness=MacroFreshness.SESSION_CLOSED)
    macro_evidence = frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.CROSS_ASSET_MACRO}
    )
    closed_spec = _spec(
        required_evidence=macro_evidence,
        macro_requirements=(_macro_requirement(),),
    )
    reasons = requirement_disqualifiers(
        DetectionContext(
            _valid_snapshot(), _book(), closed_spec, NOW, macro_alignment=closed_fact
        )
    )
    assert "macro_session_closed:us_equity" in reasons

    accepted_spec = _spec(
        required_evidence=macro_evidence,
        macro_requirements=(_macro_requirement(accept_session_closed=True),)
    )
    accepted = requirement_disqualifiers(
        DetectionContext(
            _valid_snapshot(), _book(), accepted_spec, NOW, macro_alignment=closed_fact
        )
    )
    assert not any(reason.startswith("macro_") for reason in accepted)

    stale = _macro_fact(resolved_at=NOW - timedelta(seconds=601))
    stale_reasons = requirement_disqualifiers(
        DetectionContext(
            _valid_snapshot(), _book(), accepted_spec, NOW, macro_alignment=stale
        )
    )
    assert "macro_context_stale:us_equity" in stale_reasons


def test_closed_session_does_not_mask_an_independent_feed_gap() -> None:
    strict = _spec(
        required_evidence=frozenset(
            {EvidenceGroup.STRUCTURE, EvidenceGroup.CROSS_ASSET_MACRO}
        ),
        macro_requirements=(
            _macro_requirement(
                accept_session_closed=False,
                minimum_coverage=1.0,
            ),
        ),
    )
    reasons = requirement_disqualifiers(
        DetectionContext(
            _valid_snapshot(),
            _book(),
            strict,
            NOW,
            macro_alignment=_macro_fact(freshness=MacroFreshness.SESSION_CLOSED),
        )
    )

    assert "macro_feed_unavailable:us_equity" in reasons
    assert "macro_session_closed:us_equity" not in reasons


def test_pilot_specs_declare_exact_regime_and_closed_candle_requirements() -> None:
    registry = assembly().strategy_registry
    expected = {
        "A_pullback_swing": (
            # U12b: 근거리(다중-리테스트) 경로는 추세를 요구하지 않는다 — 대표님이 지목한
            # 셋업의 관측 레짐이 transition 이었고 그래서 이 무기가 기권했다. TREND 경로의
            # 후보 순회·술어·좌표는 불변(``detectors.py`` 의 ``in_trend`` 분기).
            frozenset(
                {MarketRegime.TREND, MarketRegime.TRANSITION, MarketRegime.RANGE}
            ),
            # H1 = ema_lookback(trend_slow_ema=50): the EMA organ computes on exactly that
            # warmed window and raises below it, so the old 50-bar (= period-length, i.e. an
            # SMA) declaration no longer covers what the trend detector asks for.
            {Timeframe.M15: 3, Timeframe.H1: 150},
        ),
        "B_breakout_day": (
            frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            # 23 -> 141 (2026-09-04 수용 진입 경로): detector 의 23봉 위에 blueprint 의 수용
            # 존이 warmed ATR(14) 을 요구하고, 그 warm-up 창이 wilder_lookback(14)+1 = 141 이다.
            # A6/L3/L4/BM1 이 같은 이유로 같은 수를 선언한다 — 창이 모자라면 warmed_wilder_atr
            # 이 None 이 되어 수용 경로가 조용히 영구 미성립이 된다.
            {Timeframe.M15: 141},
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


def _m15_bar(close_at):
    return CandleBar(
        open_time=close_at - timedelta(minutes=15),
        close_time=close_at,
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.0,
        volume=100.0,
    )


def test_candle_freshness_is_judged_at_the_window_receive_instant() -> None:
    """A tick landing just after a bar boundary is not a stale feed.

    Live regression (2026-09-03, scan_dispositions.sqlite3): every one of the 1,312
    ``required_candles_stale`` cells landed 0.03-24.0s after a bar boundary. ``observe/capture.py``
    fetches the kline windows FIRST and reads the single capture clock LAST, so the bar closing at
    the boundary is legitimately not admissible yet, while the age was measured against
    ``captured_at`` -- charging the frame's own assembly latency to the market data and making a
    bound declared as exactly one cadence (900.0s for 15m in every manifest) unsatisfiable.
    """
    spec = _spec()
    captured_at = NOW + timedelta(seconds=3)
    snapshot = replace(
        _valid_snapshot(),
        captured_at=captured_at,
        coherent_watermark=NOW + timedelta(seconds=2),
        # The window was received 1s BEFORE the boundary, so its newest closed bar is the previous
        # one -- correct point-in-time content, not a fault.
        candles={Timeframe.M15: (_m15_bar(NOW - timedelta(minutes=15)),)},
        klines_received_times={Timeframe.M15: NOW - timedelta(seconds=1)},
    )

    reasons = requirement_disqualifiers(
        DetectionContext(snapshot, _book(), spec, captured_at)
    )

    assert "required_candles_stale:15m" not in reasons
    assert "required_candles_time_invalid:15m" not in reasons


def test_a_window_received_after_the_boundary_without_the_closed_bar_is_still_stale() -> None:
    """The bound is unchanged: a feed that keeps answering but stops advancing still trips."""
    spec = _spec()
    captured_at = NOW + timedelta(seconds=5)
    snapshot = replace(
        _valid_snapshot(),
        captured_at=captured_at,
        coherent_watermark=NOW + timedelta(seconds=4),
        candles={Timeframe.M15: (_m15_bar(NOW - timedelta(minutes=15)),)},
        # Received 2s AFTER the boundary and the bar that closed at the boundary is still missing.
        klines_received_times={Timeframe.M15: NOW + timedelta(seconds=2)},
    )

    reasons = requirement_disqualifiers(
        DetectionContext(snapshot, _book(), spec, captured_at)
    )

    assert "required_candles_stale:15m" in reasons


def test_snapshot_rejects_a_bar_newer_than_its_own_window_receive_clock() -> None:
    """The freshness reference and the admission bound are one contract, enforced at construction."""
    with pytest.raises(ValueError, match="closed candle extends beyond coherent watermark"):
        replace(
            _valid_snapshot(),
            candles={Timeframe.M15: (_m15_bar(NOW),)},
            klines_received_times={Timeframe.M15: NOW - timedelta(seconds=1)},
        )


def test_receive_age_is_measured_against_the_frames_own_receipt_stream() -> None:
    """A mid-frame exchange-clock step must not turn a fresh field into a fake fault.

    Live evidence (2026-09-02T21:58:29Z, scan_dispositions seq 5317-5332): 16 cells across two
    consecutive symbols of ONE scan tick reported ``required_field_receive_time_invalid`` on
    funding_rate / taker_buy_sell_ratio / crowd_top_divergence. Both ends of the receive-age
    subtraction are wall-clock instants stamped through ``ExchangeClock.now()``, which ADDS the
    offset measured at read time; ``observe/capture.py`` reads the capture clock only AFTER every
    field GET, so a ``clock_tick`` refresh that lowers the offset in between moves the capture
    instant BACKWARDS relative to receipts already stamped under the older, larger offset. The
    field was fresh; the timeline moved under it.
    """
    base = _valid_snapshot()
    mark = base.fields["mark"]
    # Receipt stamped 0.4s "after" the capture clock — exactly the offset-step artifact.
    snapshot = replace(
        base,
        fields={
            "mark": replace(
                mark,
                meta=replace(
                    mark.meta,
                    source="test",
                    event_time=NOW - timedelta(seconds=1),
                    received_time=NOW + timedelta(milliseconds=400),
                ),
            )
        },
    )

    reasons = requirement_disqualifiers(
        DetectionContext(snapshot, _book(), _spec(), NOW)
    )

    assert not any(reason.startswith("required_field_receive") for reason in reasons)


def test_a_genuinely_lagging_receipt_still_trips_the_receive_bound() -> None:
    """The bound is untouched: the reference advances with the frame's newest receipt, so a field
    that really was received long before the rest of the frame still ages past it."""
    base = _valid_snapshot()
    mark = base.fields["mark"]
    snapshot = replace(
        base,
        fields={
            "mark": replace(
                mark,
                meta=replace(
                    mark.meta,
                    source="test",
                    event_time=NOW - timedelta(seconds=1),
                    received_time=NOW - timedelta(seconds=30),
                ),
            )
        },
    )

    reasons = requirement_disqualifiers(
        DetectionContext(snapshot, _book(), _spec(), NOW)
    )

    assert "required_field_receive_stale:mark" in reasons


def test_a_skipped_arsenal_does_not_claim_evidence_it_never_gathered() -> None:
    """A requirement failure skips every detector, so the cell may not report evidence verdicts.

    ``missing_required_evidence`` and ``no_usable_detection`` are statements about detections that
    were LOOKED FOR and not found. When ``strategy/evaluator.py`` skips the roster (a requirement
    failed), nothing was looked for, so appending them states a measurement the bot never made —
    and it is the amplification the live denominator shows: 91,574 of 349,638 cell-observations
    (26%) carried ``regime_not_allowed`` yet were filed under the alphabetically-first
    ``missing_required_evidence`` (2026-09-03 24h read of scan_dispositions.sqlite3).
    """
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
        for opinion in opinions:
            assert opinion.disposition is OpinionDisposition.ABSTAIN
            assert "missing_required_evidence" not in opinion.disqualifiers
            assert "no_usable_detection" not in opinion.disqualifiers
        long_opinion = next(item for item in opinions if item.side is Side.LONG)
        assert long_opinion.disqualifiers == tuple(
            requirement_disqualifiers(
                DetectionContext(snapshot, _book(), _spec(), NOW)
            )
        )


def test_an_evaluated_roster_that_found_nothing_still_reports_no_usable_detection() -> None:
    """The evidence verdicts stay for the cells that actually ran — only the unlooked ones lose them."""
    detector = ProbeDetector()
    opinions = StrategyEvaluator({"probe": detector}).evaluate(
        DetectionContext(_valid_snapshot(), _book(), _spec(), NOW),
        situation_hint="requirements",
    )

    assert detector.calls == 1
    long_opinion = next(item for item in opinions if item.side is Side.LONG)
    assert "no_usable_detection" in long_opinion.disqualifiers
    assert "missing_required_evidence" in long_opinion.disqualifiers
