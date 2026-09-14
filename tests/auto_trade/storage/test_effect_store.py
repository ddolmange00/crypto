from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
from dataclasses import replace
import sqlite3

import pytest

import auto_trade.storage.effect_store as effect_store_module
from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.models import (
    ManagementApproval,
    OrderAction,
    OrderKind,
    PositionRef,
    build_add_approved_order,
    build_approved_order,
    build_protective_order,
)
from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus, ProtectionEvent
from auto_trade.storage.effect_store import (
    EffectState,
    KillReTripConflict,
    ReservationCapExceeded,
    SqliteEffectStore,
)
from auto_trade.storage.capture_receipts import (
    CapturePlane,
    CaptureReceiptIntent,
    read_capture_receipt,
)
from auto_trade.storage.kill import AuthorityVersionStore
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.risk.models import ReservationState, RiskLimits
from tests.auto_trade.execution.test_models_approval import (
    NOW,
    _context,
    _decision_and_intent,
    _order,
)
from tests.auto_trade.execution.test_lifecycle import event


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


def _active_stop(store, order, projection, lease, *, event_available_at=None):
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
            available_at=event_available_at,
        ),
        lease,
    )
    return stop


def _same_group_order_and_reservation(suffix: str, *, quantity_scale: float = 1.0):
    """A same-group entry leg. ``quantity_scale`` sizes the ORDER down (default 1.0 = unchanged)."""
    decision, intent = _decision_and_intent()
    intent = replace(
        intent,
        intent_id=f"entry-{suffix}",
        payload_digest=f"intent-digest-{suffix}",
        leg_id=f"leg-{suffix}",
    )
    reservation = replace(
        decision.reservation,
        reservation_id=f"reservation-{suffix}",
        intent_id=intent.intent_id,
        intent_payload_digest=intent.payload_digest,
    )
    approval = replace(
        decision.approval,
        approval_id=f"approval-{suffix}",
        intent_id=intent.intent_id,
        intent_payload_digest=intent.payload_digest,
        reservation_id=reservation.reservation_id,
        leg_id=intent.leg_id,
    )
    order = build_approved_order(
        intent=intent,
        approval=approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id=f"v3-{suffix}",
        quantity=approval.quantity * quantity_scale,
    )
    return order, reservation


def _halved_leg(suffix: str):
    """A same-group leg sized at HALF the fixture size, with the UNSCALED policy caps (HF-3).

    Exactly what a ``size_multiplier=0.5`` ADD now produces: quantity / notional / risk_cash halved,
    ``group_risk_cap_cash`` (the policy cap the leg was judged against) untouched.
    """
    order, reservation = _same_group_order_and_reservation(suffix, quantity_scale=0.5)
    return order, replace(
        reservation,
        risk_cash=reservation.risk_cash / 2,
        notional=reservation.notional / 2,
        initial_margin=reservation.initial_margin / 2,
    )


def _reservation_state(path, reservation_id: str) -> ReservationState:
    with sqlite3.connect(path) as connection:
        value = connection.execute(
            "SELECT state FROM risk_reservations WHERE reservation_id = ?",
            (reservation_id,),
        ).fetchone()[0]
    return ReservationState(value)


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


def test_execution_trace_preserves_entry_provenance_and_is_pit_bounded(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)

    store.prepare(order, decision.reservation)

    assert store.read_execution_traces(as_of=order.approved_at - timedelta(microseconds=1)) == ()
    known_after_prepare = effect_store_module.datetime.now(effect_store_module.timezone.utc)
    (trace,) = store.read_execution_traces(as_of=known_after_prepare)
    assert trace.client_order_id == order.client_order_id
    assert trace.source_decision_id == order.decision_id
    assert trace.source_intent_id == order.intent_id
    assert trace.source_intent_digest == order.intent_payload_digest
    assert trace.source_approval_id == order.approval_id
    assert trace.source_reservation_id == order.reservation_id
    assert trace.actual_approval_id == order.approval_id
    assert trace.actual_reservation_id == order.reservation_id
    assert trace.action is OrderAction.ENTRY
    assert trace.fill_event_ids == ()
    assert not trace.position_open
    assert trace.state_clock_quality == "pit_complete"
    assert order.approved_at <= trace.prepared_at <= known_after_prepare


def _unsealed_transition_count(path) -> int:
    """Rows still awaiting a visibility seal, read WITHOUT going through a sealing reader.

    Every public read API seals on the way in, so asserting through one cannot tell write-time sealing
    from read-time sealing. This goes straight at the table.
    """
    connection = sqlite3.connect(path)
    try:
        return connection.execute(
            "SELECT COUNT(*) FROM effect_transitions_v1 WHERE visible_at IS NULL"
        ).fetchone()[0]
    finally:
        connection.close()


def _written_at_values(path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return [
            row[0]
            for row in connection.execute(
                "SELECT written_at FROM effect_transitions_v1"
            ).fetchall()
        ]
    finally:
        connection.close()


def test_transition_written_at_follows_the_injected_clock_not_the_wall_clock(
    tmp_path,
) -> None:
    # ``written_at`` used to be a raw ``datetime.now()`` on a @staticmethod that could not reach the
    # injected clock, while ``visible_at`` and the revision writer both followed it. Under a virtual
    # clock (replay) that split every transition row off the dataset timeline: readers filter on
    # ``written_at <= as_of``, so with as_of in dataset-past and written_at at real-now, EVERY row was
    # excluded and ``read_execution_traces`` silently degraded to ``legacy_unverified``.
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    # A clock far in the PAST of the wall clock — the replay shape. Floored at available_at inside the
    # writer, so the observable contract is "same domain as the injected clock", not "exactly it".
    virtual_now = order.approved_at
    store = SqliteEffectStore(path, knowledge_clock=lambda: virtual_now)

    store.prepare(order, decision.reservation)

    stamps = _written_at_values(path)
    assert stamps
    for raw in stamps:
        written_at = effect_store_module.datetime.fromtimestamp(
            float(raw), tz=effect_store_module.timezone.utc
        )
        # EQUALITY, not "far from the wall clock": the writer floors written_at at available_at and
        # here both resolve to the injected instant, so this pins the value itself rather than a
        # distance that a future NOW constant could silently erase.
        assert written_at == virtual_now
        # And never before the event was available (the no-lookahead floor survives).
        assert written_at >= order.approved_at


def test_transitions_are_visible_to_a_virtual_clock_pit_cut(tmp_path) -> None:
    # The consequence that matters: a replay reading at DATASET time can see the rows it wrote. This
    # fails outright when ``written_at`` is stamped from the wall clock.
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    virtual_now = order.approved_at
    store = SqliteEffectStore(path, knowledge_clock=lambda: virtual_now)

    store.prepare(order, decision.reservation)

    transitions = store.read_effect_transitions(as_of=virtual_now)
    assert {(item.entity_kind, item.to_state) for item in transitions} == {
        ("approval", EffectState.READY.value),
        ("effect", EffectState.READY.value),
        ("execution_projection", ExecutionStatus.PREPARED.value),
        ("reservation", ReservationState.RESERVED.value),
    }


def test_execution_trace_is_pit_complete_under_a_virtual_clock(tmp_path) -> None:
    # THE consequence this unification exists for. ``read_execution_traces`` marks a trace
    # ``pit_complete`` only when the required transition rows are visible at the cut; otherwise it
    # silently reports ``legacy_unverified``. With ``written_at`` (and ``prepared_at``) on the wall
    # clock, a replay reading at DATASET time excluded every transition row, so the audit could never
    # prove a decision's state clocks — it degraded without saying why. On the injected timeline the
    # trace proves itself.
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    virtual_now = order.approved_at
    store = SqliteEffectStore(path, knowledge_clock=lambda: virtual_now)

    store.prepare(order, decision.reservation)

    (trace,) = store.read_execution_traces(as_of=virtual_now)
    assert trace.client_order_id == order.client_order_id
    assert trace.state_clock_quality == "pit_complete"


def test_write_paths_seal_visibility_at_commit_without_any_read(tmp_path) -> None:
    # THE contract behind ``_seal_after_commit`` (2026-08-10). Sealing used to happen only inside the
    # READ path, which made ``visible_at >= as_of`` structural: the caller reads its clock to build
    # ``as_of``, then the read seals with a clock read AFTERWARDS, so a reader could never see the rows
    # it had just sealed (one clock tick was enough to blank the result). Every write now seals at its
    # own COMMIT, leaving the read-path seal as the crash fallback its docstring always claimed.
    #
    # This asserts through raw SQL on purpose: any public read API seals on the way in, so an assertion
    # made through one passes whether the write sealed or not — which is exactly why the pre-existing
    # seal test (fixed ``knowledge_clock``) could not lock this.
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)

    store.prepare(order, decision.reservation)

    assert _unsealed_transition_count(path) == 0


