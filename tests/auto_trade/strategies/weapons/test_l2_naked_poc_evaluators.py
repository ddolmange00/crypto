from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.invalidation import (
    ClosedBarTerminalEvaluator,
    InvalidationEvaluatorRegistry,
    closed_boundary_invalidation_evaluator,
)
from auto_trade.entry.trigger import mark_inside_band_evaluator
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.setup.models import (
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.strategies.models import Side
from auto_trade.strategies.spec import StrategyState
from auto_trade.strategies.mean_reversion.L2_naked_poc_magnet_scalp.evaluators import (
    INVALIDATION_EVALUATORS,
    TRIGGER_EVALUATORS,
    naked_poc_magnet_invalidation_evaluator,
)
from auto_trade.strategies.mean_reversion.L2_naked_poc_magnet_scalp.manifest import SPEC


NOW = datetime(2026, 7, 17, 6, tzinfo=timezone.utc)

_TRIGGER_KEY = ("npoc_reversal_entry_window", "mark_remains_inside_closed_reversal_body")
_INVALIDATION_RULE = "closed_break_or_poc_pretouch"

# LONG: a closed bullish reversal body below an untouched higher session POC.
_LONG_ENTRY = PriceBand(100.0, 100.5, 100.2)  # reversal body band
_LONG_POC = PriceBand(102.0, 102.2, 102.1)  # untouched session POC (magnet target)
_LONG_BOUNDARY = 99.5  # closed reversal low extreme

# SHORT: a closed bearish reversal body above an untouched lower session POC.
_SHORT_ENTRY = PriceBand(102.0, 102.5, 102.2)
_SHORT_POC = PriceBand(100.0, 100.2, 100.1)
_SHORT_BOUNDARY = 103.0


def _leg(side: Side) -> LegSpec:
    band = _LONG_ENTRY if side is Side.LONG else _SHORT_ENTRY
    return LegSpec(
        leg_id="leg1",
        role=LegRole.LEG1,
        anchor_id="npoc-session-1:reversal-entry:fixture",
        band=band,
        trigger=TriggerSpec(_TRIGGER_KEY[0], _TRIGGER_KEY[1], 900, "15m"),
        allocation_frac=0.90,
        on_fail="cancel_leg",
    )


def _scenario(side: Side, *, created_at: datetime = NOW) -> ScenarioCandidate:
    if side is Side.LONG:
        poc, boundary = _LONG_POC, _LONG_BOUNDARY
    else:
        poc, boundary = _SHORT_POC, _SHORT_BOUNDARY
    return ScenarioCandidate(
        scenario_id="scenario-l2-fixture",
        input_digest="digest-l2-fixture",
        strategy_id="L2_naked_poc_magnet_scalp",
        blueprint_id="L2_NAKED_POC_MAGNET_SCALP_V1",
        blueprint_version=1,
        opinion_id="opinion-l2-fixture",
        frame_id="frame-l2-fixture",
        symbol="BTCUSDT",
        side=side,
        style="scalp",
        created_at=created_at,
        expires_at=created_at + timedelta(hours=1),
        legs=(_leg(side),),
        invalidation=InvalidationSpec(
            anchor_id="npoc-session-1:reversal-invalidation:fixture",
            boundary=boundary,
            observation_rule=_INVALIDATION_RULE,
            noise_buffer=0.0,
        ),
        payoff=PayoffPlan(
            (TargetSpec("tp1", "npoc-session-1", poc, 0.90),),
            "post_poc_structure_trail",
            3600,
        ),
        allocation=AllocationPlan(
            {LegRole.LEG1: 0.90}, 0.10, "single closed-reversal entry"
        ),
        thesis_plan=ThesisPlan(
            thesis_id="thesis-l2-fixture",
            claim="closed reversal rotates toward an untouched session POC",
            evidence_refs=("npoc-session-1",),
            disqualifiers=("session_poc_touched",),
            eligibility_conditions=("npoc_untouched",),
            geometry_refs=("npoc-session-1",),
            expected_path="rotation into an untouched POC band",
            invalidation_ref="npoc-session-1:reversal-invalidation:fixture",
        ),
    )


def _mark_snapshot(mark: float) -> SymbolSnapshot:
    observed = Observed(
        mark,
        FieldMeta(
            source="binance_futures_public",
            event_time=NOW,
            received_time=NOW,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    return SymbolSnapshot(
        frame_id="frame-l2-mark",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields={"mark": observed},
        candles={},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE,
            frozenset(),
            ("range",),
            NOW - timedelta(hours=1),
            1,
        ),
    )


def _m15(open_time: datetime, o: float, h: float, l: float, c: float) -> CandleBar:
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=15),
        open=o,
        high=h,
        low=l,
        close=c,
        volume=100.0,
    )


