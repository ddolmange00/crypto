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


def test_finite_scenario_caps_intent_freshness_at_scenario_expiry():
    """A READY calculation must never outlive the finite setup that authorized it."""
    scenario = replace(_scenario(), expires_at=NOW + timedelta(minutes=5))
    evidence = replace(_evidence(), observed_at=NOW + timedelta(minutes=4))

    intent = build_entry_intent(
        scenario,
        scenario.legs[0],
        evidence,
        decision_id="decision-finite-expiry",
        cell_key=_cell_key(),
    )

    assert intent.expires_at == scenario.expires_at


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


# ── maker 캠페인 슬라이스 D: 집행 성격 선언의 intent·digest 관통 (설계 SSOT §④) ──


def test_execution_preference_flows_from_leg_to_intent_and_binds_the_digest():
    from dataclasses import replace as _replace

    from auto_trade.scenario.models import EntryExecutionPreference

    scenario = _scenario()
    base = build_entry_intent(
        scenario, scenario.legs[0], _evidence(), decision_id="decision-1", cell_key=_cell_key()
    )
    # 기본값 = 현행 taker 거동(전 무기 byte-identical)
    assert base.execution_preference is EntryExecutionPreference.AGGRESSIVE_REQUIRED

    passive_leg = _replace(
        scenario.legs[0],
        execution_preference=EntryExecutionPreference.PASSIVE_PREFERRED,
    )
    passive_scenario = _replace(scenario, legs=(passive_leg,))
    passive = build_entry_intent(
        passive_scenario, passive_leg, _evidence(), decision_id="decision-1", cell_key=_cell_key()
    )
    assert passive.execution_preference is EntryExecutionPreference.PASSIVE_PREFERRED
    # 집행 성격이 다르면 같은 논리 시도라도 다른 payload — digest 바인딩
    assert passive.payload_digest != base.payload_digest


def test_stored_intent_without_the_preference_key_reads_as_aggressive():
    """구 durable outbox 호환: 키 없는 저장 intent = 현행 taker 거동으로 복원."""
    import json as _json

    from auto_trade.infra.scenario_store import deserialize_intent, serialize_intent
    from auto_trade.scenario.models import EntryExecutionPreference

    scenario = _scenario()
    intent = build_entry_intent(
        scenario, scenario.legs[0], _evidence(), decision_id="decision-1", cell_key=_cell_key()
    )
    encoded = serialize_intent(intent)
    legacy_payload = _json.loads(encoded)
    legacy_payload.pop("execution_preference")
    legacy = deserialize_intent(_json.dumps(legacy_payload))
    assert legacy.execution_preference is EntryExecutionPreference.AGGRESSIVE_REQUIRED
