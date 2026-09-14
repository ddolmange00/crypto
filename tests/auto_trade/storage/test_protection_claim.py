from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import timedelta
from importlib import import_module

import pytest

from auto_trade.execution.approval import ApprovalConflict, ApprovalContext
from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionProjection, ExecutionStatus, apply_execution_event
from auto_trade.execution.models import OrderAction, OrderKind, build_approved_order
from auto_trade.storage.effect_store import EffectState, SqliteEffectStore
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.strategies.models import Side
from tests.auto_trade.execution.test_models_approval import (
    NOW,
    _context,
    _decision_and_intent,
    _order,
)


def _filled_projection() -> ExecutionProjection:
    projection = ExecutionProjection.new("v3-approval-1", requested_quantity=1.0)
    return apply_execution_event(
        projection,
        ExecutionEvent(
            event_id="fill-1",
            client_order_id=projection.client_order_id,
            exchange_order_id="exchange-entry-1",
            status=ExecutionStatus.PARTIALLY_FILLED,
            cumulative_filled_quantity=0.4,
            average_fill_price=100.0,
            source_sequence=1,
            observed_at=NOW,
        ),
    )


def _protective_order(
    *,
    management_approval_id: str = "management-protect-1",
    client_order_id: str = "protect-order-1",
    stop_price: float | None = 98.0,
    take_profit_price: float | None = None,
    source_decision_id: str | None = None,
):
    models = import_module("auto_trade.execution.models")
    approval = models.ManagementApproval(
        management_approval_id=management_approval_id,
        position_ref=models.PositionRef(
            scenario_id="scenario-1",
            leg_id="leg1",
            symbol="BTCUSDT",
            side=Side.LONG,
        ),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=stop_price,
        take_profit_price=take_profit_price,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
        source_decision_id=source_decision_id,
    )
    return models.build_protective_order(
        approval,
        _filled_projection(),
        client_order_id=client_order_id,
    )


def _reduce_order(*, source_decision_id: str | None = None):
    models = import_module("auto_trade.execution.models")
    approval = models.ManagementApproval(
        management_approval_id="management-reduce-1",
        position_ref=models.PositionRef(
            scenario_id="scenario-1",
            leg_id="leg1",
            symbol="BTCUSDT",
            side=Side.LONG,
        ),
        action=OrderAction.REDUCE,
        quantity=0.2,
        close_position=False,
        stop_price=None,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
        source_decision_id=source_decision_id,
    )
    return models.build_reduce_order(
        approval,
        _filled_projection(),
        client_order_id="reduce-order-1", close_reason="manage:test")


def _risk_increasing_order(action: OrderAction):
    decision, intent = _decision_and_intent()
    return build_approved_order(
        intent=intent,
        approval=decision.approval,
        action=action,
        order_kind=OrderKind.MARKET,
        client_order_id=f"v3-{action.value}-management-lane-rejection",
        quantity=decision.approval.quantity,
    )


def _seed_default_parent_facts(path) -> None:
    order, decision = _order()
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO execution_order_facts (
                client_order_id, scenario_id, leg_id, symbol, position_side,
                strategy_id, regime, style, leverage, order_kind,
                stop_price, take_profit_price, correlation_cluster, working_type,
                order_quantity, initial_risk_cash, parent_client_order_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order.client_order_id,
                order.scenario_id,
                order.leg_id,
                order.symbol,
                order.side.value,
                order.cell_key.strategy_id,
                order.cell_key.regime,
                order.cell_key.style,
                order.leverage,
                order.order_kind.value,
                order.stop_price,
                order.take_profit_price,
                decision.reservation.correlation_cluster,
                order.working_type.value,
                order.quantity,
                order.risk_cash,
                None,
            ),
        )


def _seed_open_shadow_position(
    path,
    *,
    position_id: str = "scenario-1:leg1:BTCUSDT:long",
    symbol: str = "BTCUSDT",
    side: str = "long",
    quantity: float = 1.0,
    average_entry_price: float = 100.0,
) -> None:
    """Seed a live shadow position row so a REDUCE claim clears the slice-42h open-position
    re-confirmation bound (a REDUCE with no open position denies ``position_not_open``)."""
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT OR REPLACE INTO shadow_account_positions (
                position_id, symbol, side, quantity, average_entry_price
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (position_id, symbol, side, quantity, average_entry_price),
        )