def _candle_snapshot(bars: tuple[CandleBar, ...], at: datetime) -> SymbolSnapshot:
    return SymbolSnapshot(
        frame_id=f"frame-l2-{at.isoformat()}",
        symbol="BTCUSDT",
        captured_at=at,
        coherent_watermark=at,
        fields={},
        candles={Timeframe.M15: tuple(bars)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE,
            frozenset(),
            ("range",),
            at - timedelta(hours=1),
            1,
        ),
    )


# ── Trigger: mark inside the closed reversal body (mark_inside_band semantics) ──


def test_trigger_confirms_long_when_mark_inside_reversal_body() -> None:
    evaluator = TRIGGER_EVALUATORS[_TRIGGER_KEY]
    assessment = evaluator(_leg(Side.LONG), Side.LONG, _mark_snapshot(100.3))
    assert assessment.approached is True
    assert assessment.confirmed is True


def test_trigger_confirms_short_when_mark_inside_reversal_body() -> None:
    evaluator = TRIGGER_EVALUATORS[_TRIGGER_KEY]
    assessment = evaluator(_leg(Side.SHORT), Side.SHORT, _mark_snapshot(102.3))
    assert assessment.approached is True
    assert assessment.confirmed is True


def test_trigger_does_not_confirm_when_mark_outside_reversal_body() -> None:
    evaluator = TRIGGER_EVALUATORS[_TRIGGER_KEY]
    assessment = evaluator(_leg(Side.LONG), Side.LONG, _mark_snapshot(99.0))
    assert assessment.approached is False
    assert assessment.confirmed is False


# ── Invalidation: closed reversal-extreme break ────────────────────────────────


def test_invalidation_fires_on_long_closed_reversal_extreme_break() -> None:
    scenario = _scenario(Side.LONG)
    at = NOW + timedelta(minutes=15)
    bars = (_m15(NOW, 100.0, 100.5, 98.5, 99.0),)  # closes below the 99.5 extreme
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is True


def test_invalidation_fires_on_short_closed_reversal_extreme_break() -> None:
    scenario = _scenario(Side.SHORT)
    at = NOW + timedelta(minutes=15)
    bars = (_m15(NOW, 102.0, 104.0, 102.0, 103.5),)  # closes above the 103.0 extreme
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is True


# ── Invalidation: pre-touch of the untouched POC (magnet consumed) ─────────────


def test_invalidation_fires_when_closed_bar_pretouches_long_poc() -> None:
    scenario = _scenario(Side.LONG)
    at = NOW + timedelta(minutes=15)
    # No extreme break (close 101.5 > 99.5) but the bar overlaps the POC band.
    bars = (_m15(NOW, 101.0, 102.1, 100.9, 101.5),)
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is True


def test_invalidation_fires_when_closed_bar_pretouches_short_poc() -> None:
    scenario = _scenario(Side.SHORT)
    at = NOW + timedelta(minutes=15)
    # No extreme break (close 100.5 < 103.0) but the bar overlaps the POC band.
    bars = (_m15(NOW, 100.9, 101.0, 100.1, 100.5),)
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is True


def test_invalidation_holds_when_no_break_and_no_pretouch() -> None:
    scenario = _scenario(Side.LONG)
    at = NOW + timedelta(minutes=15)
    # Above the extreme (no break) and below the POC band (no pre-touch).
    bars = (_m15(NOW, 101.0, 101.5, 100.5, 101.0),)
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is False


def test_pretouch_ignores_bars_at_or_before_scenario_creation() -> None:
    scenario = _scenario(Side.LONG, created_at=NOW)
    at = NOW + timedelta(minutes=15)
    # A POC-overlapping bar that closed exactly at creation must be excluded, and a
    # later non-overlapping/non-breaking bar keeps the scenario valid.
    before_touch = _m15(NOW - timedelta(minutes=15), 101.0, 102.1, 100.9, 101.0)
    after_clean = _m15(NOW, 101.0, 101.5, 100.5, 101.0)
    snapshot = _candle_snapshot((before_touch, after_clean), at)
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], snapshot
    ) is False


