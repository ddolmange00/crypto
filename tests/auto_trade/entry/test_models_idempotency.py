from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.entry.models import EntryIntent, TriggerEvidence
from auto_trade.scenario.edge import CellKey
from auto_trade.scenario.models import (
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
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def _scenario():
    leg = LegSpec(
        "leg1",
        LegRole.LEG1,
        "support-1",
        PriceBand(99.0, 101.0, 100.0),
        TriggerSpec("touch_anchor", "close_reclaims_anchor", 900),
        0.9,
        "cancel_leg",
    )
    invalidation = InvalidationSpec("support-0", 95.0, "closed_bar_beyond", 0.5)
    payoff = PayoffPlan(
        (TargetSpec("tp1", "resistance-1", PriceBand(109, 111, 110), 0.6),),
        "structure_trail",
        14400,
    )
    return ScenarioCandidate(
        scenario_id="scenario-1",
        input_digest="scenario-digest",
        strategy_id="A_pullback_swing",
        blueprint_id="A_PULLBACK_SWING_V1",
        blueprint_version=1,
        opinion_id="opinion-1",
        frame_id="frame-1",
        symbol="BTCUSDT",
        side=Side.LONG,
        style="swing",
        created_at=NOW,
        expires_at=NOW + timedelta(hours=1),
        legs=(leg,),
        invalidation=invalidation,
        payoff=payoff,
        allocation=AllocationPlan({LegRole.LEG1: 0.9}, 0.1, "one entry"),
        thesis_plan=ThesisPlan(
            "thesis-1",
            "support holds",
            ("detector-1",),
            ("close_below",),
            ("data_healthy",),
            ("support-1", "support-0", "resistance-1"),
            "reclaim then continuation",
            "support-0",
        ),
    )


def _evidence():
    return TriggerEvidence(
        frame_id="frame-2",
        observed_at=NOW + timedelta(minutes=1),
        evidence_refs=("bar-closed-100", "support-1"),
        facts={"mark": 100.5, "closed_reclaim": True},
    )


def _cell_key(*, regime: str = "trend", side: Side = Side.LONG, style: str = "swing"):
    return CellKey(
        strategy_id="A_pullback_swing",
        regime=regime,
        side=side,
        style=style,
    )


def test_entry_intent_has_no_sizing_execution_or_broker_authority():
    names = {field.name for field in fields(EntryIntent)}
    assert names.isdisjoint(
        {"qty", "quantity", "notional", "leverage", "risk_cash", "broker", "order_id"}
    )


def test_entry_intent_is_deterministic_for_same_logical_attempt():
    scenario = _scenario()
    first = build_entry_intent(
        scenario, scenario.legs[0], _evidence(), decision_id="decision-1", cell_key=_cell_key()
    )
    second = build_entry_intent(
        scenario, scenario.legs[0], _evidence(), decision_id="decision-1", cell_key=_cell_key()
    )
    assert first == second
    assert first.intent_id.startswith("entry-")
    assert first.payload_digest
    assert first.reservation_group_id == "reserve-scenario-1"
    assert first.style == "swing"


def test_entry_intent_payload_is_bound_to_scenario_style():
    scenario = _scenario()
    first = build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        decision_id="decision-1",
        cell_key=_cell_key(),
    )
    changed = build_entry_intent(
        replace(scenario, style="day"),
        scenario.legs[0],
        _evidence(),
        decision_id="decision-1",
        cell_key=_cell_key(style="day"),
    )

    assert first.intent_id == changed.intent_id
    assert first.style == "swing"
    assert changed.style == "day"
    assert first.payload_digest != changed.payload_digest


def test_entry_intent_payload_binds_the_full_point_in_time_cell_key():
    scenario = _scenario()
    first = build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        decision_id="decision-1",
        cell_key=_cell_key(),
    )
    changed = build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        decision_id="decision-1",
        cell_key=_cell_key(regime="range"),
    )

    assert first.cell_key == _cell_key()
    assert first.intent_id == changed.intent_id
    assert first.payload_digest != changed.payload_digest


def test_same_logical_key_changes_digest_when_payload_changes():
    scenario = _scenario()
    first = build_entry_intent(
        scenario, scenario.legs[0], _evidence(), decision_id="decision-1", cell_key=_cell_key()
    )
    changed = TriggerEvidence(
        frame_id="frame-2",
        observed_at=_evidence().observed_at,
        evidence_refs=_evidence().evidence_refs,
        facts={"mark": 100.8, "closed_reclaim": True},
    )
    second = build_entry_intent(
        scenario, scenario.legs[0], changed, decision_id="decision-1", cell_key=_cell_key()
    )
    assert first.intent_id == second.intent_id
    assert first.payload_digest != second.payload_digest


def test_intent_rejects_leg_not_owned_by_scenario():
    scenario = _scenario()
    alien = LegSpec(
        "leg-x",
        LegRole.LEG2,
        "alien",
        PriceBand(90, 91, 90.5),
        TriggerSpec("touch", "close", 60),
        0.1,
        "cancel",
    )
    with pytest.raises(ValueError, match="scenario"):
        build_entry_intent(
            scenario,
            alien,
            _evidence(),
            decision_id="decision-1",
            cell_key=_cell_key(),
        )