def test_management_prepare_requires_no_reservation(tmp_path) -> None:
    path = tmp_path / "management.sqlite3"
    order = _protective_order()
    store = SqliteEffectStore(path)
    _seed_default_parent_facts(path)

    prepared = store.prepare_management(order)
    replay = store.prepare_management(order)

    assert prepared.acquired
    assert prepared.state is EffectState.READY
    assert replay == type(replay)(False, EffectState.READY, "replay")
    assert store.counts() == {"reservations": 0, "approvals": 1, "outbox": 1}
    projection = SqliteEffectStore(path).read_projection(order.client_order_id)
    assert projection.requested_quantity == order.quantity
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            """
            SELECT a.reservation_id, o.action
            FROM effect_approvals a
            JOIN effect_outbox o ON o.approval_id = a.approval_id
            WHERE a.approval_id = ?
            """,
            (order.approval_id,),
        ).fetchone()
    assert row == (None, OrderAction.PROTECT.value)


@pytest.mark.parametrize("builder", [_protective_order, _reduce_order])
def test_pre_source_management_order_replays_after_decision_lineage_upgrade(
    tmp_path, builder
) -> None:
    path = tmp_path / f"pre-source-{builder.__name__}.sqlite3"
    store = SqliteEffectStore(path)
    _seed_default_parent_facts(path)
    old_order = builder()
    assert store.prepare_management(old_order).acquired

    upgraded = builder(source_decision_id="manage-decision-1")
    replay = SqliteEffectStore(path).prepare_management(upgraded)

    assert replay == type(replay)(False, EffectState.READY, "replay")


def test_management_prepare_rejects_missing_parent_facts(tmp_path) -> None:
    store = SqliteEffectStore(tmp_path / "missing-parent.sqlite3")

    with pytest.raises(ApprovalConflict, match="parent order facts are unavailable"):
        store.prepare_management(_protective_order())