# ── Boundary: exact-graze pre-touch, exact-boundary break, entry-band overlap ──


def test_pretouch_fires_on_exact_graze_at_lower_poc_edge() -> None:
    # candle.high == poc_band.low exactly: the >= overlap regula still consumes
    # the magnet even though the close (101.0) does not break the 99.5 extreme.
    scenario = _scenario(Side.LONG)  # POC band [102.0, 102.2]
    at = NOW + timedelta(minutes=15)
    bars = (_m15(NOW, 101.0, 102.0, 100.5, 101.0),)
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is True


def test_pretouch_fires_on_exact_graze_at_upper_poc_edge() -> None:
    # Mirror graze: candle.low == poc_band.high exactly still overlaps the band.
    scenario = _scenario(Side.LONG)  # POC band [102.0, 102.2]
    at = NOW + timedelta(minutes=15)
    bars = (_m15(NOW, 102.5, 103.0, 102.2, 102.8),)
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is True


def test_invalidation_holds_on_exact_boundary_close_long() -> None:
    # close == boundary (99.5) exactly: strict `<` keeps the LONG scenario valid,
    # and the bar never reaches the POC band, so there is no pre-touch either.
    scenario = _scenario(Side.LONG)
    at = NOW + timedelta(minutes=15)
    bars = (_m15(NOW, 100.0, 100.5, 99.0, 99.5),)
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is False


def test_invalidation_holds_on_exact_boundary_close_short() -> None:
    # Mirror: close == boundary (103.0) exactly keeps the SHORT scenario valid.
    scenario = _scenario(Side.SHORT)
    at = NOW + timedelta(minutes=15)
    bars = (_m15(NOW, 102.0, 103.5, 101.5, 103.0),)
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is False


def test_entry_band_overlap_alone_does_not_invalidate() -> None:
    # A bar wholly inside the entry band [100.0, 100.5] overlaps neither the POC
    # band nor the 99.5 extreme: the scenario must stay valid (only the POC band
    # matters for pre-touch, not the entry band).
    scenario = _scenario(Side.LONG)
    at = NOW + timedelta(minutes=15)
    bars = (_m15(NOW, 100.2, 100.5, 100.0, 100.3),)
    assert naked_poc_magnet_invalidation_evaluator(
        scenario, scenario.legs[0], _candle_snapshot(bars, at)
    ) is False


# ── Wiring + ACTIVE promotion ──────────────────────────────────────────────────


def test_l2_wires_owned_evaluators_and_is_observed() -> None:
    """L2 는 2026-09-05 감사로 **관측 전용**이 됐다(목표 하한 0.30ATR < 왕복 수수료 0.303%).

    배선은 그대로 살아 있어야 한다 — 관측 전용은 "끈 것"이 아니라 "돈을 안 거는 것"이라
    detector·evaluator·불변식은 ACTIVE 와 동일하게 유지된다. ``disabled_reason`` 은 비활성
    전용 칸이므로 여전히 비어 있다.
    """
    assert TRIGGER_EVALUATORS == {_TRIGGER_KEY: mark_inside_band_evaluator}
    assert INVALIDATION_EVALUATORS == {
        _INVALIDATION_RULE: ClosedBarTerminalEvaluator(naked_poc_magnet_invalidation_evaluator, context_bars=0),
    }
    assert SPEC.state is StrategyState.PASSIVE_OBSERVE
    assert SPEC.state.runs_detectors and not SPEC.state.may_materialize
    assert SPEC.disabled_reason == ""