def test_terminalization_sweeps_seal_visibility_at_commit(tmp_path) -> None:
    # §3-K: the class is "every write path that touches a sealed table", not "the one that showed up in
    # a failing test". The terminalization sweeps write operational transitions through a different
    # helper than ``prepare`` does, and they run on the calibration tick, so an unsealed sweep would
    # keep re-introducing the blind window the write-time seal exists to close.
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)

    store.terminalize_settled_orders()
    store.terminalize_unknown_orders()

    assert _unsealed_transition_count(path) == 0


def test_effect_transitions_preserve_event_available_and_physical_write_clocks(tmp_path) -> None:
    order, decision = _order()
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3")
    store.prepare(order, decision.reservation)
    known_after_prepare = effect_store_module.datetime.now(effect_store_module.timezone.utc)

    transitions = store.read_effect_transitions(as_of=known_after_prepare)
    assert {(item.entity_kind, item.to_state) for item in transitions} == {
        ("approval", EffectState.READY.value),
        ("effect", EffectState.READY.value),
        ("execution_projection", ExecutionStatus.PREPARED.value),
        ("reservation", ReservationState.RESERVED.value),
    }
    assert all(item.event_observed_at == order.approved_at for item in transitions)
    assert all(
        item.event_observed_at <= item.available_at <= item.written_at <= known_after_prepare
        for item in transitions
    )
    first_available = min(item.available_at for item in transitions)
    assert store.read_effect_transitions(
        as_of=first_available - timedelta(microseconds=1)
    ) == ()


def test_effect_transition_is_hidden_until_the_post_commit_visibility_seal(tmp_path) -> None:
    order, decision = _order()
    visible_at = effect_store_module.datetime.now(effect_store_module.timezone.utc) + timedelta(
        minutes=10
    )
    store = SqliteEffectStore(
        tmp_path / "runtime.sqlite3", knowledge_clock=lambda: visible_at
    )
    store.prepare(order, decision.reservation)

    assert store.read_effect_transitions(
        as_of=visible_at - timedelta(microseconds=1)
    ) == ()
    transitions = store.read_effect_transitions(as_of=visible_at)
    assert transitions
    assert all(item.visible_at == visible_at for item in transitions)


def test_execution_and_fill_capture_receipts_commit_with_the_source_rows(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "capture-test", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).state is EffectState.CLAIMED
    fill_event = ExecutionEvent(
        event_id="fill-with-capture",
        client_order_id=order.client_order_id,
        exchange_order_id="shadow-fill-with-capture",
        status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=order.quantity,
        average_fill_price=order.reference_price,
        source_sequence=1,
        observed_at=NOW + timedelta(seconds=2),
        available_at=NOW + timedelta(seconds=3),
    )
    expectations = tuple(
        CaptureReceiptIntent(
            attempt_id=f"attempt-{plane.value}",
            plane=plane,
            source_store="runtime-effect",
            scope_key=fill_event.event_id,
            expected=1,
            expectation_digest=f"expected-{plane.value}",
        )
        for plane in (CapturePlane.EFFECT, CapturePlane.FILL)
    )

    store.record_execution(fill_event, lease, capture_expectations=expectations)

    effect_receipt = read_capture_receipt(path, "attempt-effect")
    fill_receipt = read_capture_receipt(path, "attempt-fill")
    assert effect_receipt is not None and effect_receipt.written == 1
    assert effect_receipt.source_digest == fill_event.digest
    assert fill_receipt is not None and fill_receipt.written == 1
    assert fill_receipt.source_digest != fill_event.digest


def test_post_risk_disposition_is_append_only_and_pit_bounded(tmp_path) -> None:
    order, _decision = _order()
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3")
    available_at = order.approved_at + timedelta(seconds=2)

    assert store.record_post_risk_disposition(
        order, reason="reservation_contention", available_at=available_at
    )
    assert not store.record_post_risk_disposition(
        order, reason="reservation_contention", available_at=available_at
    )
    assert store.read_post_risk_dispositions(
        as_of=available_at - timedelta(microseconds=1)
    ) == ()
    (record,) = store.read_post_risk_dispositions(as_of=available_at)
    assert record.decision_id == order.decision_id
    assert record.reason == "reservation_contention"


def test_prepare_crash_reaper_releases_expired_unclaimed_cap_exclusively(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    blocked_order, blocked_reservation = _same_group_order_and_reservation("blocked")
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)

    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT expires_at FROM risk_reservations WHERE reservation_id = ?",
            (decision.reservation.reservation_id,),
        ).fetchone() == (decision.reservation.expires_at.isoformat(),)
    with pytest.raises(ApprovalConflict, match="group risk cap"):
        store.prepare(blocked_order, blocked_reservation)

    restarted = SqliteEffectStore(path)
    assert restarted.reap_expired_reservations(decision.reservation.expires_at) == 0
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RESERVED
    )
    assert restarted.reap_expired_reservations(
        decision.reservation.expires_at + timedelta(microseconds=1)
    ) == 1
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )

    prepared = restarted.prepare(blocked_order, blocked_reservation)

    assert prepared.acquired
    assert prepared.state is EffectState.READY


def test_resolving_expired_ready_add_atomically_releases_old_reservation(tmp_path) -> None:
    """A retry ID cannot become visible while its predecessor still consumes risk capacity."""
    path = tmp_path / "expired-ready-add.sqlite3"
    decision, intent = _decision_and_intent()
    logical_client_order_id = "mng-add:logical-rung-1"
    order = build_add_approved_order(
        approval=decision.approval,
        decision_id=intent.decision_id,
        scenario_id=intent.scenario_id,
        cell_key=intent.cell_key,
        client_order_id=logical_client_order_id,
        quantity=decision.approval.quantity,
    )
    store = SqliteEffectStore(path)
    store.prepare(
        order,
        decision.reservation,
        planned_add_leg_id="add-leg-2",
    )
    assert store.outbox_state(logical_client_order_id) is EffectState.READY
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RESERVED
    )
    assert store.resolve_add_attempt_client_order_id(
        logical_client_order_id,
        decision.reservation.expires_at,
    ) == logical_client_order_id
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RESERVED
    )

    # Two manage workers racing after expiry must observe one serialized release and the SAME retry
    # identity; neither may expose attempt-2 or leave the predecessor consuming cap.
    retry_at = decision.reservation.expires_at + timedelta(microseconds=1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        retry_client_order_ids = tuple(
            pool.map(
                lambda _: SqliteEffectStore(path).resolve_add_attempt_client_order_id(
                    logical_client_order_id,
                    retry_at,
                ),
                range(2),
            )
        )

    assert retry_client_order_ids == (
        f"{logical_client_order_id}:attempt-1",
        f"{logical_client_order_id}:attempt-1",
    )
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )
    assert store.read_active_reservations() == ()
    retry_order, retry_reservation = _same_group_order_and_reservation("after-add-release")
    assert store.prepare(retry_order, retry_reservation).acquired