def test_filled_protective_projection_creates_no_protection_debt(tmp_path) -> None:
    path = tmp_path / "protective-fill.sqlite3"
    store = SqliteEffectStore(path)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    authority = store.authority_store()
    authority.initialize(
        kill_epoch=entry_order.kill_epoch,
        portfolio_version=entry_order.portfolio_version,
        bracket_version=entry_order.bracket_version,
        health_version=entry_order.health_version,
    )
    authority.clear()
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-protect", NOW, timedelta(minutes=1)
    )
    # Claim first so the entry fill carries the claim-time kill epoch the record_execution
    # TOCTOU guard requires (production always claims; a direct prepare->fill fails closed).
    assert store.claim(entry_order, _context(decision), lease).acquired
    entry_projection = store.record_execution(
        ExecutionEvent(
            event_id="entry-fill-before-protect",
            client_order_id=entry_order.client_order_id,
            exchange_order_id="exchange-entry-before-protect",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=entry_order.quantity,
            average_fill_price=entry_order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=1),
        ),
        lease,
    )
    models = import_module("auto_trade.execution.models")
    order = models.build_protective_order(
        models.ManagementApproval(
            management_approval_id="management-protect-fill",
            position_ref=models.PositionRef(
                scenario_id=entry_order.scenario_id,
                leg_id=entry_order.leg_id,
                symbol=entry_order.symbol,
                side=entry_order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=entry_order.reference_price * 0.99,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        entry_projection,
        client_order_id="protect-fill-order",
    )
    store.prepare_management(order)
    store.record_execution(
        ExecutionEvent(
            event_id="protect-fill-new",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-protect-1",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )
    from auto_trade.execution.protection import protection_ack_event

    store.record_protection(
        protection_ack_event(
            entry_projection,
            order,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=3),
        ),
        lease,
    )

    projection = store.record_execution(
        ExecutionEvent(
            event_id="protect-fill-1",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-protect-1",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.stop_price,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=4),
        ),
        lease,
    )

    assert projection.cumulative_filled_quantity == order.quantity
    assert store.total_protection_debt_quantity() == 0.0
    entry_after_close = store.read_projection(entry_order.client_order_id)
    assert entry_after_close.active_protection_quantities == ()
    assert order.client_order_id in entry_after_close.retired_protection_ids


def test_management_prepare_consumes_no_risk_cap(tmp_path) -> None:
    path = tmp_path / "full-cap.sqlite3"
    entry_order, entry_decision = _order()
    full_cap_reservation = replace(
        entry_decision.reservation,
        portfolio_risk_cap_cash=entry_decision.reservation.risk_cash,
    )
    store = SqliteEffectStore(path)
    store.prepare(entry_order, full_cap_reservation)

    prepared = store.prepare_management(_protective_order())

    assert prepared.acquired
    assert prepared.state is EffectState.READY
    assert store.counts() == {"reservations": 1, "approvals": 2, "outbox": 2}


def test_bracket_stop_and_tp_prepare_without_collision(tmp_path) -> None:
    stop_order = _protective_order()
    take_profit_order = _protective_order(
        management_approval_id="management-take-profit-1",
        client_order_id="take-profit-order-1",
        stop_price=None,
        take_profit_price=105.0,
    )
    store = SqliteEffectStore(tmp_path / "bracket.sqlite3")
    _seed_default_parent_facts(tmp_path / "bracket.sqlite3")

    stop = store.prepare_management(stop_order)
    take_profit = store.prepare_management(take_profit_order)

    assert stop.acquired and take_profit.acquired
    assert stop_order.intent_id.endswith(":protect:stop_market")
    assert take_profit_order.intent_id.endswith(":protect:take_profit_market")
    assert stop_order.intent_id != take_profit_order.intent_id
    assert stop_order.reservation_id == take_profit_order.reservation_id
    assert store.counts() == {"reservations": 0, "approvals": 2, "outbox": 2}


def test_rearm_sequence_prepares_unique_effects(tmp_path) -> None:
    first_order = _protective_order()
    second_order = _protective_order(
        management_approval_id="management-protect-2",
        client_order_id="protect-order-2",
    )
    store = SqliteEffectStore(tmp_path / "rearm.sqlite3")
    _seed_default_parent_facts(tmp_path / "rearm.sqlite3")

    first = store.prepare_management(first_order)
    second = store.prepare_management(second_order)

    assert first.acquired and second.acquired
    assert first_order.approval_id != second_order.approval_id
    assert first_order.client_order_id != second_order.client_order_id
    assert first_order.intent_id == second_order.intent_id
    assert first_order.reservation_id == second_order.reservation_id
    assert store.counts() == {"reservations": 0, "approvals": 2, "outbox": 2}


@pytest.mark.parametrize("action", (OrderAction.ENTRY, OrderAction.ADD))
def test_management_lane_rejects_entry_actions(tmp_path, action) -> None:
    store = SqliteEffectStore(tmp_path / f"reject-{action.value}.sqlite3")

    with pytest.raises(ValueError, match="PROTECT or REDUCE"):
        store.prepare_management(_risk_increasing_order(action))


def test_entry_prepare_still_requires_reservation(tmp_path) -> None:
    store = SqliteEffectStore(tmp_path / "entry.sqlite3")
    order, _ = _order()

    with pytest.raises(TypeError, match="reservation"):
        store.prepare(order)


def test_entry_claim_fails_when_durable_reservation_is_missing(tmp_path) -> None:
    path = tmp_path / "entry-missing-reservation.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    authority = store.authority_store()
    authority.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    authority.clear()
    with sqlite3.connect(path) as connection:
        connection.execute(
            "DELETE FROM risk_reservations WHERE reservation_id = ?",
            (order.reservation_id,),
        )
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-entry", NOW, timedelta(minutes=1)
    )

    with pytest.raises(ApprovalConflict, match="effect was not prepared"):
        store.claim(order, _context(decision), lease)


def test_reduce_prepare_and_claim_requires_no_reservation(tmp_path) -> None:
    path = tmp_path / "reduce.sqlite3"
    order = _reduce_order()
    store = SqliteEffectStore(path)
    _seed_default_parent_facts(path)
    # A REDUCE now re-confirms the open position at claim time (slice 42h double-close guard),
    # so the reduced position must exist; the reservation/kill-independence this test asserts is
    # unchanged.
    _seed_open_shadow_position(path)
    prepared = store.prepare_management(order)
    authority = store.authority_store()
    authority.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    authority.clear()
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-reduce", NOW, timedelta(minutes=1)
    )

    claimed = store.claim(
        order,
        ApprovalContext(
            now=NOW + timedelta(seconds=1),
            portfolio_version=999,
            reservation_version=999,
            bracket_version="stale",
            health_version="stale",
            kill_epoch=999,
            kill_entries=True,
        ),
        lease,
    )

    assert prepared.acquired
    assert claimed.acquired
    assert claimed.state is EffectState.CLAIMED
    assert store.counts()["reservations"] == 0


def test_protect_claim_passes_during_kill_trip_without_reservation(tmp_path) -> None:
    protect_path = tmp_path / "protect.sqlite3"
    protect_order = _protective_order()
    protect_store = SqliteEffectStore(protect_path)
    _seed_default_parent_facts(protect_path)
    protect_store.prepare_management(protect_order)
    assert protect_store.counts()["reservations"] == 0
    protect_authority = protect_store.authority_store()
    protect_authority.initialize(
        kill_epoch=protect_order.kill_epoch,
        portfolio_version=protect_order.portfolio_version,
        bracket_version=protect_order.bracket_version,
        health_version=protect_order.health_version,
    )
    protect_authority.clear()
    protect_authority.trip("manual trip")
    protect_lease = SqliteOwnershipStore(protect_path).acquire(
        "effect-outbox", "executor-protect", NOW, timedelta(minutes=1)
    )
    protect_context = ApprovalContext(
        now=NOW + timedelta(seconds=1),
        portfolio_version=999,
        reservation_version=999,
        bracket_version="stale",
        health_version="stale",
        kill_epoch=999,
        kill_entries=True,
    )

    protected = protect_store.claim(protect_order, protect_context, protect_lease)

    assert protected.acquired
    assert protected.state is EffectState.CLAIMED

    entry_path = tmp_path / "entry.sqlite3"
    entry_order, entry_decision = _order()
    entry_store = SqliteEffectStore(entry_path)
    entry_store.prepare(entry_order, entry_decision.reservation)
    entry_authority = entry_store.authority_store()
    entry_authority.initialize(
        kill_epoch=entry_order.kill_epoch,
        portfolio_version=entry_order.portfolio_version,
        bracket_version=entry_order.bracket_version,
        health_version=entry_order.health_version,
    )
    entry_authority.clear()
    entry_authority.trip("manual trip")
    entry_lease = SqliteOwnershipStore(entry_path).acquire(
        "effect-outbox", "executor-entry", NOW, timedelta(minutes=1)
    )

    denied = entry_store.claim(entry_order, _context(entry_decision), entry_lease)

    assert not denied.acquired
    assert denied.state is EffectState.DENIED
    assert denied.reason == "kill_entries"


@pytest.mark.parametrize("reason", ("entry_rate:6/10m", "add_rate:24/10m"))
def test_protective_claim_is_never_blocked_by_a_freq_kill(tmp_path, reason) -> None:
    """구조확정 2: a freq kill blocks ENTRIES, never the protective/exit lane.

    KILL-1 added the second rate axis (``add_rate:``) — it must inherit the SAME carve-out, so a
    position can still be protected / tightened / flattened while an ADD-rate latch is active.
    """
    path = tmp_path / f"protect-{reason.split(':')[0]}.sqlite3"
    order = _protective_order()
    store = SqliteEffectStore(path)
    _seed_default_parent_facts(path)
    store.prepare_management(order)
    authority = store.authority_store()
    authority.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    authority.clear()
    authority.trip(reason)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-protect", NOW, timedelta(minutes=1)
    )

    claimed = store.claim(
        order,
        ApprovalContext(
            now=NOW + timedelta(seconds=1),
            # Deliberately stale/mismatched versions + kill_entries True: the risk-REDUCING carve-out
            # short-circuits before every one of those gates.
            portfolio_version=999,
            reservation_version=999,
            bracket_version="stale",
            health_version="stale",
            kill_epoch=999,
            kill_entries=True,
        ),
        lease,
    )

    assert claimed.acquired
    assert claimed.state is EffectState.CLAIMED
    assert authority.read().kill_reason == reason  # the latch is still up — exits ran under it


