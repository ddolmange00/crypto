from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import hashlib
from importlib import import_module
import json

import pytest

from auto_trade.execution.lifecycle import (
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
    apply_execution_event,
    apply_protection_event,
)
from auto_trade.execution.models import OrderAction, OrderKind, build_approved_order
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import RiskLimits
from auto_trade.strategies.models import Side
from tests.auto_trade.execution.test_models_approval import _decision_and_intent
from tests.auto_trade.risk.test_engine import (
    NOW,
    _bracket,
    _edge,
    _feasibility,
    _intent,
    _portfolio,
)


def _protection_api():
    models = import_module("auto_trade.execution.models")
    protection = import_module("auto_trade.execution.protection")
    return (
        models.ManagementApproval,
        models.PositionRef,
        models.build_protective_order,
        protection.plan_protection,
        protection.protection_ack_event,
    )


def _management_approval(*, action: OrderAction = OrderAction.PROTECT):
    ManagementApproval, PositionRef, *_ = _protection_api()
    return ManagementApproval(
        management_approval_id=f"management-{action.value}-1",
        position_ref=PositionRef(
            scenario_id="scenario-1",
            leg_id="leg1",
            symbol="BTCUSDT",
            side=Side.LONG,
        ),
        action=action,
        quantity=0.25 if action is OrderAction.REDUCE else None,
        close_position=action is OrderAction.PROTECT,
        stop_price=98.0 if action is OrderAction.PROTECT else None,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )


def _projection(cumulative: float, *, requested: float = 1.0, sequence: int = 1):
    projection = ExecutionProjection.new("entry-order-1", requested_quantity=requested)
    status = (
        ExecutionStatus.FILLED
        if cumulative == requested
        else ExecutionStatus.PARTIALLY_FILLED
    )
    return apply_execution_event(
        projection,
        ExecutionEvent(
            event_id=f"fill-{sequence}",
            client_order_id=projection.client_order_id,
            exchange_order_id="exchange-entry-1",
            status=status,
            cumulative_filled_quantity=cumulative,
            average_fill_price=100.0,
            source_sequence=sequence,
            observed_at=NOW + timedelta(seconds=sequence),
        ),
    )


def test_first_fill_protection_cycle_unblocks_entries() -> None:
    *_, plan_protection, protection_ack_event = _protection_api()
    projection = _projection(0.4)

    order = plan_protection(
        projection,
        _management_approval(),
        client_order_id="protect-order-1",
    )
    assert order is not None

    projection = apply_protection_event(
        projection,
        protection_ack_event(projection, order, source_sequence=2, observed_at=NOW),
    )
    assert projection.protection_debt_quantity == 0.0

    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(protection_debt_quantity=projection.protection_debt_quantity),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert "protection_debt" not in decision.reasons


def test_partial_fill_rearms_protection() -> None:
    *_, plan_protection, protection_ack_event = _protection_api()
    approval = _management_approval()
    projection = _projection(0.1 + 0.2)

    first = plan_protection(
        projection,
        approval,
        client_order_id="protect-order-1",
    )
    assert first is not None
    assert first.quantity == projection.cumulative_filled_quantity
    projection = apply_protection_event(
        projection,
        protection_ack_event(projection, first, source_sequence=2, observed_at=NOW),
    )
    assert projection.protection_debt_quantity == 0.0
    assert plan_protection(
        projection,
        approval,
        client_order_id="protect-order-no-debt",
    ) is None

    projection = apply_execution_event(
        projection,
        ExecutionEvent(
            event_id="fill-3",
            client_order_id=projection.client_order_id,
            exchange_order_id="exchange-entry-1",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=1.0,
            average_fill_price=100.0,
            source_sequence=3,
            observed_at=NOW + timedelta(seconds=3),
        ),
    )
    second = plan_protection(
        projection,
        approval,
        client_order_id="protect-order-2",
    )
    assert second is not None
    assert second.quantity == projection.cumulative_filled_quantity
    projection = apply_protection_event(
        projection,
        protection_ack_event(projection, second, source_sequence=4, observed_at=NOW),
    )
    assert projection.protection_debt_quantity == 0.0