def test_ready_add_with_missing_expiry_never_mints_a_retry(tmp_path) -> None:
    """Corrupt legacy expiry evidence stays on the same fail-closed attempt and keeps its cap."""
    path = tmp_path / "missing-expiry-add.sqlite3"
    decision, intent = _decision_and_intent()
    logical_client_order_id = "mng-add:missing-expiry-rung"
    order = build_add_approved_order(
        approval=decision.approval,
        decision_id=intent.decision_id,
        scenario_id=intent.scenario_id,
        cell_key=intent.cell_key,
        client_order_id=logical_client_order_id,
        quantity=decision.approval.quantity,
    )
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation, planned_add_leg_id="add-leg-2")
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE risk_reservations SET expires_at = NULL WHERE reservation_id = ?",
            (decision.reservation.reservation_id,),
        )

    assert store.resolve_add_attempt_client_order_id(
        logical_client_order_id,
        decision.reservation.expires_at + timedelta(days=1),
    ) == logical_client_order_id
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RESERVED
    )
    with pytest.raises(ValueError, match="missing durable expiry evidence"):
        store.read_active_reservations()


def test_claimed_and_filled_add_attempts_never_advance_retry_identity(tmp_path) -> None:
    path = tmp_path / "claimed-filled-add.sqlite3"
    decision, intent = _decision_and_intent()
    logical_client_order_id = "mng-add:claimed-filled-rung"
    order = build_add_approved_order(
        approval=decision.approval,
        decision_id=intent.decision_id,
        scenario_id=intent.scenario_id,
        cell_key=intent.cell_key,
        client_order_id=logical_client_order_id,
        quantity=decision.approval.quantity,
    )
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation, planned_add_leg_id="add-leg-2")
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "add-resolver-test", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).state is EffectState.CLAIMED
    assert store.resolve_add_attempt_client_order_id(
        logical_client_order_id,
        decision.reservation.expires_at + timedelta(days=1),
    ) == logical_client_order_id

    store.record_execution(
        ExecutionEvent(
            event_id="filled-claimed-add",
            client_order_id=logical_client_order_id,
            exchange_order_id="shadow-filled-claimed-add",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )
    assert store.resolve_add_attempt_client_order_id(
        logical_client_order_id,
        decision.reservation.expires_at + timedelta(days=1),
    ) == logical_client_order_id


def test_legacy_null_expiry_is_migrated_as_never_expiring_and_not_reaped(tmp_path) -> None:
    path = tmp_path / "legacy-null-expiry.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE risk_reservations (
                reservation_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
                group_id TEXT NOT NULL, group_risk_cap_cash REAL NOT NULL,
                portfolio_risk_cap_cash REAL NOT NULL,
                cluster_risk_cap_cash REAL NOT NULL,
                portfolio_margin_cap_cash REAL NOT NULL, intent_id TEXT NOT NULL,
                intent_payload_digest TEXT NOT NULL, symbol TEXT NOT NULL,
                side TEXT NOT NULL, correlation_cluster TEXT NOT NULL,
                risk_cash REAL NOT NULL, notional REAL NOT NULL,
                initial_margin REAL NOT NULL, state TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO risk_reservations VALUES "
            "('legacy-reservation', 1, 'legacy-group', 10.0, 10.0, 10.0, 10.0, "
            "'legacy-intent', 'legacy-digest', 'BTCUSDT', 'long', 'btc-beta', "
            "1.0, 10.0, 1.0, 'reserved')"
        )
    store = SqliteEffectStore(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO effect_approvals VALUES (?, ?, ?, ?, ?, ?)",
            (
                "legacy-approval",
                "legacy-order",
                "legacy-payload",
                "legacy-reservation",
                EffectState.READY.value,
                "ready",
            ),
        )
        connection.execute(
            """
            INSERT INTO effect_outbox (
                effect_id, approval_id, client_order_id, payload_digest,
                state, owner_fencing_token, claimed_at, action, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy-effect",
                "legacy-approval",
                "legacy-order",
                "legacy-payload",
                EffectState.READY.value,
                None,
                None,
                OrderAction.ENTRY.value,
                "ready",
            ),
        )

    assert store.reap_expired_reservations(NOW + timedelta(days=3650)) == 0
    with sqlite3.connect(path) as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(risk_reservations)")
        }
        row = connection.execute(
            "SELECT expires_at, state FROM risk_reservations "
            "WHERE reservation_id = 'legacy-reservation'"
        ).fetchone()
    assert "expires_at" in columns
    assert row == (None, ReservationState.RESERVED.value)


def test_reaper_releases_expired_claimed_but_unfilled_orphan_reservation(tmp_path) -> None:
    # A crash between the claim commit and the fill leaves a CLAIMED-but-unfilled effect.
    # If downtime outran the intent TTL, reap_intents pruned the intent, so no tick can
    # resume the fill: the RESERVED cap would leak forever. The reaper now releases it
    # (a resume of an expired reservation would be a forbidden late fill).
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired

    # Not yet expired: the reservation may still resume-fill, so it is left RESERVED.
    assert store.reap_expired_reservations(decision.reservation.expires_at) == 0
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RESERVED
    )
    # Past expiry: the claimed orphan's reservation is released (no leak).
    assert store.reap_expired_reservations(
        decision.reservation.expires_at + timedelta(seconds=1)
    ) == 1
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )
    # Idempotent: a second reap does not double-release.
    assert store.reap_expired_reservations(
        decision.reservation.expires_at + timedelta(seconds=2)
    ) == 0


def test_a_hazard_shrunken_leg_must_not_persist_a_shrunken_group_cap(tmp_path) -> None:
    """HF-3 S2-3 round trip: ``prepare`` folds group caps with ``MIN(...)`` over the ACTIVE rows.

    Both halves below persist the SAME hazard-shrunken leg (risk_cash 45 instead of 90). The only
    difference is the ``group_risk_cap_cash`` the row carries — and that alone decides whether the
    scenario's NEXT (calm) rung is admissible. Writing a hazard-scaled cap silently converts a size
    dial into a ``ReservationCapExceeded`` refusal of a later leg, attributed to nothing.
    """
    shrunken_order, shrunken_reservation = _halved_leg("hazard")
    sibling_order, sibling_reservation = _halved_leg("sibling")

    poisoned = SqliteEffectStore(tmp_path / "poisoned.sqlite3")
    poisoned.prepare(
        shrunken_order, replace(shrunken_reservation, group_risk_cap_cash=50.0)
    )
    with pytest.raises(ApprovalConflict, match="group risk cap"):
        poisoned.prepare(sibling_order, sibling_reservation)

    # What 06 writes now: the leg is shrunken, the POLICY cap it was judged against is not.
    honest = SqliteEffectStore(tmp_path / "honest.sqlite3")
    honest.prepare(shrunken_order, shrunken_reservation)
    honest.prepare(sibling_order, sibling_reservation)
    assert honest.counts()["reservations"] == 2


# ── 공유 자본 (S04): 두 심볼은 한 원장 위에서 같은 예산을 쓴다 ─────────────────────
def test_two_symbols_share_one_portfolio_risk_budget_in_the_reservation_ledger(
    tmp_path,
) -> None:
    """BTC 예약이 선 뒤 ETH 예약은 **같은** 포트폴리오 예산에서 판정된다(합산 초과 = 거절).

    다중 심볼 리플레이(S04)의 자본 경합은 여기서 결판난다: ``prepare`` 의 포트폴리오 합산은
    ``WHERE state NOT IN (released, consumed)`` 뿐 **심볼 필터가 없고**, 검사와 INSERT 가
    ``BEGIN IMMEDIATE`` 한 트랜잭션 안에 있다(TOCTOU 없음). 심볼별 독립 계좌를 사후 합산하는
    백테스트로는 이 거절이 절대 관측되지 않는다 — 그 설계가 금지된 이유다.
    """
    # per-trade 상한은 포트폴리오 상한을 넘을 수 없다(RiskLimits 불변식) — 함께 내린다.
    tight = RiskLimits(max_trade_risk_fraction=0.015, max_portfolio_heat_fraction=0.015)  # 예산 150 < 두 예약 합 180
    btc_order, btc_decision = _order(limits=tight)
    eth_order, eth_decision = _order(symbol="ETHUSDT", limits=tight)
    assert btc_order.symbol != eth_order.symbol
    assert btc_decision.reservation.risk_cash + eth_decision.reservation.risk_cash > (
        eth_decision.reservation.portfolio_risk_cap_cash
    )

    store = SqliteEffectStore(tmp_path / "shared.sqlite3")
    assert store.prepare(btc_order, btc_decision.reservation).acquired
    with pytest.raises(ReservationCapExceeded, match="portfolio risk cap"):
        store.prepare(eth_order, eth_decision.reservation)
    assert store.counts()["reservations"] == 1  # 두 번째 예약은 원장에 서지 않는다

    # 예산을 넓히면 둘 다 선다 — 위 거절이 '심볼이 달라서'가 아니라 '예산이 하나여서'임을 증명.
    wide = SqliteEffectStore(tmp_path / "wide.sqlite3")
    wide_btc_order, wide_btc = _order()
    wide_eth_order, wide_eth = _order(symbol="ETHUSDT")
    assert wide.prepare(wide_btc_order, wide_btc.reservation).acquired
    assert wide.prepare(wide_eth_order, wide_eth.reservation).acquired
    assert wide.counts()["reservations"] == 2


def test_two_symbols_share_one_cluster_risk_budget_in_the_reservation_ledger(
    tmp_path,
) -> None:
    """포트폴리오 예산이 남아도 **같은 상관 클러스터**의 두 심볼은 클러스터 예산을 나눠 쓴다.

    라이브의 BTC·ETH 는 한 클러스터(``bootstrap`` crypto-majors)이므로 이 축이 실제로 물린다.
    """
    tight = RiskLimits(max_trade_risk_fraction=0.015, max_cluster_heat_fraction=0.015)  # 클러스터 예산 150 < 합 180
    btc_order, btc_decision = _order(limits=tight)
    eth_order, eth_decision = _order(symbol="ETHUSDT", limits=tight)
    assert (
        btc_decision.reservation.correlation_cluster
        == eth_decision.reservation.correlation_cluster
    )

    store = SqliteEffectStore(tmp_path / "cluster.sqlite3")
    assert store.prepare(btc_order, btc_decision.reservation).acquired
    with pytest.raises(ReservationCapExceeded, match="cluster risk cap"):
        store.prepare(eth_order, eth_decision.reservation)


def _claimed_entry(tmp_path):
    path = tmp_path / "resume.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    authority = _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired
    return path, store, order, decision, lease, authority


def test_resume_entry_or_abandon_allows_a_live_claimed_entry(tmp_path) -> None:
    # A same-window resume with kill clear and reservation live may still fill: None.
    path, store, order, decision, lease, _ = _claimed_entry(tmp_path)
    assert (
        store.resume_entry_or_abandon(
            order.client_order_id, NOW + timedelta(seconds=1), lease
        )
        is None
    )
    assert store.outbox_state(order.client_order_id) is EffectState.CLAIMED
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RESERVED
    )


def test_resume_entry_or_abandon_denies_and_releases_an_expired_reservation(
    tmp_path,
) -> None:
    """The fill-time gate owns expiry even when the periodic reaper has not run yet."""
    path, store, order, decision, lease, _ = _claimed_entry(tmp_path)

    reason = store.resume_entry_or_abandon(
        order.client_order_id,
        decision.reservation.expires_at + timedelta(seconds=1),
        lease,
    )

    assert reason == "reservation_expired"
    assert store.outbox_state(order.client_order_id) is EffectState.DENIED
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )
    telemetry = store.read_binding_telemetry()
    assert telemetry[-1].decision == "deny"
    assert telemetry[-1].reasons == ("reservation_expired",)
    assert telemetry[-1].observed_at == decision.reservation.expires_at + timedelta(
        seconds=1
    )
    known_after_abandon = effect_store_module.datetime.now(effect_store_module.timezone.utc)
    transitions = store.read_effect_transitions(as_of=known_after_abandon)
    assert (
        "effect",
        EffectState.CLAIMED.value,
        EffectState.DENIED.value,
    ) in {
        (item.entity_kind, item.from_state, item.to_state)
        for item in transitions
        if item.client_order_id == order.client_order_id
    }
    assert (
        "reservation",
        ReservationState.RESERVED.value,
        ReservationState.RELEASED.value,
    ) in {
        (item.entity_kind, item.from_state, item.to_state)
        for item in transitions
        if item.client_order_id == order.client_order_id
    }


def test_resume_entry_or_abandon_denies_and_releases_on_kill(tmp_path) -> None:
    # 정책3: a kill tripped during downtime blocks the resume fill (a fresh simulation,
    # not an in-flight order) — the claimed entry is denied and its reservation released.
    path, store, order, decision, lease, authority = _claimed_entry(tmp_path)
    authority.trip("kill during downtime")

    reason = store.resume_entry_or_abandon(
        order.client_order_id, NOW + timedelta(seconds=1), lease
    )

    assert reason == "kill_entries"
    assert store.outbox_state(order.client_order_id) is EffectState.DENIED
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )
    # Idempotent: the DENIED effect is no longer a live claim to abandon.
    assert (
        store.resume_entry_or_abandon(
            order.client_order_id, NOW + timedelta(seconds=2), lease
        )
        is None
    )


def test_resume_entry_or_abandon_denies_on_released_reservation(tmp_path) -> None:
    # A late resume is forbidden: once the reaper released the reservation (window lapsed),
    # the claimed entry is denied rather than resume-filled against a released cap.
    path, store, order, decision, lease, _ = _claimed_entry(tmp_path)
    assert store.reap_expired_reservations(
        decision.reservation.expires_at + timedelta(seconds=1)
    ) == 1

    reason = store.resume_entry_or_abandon(
        order.client_order_id, decision.reservation.expires_at + timedelta(seconds=2), lease
    )

    assert reason == "reservation_released"
    assert store.outbox_state(order.client_order_id) is EffectState.DENIED


def test_resume_entry_or_abandon_forced_reason_denies_only_unfilled_claim(tmp_path) -> None:
    path, store, order, decision, lease, _ = _claimed_entry(tmp_path)

    reason = store.resume_entry_or_abandon(
        order.client_order_id,
        NOW + timedelta(seconds=1),
        lease,
        forced_reason="target_reward_under_fee_floor_at_fill",
    )

    assert reason == "target_reward_under_fee_floor_at_fill"
    assert store.outbox_state(order.client_order_id) is EffectState.DENIED
    assert store.read_projection(order.client_order_id).status is ExecutionStatus.PREPARED
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )
    telemetry = store.read_binding_telemetry()
    assert telemetry[-1].decision == "deny"
    assert telemetry[-1].reasons == ("target_reward_under_fee_floor_at_fill",)


def test_forced_post_intent_veto_also_seals_unclaimed_ready_prepare(tmp_path) -> None:
    """Crash-after-prepare cannot leave an invalidated READY reservation live until TTL."""
    path = tmp_path / "ready-forced-veto.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )

    reason = store.resume_entry_or_abandon(
        order.client_order_id,
        NOW + timedelta(seconds=1),
        lease,
        forced_reason="intent_invalidated",
    )

    assert reason == "intent_invalidated"
    assert store.outbox_state(order.client_order_id) is EffectState.DENIED
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )


def test_resume_entry_or_abandon_rejects_a_non_risk_increasing_effect(tmp_path) -> None:
    path, store, order, decision, lease, _ = _claimed_entry(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE effect_outbox SET action = ? WHERE client_order_id = ?",
            (OrderAction.REDUCE.value, order.client_order_id),
        )

    with pytest.raises(ApprovalConflict, match="risk-increasing"):
        store.resume_entry_or_abandon(
            order.client_order_id,
            NOW + timedelta(seconds=1),
            lease,
            forced_reason="target_reward_under_fee_floor_at_fill",
        )

    assert store.outbox_state(order.client_order_id) is EffectState.CLAIMED
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RESERVED
    )


def test_resume_entry_or_abandon_cannot_rewrite_an_already_filled_claim(tmp_path) -> None:
    path, store, order, decision, lease, _ = _claimed_entry(tmp_path)
    store.record_execution(
        ExecutionEvent(
            event_id="filled-before-forced-abandon",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-filled-before-forced-abandon",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=1),
        ),
        lease,
    )

    with pytest.raises(ApprovalConflict, match="claimed and unfilled"):
        store.resume_entry_or_abandon(
            order.client_order_id,
            NOW + timedelta(seconds=2),
            lease,
            forced_reason="target_reward_under_fee_floor_at_fill",
        )

    assert store.outbox_state(order.client_order_id) is EffectState.CLAIMED
    assert store.read_projection(order.client_order_id).status is ExecutionStatus.FILLED
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.CONSUMED
    )


def _regress_reservation_to_reserved(path, reservation_id: str) -> None:
    """Simulate a pre-I3b-a database whose durable row missed the transition."""

    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE risk_reservations SET state = ? WHERE reservation_id = ?",
            (ReservationState.RESERVED.value, reservation_id),
        )


def test_initialize_migration_releases_stale_denied_reservation(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    authority = _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    authority.trip("manual trip")
    assert store.claim(order, _context(decision), lease).state is EffectState.DENIED
    _regress_reservation_to_reserved(path, decision.reservation.reservation_id)

    SqliteEffectStore(path)

    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )


def test_entry_fill_with_null_claim_epoch_fails_closed(tmp_path) -> None:
    # An ENTRY reaching a fill with NULL kill_epoch never passed the claim gate (a direct
    # prepare->record bypass of the durable kill CAS). On the V3 greenfield schema kill_epoch
    # exists from table creation, so a NULL here is a bypass — fail closed (정책3), not skip.
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired
    # Simulate the bypass: strip the claim-time epoch the claim CAS wrote.
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE effect_outbox SET kill_epoch = NULL WHERE client_order_id = ?",
            (order.client_order_id,),
        )

    with pytest.raises(KillReTripConflict):
        store.record_execution(
            ExecutionEvent(
                event_id="filled-entry-null-epoch",
                client_order_id=order.client_order_id,
                exchange_order_id="exchange-entry",
                status=ExecutionStatus.FILLED,
                cumulative_filled_quantity=order.quantity,
                average_fill_price=order.reference_price,
                source_sequence=1,
                observed_at=NOW + timedelta(seconds=2),
            ),
            lease,
        )


def test_initialize_migration_consumes_stale_filled_reservation(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired
    store.record_execution(
        ExecutionEvent(
            event_id="filled-entry",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-entry",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )
    _regress_reservation_to_reserved(path, decision.reservation.reservation_id)

    SqliteEffectStore(path)

    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.CONSUMED
    )


@pytest.mark.parametrize(
    "status",
    (
        ExecutionStatus.CANCELED,
        ExecutionStatus.REJECTED,
        ExecutionStatus.EXPIRED,
    ),
)
def test_initialize_migration_moves_stale_zero_fill_reservation_to_release_pending(
    tmp_path, status
) -> None:
    path = tmp_path / f"runtime-{status.value}.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired
    store.record_execution(
        ExecutionEvent(
            event_id=f"zero-fill-{status.value}",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-entry",
            status=status,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )
    _regress_reservation_to_reserved(path, decision.reservation.reservation_id)

    SqliteEffectStore(path)

    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASE_PENDING
    )


def _stop_with_parent(tmp_path):
    """A filled parent entry + one live (NEW) protective stop — the sweep fixture."""
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired
    parent = store.record_execution(
        ExecutionEvent(
            event_id="filled-parent",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-parent",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=1),
        ),
        lease,
    )
    stop = _active_stop(store, order, parent, lease)
    return store, stop, lease


def test_execution_trace_protection_topology_is_reconstructed_at_the_pit_cut(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired
    parent = store.record_execution(
        ExecutionEvent(
            event_id="pit-parent-fill",
            client_order_id=order.client_order_id,
            exchange_order_id="pit-parent-exchange",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=1),
        ),
        lease,
    )
    known = effect_store_module.datetime.now(effect_store_module.timezone.utc)
    stop_available = known + timedelta(hours=1)
    stop = _active_stop(
        store, order, parent, lease, event_available_at=stop_available
    )
    before_stop = known + timedelta(minutes=30)
    after_stop = known + timedelta(hours=2)

    before = {
        trace.client_order_id: trace
        for trace in store.read_execution_traces(as_of=before_stop)
    }
    after = {
        trace.client_order_id: trace
        for trace in store.read_execution_traces(as_of=after_stop)
    }
    assert before[order.client_order_id].active_protection_quantities == ()
    assert after[order.client_order_id].active_protection_quantities == (
        (stop.client_order_id, stop.quantity),
    )


def test_settled_order_sweep_leaves_a_live_resting_stop_untouched(tmp_path) -> None:
    """THE SAFETY LOCK: a still-working (NEW) protective stop must never be terminalized."""
    store, stop, _lease = _stop_with_parent(tmp_path)

    assert store.terminalize_settled_orders() == 0
    assert store.outbox_state(stop.client_order_id) is EffectState.READY


def test_settled_order_sweep_terminalizes_a_canceled_stop(tmp_path) -> None:
    """The leak this closes: a superseded (CANCELED) stop's outbox row stayed READY forever."""
    store, stop, lease = _stop_with_parent(tmp_path)
    store.record_execution(
        ExecutionEvent(
            event_id=f"canceled:{stop.client_order_id}",
            client_order_id=stop.client_order_id,
            exchange_order_id=f"exchange:{stop.client_order_id}",
            status=ExecutionStatus.CANCELED,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=3),
        ),
        lease,
    )
    assert store.outbox_state(stop.client_order_id) is EffectState.READY  # the leak, pre-sweep

    assert store.terminalize_settled_orders() == 1
    assert store.outbox_state(stop.client_order_id) is EffectState.TERMINAL
    transitions = store.read_effect_transitions(
        as_of=effect_store_module.datetime.now(effect_store_module.timezone.utc)
    )
    assert (
        "effect",
        EffectState.READY.value,
        EffectState.TERMINAL.value,
    ) in {
        (item.entity_kind, item.from_state, item.to_state)
        for item in transitions
        if item.client_order_id == stop.client_order_id
    }
    # Idempotent: a second sweep finds nothing.
    assert store.terminalize_settled_orders() == 0


