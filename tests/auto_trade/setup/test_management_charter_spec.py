"""S1 — 04 declares the charter spec (ratios/orderings + the one unrecoverable birth observation).

The ATR and the entry-timeframe agreement are only knowable HERE: ``entry/`` carries no candles at
trigger time and the fill lane is driven from durable state alone, so anything this boundary does not
capture cannot be reconstructed later. These tests lock that capture, its fail-closed cases, and the
durable round trip (including a pre-slice row that has no charter at all).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

import pytest

from auto_trade.storage.scenario_store import (
    deserialize_candidate,
    serialize_candidate,
)
from auto_trade.position.payoff import PayoffConfig
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    Timeframe,
)
from auto_trade.setup.materializer import (
    _CHARTER_ATR_PERIOD,
    _build_management_charter,
)
from auto_trade.setup.models import (
    ExitPolicy,
    ExitStyle,
    LegRole,
    LegSpec,
    ManagementCharterSpec,
    PriceBand,
    ThesisKind,
    TriggerSpec,
)
from tests.auto_trade.entry.test_models_idempotency import _scenario

NOW = datetime(2026, 7, 27, 12, 0, tzinfo=timezone.utc)


def _candles(timeframe: Timeframe, count: int = 140) -> tuple[CandleBar, ...]:
    step = timedelta(minutes=60 if timeframe is Timeframe.H1 else 3)
    bars = []
    for index in range(count):
        open_time = NOW - step * (count - index)
        base = 100.0 + index
        bars.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + step,
                open=base,
                high=base + 2.0,
                low=base - 2.0,
                close=base + 1.0,
                volume=10.0,
            )
        )
    return tuple(bars)


def _snapshot(
    *, timeframe: Timeframe = Timeframe.H1, regime: MarketRegime = MarketRegime.TREND, count: int = 140
):
    from auto_trade.market_data.health import DataHealth, DataHealthState
    from auto_trade.market_data.models import SymbolSnapshot

    candles = _candles(timeframe, count)
    watermark = candles[-1].close_time if candles else NOW
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={},
        candles={timeframe: candles},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            primary_regime=regime,
            overlays=frozenset(),
            evidence=("fixture",),
            entered_at=watermark - timedelta(hours=1),
            revision=1,
        ),
    )


def _policy(kind=ThesisKind.CONTINUATION, style=ExitStyle.SWING) -> ExitPolicy:
    return ExitPolicy(thesis_kind=kind, style=style, runner_fraction=0.6)


def _candidate(*, timeframe: str = "1h", legs=None):
    scenario = _scenario()
    if legs is not None:
        return replace(scenario, legs=legs)
    leg = scenario.legs[0]
    return replace(
        scenario, legs=(replace(leg, trigger=replace(leg.trigger, timeframe=timeframe)),)
    )


def test_the_spec_captures_the_thesis_ratios_and_the_birth_atr() -> None:
    spec = _build_management_charter(_candidate(), _snapshot(), _policy())

    assert isinstance(spec, ManagementCharterSpec)
    assert spec.thesis_kind is ThesisKind.CONTINUATION
    assert spec.exit_style is ExitStyle.SWING
    assert spec.thesis_timeframe == "1h"
    assert spec.atr_period == _CHARTER_ATR_PERIOD
    assert spec.thesis_atr > 0
    assert spec.birth_regime == "trend"
    assert spec.max_holding_seconds == _candidate().payoff.max_holding_seconds


def test_the_birth_atr_is_the_same_organ_and_period_the_manage_lane_measures_with() -> None:
    # A MIRROR, not an import (04 may not depend on an 08 config) — locked so the two cannot drift.
    assert _CHARTER_ATR_PERIOD == PayoffConfig().atr_period

    from auto_trade.market_data.indicators import warmed_wilder_atr

    snapshot = _snapshot()
    spec = _build_management_charter(_candidate(), snapshot, _policy())
    assert spec.thesis_atr == pytest.approx(
        warmed_wilder_atr(snapshot.candles[Timeframe.H1], _CHARTER_ATR_PERIOD)
    )


@pytest.mark.parametrize(
    "kind, expected_mult, expected_units, expected_ratios",
    [
        # A fade that hands profit back has failed its thesis; a continuation is meant to sit through
        # pullbacks. Units are the SHARED budget of both add families, and mean-reversion gets exactly
        # its one planned ladder rung (never a pyramid).
        (ThesisKind.MEAN_REVERSION, 0.6, 1, (1.0,)),
        (ThesisKind.MOMENTUM, 1.0, 2, (1.0, 0.5)),
        (ThesisKind.CONTINUATION, 1.4, 3, (1.0, 0.5, 0.25)),
    ],
)
def test_the_declaration_is_keyed_only_by_the_thesis(
    kind, expected_mult, expected_units, expected_ratios
) -> None:
    spec = _build_management_charter(_candidate(), _snapshot(), _policy(kind=kind))
    assert spec.kind_giveback_mult == pytest.approx(expected_mult)
    assert spec.add_units == expected_units
    assert spec.add_size_ratios == expected_ratios


@pytest.mark.parametrize(
    "kind, trend_units, range_units",
    [
        (ThesisKind.CONTINUATION, 3, 2),
        (ThesisKind.MOMENTUM, 2, 1),
        (ThesisKind.MEAN_REVERSION, 1, 0),
    ],
)
def test_a_range_birth_spends_one_unit_of_the_add_budget(kind, trend_units, range_units) -> None:
    trend = _build_management_charter(_candidate(), _snapshot(), _policy(kind=kind))
    ranged = _build_management_charter(
        _candidate(), _snapshot(regime=MarketRegime.RANGE), _policy(kind=kind)
    )
    assert trend.add_units == trend_units
    assert ranged.add_units == range_units
    assert len(ranged.add_size_ratios) == range_units


def test_no_declared_thesis_yields_no_charter() -> None:
    assert _build_management_charter(_candidate(), _snapshot(), None) is None


def test_an_uncomputable_birth_atr_yields_no_charter() -> None:
    # Fewer than period+1 closed bars -> the ATR organ abstains -> so does the charter (never a
    # fabricated volatility).
    assert (
        _build_management_charter(_candidate(), _snapshot(count=5), _policy()) is None
    )
    # No window for the thesis timeframe at all.
    assert (
        _build_management_charter(
            _candidate(timeframe="4h"), _snapshot(), _policy()
        )
        is None
    )


def test_an_unsupported_timeframe_yields_no_charter() -> None:
    assert (
        _build_management_charter(_candidate(timeframe="7m"), _snapshot(), _policy())
        is None
    )


def test_entry_legs_that_disagree_on_their_timeframe_yield_no_charter() -> None:
    # Two entry legs judged on different horizons have no single thesis timeframe, so there is no
    # honest ATR to normalize by — abstain rather than pick one.
    scenario = _scenario()
    leg1 = scenario.legs[0]
    leg2 = LegSpec(
        "leg2",
        LegRole.LEG2,
        "support-1",
        PriceBand(97.0, 99.0, 98.0),
        TriggerSpec("touch_anchor", "close_reclaims_anchor", 900, "3m"),
        0.05,
        "cancel_leg",
    )
    from auto_trade.setup.models import AllocationPlan

    candidate = replace(
        scenario,
        legs=(replace(leg1, trigger=replace(leg1.trigger, timeframe="1h")), leg2),
        allocation=AllocationPlan(
            {LegRole.LEG1: leg1.allocation_frac, LegRole.LEG2: leg2.allocation_frac},
            0.05,
            "two entries",
        ),
    )
    assert _build_management_charter(candidate, _snapshot(), _policy()) is None


def test_an_add_leg_does_not_break_the_entry_timeframe_agreement() -> None:
    # The ADD rung's own trigger horizon is irrelevant to the thesis judgment horizon.
    scenario = _scenario()
    leg1 = scenario.legs[0]
    add = LegSpec(
        "add1",
        LegRole.ADD,
        "support-1",
        PriceBand(97.0, 99.0, 98.0),
        TriggerSpec("touch_anchor", "close_reclaims_anchor", 900, "3m"),
        0.05,
        "cancel_leg",
    )
    from auto_trade.setup.models import AllocationPlan

    candidate = replace(
        scenario,
        legs=(replace(leg1, trigger=replace(leg1.trigger, timeframe="1h")), add),
        allocation=AllocationPlan(
            {LegRole.LEG1: leg1.allocation_frac, LegRole.ADD: add.allocation_frac},
            0.05,
            "entry plus rung",
        ),
    )
    spec = _build_management_charter(candidate, _snapshot(), _policy())
    assert spec is not None
    assert spec.thesis_timeframe == "1h"


def test_the_spec_round_trips_through_the_durable_candidate_document() -> None:
    spec = _build_management_charter(_candidate(), _snapshot(), _policy())
    source = _candidate()
    candidate = replace(
        source,
        payoff=replace(source.payoff, runner_policy="fixture_runner"),
        charter_spec=spec,
    )

    document = serialize_candidate(candidate)
    payload = json.loads(document)["charter_spec"]
    restored = deserialize_candidate(document)

    assert spec.tp1_target is None
    assert candidate.charter_spec is not None
    assert candidate.charter_spec.tp1_target == candidate.payoff.targets[0]
    assert payload["tp1_target"]["target_id"] == candidate.payoff.targets[0].target_id
    assert payload["runner_policy"] == candidate.payoff.runner_policy
    assert restored.charter_spec == candidate.charter_spec
    assert restored == candidate


def test_a_pre_slice_candidate_document_still_decodes_with_no_charter() -> None:
    import json

    payload = json.loads(serialize_candidate(_candidate()))
    payload.pop("charter_spec")

    restored = deserialize_candidate(json.dumps(payload))

    assert restored.charter_spec is None


def test_the_spec_rejects_an_incoherent_declaration() -> None:
    with pytest.raises(ValueError, match="add_size_ratios must match add_units"):
        ManagementCharterSpec(
            thesis_kind=ThesisKind.MOMENTUM,
            exit_style=ExitStyle.SCALP,
            kind_giveback_mult=1.0,
            add_units=3,
            add_size_ratios=(1.0,),
            thesis_timeframe="3m",
            thesis_atr=5.0,
            atr_period=14,
            birth_regime="trend",
            max_holding_seconds=1800,
        )
    with pytest.raises(ValueError, match="non-increasing"):
        ManagementCharterSpec(
            thesis_kind=ThesisKind.MOMENTUM,
            exit_style=ExitStyle.SCALP,
            kind_giveback_mult=1.0,
            add_units=2,
            add_size_ratios=(0.5, 1.0),
            thesis_timeframe="3m",
            thesis_atr=5.0,
            atr_period=14,
            birth_regime="trend",
            max_holding_seconds=1800,
        )