@pytest.mark.parametrize("side", (Side.LONG, Side.SHORT))
@pytest.mark.parametrize("event_kind", ("boundary_break", "poc_touch"))
@pytest.mark.parametrize("close_offset_minutes", (-15, 0, 15))
def test_production_terminal_registry_preserves_postbirth_events_after_recovery(
    side, event_kind, close_offset_minutes
):
    scenario = _scenario(side)
    event_open = NOW + timedelta(minutes=close_offset_minutes - 15)
    if event_kind == "boundary_break":
        prices = (100.0, 100.5, 98.5, 99.0) if side is Side.LONG else (102.0, 104.0, 102.0, 103.5)
    else:
        prices = (101.0, 102.1, 100.9, 101.5) if side is Side.LONG else (100.9, 101.0, 100.1, 100.5)
    event_bar = _m15(event_open, *prices)
    clean_prices = (101.0, 101.5, 100.5, 101.0) if side is Side.LONG else (102.0, 102.5, 101.5, 102.0)
    clean = _m15(max(NOW, event_bar.close_time), *clean_prices)
    snapshot = _candle_snapshot((event_bar, clean), clean.close_time)
    registry = InvalidationEvaluatorRegistry(INVALIDATION_EVALUATORS)

    assert registry.evaluate_since_creation(scenario, scenario.legs[0], snapshot) is (
        close_offset_minutes > 0
    )
    # Entry folds events; direct evaluation still sees a recovered current close
    # and retains only the already-existing postbirth POC consumption rule.
    expected_current = event_kind == "poc_touch" and close_offset_minutes > 0
    assert naked_poc_magnet_invalidation_evaluator(scenario, scenario.legs[0], snapshot) is expected_current
    assert registry.evaluate(scenario, scenario.legs[0], snapshot) is expected_current
    assert closed_boundary_invalidation_evaluator(scenario, scenario.legs[0], snapshot) is False


@pytest.mark.parametrize("side", (Side.LONG, Side.SHORT))
@pytest.mark.parametrize("close_offset_minutes", (0, 15))
def test_production_terminal_birth_bound_with_no_recovery_bar(side, close_offset_minutes):
    scenario = _scenario(side)
    prices = (100.0, 100.5, 98.5, 99.0) if side is Side.LONG else (102.0, 104.0, 102.0, 103.5)
    bar = _m15(NOW + timedelta(minutes=close_offset_minutes - 15), *prices)
    snapshot = _candle_snapshot((bar,), bar.close_time)
    registry = InvalidationEvaluatorRegistry(INVALIDATION_EVALUATORS)
    assert registry.evaluate(scenario, scenario.legs[0], snapshot) is True
    assert registry.evaluate_since_creation(scenario, scenario.legs[0], snapshot) is (
        close_offset_minutes > 0
    )


@pytest.mark.parametrize("side", (Side.LONG, Side.SHORT))
@pytest.mark.parametrize("kind", ("boundary", "poc"))
def test_production_l2_recovers_evicted_terminal_through_watch_store(tmp_path, side, kind):
    from auto_trade.app.opportunity_gate import AdmitAllGate
    from auto_trade.app.loops.watch_loop import run_scenario_watch_tick
    from auto_trade.entry.lifecycle import LegState
    from auto_trade.entry.trigger import TriggerEvaluatorRegistry
    from auto_trade.storage.scenario_store import SqliteScenarioStore
    from auto_trade.market_data.quality import FreshnessPolicy
    from tests.auto_trade.app.test_watch import _HistorySource
    scenario = _scenario(side)
    if side is Side.LONG:
        safe = (100.0, 101.0, 99.8, 100.5)
        event = (100.0, 100.5, 98.5, 99.0) if kind == "boundary" else (100.0, 102.1, 99.8, 100.5)
    else:
        safe = (102.0, 102.8, 101.0, 102.0)
        event = (102.0, 104.0, 102.0, 103.5) if kind == "boundary" else (102.0, 102.8, 100.1, 102.0)
    bars = (_m15(NOW, *safe), _m15(NOW + timedelta(minutes=15), *event),
            _m15(NOW + timedelta(minutes=30), *safe))
    snapshot = _candle_snapshot((bars[-1],), bars[-1].close_time)
    store = SqliteScenarioStore(tmp_path / "l2.db")
    store.write_candidate(scenario)
    source = _HistorySource(bars)
    available = snapshot.captured_at + timedelta(seconds=1)
    report = run_scenario_watch_tick(
        store, {scenario.symbol: snapshot}, TriggerEvaluatorRegistry(TRIGGER_EVALUATORS),
        InvalidationEvaluatorRegistry(INVALIDATION_EVALUATORS), now=snapshot.captured_at,
        monotonic_now=1.0, mark_freshness_policy=FreshnessPolicy(5, 5),
        opportunity_gate=AdmitAllGate(), closed_candle_source=source,
        decision_clock=lambda: (available, 2.0),
    )
    assert report.leg_errors == () and report.events_applied == 1
    assert report.intents == ()
    row = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert row.runtime.state is LegState.INVALIDATED
    assert row.validation.evaluated_through == bars[0].close_time
    assert row.runtime.last_occurred_at == available
    # Manage's direct evaluator still reads the recovered current frame only.
    assert naked_poc_magnet_invalidation_evaluator(scenario, scenario.legs[0], snapshot) is False