def test_settled_order_sweep_never_touches_a_reservation_owning_entry(tmp_path) -> None:
    """§3-J LOCK: only PROTECT rows are swept. An ENTRY row owns a reservation whose release
    (``reap_expired_reservations``) joins on outbox state READY/CLAIMED — terminalizing it would
    strand the reserved cap, so the sweep must never consider it regardless of projection status."""
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)  # ENTRY -> READY outbox + RESERVED reservation
    _ready_authority(store, order)

    assert store.terminalize_settled_orders() == 0
    assert store.outbox_state(order.client_order_id) is EffectState.READY


def test_initialize_migration_rerun_is_idempotent_and_skips_management_rows(
    tmp_path,
) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired
    parent = store.record_execution(
        ExecutionEvent(
            event_id="filled-parent",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-parent",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=1),
        ),
        lease,
    )
    stop = _active_stop(store, order, parent, lease)
    _regress_reservation_to_reserved(path, decision.reservation.reservation_id)

    SqliteEffectStore(path)

    def _snapshot():
        with sqlite3.connect(path) as connection:
            reservations = connection.execute(
                "SELECT * FROM risk_reservations ORDER BY reservation_id"
            ).fetchall()
            approvals = connection.execute(
                "SELECT approval_id, reservation_id, state "
                "FROM effect_approvals ORDER BY approval_id"
            ).fetchall()
        return reservations, approvals

    first = _snapshot()
    _, approvals = first
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT reservation_id, state FROM risk_reservations"
        ).fetchall() == [
            (decision.reservation.reservation_id, ReservationState.CONSUMED.value)
        ]
    management = [row for row in approvals if row[0] == f"stop-approval:{order.client_order_id}"]
    assert management == [
        (f"stop-approval:{order.client_order_id}", None, EffectState.READY.value)
    ]

    SqliteEffectStore(path)

    assert _snapshot() == first