def test_protective_builder_enforces_reduce_only_and_same_float_quantity() -> None:
    _, _, build_protective_order, *_ = _protection_api()
    projection = _projection(0.1 + 0.2)

    order = build_protective_order(
        _management_approval(),
        projection,
        client_order_id="protect-order-1",
    )

    assert order.action is OrderAction.PROTECT
    assert order.order_kind is OrderKind.STOP_MARKET
    assert OrderKind.TAKE_PROFIT_MARKET.value == "take_profit_market"
    assert order.reduce_only
    assert order.close_position
    assert order.quantity == projection.cumulative_filled_quantity
    assert order.quantity.hex() == projection.cumulative_filled_quantity.hex()
    assert order.side is Side.SHORT
    with pytest.raises(ValueError, match="risk-reducing action must be reduce_only"):
        replace(order, reduce_only=False)


def test_take_profit_protective_builder_uses_take_profit_market() -> None:
    models = import_module("auto_trade.execution.models")
    projection = _projection(0.4)
    approval = replace(
        _management_approval(),
        stop_price=None,
        take_profit_price=105.0,
    )

    order = models.build_protective_order(
        approval,
        projection,
        client_order_id="take-profit-order-1",
    )

    assert order.order_kind is OrderKind.TAKE_PROFIT_MARKET
    assert order.stop_price is None
    assert order.take_profit_price == 105.0


def test_management_intent_identity_includes_action_and_order_kind() -> None:
    models = import_module("auto_trade.execution.models")
    projection = _projection(0.4)
    stop = models.build_protective_order(
        _management_approval(),
        projection,
        client_order_id="protect-identity-stop",
    )
    take_profit = models.build_protective_order(
        replace(
            _management_approval(),
            management_approval_id="management-protect-tp-identity",
            stop_price=None,
            take_profit_price=105.0,
        ),
        projection,
        client_order_id="protect-identity-tp",
    )
    reduce = models.build_reduce_order(
        _management_approval(action=OrderAction.REDUCE),
        projection,
        client_order_id="reduce-identity-market",
        close_reason="manage:test",
    )

    identity = "mgmt:scenario-1:leg1:BTCUSDT:long"
    assert stop.intent_id == f"{identity}:protect:stop_market"
    assert take_profit.intent_id == f"{identity}:protect:take_profit_market"
    assert reduce.intent_id == f"{identity}:reduce:market"
    assert stop.reservation_id == take_profit.reservation_id == reduce.reservation_id


def test_reduce_builder_caps_approval_quantity_by_filled_quantity() -> None:
    models = import_module("auto_trade.execution.models")
    projection = _projection(0.4)
    approval = _management_approval(action=OrderAction.REDUCE)

    order = models.build_reduce_order(
        approval,
        projection,
        client_order_id="reduce-order-1", close_reason="manage:test")

    assert order.action is OrderAction.REDUCE
    assert order.order_kind is OrderKind.MARKET
    assert order.reduce_only
    assert not order.close_position
    assert order.quantity == approval.quantity
    with pytest.raises(ValueError, match="filled quantity"):
        models.build_reduce_order(
            replace(approval, quantity=0.5),
            projection,
            client_order_id="reduce-order-too-large",
            close_reason="manage:test",
        )


def test_management_approval_rejects_risk_increasing_action() -> None:
    ManagementApproval, PositionRef, *_ = _protection_api()

    with pytest.raises(ValueError, match="risk-increasing action"):
        ManagementApproval(
            management_approval_id="management-entry-1",
            position_ref=PositionRef(
                scenario_id="scenario-1",
                leg_id="leg1",
                symbol="BTCUSDT",
                side=Side.LONG,
            ),
            action=OrderAction.ENTRY,
            quantity=1.0,
            close_position=False,
            stop_price=None,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        )

    with pytest.raises(ValueError, match="OrderAction"):
        replace(_management_approval(), action="protect")


def test_entry_builder_still_rejects_protect_reduce() -> None:
    decision, intent = _decision_and_intent()

    for action in (OrderAction.PROTECT, OrderAction.REDUCE):
        with pytest.raises(ValueError, match="position-bound management approval"):
            build_approved_order(
                intent=intent,
                approval=decision.approval,
                action=action,
                order_kind=OrderKind.MARKET,
                client_order_id=f"entry-builder-{action.value}",
                quantity=decision.approval.quantity,
            )