def test_protective_claim_never_counts_toward_entry_rate(tmp_path) -> None:
    """claimed_at feeds only the entry-rate kill metric; a protective re-arm
    burst must not trip (or count toward) the entry freq kill."""

    path = tmp_path / "protect-rate.sqlite3"
    order = _protective_order()
    store = SqliteEffectStore(path)
    _seed_default_parent_facts(path)
    store.prepare_management(order)
    authority = store.authority_store()
    authority.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    authority.clear()
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-protect", NOW, timedelta(minutes=1)
    )

    claimed = store.claim(
        order,
        ApprovalContext(
            now=NOW + timedelta(seconds=1),
            portfolio_version=order.portfolio_version,
            reservation_version=order.reservation_version,
            bracket_version=order.bracket_version,
            health_version=order.health_version,
            kill_epoch=order.kill_epoch,
            kill_entries=False,
        ),
        lease,
    )

    assert claimed.acquired
    assert store.count_entry_claims_since(NOW) == 0
    assert store.count_add_claims_since(NOW) == 0
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT claimed_at FROM effect_outbox WHERE approval_id = ?",
            (order.approval_id,),
        ).fetchone()
    assert row[0] is None


def test_entry_prepare_rejects_management_actions(tmp_path) -> None:
    store = SqliteEffectStore(tmp_path / "single-path.sqlite3")
    order = _protective_order()

    with pytest.raises(ValueError, match="prepare_management"):
        store.prepare(order, None)