def test_fill_after_reaper_release_fails_closed_and_rolls_back(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    # Claim (writing the claim-time kill epoch) so the late fill reaches the reservation
    # guard rather than the NULL-epoch fail-closed; then reap the CLAIMED-but-unfilled
    # reservation before the fill — the exact "resume of a reaped claim" the guard defends.
    assert store.claim(order, _context(decision), lease).acquired
    assert store.reap_expired_reservations(
        decision.reservation.expires_at + timedelta(seconds=1)
    ) == 1
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )

    with pytest.raises(
        effect_store_module.ReleasedReservationConflict, match="released reservation"
    ):
        store.record_execution(
            ExecutionEvent(
                event_id="fill-after-reap",
                client_order_id=order.client_order_id,
                exchange_order_id="exchange-entry",
                status=ExecutionStatus.FILLED,
                cumulative_filled_quantity=order.quantity,
                average_fill_price=order.reference_price,
                source_sequence=1,
                observed_at=NOW + timedelta(seconds=2),
            ),
            lease,
        )

    projection = store.read_projection(order.client_order_id)
    assert projection.status is ExecutionStatus.PREPARED
    assert projection.cumulative_filled_quantity == 0.0
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM execution_events"
        ).fetchone() == (0,)
        assert connection.execute(
            "SELECT COUNT(*) FROM shadow_account_fills"
        ).fetchone() == (0,)
        assert connection.execute(
            "SELECT COUNT(*) FROM shadow_account_positions"
        ).fetchone() == (0,)
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASED
    )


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


