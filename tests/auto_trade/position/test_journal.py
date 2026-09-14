"""M9-a pure decision-record contract: schema, codec, builder, point-in-time discipline."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from auto_trade.execution.protection import ProtectionExpectationV1
from auto_trade.position.intent import build_add_intent, build_flatten_directive, build_tighten_directive
from auto_trade.position.journal import (
    ManageDecisionRecord,
    build_decision_record,
    decision_record_digest,
    deserialize_decision_record,
    serialize_decision_record,
)
from auto_trade.position.models import (
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    Priority,
    ProposedGeometry,
    Situation,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side


T0 = datetime(2026, 7, 20, 12, tzinfo=timezone.utc)


def _position(*, current_stop=None, take_profit_1=None, invalidation_price=None):
    return PositionSnapshot(
        position_id="scn-1:leg-1:BTCUSDT:long",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=64000.0,
        open_quantity=0.5,
        scenario_id="scn-1",
        leg_id="leg-1",
        current_stop=current_stop,
        take_profit_1=take_profit_1,
        invalidation_price=invalidation_price,
    )


def _frame(position=None, *, mark_price=64500.0):
    return ManageFrame(
        frame_id="manage:frame-1:scn-1:leg-1:BTCUSDT:long",
        observed_at=T0,
        mark_price=mark_price,
        kill_exit_required=False,
        protected_quantity=0.5,
        position=position or _position(),
    )


def _decision(
    *,
    situation=Situation.STRUCTURAL_INVALIDATION,
    action=ManageAction.FULL_EXIT,
    priority=Priority.P1_HARD_INVALIDATION,
    route=DownstreamRoute.RISK_REDUCE,
    suppressed=(),
    geometry=None,
):
    return ManageDecision(
        decision_id="manage-abc123",
        position_id="scn-1:leg-1:BTCUSDT:long",
        frame_id="manage:frame-1:scn-1:leg-1:BTCUSDT:long",
        position_version=3,
        situation=situation,
        action=action,
        priority=priority,
        evidence_refs=("frame:manage:frame-1:scn-1:leg-1:BTCUSDT:long",),
        suppressed_situations=suppressed,
        required_downstream_route=route,
        proposed_geometry=geometry,
        idempotency_key="mng-abc123",
        policy_version="manage:resolve:v2",
    )


def test_record_round_trip_is_byte_stable_and_digest_is_deterministic():
    record = ManageDecisionRecord(
        decision_id="manage-abc123",
        position_id="scn-1:leg-1:BTCUSDT:long",
        frame_id="manage:frame-1:scn-1:leg-1:BTCUSDT:long",
        observed_at=T0,
        available_at=T0,
        position_version=3,
        situation="structural_invalidation",
        action="full_exit",
        route="risk_reduce",
        reason="accepted",
        suppressed_situations=("breakeven_earned", "tp1_reached"),
        favorable_r=1.4,
        max_favorable_r=2.1,
        directive_action="reduce",
        directive_quantity=0.5,
        directive_close_position=True,
        directive_residual_quantity=0.0,
        directive_full_close=True,
    )
    encoded = serialize_decision_record(record)
    assert deserialize_decision_record(encoded) == record
    # Re-serializing the round-tripped record yields the identical bytes (deterministic codec).
    assert serialize_decision_record(deserialize_decision_record(encoded)) == encoded
    assert decision_record_digest(record) == decision_record_digest(
        deserialize_decision_record(encoded)
    )


def test_expected_protection_topology_round_trips_and_binds_decision_content() -> None:
    topology = (
        ProtectionExpectationV1("entry-a", "protect-a", 0.60),
        ProtectionExpectationV1("entry-b", "protect-b", 0.15),
    )
    record = ManageDecisionRecord(
        decision_id="manage-partial-topology",
        position_id="scn-1:leg-1:BTCUSDT:long",
        frame_id="manage:frame-partial-topology",
        observed_at=T0,
        available_at=T0,
        position_version=3,
        situation="tp1_reached",
        action="partial_exit",
        route="risk_reduce",
        reason="accepted",
        suppressed_situations=(),
        favorable_r=1.4,
        max_favorable_r=2.1,
        directive_action="reduce",
        directive_quantity=0.25,
        directive_close_position=False,
        directive_residual_quantity=0.75,
        directive_full_close=False,
        expected_protection_topology=topology,
    )

    encoded = serialize_decision_record(record)
    decoded = deserialize_decision_record(encoded)
    assert decoded == record
    assert decoded.expected_protection_topology == topology
    assert decision_record_digest(record) == decision_record_digest(decoded)

    changed = ManageDecisionRecord(
        **{
            **record.__dict__,
            "expected_protection_topology": (
                ProtectionExpectationV1("entry-a", "protect-a", 0.55),
                ProtectionExpectationV1("entry-b", "protect-b", 0.20),
            ),
        }
    )
    assert decision_record_digest(changed) != decision_record_digest(record)

    legacy_payload = json.loads(encoded)
    legacy_payload.pop("expected_protection_topology")
    legacy = deserialize_decision_record(
        json.dumps(legacy_payload, sort_keys=True, separators=(",", ":"))
    )
    assert legacy.expected_protection_topology is None


@pytest.mark.parametrize(
    "topology",
    [
        (
            ProtectionExpectationV1("entry-a", "protect-a", 0.60),
            ProtectionExpectationV1("entry-a", "protect-b", 0.15),
        ),
        (
            ProtectionExpectationV1("entry-a", "protect-a", 0.60),
            ProtectionExpectationV1("entry-b", "protect-a", 0.15),
        ),
        (
            ProtectionExpectationV1("entry-a", "protect-a", 0.50),
            ProtectionExpectationV1("entry-b", "protect-b", 0.15),
        ),
    ],
)
def test_expected_protection_topology_rejects_duplicate_or_wrong_total(topology) -> None:
    with pytest.raises(ValueError, match="topology"):
        ManageDecisionRecord(
            decision_id="manage-partial-topology-invalid",
            position_id="scn-1:leg-1:BTCUSDT:long",
            frame_id="manage:frame-partial-topology-invalid",
            observed_at=T0,
            available_at=T0,
            position_version=3,
            situation="tp1_reached",
            action="partial_exit",
            route="risk_reduce",
            reason="accepted",
            suppressed_situations=(),
            favorable_r=1.4,
            max_favorable_r=2.1,
            directive_action="reduce",
            directive_quantity=0.25,
            directive_close_position=False,
            directive_residual_quantity=0.75,
            directive_full_close=False,
            expected_protection_topology=topology,
        )


def test_typed_suppressed_action_round_trips_and_legacy_reason_stays_readable():
    record = ManageDecisionRecord(
        decision_id="manage-suppressed",
        position_id="scn-1:leg-1:BTCUSDT:long",
        frame_id="manage:frame-suppressed",
        observed_at=T0,
        available_at=T0,
        position_version=3,
        situation="regime_transition",
        action="hold",
        route="none",
        reason="manual_only_suppressed:partial_exit",
        suppressed_situations=(),
        favorable_r=1.0,
        max_favorable_r=1.2,
        suppressed_action="partial_exit",
        suppressed_action_verified=True,
    )
    encoded = serialize_decision_record(record)
    decoded = deserialize_decision_record(encoded)
    assert decoded.suppressed_action == "partial_exit"
    assert decoded.suppressed_action_verified

    legacy_payload = json.loads(encoded)
    legacy_payload.pop("suppressed_action")
    legacy = deserialize_decision_record(
        json.dumps(legacy_payload, sort_keys=True, separators=(",", ":"))
    )
    assert legacy.suppressed_action is None
    assert not legacy.suppressed_action_verified

    with pytest.raises(ValueError, match="same action"):
        ManageDecisionRecord(
            **{
                **record.__dict__,
                "reason": "manual_only_suppressed:tighten_stop",
            }
        )


def test_build_decision_record_flatten_carries_directive_summary_and_r_coordinates():
    decision = _decision()
    frame = _frame()
    directive = build_flatten_directive(
        decision, frame, issued_at=T0, ttl_sec=300.0
    )
    record = build_decision_record(
        decision=decision,
        frame=frame,
        directive=directive,
        add_intent=None,
        reason="accepted",
        favorable_r=1.4,
        max_favorable_r=2.1,
    )
    assert record.decision_id == "manage-abc123"
    assert record.situation == "structural_invalidation"
    assert record.action == "full_exit"
    assert record.route == "risk_reduce"
    # Directive execution parameters summarized from the assembled FlattenDirective.
    assert record.directive_action == "reduce"
    assert record.directive_close_position is True
    assert record.directive_quantity == pytest.approx(0.5)
    assert record.directive_full_close is True
    assert record.directive_residual_quantity == pytest.approx(0.0)
    assert record.directive_stop_price is None
    # R coordinates are the exact scalars passed (never recomputed).
    assert record.favorable_r == 1.4
    assert record.max_favorable_r == 2.1
    # No add lane.
    assert record.add_planned_leg_id is None
    assert record.add_band_low is None and record.add_band_high is None


def test_build_decision_record_tighten_summarizes_the_protective_stop():
    decision = _decision(
        situation=Situation.EXHAUSTION_GIVEBACK,
        action=ManageAction.TIGHTEN_STOP,
        priority=Priority.P3_PROFIT_PROTECT,
        route=DownstreamRoute.RISK_REDUCE,
        geometry=ProposedGeometry(stop_price=63500.0),
    )
    frame = _frame(_position(current_stop=63000.0))
    outcome = build_tighten_directive(decision, frame, issued_at=T0, ttl_sec=300.0)
    assert outcome.directive is not None
    record = build_decision_record(
        decision=decision,
        frame=frame,
        directive=outcome.directive,
        add_intent=None,
        reason=outcome.reason,
        favorable_r=0.9,
        max_favorable_r=1.2,
    )
    assert record.directive_action == "protect"
    assert record.directive_quantity is None
    assert record.directive_close_position is True
    assert record.directive_stop_price == pytest.approx(63500.0)
    assert record.directive_full_close is False
    assert record.directive_residual_quantity == pytest.approx(0.5)


def test_build_decision_record_add_intent_summary_and_no_directive():
    decision = _decision(
        situation=Situation.PLANNED_LADDER_READY,
        action=ManageAction.ADD_PARTIAL,
        priority=Priority.P5_PLANNED_ADD,
        route=DownstreamRoute.RISK_INCREASE,
        geometry=ProposedGeometry(add_band=(63000.0, 63500.0)),
    )
    frame = _frame()
    add_intent = build_add_intent(
        decision,
        frame,
        cell_key=CellKey(strategy_id="s1", regime="trend", side=Side.LONG, style="swing"),
        planned_add_leg_id="rung-2",
        created_at=T0,
        ttl_sec=300.0,
    )
    record = build_decision_record(
        decision=decision,
        frame=frame,
        directive=None,
        add_intent=add_intent,
        reason="add_intent_assembled",
        favorable_r=1.1,
        max_favorable_r=1.1,
    )
    assert record.add_planned_leg_id == "rung-2"
    assert record.add_band_low == pytest.approx(63000.0)
    assert record.add_band_high == pytest.approx(63500.0)
    # An ADD assembles no protective directive — every directive field abstains.
    assert record.directive_action is None
    assert record.directive_quantity is None
    assert record.directive_full_close is None


def test_build_decision_record_preserves_the_full_suppressed_set():
    decision = _decision(
        situation=Situation.STRUCTURAL_INVALIDATION,
        action=ManageAction.FULL_EXIT,
        suppressed=(Situation.THESIS_DISQUALIFIER_FIRED, Situation.TP1_REACHED),
    )
    frame = _frame()
    directive = build_flatten_directive(decision, frame, issued_at=T0, ttl_sec=300.0)
    record = build_decision_record(
        decision=decision,
        frame=frame,
        directive=directive,
        add_intent=None,
        reason="accepted",
        favorable_r=None,
        max_favorable_r=None,
    )
    assert record.suppressed_situations == ("thesis_disqualifier_fired", "tp1_reached")
    # None R coordinates survive the round trip (denominator unavailable).
    assert record.favorable_r is None and record.max_favorable_r is None
    assert deserialize_decision_record(serialize_decision_record(record)) == record


def test_record_is_point_in_time_observed_at_comes_from_the_frame_not_wall_clock():
    # observed_at is the FRAME observation instant, not the (later) record-time — a decision record
    # can never carry an instant the decision did not observe (lookahead-free by construction).
    frame = _frame()
    record = build_decision_record(
        decision=_decision(),
        frame=frame,
        directive=None,
        add_intent=None,
        reason="hold",
        favorable_r=0.0,
        max_favorable_r=0.0,
    )
    assert record.observed_at == frame.observed_at == T0
    assert record.position_version == 3  # frame identity, not re-derived


def test_build_decision_record_rejects_a_directive_and_add_intent_together():
    decision = _decision()
    frame = _frame()
    directive = build_flatten_directive(decision, frame, issued_at=T0, ttl_sec=300.0)
    add_decision = _decision(
        situation=Situation.PLANNED_LADDER_READY,
        action=ManageAction.ADD_PARTIAL,
        priority=Priority.P5_PLANNED_ADD,
        route=DownstreamRoute.RISK_INCREASE,
        geometry=ProposedGeometry(add_band=(63000.0, 63500.0)),
    )
    add_intent = build_add_intent(
        add_decision,
        frame,
        cell_key=CellKey(strategy_id="s1", regime="trend", side=Side.LONG, style="swing"),
        planned_add_leg_id="rung-2",
        created_at=T0,
        ttl_sec=300.0,
    )
    # a FLATTEN (risk-reducing) directive with an ADD is contradictory -> still rejected (2026-07-23).
    with pytest.raises(ValueError, match="risk-reducing .REDUCE/FLATTEN. directive cannot carry an add"):
        build_decision_record(
            decision=decision,
            frame=frame,
            directive=directive,
            add_intent=add_intent,
            reason="accepted",
            favorable_r=None,
            max_favorable_r=None,
        )


def test_build_decision_record_allows_a_protective_tighten_with_an_add() -> None:
    # 2026-07-23 latent-coupling fix (#1 불타기): the augmentation lane raises the stop (TightenDirective)
    # AND adds to a winner in the SAME tick (Turtle 스탑인상+증량). The record must carry BOTH — the prior
    # blanket "directive XOR add" guard silently dropped every such record (codex REFUTE). Now it persists.
    from auto_trade.position.intent import build_tighten_directive

    decision = _decision(
        situation=Situation.TREND_ALIVE,
        action=ManageAction.TIGHTEN_STOP,
        priority=Priority.P4_HOLD,
        route=DownstreamRoute.RISK_REDUCE,  # a stop-tighten is risk-reducing (assembler-required)
        geometry=ProposedGeometry(stop_price=63500.0),
    )
    frame = _frame(_position(current_stop=63000.0))  # improving stop -> non-None tighten directive
    tighten = build_tighten_directive(decision, frame, issued_at=T0, ttl_sec=300.0)
    assert tighten.directive is not None
    add_decision = _decision(
        situation=Situation.PLANNED_LADDER_READY,
        action=ManageAction.ADD_PARTIAL,
        priority=Priority.P5_PLANNED_ADD,
        route=DownstreamRoute.RISK_INCREASE,
        geometry=ProposedGeometry(add_band=(64000.0, 64500.0)),
    )
    add_intent = build_add_intent(
        add_decision,
        frame,
        cell_key=CellKey(strategy_id="s1", regime="trend", side=Side.LONG, style="swing"),
        planned_add_leg_id="rung-2",
        created_at=T0,
        ttl_sec=300.0,
    )
    record = build_decision_record(
        decision=decision,
        frame=frame,
        directive=tighten.directive,
        add_intent=add_intent,
        reason="accepted",
        favorable_r=1.2,
        max_favorable_r=1.5,
    )
    # both the protective stop AND the add band are journaled (neither dropped):
    assert record.directive_stop_price == pytest.approx(63500.0)
    assert record.add_planned_leg_id == "rung-2"
    assert record.add_band_low == pytest.approx(64000.0)
    assert record.add_band_high == pytest.approx(64500.0)


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"observed_at": datetime(2026, 7, 20, 12)}, "timezone-aware"),
        ({"position_version": -1}, "non-negative"),
        ({"favorable_r": float("nan")}, "finite"),
        ({"add_band_low": 100.0, "add_band_high": None}, "both be present"),
        ({"add_band_low": 200.0, "add_band_high": 100.0}, "below high"),
    ],
)
def test_record_validation_rejects_malformed_fields(kwargs, match):
    base = dict(
        decision_id="manage-abc123",
        position_id="scn-1:leg-1:BTCUSDT:long",
        frame_id="manage:frame-1",
        observed_at=T0,
        available_at=T0,
        position_version=3,
        situation="hold",
        action="hold",
        route="none",
        reason="hold",
        suppressed_situations=(),
        favorable_r=None,
        max_favorable_r=None,
    )
    base.update(kwargs)
    with pytest.raises(ValueError, match=match):
        ManageDecisionRecord(**base)


# ── live decision frame (2026-09-05): the record says which price definition it judged on ────────


def test_mark_basis_quote_mid_round_trips_and_is_decision_content() -> None:
    from auto_trade.market_data.source_fields import QUOTE_MID_BASIS

    base = dict(
        decision_id="manage-live-1",
        position_id="scn-1:leg-1:BTCUSDT:long",
        frame_id="manage:frame-1~live:1757073600000:scn-1:leg-1:BTCUSDT:long",
        observed_at=T0,
        available_at=T0,
        position_version=3,
        situation="structural_invalidation",
        action="full_exit",
        route="risk_reduce",
        reason="accepted",
        suppressed_situations=(),
        favorable_r=-1.0,
        max_favorable_r=0.2,
    )
    live = ManageDecisionRecord(mark_basis=QUOTE_MID_BASIS, **base)
    plain = ManageDecisionRecord(**base)
    encoded = serialize_decision_record(live)
    assert deserialize_decision_record(encoded) == live
    assert deserialize_decision_record(encoded).mark_basis == QUOTE_MID_BASIS
    # CONTENT: judging the same decision on a different price definition is a different record.
    assert decision_record_digest(live) != decision_record_digest(plain)
    assert "mark_basis" in json.loads(encoded)


def test_mark_basis_snapshot_mark_folds_to_absent_so_legacy_bytes_are_unchanged() -> None:
    from auto_trade.market_data.source_fields import SNAPSHOT_MARK_BASIS

    kwargs = dict(
        decision_id="manage-plain-1",
        position_id="scn-1:leg-1:BTCUSDT:long",
        frame_id="manage:frame-1:scn-1:leg-1:BTCUSDT:long",
        observed_at=T0,
        available_at=T0,
        position_version=3,
        situation="hold",
        action="hold",
        route="none",
        reason="hold",
        suppressed_situations=(),
        favorable_r=None,
        max_favorable_r=None,
    )
    explicit = ManageDecisionRecord(mark_basis=SNAPSHOT_MARK_BASIS, **kwargs)
    implicit = ManageDecisionRecord(**kwargs)
    assert explicit.mark_basis is None
    assert serialize_decision_record(explicit) == serialize_decision_record(implicit)
    assert "mark_basis" not in json.loads(serialize_decision_record(explicit))
    with pytest.raises(ValueError, match="mark_basis"):
        ManageDecisionRecord(mark_basis="last_trade", **kwargs)


def test_build_decision_record_carries_the_frame_mark_basis() -> None:
    from dataclasses import replace as _replace

    from auto_trade.market_data.source_fields import QUOTE_MID_BASIS

    frame = _replace(
        _frame(), frame_id="manage:frame-1~live:1757073600000:scn-1", mark_basis=QUOTE_MID_BASIS
    )
    record = build_decision_record(
        decision=_decision(),
        frame=frame,
        directive=None,
        add_intent=None,
        reason="accepted",
        favorable_r=None,
        max_favorable_r=None,
    )
    assert record.mark_basis == QUOTE_MID_BASIS
    plain = build_decision_record(
        decision=_decision(),
        frame=_frame(),
        directive=None,
        add_intent=None,
        reason="accepted",
        favorable_r=None,
        max_favorable_r=None,
    )
    assert plain.mark_basis is None
