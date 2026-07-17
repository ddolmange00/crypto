from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from dataclasses import replace
import sqlite3

import pytest

import auto_trade.infra.effect_store as effect_store_module
from auto_trade.execute.approval import ApprovalConflict
from auto_trade.execute.models import (
    ManagementApproval,
    OrderAction,
    OrderKind,
    PositionRef,
    build_approved_order,
    build_protective_order,
)
from auto_trade.execute.lifecycle import ExecutionEvent, ExecutionStatus, ProtectionEvent
from auto_trade.infra.effect_store import EffectState, SqliteEffectStore
from auto_trade.infra.kill import AuthorityVersionStore
from auto_trade.infra.ownership import SqliteOwnershipStore
from tests.auto_trade.execute.test_models_approval import (
    NOW,
    _context,
    _decision_and_intent,
    _order,
)
from tests.auto_trade.execute.test_lifecycle import event


def _ready_authority(effect: SqliteEffectStore, order) -> AuthorityVersionStore:
    store = effect.authority_store()
    store.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    state = store.clear()
    assert not state.kill_entries
    return store


def _active_stop(store, order, projection, lease):
    stop = build_protective_order(
        ManagementApproval(
            management_approval_id=f"stop-approval:{order.client_order_id}",
            position_ref=PositionRef(
                order.scenario_id,
                order.leg_id,
                order.symbol,
                order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=projection.average_fill_price * 0.98,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        projection,
        client_order_id=f"stop:{order.client_order_id}",
    )
    store.prepare_management(stop)
    store.record_execution(
        ExecutionEvent(
            event_id=f"new:{stop.client_order_id}",
            client_order_id=stop.client_order_id,
            exchange_order_id=f"exchange:{stop.client_order_id}",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )
    return stop


def test_prepare_effect_atomically_persists_reservation_approval_and_outbox(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)

    store.prepare(order, decision.reservation)

    assert store.counts() == {"reservations": 1, "approvals": 1, "outbox": 1}
    telemetry = store.read_binding_telemetry()
    assert len(telemetry) == 1
    assert telemetry[0].cell_key == order.cell_key
    assert telemetry[0].decision == "approve"
    assert telemetry[0].reasons == decision.approval.constraint_bindings
    assert telemetry[0].arming_state == decision.approval.arming_state
    assert telemetry[0].observed_at == decision.approval.issued_at
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT action FROM effect_outbox WHERE approval_id = ?",
            (order.approval_id,),
        ).fetchone() == (OrderAction.ENTRY.value,)
    replay = SqliteEffectStore(path).prepare(order, decision.reservation)
    assert replay.state is EffectState.READY
    assert store.counts() == {"reservations": 1, "approvals": 1, "outbox": 1}


def test_prepare_replay_repairs_missing_approve_telemetry(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "DELETE FROM binding_telemetry_effects WHERE approval_id = ?",
            (order.approval_id,),
        )
        connection.execute("DELETE FROM binding_telemetry")

    replay = SqliteEffectStore(path).prepare(order, decision.reservation)

    assert replay == type(replay)(False, EffectState.READY, "replay")
    assert SqliteEffectStore(path).read_binding_telemetry() == (
        effect_store_module.BindingTelemetryRecord(
            cell_key=order.cell_key,
            decision="approve",
            reasons=order.constraint_bindings,
            arming_state=order.arming_state,
            observed_at=order.approved_at,
        ),
    )


def test_prepare_crash_rolls_back_all_three_records(tmp_path) -> None:
    order, decision = _order()
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3")

    with pytest.raises(RuntimeError, match="injected crash"):
        store.prepare(order, decision.reservation, fail_after_statement=2)

    assert store.counts() == {"reservations": 0, "approvals": 0, "outbox": 0}


def test_approve_telemetry_and_effect_roll_back_in_one_transaction(tmp_path) -> None:
    order, decision = _order()
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3")

    with pytest.raises(RuntimeError, match="injected crash"):
        store.prepare(
            order,
            decision.reservation,
            fail_after_statement=5,
        )

    assert store.counts() == {"reservations": 0, "approvals": 0, "outbox": 0}
    assert store.read_binding_telemetry() == ()


def test_prepare_atomically_rejects_concurrent_same_group_overallocation(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    first_order, first_decision = _order()
    second_decision, second_intent = _decision_and_intent()
    second_intent = replace(
        second_intent,
        intent_id="entry-second",
        payload_digest="intent-digest-second",
        leg_id="leg2",
    )
    second_reservation = replace(
        second_decision.reservation,
        reservation_id="reservation-second",
        intent_id=second_intent.intent_id,
        intent_payload_digest=second_intent.payload_digest,
    )
    second_approval = replace(
        second_decision.approval,
        approval_id="approval-second",
        intent_id=second_intent.intent_id,
        intent_payload_digest=second_intent.payload_digest,
        reservation_id=second_reservation.reservation_id,
        leg_id="leg2",
    )
    second_order = build_approved_order(
        intent=second_intent,
        approval=second_approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id="v3-approval-2",
        quantity=second_approval.quantity,
    )

    store = SqliteEffectStore(path)
    store.prepare(first_order, first_decision.reservation)
    with pytest.raises(ApprovalConflict, match="group risk cap"):
        store.prepare(second_order, second_reservation)
    assert store.counts() == {"reservations": 1, "approvals": 1, "outbox": 1}


@pytest.mark.parametrize(
    ("cap_field", "amount_field", "reason"),
    (
        ("portfolio_risk_cap_cash", "risk_cash", "portfolio risk cap"),
        ("cluster_risk_cap_cash", "risk_cash", "cluster risk cap"),
        ("portfolio_margin_cap_cash", "initial_margin", "portfolio margin cap"),
    ),
)
def test_prepare_atomically_rejects_cross_group_shared_cap_overallocation(
    tmp_path, cap_field, amount_field, reason
) -> None:
    path = tmp_path / "runtime.sqlite3"
    first_order, first_decision = _order()
    shared_cap = getattr(first_decision.reservation, amount_field) * 1.5
    first_reservation = replace(
        first_decision.reservation,
        **{cap_field: shared_cap},
    )
    second_decision, second_intent = _decision_and_intent()
    second_intent = replace(
        second_intent,
        intent_id="entry-cross-group",
        payload_digest="intent-digest-cross-group",
        reservation_group_id="scenario:other",
    )
    second_reservation = replace(
        second_decision.reservation,
        reservation_id="reservation-cross-group",
        group_id=second_intent.reservation_group_id,
        intent_id=second_intent.intent_id,
        intent_payload_digest=second_intent.payload_digest,
        **{cap_field: shared_cap},
    )
    second_approval = replace(
        second_decision.approval,
        approval_id="approval-cross-group",
        intent_id=second_intent.intent_id,
        intent_payload_digest=second_intent.payload_digest,
        reservation_id=second_reservation.reservation_id,
    )
    second_order = build_approved_order(
        intent=second_intent,
        approval=second_approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id="v3-cross-group",
        quantity=second_approval.quantity,
    )

    store = SqliteEffectStore(path)
    store.prepare(first_order, first_reservation)
    with pytest.raises(ApprovalConflict, match=reason):
        store.prepare(second_order, second_reservation)
    assert store.counts() == {"reservations": 1, "approvals": 1, "outbox": 1}


def test_effect_claim_is_exactly_once_and_requires_current_fencing_token(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )

    def claim():
        return SqliteEffectStore(path).claim(order, _context(decision), lease)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: claim(), range(2)))

    assert sum(item.acquired for item in outcomes) == 1
    assert {item.state for item in outcomes} == {EffectState.CLAIMED}

    replacement = SqliteOwnershipStore(path).acquire(
        "effect-outbox",
        "executor-b",
        NOW + timedelta(minutes=2),
        timedelta(minutes=1),
    )
    second_order, second_decision = _order()
    # Reusing the exact payload is replay-safe, but the old process cannot mutate it.
    with pytest.raises(RuntimeError, match="stale fencing token"):
        SqliteEffectStore(path).claim(second_order, _context(second_decision), lease)
    assert replacement.fencing_token > lease.fencing_token


def test_kill_trips_between_prepare_and_claim(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    authority = _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    authority.trip("manual trip")

    outcome = store.claim(order, _context(decision), lease)

    assert not outcome.acquired
    assert outcome.state is EffectState.DENIED
    assert outcome.reason == "kill_entries"


def test_effect_authority_store_trip_is_seen_by_same_effect_claim(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    effect = SqliteEffectStore(path)
    effect.prepare(order, decision.reservation)
    # Bootstrap the known effect DB directly so a wrongly bound factory leaves
    # claim ALLOWing instead of false-passing on an uninitialized fail-closed row.
    baseline = AuthorityVersionStore(path)
    baseline.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    assert not baseline.clear().kill_entries
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )

    effect.authority_store().trip("factory-bound trip")
    outcome = effect.claim(order, _context(decision), lease)

    assert not outcome.acquired
    assert outcome.state is EffectState.DENIED
    assert outcome.reason == "kill_entries"


def test_kill_epoch_advance_denies_stale_order(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    authority = _ready_authority(store, order)
    authority.trip("manual trip")
    authority.clear()
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )

    outcome = store.claim(order, _context(decision), lease)

    assert not outcome.acquired
    assert outcome.state is EffectState.DENIED
    assert outcome.reason == "kill_epoch_changed"


@pytest.mark.parametrize(
    ("axis", "reason"),
    (
        ("kill_epoch", "kill_epoch_changed"),
        ("portfolio_version", "portfolio_version_changed"),
        ("bracket_version", "bracket_version_changed"),
        ("health_version", "health_version_changed"),
    ),
)
def test_claim_denies_each_durable_authority_axis_mismatch(
    tmp_path, axis, reason
) -> None:
    path = tmp_path / f"runtime-{axis}.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    authority = _ready_authority(store, order)
    if axis == "kill_epoch":
        authority.trip("advance epoch")
        authority.clear()
    else:
        changes = {
            "portfolio_version": order.portfolio_version,
            "bracket_version": order.bracket_version,
            "health_version": order.health_version,
        }
        changes[axis] = (
            order.portfolio_version + 1
            if axis == "portfolio_version"
            else f"{changes[axis]}-next"
        )
        authority.publish_versions(**changes)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )

    outcome = store.claim(order, _context(decision), lease)

    assert not outcome.acquired
    assert outcome.state is EffectState.DENIED
    assert outcome.reason == reason


def test_claim_trusts_only_now_from_context(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )

    outcome = store.claim(
        order,
        _context(
            decision,
            kill_entries=True,
            kill_epoch=999,
            portfolio_version=999,
            reservation_version=999,
            bracket_version="stale-context",
            health_version="stale-context",
        ),
        lease,
    )

    assert outcome.acquired
    assert outcome.state is EffectState.CLAIMED


def test_payload_collision_rolls_back_without_mutating_existing_effect(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)

    from dataclasses import replace

    with pytest.raises((ApprovalConflict, ValueError)):
        collision = replace(order, payload_digest="0" * 64)
        store.prepare(collision, decision.reservation)
    assert store.counts() == {"reservations": 1, "approvals": 1, "outbox": 1}


@pytest.mark.parametrize(
    ("column", "value", "reason"),
    (("version", 2, "reservation_version_changed"), ("state", "released", "reservation_not_active")),
)
def test_claim_rechecks_durable_reservation_version_and_state(
    tmp_path, column, value, reason
) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            f"UPDATE risk_reservations SET {column} = ? WHERE reservation_id = ?",
            (value, decision.reservation.reservation_id),
        )
    outcome = store.claim(order, _context(decision), lease)
    assert not outcome.acquired
    assert outcome.state is EffectState.DENIED
    assert outcome.reason == reason