def _enrollment_qa_spec(order):
    from auto_trade.execution.passive_measurement import PassiveMeasurementSpec
    from auto_trade.execution.shadow import ShadowBook, ShadowLevel
    from auto_trade.strategies.models import Side

    return PassiveMeasurementSpec(
        order.client_order_id, order.symbol, Side.LONG, order.quantity, 100.0,
        NOW, NOW + timedelta(seconds=10),
        ShadowBook((ShadowLevel(100, 1000),), (ShadowLevel(101, 1000),), "qa-original", NOW),
        "qa-context", 0.0004, 0.0002, 1.0,
    )


@pytest.mark.parametrize("failure_statement", [1, 2, 5])
def test_enrollment_qa_approval_rollback_removes_enrollment(tmp_path, failure_statement):
    order, decision = _order()
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3", knowledge_clock=lambda: NOW)
    original = _enrollment_qa_spec(order)
    with pytest.raises(RuntimeError, match="injected crash"):
        store.prepare(order, decision.reservation, passive_measurement_spec=original,
                      fail_after_statement=failure_statement)
    assert store.counts() == {"reservations": 0, "approvals": 0, "outbox": 0}
    assert store.read_binding_telemetry() == ()
    with sqlite3.connect(tmp_path / "runtime.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM passive_measurement_enrollments_v1").fetchone()[0] == 0
    assert store.passive_measurement_expectations(original.context_key, original.deadline) == ()


def test_enrollment_qa_exact_retry_is_idempotent_and_altered_spec_conflicts(tmp_path):
    order, decision = _order()
    path = tmp_path / "runtime.sqlite3"
    store = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    original = _enrollment_qa_spec(order)
    store.prepare(order, decision.reservation, passive_measurement_spec=original)
    with sqlite3.connect(path) as connection:
        before = tuple(connection.iterdump())
    reopened = SqliteEffectStore(path, knowledge_clock=lambda: original.deadline)
    reopened.prepare(order, decision.reservation, passive_measurement_spec=original)
    offset = timezone(timedelta(hours=9))
    equivalent = replace(
        original, accepted_at=original.accepted_at.astimezone(offset),
        deadline=original.deadline.astimezone(offset),
        decision_book=replace(original.decision_book, as_of=original.decision_book.as_of.astimezone(offset)),
    )
    reopened.prepare(order, decision.reservation, passive_measurement_spec=equivalent)
    with sqlite3.connect(path) as connection:
        assert tuple(connection.iterdump()) == before
    for changed in (replace(original, maker_fee_rate=0.0003),
                    replace(original, deadline=original.deadline + timedelta(seconds=1)),
                    replace(original, decision_book=replace(original.decision_book, source_frame_id="new-book"))):
        with pytest.raises(ApprovalConflict, match="immutable"):
            reopened.prepare(order, decision.reservation, passive_measurement_spec=changed)
        with sqlite3.connect(path) as connection:
            assert tuple(connection.iterdump()) == before
    assert reopened.passive_measurement_expectations(original.context_key, original.deadline)[0].spec == original


@pytest.mark.parametrize("seal_missing", [False, True])
def test_enrollment_qa_late_physical_visibility_never_backdates(tmp_path, monkeypatch, seal_missing):
    order, decision = _order()
    original = _enrollment_qa_spec(order)
    late = original.deadline + timedelta(seconds=5)
    path = tmp_path / "runtime.sqlite3"
    store = SqliteEffectStore(path, knowledge_clock=lambda: NOW if seal_missing else late)
    if seal_missing:
        monkeypatch.setattr(store, "_seal_effect_transition_visibility", lambda connection: None)
    store.prepare(order, decision.reservation, passive_measurement_spec=original)
    reader = SqliteEffectStore(path, read_only=True, initialize=False, knowledge_clock=lambda: late)
    assert reader.passive_measurement_expectations(original.context_key, original.deadline - timedelta(microseconds=1)) == ()
    if seal_missing:
        with pytest.raises(ValueError, match="visibility"):
            reader.passive_measurement_expectations(original.context_key, original.deadline)
        with pytest.raises(ValueError, match="visibility"):
            reader.passive_measurement_expectations(original.context_key, late)
        recovered = SqliteEffectStore(path, knowledge_clock=lambda: late)
        assert recovered.passive_measurement_expectations(original.context_key, late)[0].spec == original
        assert recovered.passive_measurement_expectations(original.context_key, late - timedelta(microseconds=1)) == ()
    else:
        assert reader.passive_measurement_expectations(original.context_key, original.deadline) == ()
        assert reader.passive_measurement_expectations(original.context_key, late)[0].spec == original


