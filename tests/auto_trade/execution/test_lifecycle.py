from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.lifecycle import (
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
    ProtectionEvent,
    apply_execution_event,
    apply_protection_event,
)


NOW = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)


def event(
    event_id: str,
    status: ExecutionStatus,
    cumulative: float,
    *,
    sequence: int,
) -> ExecutionEvent:
    return ExecutionEvent(
        event_id=event_id,
        client_order_id="v3-order-1",
        exchange_order_id="exchange-1",
        status=status,
        cumulative_filled_quantity=cumulative,
        average_fill_price=100.0 if cumulative else None,
        source_sequence=sequence,
        observed_at=NOW + timedelta(seconds=sequence),
    )


def test_ambiguous_submit_is_unknown_and_late_fill_converges_monotonically() -> None:
    projection = ExecutionProjection.new("v3-order-1", requested_quantity=1.0)
    projection = apply_execution_event(
        projection,
        event("e1", ExecutionStatus.UNKNOWN, 0.0, sequence=1),
    )
    assert projection.status is ExecutionStatus.UNKNOWN
    assert not projection.terminal

    projection = apply_execution_event(
        projection,
        event("e2", ExecutionStatus.PARTIALLY_FILLED, 0.4, sequence=2),
    )
    assert projection.cumulative_filled_quantity == 0.4
    assert projection.protection_debt_quantity == 0.4

    projection = apply_execution_event(
        projection,
        event("e3", ExecutionStatus.FILLED, 1.0, sequence=3),
    )
    assert projection.status is ExecutionStatus.FILLED
    assert projection.terminal
    assert projection.cumulative_filled_quantity == 1.0


def test_duplicate_event_is_idempotent_but_sequence_or_fill_regression_is_rejected() -> None:
    projection = ExecutionProjection.new("v3-order-1", requested_quantity=1.0)
    partial = event("e1", ExecutionStatus.PARTIALLY_FILLED, 0.4, sequence=2)
    projection = apply_execution_event(projection, partial)

    assert apply_execution_event(projection, partial) is projection
    with pytest.raises(ValueError, match="source sequence"):
        apply_execution_event(
            projection,
            event("e2", ExecutionStatus.PARTIALLY_FILLED, 0.5, sequence=1),
        )
    with pytest.raises(ValueError, match="cannot regress"):
        apply_execution_event(
            projection,
            event("e3", ExecutionStatus.PARTIALLY_FILLED, 0.3, sequence=3),
        )


def test_protection_debt_must_track_every_fill_delta_before_entry_can_unblock() -> None:
    projection = ExecutionProjection.new("v3-order-1", requested_quantity=1.0)
    projection = apply_execution_event(
        projection,
        event("e1", ExecutionStatus.PARTIALLY_FILLED, 0.4, sequence=1),
    )
    projection = apply_protection_event(
        projection,
        ProtectionEvent(
            event_id="p1",
            client_order_id="v3-order-1",
            protected_quantity=0.4,
            observed_at=NOW + timedelta(seconds=2),
        ),
    )
    assert projection.protection_debt_quantity == 0

    projection = apply_execution_event(
        projection,
        event("e2", ExecutionStatus.FILLED, 1.0, sequence=3),
    )
    assert projection.protection_debt_quantity == 0.6
    with pytest.raises(ValueError, match="cannot exceed filled"):
        apply_protection_event(
            projection,
            ProtectionEvent(
                event_id="p2",
                client_order_id="v3-order-1",
                protected_quantity=1.1,
                observed_at=NOW + timedelta(seconds=4),
            ),
        )


def test_terminal_state_accepts_exact_replay_only() -> None:
    projection = ExecutionProjection.new("v3-order-1", requested_quantity=1.0)
    filled = event("e1", ExecutionStatus.FILLED, 1.0, sequence=1)
    projection = apply_execution_event(projection, filled)

    assert apply_execution_event(projection, filled) is projection
    with pytest.raises(ValueError, match="terminal"):
        apply_execution_event(
            projection,
            event("e2", ExecutionStatus.CANCELED, 1.0, sequence=2),
        )


def test_cancel_then_late_fill_is_adopted_but_status_regression_is_rejected() -> None:
    projection = ExecutionProjection.new("v3-order-1", requested_quantity=1.0)
    projection = apply_execution_event(
        projection, event("e1", ExecutionStatus.CANCELED, 0.0, sequence=1)
    )
    projection = apply_execution_event(
        projection,
        event("e2", ExecutionStatus.PARTIALLY_FILLED, 0.4, sequence=2),
    )
    assert projection.cumulative_filled_quantity == 0.4
    assert projection.protection_debt_quantity == 0.4

    with pytest.raises(ValueError, match="illegal execution transition"):
        apply_execution_event(
            projection,
            event("e3", ExecutionStatus.NEW, 0.4, sequence=3),
        )