def test_entry_builder_digest_adds_the_point_in_time_cell_key() -> None:
    decision, intent = _decision_and_intent()
    order = build_approved_order(
        intent=intent,
        approval=decision.approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id="legacy-digest-entry",
        quantity=decision.approval.quantity,
    )
    legacy_fields = {
        "approval_id": order.approval_id,
        "reservation_id": order.reservation_id,
        "reservation_version": order.reservation_version,
        "intent_id": order.intent_id,
        "intent_payload_digest": order.intent_payload_digest,
        "decision_id": order.decision_id,
        "scenario_id": order.scenario_id,
        "leg_id": order.leg_id,
        "client_order_id": order.client_order_id,
        "symbol": order.symbol,
        "side": order.side.value,
        "action": order.action.value,
        "order_kind": order.order_kind.value,
        "quantity": order.quantity,
        "reference_price": order.reference_price,
        "limit_price": order.limit_price,
        "stop_price": order.stop_price,
        "notional": order.notional,
        "risk_cash": order.risk_cash,
        "leverage": order.leverage,
        "reduce_only": order.reduce_only,
        "post_only": order.post_only,
        "time_in_force": order.time_in_force,
        "edge_digest": order.edge_digest,
        "feasibility_digest": order.feasibility_digest,
        "portfolio_version": order.portfolio_version,
        "bracket_version": order.bracket_version,
        "health_version": order.health_version,
        "kill_epoch": order.kill_epoch,
        "policy_version": order.policy_version,
        "expires_at": order.expires_at.isoformat(),
        "cell_key": {
            "strategy_id": order.cell_key.strategy_id,
            "regime": order.cell_key.regime,
            "side": order.cell_key.side.value,
            "style": order.cell_key.style,
        },
        "approved_at": order.approved_at.isoformat(),
        "arming_state": order.arming_state,
        "constraint_bindings": order.constraint_bindings,
    }
    encoded = json.dumps(legacy_fields, sort_keys=True, separators=(",", ":"))

    assert order.payload_digest == hashlib.sha256(encoded.encode()).hexdigest()


def test_contract_price_protective_builder_preserves_legacy_payload_digest() -> None:
    models = import_module("auto_trade.execution.models")
    order = models.build_protective_order(
        _management_approval(),
        _projection(0.4),
        client_order_id="legacy-digest-protective",
    )
    legacy_fields = {
        "approval_id": order.approval_id,
        "reservation_id": order.reservation_id,
        "reservation_version": order.reservation_version,
        "intent_id": order.intent_id,
        "intent_payload_digest": order.intent_payload_digest,
        "decision_id": order.decision_id,
        "scenario_id": order.scenario_id,
        "leg_id": order.leg_id,
        "client_order_id": order.client_order_id,
        "symbol": order.symbol,
        "side": order.side.value,
        "action": order.action.value,
        "order_kind": order.order_kind.value,
        "quantity": order.quantity,
        "reference_price": order.reference_price,
        "limit_price": order.limit_price,
        "stop_price": order.stop_price,
        "notional": order.notional,
        "risk_cash": order.risk_cash,
        "leverage": order.leverage,
        "reduce_only": order.reduce_only,
        "post_only": order.post_only,
        "time_in_force": order.time_in_force,
        "edge_digest": order.edge_digest,
        "feasibility_digest": order.feasibility_digest,
        "portfolio_version": order.portfolio_version,
        "bracket_version": order.bracket_version,
        "health_version": order.health_version,
        "kill_epoch": order.kill_epoch,
        "policy_version": order.policy_version,
        "expires_at": order.expires_at.isoformat(),
        "take_profit_price": order.take_profit_price,
        "close_position": order.close_position,
    }
    encoded = json.dumps(legacy_fields, sort_keys=True, separators=(",", ":"))

    legacy_digest = models.legacy_contract_payload_digest(order)
    assert legacy_digest == hashlib.sha256(encoded.encode()).hexdigest()
    assert order.payload_digest != legacy_digest


def test_reduce_builder_rejects_full_position_quantity() -> None:
    models = import_module("auto_trade.execution.models")
    projection = _projection(0.4)
    approval = replace(
        _management_approval(action=OrderAction.REDUCE),
        quantity=projection.cumulative_filled_quantity,
    )

    with pytest.raises(ValueError, match="full close is PROTECT"):
        models.build_reduce_order(
            approval,
            projection,
            client_order_id="reduce-order-full-close", close_reason="manage:test")