@pytest.mark.parametrize("corruption", ["null", "text", "nonfinite", "nonmonotonic"])
def test_enrollment_qa_invalid_visibility_is_unavailable_not_empty(tmp_path, corruption):
    order, decision = _order()
    original = _enrollment_qa_spec(order)
    path = tmp_path / "runtime.sqlite3"
    store = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    store.prepare(order, decision.reservation, passive_measurement_spec=original)
    with sqlite3.connect(path) as connection:
        if corruption == "nonmonotonic":
            connection.execute("UPDATE passive_measurement_enrollments_v1 SET written_at=?, visible_at=?",
                               ((NOW + timedelta(seconds=5)).timestamp(), (NOW + timedelta(seconds=4)).timestamp()))
        else:
            value = {"null": None, "text": "unverified", "nonfinite": float("inf")}[corruption]
            connection.execute("UPDATE passive_measurement_enrollments_v1 SET visible_at=?", (value,))
    reader = SqliteEffectStore(path, read_only=True, initialize=False, knowledge_clock=lambda: original.deadline)
    with pytest.raises(ValueError, match="visibility"):
        reader.passive_measurement_expectations(original.context_key, original.deadline)


@pytest.mark.parametrize("corruption", ["duplicate_key", "nonfinite", "untyped_payload"])
def test_enrollment_qa_enrollment_reads_strict_shared_codec(tmp_path, corruption):
    import json
    order, decision = _order()
    original = _enrollment_qa_spec(order)
    path = tmp_path / "runtime.sqlite3"
    store = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    store.prepare(order, decision.reservation, passive_measurement_spec=original)
    with sqlite3.connect(path) as connection:
        encoded = connection.execute("SELECT spec_json FROM passive_measurement_enrollments_v1").fetchone()[0]
        document = json.loads(encoded)
        assert document["type"] == "PassiveMeasurementSpec"
        if corruption == "duplicate_key":
            encoded = '{"type":"PassiveMeasurementSpec",' + encoded[1:]
        elif corruption == "nonfinite":
            document["payload"]["requested_quantity"] = float("inf")
            encoded = json.dumps(document)
        else:
            encoded = json.dumps(original.to_dict())
        connection.execute("UPDATE passive_measurement_enrollments_v1 SET spec_json=?", (encoded,))
    reader = SqliteEffectStore(path, read_only=True, initialize=False, knowledge_clock=lambda: original.deadline)
    with pytest.raises(ValueError):
        reader.passive_measurement_expectations(original.context_key, original.deadline)


def test_enrollment_qa_legacy_missing_root_remains_explicit_without_backfill(tmp_path):
    import hashlib
    from auto_trade.storage.passive_measurement_store import SqlitePassiveMeasurementStore

    order, decision = _order()
    original = _enrollment_qa_spec(order)
    token = hashlib.sha256(original.context_key.encode()).hexdigest()
    order = replace(order, execution_cost_basis=f"passive_cost_context={token}")
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3", knowledge_clock=lambda: NOW)
    store.prepare(order, decision.reservation)
    expected = store.passive_measurement_expectations(original.context_key, original.deadline)
    assert len(expected) == 1 and expected[0].observation_id == order.client_order_id
    assert expected[0].spec is None
    measurements = SqlitePassiveMeasurementStore(tmp_path / "cost.sqlite3", knowledge_clock=lambda: NOW)
    cohort = measurements.sample_cohort(original.context_key, original.deadline, expectations=expected)
    assert cohort.samples == () and cohort.unmeasured_observation_ids == (order.client_order_id,)
    assert store.passive_measurement_expectations(original.context_key + "-other", original.deadline) == ()
    with pytest.raises(ApprovalConflict, match="cannot reconstruct"):
        store.prepare(order, decision.reservation, passive_measurement_spec=original)
    assert store.passive_measurement_expectations(original.context_key, original.deadline) == expected