def test_protection_loss_is_scoped_to_the_canceled_stop_identity() -> None:
    import auto_trade.execution.lifecycle as lifecycle

    projection = ExecutionProjection.new("v3-order-1", requested_quantity=1.0)
    projection = apply_execution_event(
        projection,
        event("fill-1", ExecutionStatus.PARTIALLY_FILLED, 0.4, sequence=1),
    )
    projection = apply_protection_event(
        projection,
        ProtectionEvent(
            event_id="protect-a-ack",
            client_order_id="v3-order-1",
            protective_client_order_id="protect-a",
            kind=lifecycle.ProtectionEventKind.ACKNOWLEDGED,
            protected_quantity=0.4,
            observed_at=NOW + timedelta(seconds=2),
        ),
    )
    projection = apply_execution_event(
        projection,
        event("fill-2", ExecutionStatus.FILLED, 1.0, sequence=3),
    )
    projection = apply_protection_event(
        projection,
        ProtectionEvent(
            event_id="protect-b-ack",
            client_order_id="v3-order-1",
            protective_client_order_id="protect-b",
            kind=lifecycle.ProtectionEventKind.ACKNOWLEDGED,
            protected_quantity=1.0,
            observed_at=NOW + timedelta(seconds=4),
        ),
    )
    assert projection.protected_quantity == 1.0

    projection = apply_protection_event(
        projection,
        ProtectionEvent(
            event_id="protect-b-lost",
            client_order_id="v3-order-1",
            protective_client_order_id="protect-b",
            kind=lifecycle.ProtectionEventKind.LOST,
            protected_quantity=1.0,
            observed_at=NOW + timedelta(seconds=5),
        ),
    )
    assert projection.protected_quantity == 0.4
    assert projection.protection_debt_quantity == 0.6

    projection = apply_protection_event(
        projection,
        ProtectionEvent(
            event_id="protect-a-lost",
            client_order_id="v3-order-1",
            protective_client_order_id="protect-a",
            kind=lifecycle.ProtectionEventKind.LOST,
            protected_quantity=0.4,
            observed_at=NOW + timedelta(seconds=6),
        ),
    )
    assert projection.protected_quantity == 0.0
    assert projection.protection_debt_quantity == 1.0


def test_lost_stop_identity_is_tombstoned_against_delayed_ack() -> None:
    import auto_trade.execution.lifecycle as lifecycle

    projection = ExecutionProjection.new("v3-order-1", requested_quantity=1.0)
    projection = apply_execution_event(
        projection,
        event("fill-1", ExecutionStatus.FILLED, 1.0, sequence=1),
    )
    ack = ProtectionEvent(
        event_id="protect-a-ack",
        client_order_id="v3-order-1",
        protective_client_order_id="protect-a",
        kind=lifecycle.ProtectionEventKind.ACKNOWLEDGED,
        protected_quantity=1.0,
        observed_at=NOW + timedelta(seconds=2),
    )
    projection = apply_protection_event(projection, ack)
    projection = apply_protection_event(
        projection,
        ProtectionEvent(
            event_id="protect-a-lost",
            client_order_id="v3-order-1",
            protective_client_order_id="protect-a",
            kind=lifecycle.ProtectionEventKind.LOST,
            protected_quantity=1.0,
            observed_at=NOW + timedelta(seconds=3),
        ),
    )

    with pytest.raises(ValueError, match="retired"):
        apply_protection_event(
            projection,
            replace(ack, event_id="protect-a-delayed-ack"),
        )
    assert projection.protection_debt_quantity == 1.0


# LEGACY REPLAY CONTRACT: a feeless ExecutionEvent's payload digest must stay
# byte-for-byte stable. Durable rows persisted before X6/X7 fee economics carry no
# fee keys; a refactor that changes the digest payload (key order, added keys,
# serialisation) would silently break their exactly-once replay. The constant below
# is the CURRENT implementation's digest for the canonical feeless event — a drift
# fails here first instead of corrupting durable replay downstream.
_FEELESS_DIGEST = "810fcc6ba5de0bb75c20d92a0a78919bb148a6996b2ea137e67dfd0e234af294"


def test_feeless_execution_event_digest_is_byte_stable_for_legacy_replay() -> None:
    feeless = ExecutionEvent(
        event_id="digest-contract-event",
        client_order_id="digest-contract-order",
        exchange_order_id="digest-contract-exchange",
        status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=1.0,
        average_fill_price=100.0,
        source_sequence=1,
        observed_at=datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc),
    )
    assert feeless.fee_quote is None and feeless.liquidity_role is None
    assert feeless.digest == _FEELESS_DIGEST

    # Fee keys are appended only when present, so a fee-carrying event necessarily
    # yields a different digest and can never replay onto a feeless durable row.
    fee_carrying = replace(feeless, fee_quote=0.02, liquidity_role="maker")
    assert fee_carrying.digest != _FEELESS_DIGEST