def test_reduce_builder_allows_full_flatten_with_close_position() -> None:
    # F2: REDUCE + close_position=True is the immediate full-flatten path — a market
    # reduce_only order sized to the full filled quantity.
    models = import_module("auto_trade.execution.models")
    projection = _projection(0.4)
    flatten = replace(
        _management_approval(action=OrderAction.REDUCE),
        quantity=projection.cumulative_filled_quantity,
        close_position=True,
    )
    order = models.build_reduce_order(
        flatten, projection, client_order_id="flatten-order-1", close_reason="manage:test")
    assert order.action is OrderAction.REDUCE
    assert order.close_position is True
    assert order.order_kind is OrderKind.MARKET
    assert order.reduce_only is True
    assert order.quantity == pytest.approx(projection.cumulative_filled_quantity)


def test_reduce_flatten_quantity_cannot_exceed_filled() -> None:
    models = import_module("auto_trade.execution.models")
    projection = _projection(0.4)
    flatten = replace(
        _management_approval(action=OrderAction.REDUCE),
        quantity=projection.cumulative_filled_quantity + 0.1,
        close_position=True,
    )
    with pytest.raises(ValueError, match="flatten quantity cannot exceed"):
        models.build_reduce_order(flatten, projection, client_order_id="flatten-over", close_reason="manage:test")


def test_protective_stop_must_sit_on_loss_side() -> None:
    models = import_module("auto_trade.execution.models")
    projection = _projection(0.4)  # avg fill 100.0, LONG position

    with pytest.raises(ValueError, match="loss side"):
        models.build_protective_order(
            replace(_management_approval(), stop_price=105.0),
            projection,
            client_order_id="protect-wrong-side-stop",
        )
    with pytest.raises(ValueError, match="gain side"):
        models.build_protective_order(
            replace(_management_approval(), stop_price=None, take_profit_price=95.0),
            projection,
            client_order_id="protect-wrong-side-tp",
        )


def test_protect_order_requires_protective_kind() -> None:
    _, _, build_protective_order, *_ = _protection_api()
    projection = _projection(0.4)
    order = build_protective_order(
        _management_approval(),
        projection,
        client_order_id="protect-order-kind",
    )

    with pytest.raises(ValueError, match="protective order kind"):
        replace(order, order_kind=OrderKind.MARKET)


def test_ack_requires_stop_side_protect_order() -> None:
    models = import_module("auto_trade.execution.models")
    *_, protection_ack_event = _protection_api()
    projection = _projection(0.4)
    tp_only = models.build_protective_order(
        replace(_management_approval(), stop_price=None, take_profit_price=105.0),
        projection,
        client_order_id="take-profit-order-ack",
    )

    with pytest.raises(ValueError, match="stop-side"):
        protection_ack_event(projection, tp_only, source_sequence=2, observed_at=NOW)


def test_ack_credits_plan_time_quantity_not_current_fill() -> None:
    *_, plan_protection, protection_ack_event = _protection_api()
    approval = _management_approval()
    projection = _projection(0.4)
    planned = plan_protection(projection, approval, client_order_id="protect-order-1")
    assert planned is not None

    grown = apply_execution_event(
        projection,
        ExecutionEvent(
            event_id="fill-2",
            client_order_id=projection.client_order_id,
            exchange_order_id="exchange-entry-1",
            status=ExecutionStatus.PARTIALLY_FILLED,
            cumulative_filled_quantity=0.7,
            average_fill_price=100.0,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=2),
        ),
    )
    acked = apply_protection_event(
        grown,
        protection_ack_event(grown, planned, source_sequence=3, observed_at=NOW),
    )

    assert acked.protected_quantity == planned.quantity
    assert acked.protection_debt_quantity > 0.0


def test_management_approval_rejects_bool_quantity() -> None:
    with pytest.raises(ValueError, match="quantity"):
        replace(_management_approval(action=OrderAction.REDUCE), quantity=True)


def test_protective_order_working_type_defaults_and_is_digest_bound() -> None:
    models = import_module("auto_trade.execution.models")
    projection = _projection(0.4)

    order = models.build_protective_order(
        _management_approval(),
        projection,
        client_order_id="protect-working-type-default",
    )

    assert order.working_type is models.WorkingType.CONTRACT_PRICE
    assert {item.value for item in models.WorkingType} == {
        "CONTRACT_PRICE",
        "MARK_PRICE",
    }
    with pytest.raises(ValueError, match="payload digest mismatch"):
        replace(order, working_type=models.WorkingType.MARK_PRICE)