@pytest.mark.parametrize("binding", ["wrong_context", "duplicate_token", "matching"])
def test_enrollment_qa_context_token_binds_exactly_one_original_cohort(tmp_path, binding):
    import hashlib
    order, decision = _order()
    original = _enrollment_qa_spec(order)
    token = "passive_cost_context=" + hashlib.sha256(original.context_key.encode()).hexdigest()
    order = replace(order, execution_cost_basis=token + ("," + token if binding == "duplicate_token" else ""))
    enrolled = replace(original, context_key="wrong-cohort") if binding == "wrong_context" else original
    path = tmp_path / "runtime.sqlite3"
    store = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    with sqlite3.connect(path) as connection:
        before = tuple(connection.iterdump())
    if binding == "matching":
        store.prepare(order, decision.reservation, passive_measurement_spec=enrolled)
        assert store.passive_measurement_expectations(original.context_key, original.deadline)[0].spec == original
        assert store.counts() == {"reservations": 1, "approvals": 1, "outbox": 1}
    else:
        with pytest.raises(ApprovalConflict):
            store.prepare(order, decision.reservation, passive_measurement_spec=enrolled)
        with sqlite3.connect(path) as connection:
            assert tuple(connection.iterdump()) == before
        assert store.counts() == {"reservations": 0, "approvals": 0, "outbox": 0}
        assert store.passive_measurement_expectations(original.context_key, original.deadline) == ()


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
    # Margin headroom (inverted sizing, 2026-07-21): the policy notional is 1.0x equity, so the
    # snapshot margin cap would trip before the SHARED cap this test parameterizes — unless the
    # margin cap IS the parameterized cap, in which case it must keep the test's own value.
    headroom = (
        {}
        if cap_field == "portfolio_margin_cap_cash"
        else {"portfolio_margin_cap_cash": 1_000_000.0}
    )
    first_reservation = replace(
        first_decision.reservation,
        **headroom,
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
        **headroom,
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


def test_a_newer_allocation_does_not_release_a_live_reservations_tighter_cap(tmp_path) -> None:
    """S07 검수 (quant #3·#4 / safety F5·F9): 예약 cap 재적용은 배분과 무관한 하드 안전선이다.

    S07 초안은 ``MIN(cap)`` 을 ``allocation_version`` 으로 스코프해, **다른** 배분에서 난 예약의
    캡을 비교 대상에서 빼려 했다. 그러면 새 배분 하나를 발행하는 것만으로 살아있는 예약의 더
    타이트한 캡이 풀린다 — 승인 가능한 위험을 키우는 방향이라 '래칫 해소'가 아니라 안전선 완화다.
    같은 심볼의 ADD 도 이 경로를 그대로 탄다(``effect_store.prepare`` 는 진입/ADD 공통 관문).
    """
    path = tmp_path / "runtime.sqlite3"
    first_order, first_decision = _order()
    tight_cap = first_decision.reservation.risk_cash * 1.5
    first_reservation = replace(
        first_decision.reservation,
        portfolio_margin_cap_cash=1_000_000.0,
        portfolio_risk_cap_cash=tight_cap,
        allocation_version="allocation-A",
    )
    second_decision, second_intent = _decision_and_intent()
    second_intent = replace(
        second_intent,
        intent_id="entry-next-allocation",
        payload_digest="intent-digest-next-allocation",
        reservation_group_id="scenario:other",
    )
    second_reservation = replace(
        second_decision.reservation,
        reservation_id="reservation-next-allocation",
        group_id=second_intent.reservation_group_id,
        intent_id=second_intent.intent_id,
        intent_payload_digest=second_intent.payload_digest,
        portfolio_margin_cap_cash=1_000_000.0,
        # A LATER, ROOMIER cap solved inside a DIFFERENT allocation.
        portfolio_risk_cap_cash=tight_cap * 100.0,
        allocation_version="allocation-B",
    )
    second_approval = replace(
        second_decision.approval,
        approval_id="approval-next-allocation",
        intent_id=second_intent.intent_id,
        intent_payload_digest=second_intent.payload_digest,
        reservation_id=second_reservation.reservation_id,
    )
    second_order = build_approved_order(
        intent=second_intent,
        approval=second_approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id="v3-next-allocation",
        quantity=second_approval.quantity,
    )

    store = SqliteEffectStore(path)
    store.prepare(first_order, first_reservation)
    with pytest.raises(ApprovalConflict, match="portfolio risk cap"):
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


def test_denied_effect_releases_reservation_in_same_commit(tmp_path) -> None:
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

    assert outcome == type(outcome)(False, EffectState.DENIED, "kill_entries")
    with sqlite3.connect(path) as connection:
        persisted = connection.execute(
            """
            SELECT o.state, a.state, r.state
            FROM effect_outbox o
            JOIN effect_approvals a ON a.approval_id = o.approval_id
            JOIN risk_reservations r ON r.reservation_id = a.reservation_id
            WHERE a.approval_id = ?
            """,
            (order.approval_id,),
        ).fetchone()
    assert persisted == (
        EffectState.DENIED.value,
        EffectState.DENIED.value,
        ReservationState.RELEASED.value,
    )


def test_claim_deny_records_durable_binding_telemetry(tmp_path) -> None:
    # 구조확정 5: every entry deny is durable telemetry, so the learning loop observes a
    # claim-time authority deny by reading binding_telemetry alone (not only the outbox
    # reason). prepare records the approve; the claim deny appends a matching deny row.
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
    assert outcome.state is EffectState.DENIED

    telemetry = store.read_binding_telemetry()
    decisions = [record.decision for record in telemetry]
    assert "approve" in decisions  # from prepare
    deny_rows = [record for record in telemetry if record.decision == "deny"]
    assert len(deny_rows) == 1
    assert deny_rows[0].reasons == ("kill_entries",)
    assert deny_rows[0].cell_key == order.cell_key

    # Idempotent: re-claiming the now-DENIED effect does not append a second deny row.
    assert store.claim(order, _context(decision), lease).state is EffectState.DENIED
    assert sum(record.decision == "deny" for record in store.read_binding_telemetry()) == 1


def test_denial_release_failure_rolls_back_effect_and_reservation_together(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    authority = _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    authority.trip("manual trip")
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TRIGGER abort_reservation_release
            BEFORE UPDATE OF state ON risk_reservations
            WHEN NEW.state = 'released'
            BEGIN
                SELECT RAISE(ABORT, 'release crash');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="release crash"):
        store.claim(order, _context(decision), lease)

    with sqlite3.connect(path) as connection:
        persisted = connection.execute(
            """
            SELECT o.state, a.state, r.state
            FROM effect_outbox o
            JOIN effect_approvals a ON a.approval_id = o.approval_id
            JOIN risk_reservations r ON r.reservation_id = a.reservation_id
            WHERE a.approval_id = ?
            """,
            (order.approval_id,),
        ).fetchone()
    assert persisted == (
        EffectState.READY.value,
        EffectState.READY.value,
        ReservationState.RESERVED.value,
    )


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
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired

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
    from auto_trade.execution.protection import protection_ack_event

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


def test_filled_projection_consumes_reservation_exactly_once(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired
    filled = ExecutionEvent(
        event_id="filled-entry",
        client_order_id=order.client_order_id,
        exchange_order_id="exchange-entry",
        status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=order.quantity,
        average_fill_price=order.reference_price,
        source_sequence=1,
        observed_at=NOW + timedelta(seconds=2),
    )

    projection = store.record_execution(filled, lease)

    assert projection.status is ExecutionStatus.FILLED
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.CONSUMED
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_consumed_retransition
            BEFORE UPDATE OF state ON risk_reservations
            WHEN OLD.state = 'consumed'
            BEGIN
                SELECT RAISE(ABORT, 'consumed twice');
            END
            """
        )

    assert store.record_execution(filled, lease) == projection
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.CONSUMED
    )


@pytest.mark.parametrize(
    "status",
    (
        ExecutionStatus.CANCELED,
        ExecutionStatus.REJECTED,
        ExecutionStatus.EXPIRED,
    ),
)
def test_zero_fill_terminal_holds_cap_in_release_pending(tmp_path, status) -> None:
    path = tmp_path / f"runtime-{status.value}.sqlite3"
    order, decision = _order()
    blocked_order, blocked_reservation = _same_group_order_and_reservation(status.value)
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired

    projection = store.record_execution(
        ExecutionEvent(
            event_id=f"zero-fill-{status.value}",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-entry",
            status=status,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )

    assert projection.status is status
    assert projection.cumulative_filled_quantity == 0.0
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.RELEASE_PENDING
    )
    assert store.reap_expired_reservations(
        decision.reservation.expires_at + timedelta(seconds=1)
    ) == 0
    with pytest.raises(ApprovalConflict, match="group risk cap"):
        store.prepare(blocked_order, blocked_reservation)

    late_fill = store.record_execution(
        ExecutionEvent(
            event_id=f"late-fill-{status.value}",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-entry",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=3),
        ),
        lease,
    )

    assert late_fill.status is ExecutionStatus.FILLED
    assert (
        _reservation_state(path, decision.reservation.reservation_id)
        is ReservationState.CONSUMED
    )


def test_management_null_reservation_is_untouched_by_terminal_and_reaper(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    assert store.claim(order, _context(decision), lease).acquired
    parent = store.record_execution(
        ExecutionEvent(
            event_id="filled-parent",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-parent",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=1),
        ),
        lease,
    )
    stop = _active_stop(store, order, parent, lease)

    store.record_execution(
        ExecutionEvent(
            event_id="canceled-management",
            client_order_id=stop.client_order_id,
            exchange_order_id=f"exchange:{stop.client_order_id}",
            status=ExecutionStatus.CANCELED,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=3),
        ),
        lease,
    )

    assert store.reap_expired_reservations(
        decision.reservation.expires_at + timedelta(seconds=1)
    ) == 0
    with sqlite3.connect(path) as connection:
        management_reservation = connection.execute(
            "SELECT reservation_id FROM effect_approvals WHERE client_order_id = ?",
            (stop.client_order_id,),
        ).fetchone()
        reservations = connection.execute(
            "SELECT reservation_id, state FROM risk_reservations"
        ).fetchall()
    assert management_reservation == (None,)
    assert reservations == [
        (decision.reservation.reservation_id, ReservationState.CONSUMED.value)
    ]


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



def test_claim_denies_same_symbol_risk_increase_under_passive_tape_conflict(tmp_path) -> None:
    """maker E (설계 §② 7): coverage conflict(UNKNOWN_DATA) 동결 심볼의 신규 risk-increase
    는 claim 의 durable 게이트가 거부한다 — 실제 노출량을 증명할 수 없는 심볼에 리스크를
    더 얹지 않는다. 리스크-감소 경로는 대상이 아니다(구조확정 2)."""
    from datetime import timedelta as _td

    from auto_trade.execution.queue_model import PassiveTapeState
    from auto_trade.strategies.models import Side as _Side

    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path)
    store.prepare(order, decision.reservation)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    store.accept_passive_order(
        client_order_id="mkr-frozen-1",
        symbol=order.symbol,
        side=_Side.LONG,
        requested_quantity=1.0,
        limit_price=90.0,
        accepted_at=NOW - _td(minutes=1),
        deadline=NOW + _td(minutes=5),
        book_frame_id="frame-x",
        state=PassiveTapeState(
            effective_queue_remaining=3.0, filled_quantity=0.0,
            worst_markout_bps=None, last_aggregate_id=None, last_event_time=None,
        ),
    )
    assert store.mark_passive_coverage_conflict(
        "mkr-frozen-1", detail="gap", expected_version=0
    )

    outcome = store.claim(order, _context(decision), lease)

    assert not outcome.acquired
    assert outcome.state is EffectState.DENIED
    assert outcome.reason == "passive_tape_unknown"