def test_effect_claim_requires_the_exact_effect_outbox_lease(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    wrong = SqliteOwnershipStore(path).acquire(
        "position:1", "executor-a", NOW, timedelta(minutes=1)
    )
    with pytest.raises(RuntimeError, match="effect-outbox lease"):
        store.claim(order, _context(decision), wrong)


def test_execution_and_protection_projection_survive_restart_and_are_idempotent(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )

    unknown = event("e1", ExecutionStatus.UNKNOWN, 0.0, sequence=1)
    partial = event("e2", ExecutionStatus.PARTIALLY_FILLED, order.quantity / 2, sequence=2)
    # The shared lifecycle fixture uses a fixed client id and quantity; bind events to this order.
    from dataclasses import replace

    unknown = replace(unknown, client_order_id=order.client_order_id, exchange_order_id=None)
    partial = replace(
        partial,
        client_order_id=order.client_order_id,
        cumulative_filled_quantity=order.quantity / 2,
    )
    store.record_execution(unknown, lease)
    projection = store.record_execution(partial, lease)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.protection_debt_quantity == pytest.approx(order.quantity / 2)

    restarted = SqliteEffectStore(path)
    assert restarted.read_projection(order.client_order_id) == projection
    assert restarted.record_execution(partial, lease) == projection
    assert restarted.total_protection_debt_quantity() == pytest.approx(order.quantity / 2)

    stop = _active_stop(restarted, order, projection, lease)
    from auto_trade.execute.protection import protection_ack_event

    protected = restarted.record_protection(
        protection_ack_event(
            projection,
            stop,
            source_sequence=3,
            observed_at=NOW + timedelta(seconds=3),
        ),
        lease,
    )
    assert protected.protection_debt_quantity == 0
    assert SqliteEffectStore(path).total_protection_debt_quantity() == 0


def test_total_protection_debt_reads_one_sqlite_snapshot(tmp_path, monkeypatch) -> None:
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3")
    original = effect_store_module.current_open_protection_debt_quantity
    transaction_states = []

    def assert_transaction(connection, **kwargs):
        transaction_states.append(connection.in_transaction)
        return original(connection, **kwargs)

    monkeypatch.setattr(
        effect_store_module,
        "current_open_protection_debt_quantity",
        assert_transaction,
    )

    assert store.total_protection_debt_quantity() == 0.0
    assert transaction_states == [True]


def test_current_open_debt_normalizes_sub_epsilon_float_dust(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT INTO shadow_account_positions (
                position_id, symbol, side, quantity, average_entry_price
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                f"{order.scenario_id}:{order.leg_id}:{order.symbol}:{order.side.value}",
                order.symbol,
                order.side.value,
                0.1 + 0.2,
                order.reference_price,
            ),
        )
        connection.execute(
            """
            UPDATE execution_projections
            SET cumulative_filled_quantity = ?, protected_quantity = ?
            WHERE client_order_id = ?
            """,
            (0.3, 0.3, order.client_order_id),
        )

    assert store.total_protection_debt_quantity() == 0.0