def test_mark_price_protective_order_is_valid_but_invalid_type_is_rejected() -> None:
    models = import_module("auto_trade.execution.models")
    projection = _projection(0.4)

    order = models.build_protective_order(
        _management_approval(),
        projection,
        client_order_id="protect-working-type-mark",
        working_type=models.WorkingType.MARK_PRICE,
    )

    assert order.working_type is models.WorkingType.MARK_PRICE
    with pytest.raises(ValueError, match="working_type"):
        replace(order, working_type="MARK_PRICE")


def test_mark_price_stop_cannot_credit_contract_stream_protection() -> None:
    models = import_module("auto_trade.execution.models")
    *_, protection_ack_event = _protection_api()
    projection = _projection(0.4)
    order = models.build_protective_order(
        _management_approval(),
        projection,
        client_order_id="protect-working-type-mark-ack",
        working_type=models.WorkingType.MARK_PRICE,
    )

    with pytest.raises(ValueError, match="MARK_PRICE.*mark stream"):
        protection_ack_event(projection, order, source_sequence=2, observed_at=NOW)


def test_protection_ack_identity_binds_parent_and_protective_order() -> None:
    models = import_module("auto_trade.execution.models")
    *_, protection_ack_event = _protection_api()
    projection = _projection(0.4)
    first = models.build_protective_order(
        _management_approval(),
        projection,
        client_order_id="protect-ack-identity-a",
    )
    second = models.build_protective_order(
        replace(
            _management_approval(),
            management_approval_id="management-protect-ack-identity-b",
        ),
        projection,
        client_order_id="protect-ack-identity-b",
    )

    assert first.parent_client_order_id == projection.client_order_id
    assert protection_ack_event(
        projection, first, source_sequence=2, observed_at=NOW
    ).event_id != protection_ack_event(
        projection, second, source_sequence=2, observed_at=NOW
    ).event_id
    wrong_parent = _projection(0.4, sequence=3)
    wrong_parent = replace(wrong_parent, client_order_id="different-entry-order")
    with pytest.raises(ValueError, match="parent"):
        protection_ack_event(
            wrong_parent, first, source_sequence=4, observed_at=NOW
        )
    with pytest.raises(ValueError, match="payload digest mismatch"):
        replace(first, parent_client_order_id="tampered-parent-order")


def test_multi_parent_protection_topology_is_deterministic_and_residual_bounded() -> None:
    protection = import_module("auto_trade.execution.protection")

    planned = protection.plan_protection_topology(
        idempotency_key="mng-partial-1",
        residual_quantity=0.75,
        funded_parents=(("entry-b", 0.40), ("entry-a", 0.60)),
    )
    reordered = protection.plan_protection_topology(
        idempotency_key="mng-partial-1",
        residual_quantity=0.75,
        funded_parents=(("entry-a", 0.60), ("entry-b", 0.40)),
    )

    assert planned == reordered
    assert tuple(item.parent_client_order_id for item in planned) == (
        "entry-a",
        "entry-b",
    )
    assert tuple(item.protected_quantity for item in planned) == pytest.approx((0.60, 0.15))
    assert all(item.protective_client_order_id.startswith("mng-protect:mng-partial-1:") for item in planned)

    first_only = protection.plan_protection_topology(
        idempotency_key="mng-partial-1",
        residual_quantity=0.50,
        funded_parents=(("entry-b", 0.40), ("entry-a", 0.60)),
    )
    assert len(first_only) == 1
    assert first_only[0].parent_client_order_id == "entry-a"
    assert first_only[0].protected_quantity == pytest.approx(0.50)


@pytest.mark.parametrize(
    ("parents", "residual", "message"),
    [
        ((("entry-a", 0.6), ("entry-a", 0.4)), 0.5, "unique"),
        ((("entry-a", 0.0),), 0.5, "positive"),
        ((("entry-a", float("nan")),), 0.5, "finite"),
        ((("entry-a", 0.4),), 0.5, "capacity"),
    ],
)
def test_multi_parent_protection_topology_rejects_ambiguous_or_insufficient_inputs(
    parents, residual, message
) -> None:
    protection = import_module("auto_trade.execution.protection")

    with pytest.raises(ValueError, match=message):
        protection.plan_protection_topology(
            idempotency_key="mng-partial-2",
            residual_quantity=residual,
            funded_parents=parents,
        )