def test_legacy_not_null_schema_migrates_for_management_lane(tmp_path) -> None:
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE risk_reservations (
                reservation_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
                group_id TEXT NOT NULL, group_risk_cap_cash REAL NOT NULL,
                portfolio_risk_cap_cash REAL NOT NULL, cluster_risk_cap_cash REAL NOT NULL,
                portfolio_margin_cap_cash REAL NOT NULL, intent_id TEXT NOT NULL,
                intent_payload_digest TEXT NOT NULL, symbol TEXT NOT NULL,
                side TEXT NOT NULL, correlation_cluster TEXT NOT NULL,
                risk_cash REAL NOT NULL, notional REAL NOT NULL,
                initial_margin REAL NOT NULL, state TEXT NOT NULL
            );
            CREATE TABLE effect_approvals (
                approval_id TEXT PRIMARY KEY,
                client_order_id TEXT NOT NULL UNIQUE,
                payload_digest TEXT NOT NULL,
                reservation_id TEXT NOT NULL UNIQUE,
                state TEXT NOT NULL,
                reason TEXT NOT NULL,
                FOREIGN KEY (reservation_id) REFERENCES risk_reservations(reservation_id)
            );
            """
        )
        connection.execute(
            "INSERT INTO risk_reservations VALUES "
            "('res-legacy', 1, 'g', 1.0, 1.0, 1.0, 1.0, 'intent-legacy', "
            "'digest-legacy', 'BTCUSDT', 'long', 'cluster', 1.0, 10.0, 1.0, 'reserved')"
        )
        connection.execute(
            "INSERT INTO effect_approvals VALUES "
            "('approval-legacy', 'order-legacy', 'digest-legacy', "
            "'res-legacy', 'ready', 'ready')"
        )

    store = SqliteEffectStore(path)
    _seed_default_parent_facts(path)
    prepared = store.prepare_management(_protective_order())

    assert prepared.acquired
    with sqlite3.connect(path) as connection:
        notnull = {
            row[1]: row[3]
            for row in connection.execute("PRAGMA table_info(effect_approvals)")
        }
        legacy_row = connection.execute(
            "SELECT client_order_id, reservation_id FROM effect_approvals "
            "WHERE approval_id = 'approval-legacy'"
        ).fetchone()
    assert notnull["reservation_id"] == 0
    assert legacy_row == ("order-legacy", "res-legacy")


def test_legacy_contract_protective_without_parent_fails_closed(tmp_path) -> None:
    models = import_module("auto_trade.execution.models")
    path = tmp_path / "legacy-protective-digest.sqlite3"
    order = _protective_order()
    store = SqliteEffectStore(path)
    _seed_default_parent_facts(path)
    store.prepare_management(order)
    legacy_digest = models.legacy_contract_payload_digest(order)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE effect_approvals SET payload_digest = ? WHERE approval_id = ?",
            (legacy_digest, order.approval_id),
        )
        connection.execute(
            "UPDATE effect_outbox SET payload_digest = ?, action = NULL "
            "WHERE approval_id = ?",
            (legacy_digest, order.approval_id),
        )
        connection.execute(
            "UPDATE execution_projections SET close_position = 0 "
            "WHERE client_order_id = ?",
            (order.client_order_id,),
        )
        connection.execute(
            "UPDATE execution_order_facts SET parent_client_order_id = NULL "
            "WHERE client_order_id = ?",
            (order.client_order_id,),
        )

    with pytest.raises(ApprovalConflict, match="parent binding is unavailable"):
        SqliteEffectStore(path).prepare_management(order)

    with sqlite3.connect(path) as connection:
        approval_digest = connection.execute(
            "SELECT payload_digest FROM effect_approvals WHERE approval_id = ?",
            (order.approval_id,),
        ).fetchone()[0]
        outbox_digest = connection.execute(
            "SELECT payload_digest FROM effect_outbox WHERE approval_id = ?",
            (order.approval_id,),
        ).fetchone()[0]
        parent_id = connection.execute(
            "SELECT parent_client_order_id FROM execution_order_facts "
            "WHERE client_order_id = ?",
            (order.client_order_id,),
        ).fetchone()[0]
    assert approval_digest == outbox_digest == legacy_digest
    assert parent_id is None


def test_legacy_contract_digest_upgrades_only_with_durable_parent_binding(
    tmp_path,
) -> None:
    models = import_module("auto_trade.execution.models")
    path = tmp_path / "legacy-protective-bound.sqlite3"
    order = _protective_order()
    store = SqliteEffectStore(path)
    _seed_default_parent_facts(path)
    store.prepare_management(order)
    legacy_digest = models.legacy_contract_payload_digest(order)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE effect_approvals SET payload_digest = ? WHERE approval_id = ?",
            (legacy_digest, order.approval_id),
        )
        connection.execute(
            "UPDATE effect_outbox SET payload_digest = ?, action = NULL "
            "WHERE approval_id = ?",
            (legacy_digest, order.approval_id),
        )
        connection.execute(
            "UPDATE execution_projections SET close_position = 0 "
            "WHERE client_order_id = ?",
            (order.client_order_id,),
        )

    replay = SqliteEffectStore(path).prepare_management(order)

    assert replay == type(replay)(False, EffectState.READY, "replay")
    with sqlite3.connect(path) as connection:
        digests = connection.execute(
            """
            SELECT a.payload_digest, o.payload_digest
            FROM effect_approvals a
            JOIN effect_outbox o ON o.approval_id = a.approval_id
            WHERE a.approval_id = ?
            """,
            (order.approval_id,),
        ).fetchone()
    assert digests == (order.payload_digest, order.payload_digest)
    assert SqliteEffectStore(path).read_projection(order.client_order_id).close_position


def test_legacy_protect_projection_backfills_close_position_but_not_activation(
    tmp_path,
) -> None:
    path = tmp_path / "legacy-protect-projection.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE effect_outbox (
                effect_id TEXT PRIMARY KEY,
                approval_id TEXT NOT NULL UNIQUE,
                client_order_id TEXT NOT NULL UNIQUE,
                payload_digest TEXT NOT NULL,
                state TEXT NOT NULL,
                owner_fencing_token INTEGER,
                claimed_at TEXT,
                action TEXT,
                reason TEXT NOT NULL
            );
            CREATE TABLE execution_projections (
                client_order_id TEXT PRIMARY KEY,
                requested_quantity REAL NOT NULL,
                exchange_order_id TEXT,
                status TEXT NOT NULL,
                cumulative_filled_quantity REAL NOT NULL,
                average_fill_price REAL,
                protected_quantity REAL NOT NULL,
                last_source_sequence INTEGER NOT NULL,
                execution_event_digests TEXT NOT NULL,
                protection_event_digests TEXT NOT NULL
            );
            """
        )
        connection.execute(
            "INSERT INTO effect_outbox VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy-effect",
                "legacy-approval",
                "legacy-protect-order",
                "legacy-digest",
                "ready",
                None,
                None,
                OrderAction.PROTECT.value,
                "ready",
            ),
        )
        connection.execute(
            "INSERT INTO execution_projections VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy-protect-order",
                1.0,
                "legacy-exchange-order",
                ExecutionStatus.NEW.value,
                0.0,
                None,
                0.0,
                1,
                "[]",
                "[]",
            ),
        )

    projection = SqliteEffectStore(path).read_projection("legacy-protect-order")

    assert projection.close_position
    assert projection.last_observed_at is None
