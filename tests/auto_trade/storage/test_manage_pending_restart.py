"""M10 / I10a durable pending-exit restore: restart matrix, action CAS races, crash injection.

The manage lifecycle's ``exit_pending`` input used to be the literal ``False``, so a crash between a
reduce claim and its fill was FORGOTTEN on restart. This module drives the real durable machinery:

* **Restart generator** — every legal ``(effect state, projection status)`` cell of the declared
  :data:`~auto_trade.storage.effect_store._PENDING_EXIT_SCHEMA` is materialized on a real store, then
  read back through a FRESH store handle (a process restart), asserting the declared disposition /
  in-flight flag and that a restart never increases exposure or duplicates a fill.
* **Action CAS matrix** — ``FULL_EXIT×ADD``, ``PARTIAL_EXIT×TIGHTEN``, ``ADD×ADD``, ``CANCEL×fill``,
  ``REARM×FULL_EXIT`` raced by two threads on two independent store handles: winner ≤ 1, every loser
  a typed denial (never an exception escaping as success), duplicate fill/reduce = 0, position
  version monotone, protection credit never exceeding the open quantity.
* **Statement-boundary crash injection** — a fill transaction is killed after each of its first N
  statements; every restart must land on a legal pending state with an all-or-nothing fill.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from auto_trade.execution.approval import ApprovalContext, ApprovalConflict
from auto_trade.execution.lifecycle import (
    ExecutionEvent,
    ExecutionStatus,
    ProtectionEvent,
    ProtectionEventKind,
)
from auto_trade.execution.models import (
    ManagementApproval,
    OrderAction,
    PositionRef,
    build_add_approved_order,
    build_protective_order,
    build_reduce_order,
)
from auto_trade.storage.effect_store import (
    _PENDING_EXIT_SCHEMA,
    PENDING_EXIT_CLAIMED_UNFILLED,
    PENDING_EXIT_PARTIALLY_SETTLED,
    PENDING_EXIT_PREPARED,
    PENDING_EXIT_RESTING,
    PENDING_EXIT_UNKNOWN,
    EffectState,
    SqliteEffectStore,
)
from tests.auto_trade.execution.test_models_approval import NOW, _context, _order
from tests.auto_trade.storage.test_shadow_account_ledger import (
    _claim_entry,
    _fill,
    _lease,
    _reduce,
)


# --------------------------------------------------------------------------- helpers


def _reduce_context(order) -> ApprovalContext:
    # A REDUCE skips the authority/version checks (구조확정2 risk-reduction carve-out); only the
    # approval window matters and NOW+5s precedes it.
    return ApprovalContext(
        now=NOW + timedelta(seconds=5),
        portfolio_version=order.portfolio_version,
        reservation_version=order.reservation_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
        kill_epoch=order.kill_epoch,
        kill_entries=False,
    )


def _open_position(store, path):
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="entry-fill", price=entry_order.reference_price),
        lease,
    )
    return entry_order, entry_projection, decision, lease


def _pending(store, entry_order):
    return store.read_pending_exit_effect(
        entry_order.scenario_id,
        entry_order.leg_id,
        entry_order.symbol,
        entry_order.side,
    )


def _open_quantity(store) -> float:
    positions = store.read_shadow_account().open_positions
    return sum(position.quantity for position in positions)


def _position_version(path, position_id) -> int:
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT position_version FROM shadow_account_positions WHERE position_id = ?",
            (position_id,),
        ).fetchone()
    return 0 if row is None else int(row["position_version"])


def _position_id(entry_order) -> str:
    return (
        f"{entry_order.scenario_id}:{entry_order.leg_id}:{entry_order.symbol}:"
        f"{entry_order.side.value}"
    )


def _fill_count(path, client_order_id) -> int:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT COUNT(*) FROM shadow_account_fills WHERE client_order_id = ?",
            (client_order_id,),
        ).fetchone()
    return int(row[0])


def test_execution_identity_reads_one_owner_without_history_or_writes(tmp_path, monkeypatch):
    path = tmp_path / "identity.sqlite3"
    cutoff = NOW + timedelta(seconds=20)
    store = SqliteEffectStore(path, knowledge_clock=lambda: cutoff)
    entry, projection, _decision, _lease_value = _open_position(store, path)
    reduce = _reduce(entry, projection, quantity=entry.quantity * 0.5,
                     client_order_id="identity-reduce")
    store.prepare_management(reduce)
    with sqlite3.connect(path) as connection:
        before = tuple(connection.iterdump())

    def forbid_clock():
        pytest.fail("identity lookup must not observe or seal a new clock")

    connect = store._connect

    def connect_without_history():
        connection = connect()
        # An actual SQLite authorizer makes a hidden full-fill-history scan fail.
        connection.set_authorizer(lambda action, table, *_args:
            sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ and table == "shadow_account_fills"
            else sqlite3.SQLITE_OK)
        return connection

    monkeypatch.setattr(store, "_connect", connect_without_history)
    monkeypatch.setattr(store, "_knowledge_clock", forbid_clock)
    assert store.read_execution_order_identity(entry.client_order_id, as_of=cutoff) == (
        _position_id(entry), OrderAction.ENTRY)
    assert store.read_execution_order_identity(reduce.client_order_id, as_of=cutoff) == (
        _position_id(entry), OrderAction.REDUCE)
    assert store.read_execution_order_identity("unknown-order", as_of=cutoff) is None
    with sqlite3.connect(path) as connection:
        assert tuple(connection.iterdump()) == before


@pytest.mark.parametrize("unsealed", [False, True])
def test_execution_identity_rejects_future_or_unsealed_runtime(tmp_path, unsealed):
    path = tmp_path / "identity-fence.sqlite3"
    cutoff = NOW + timedelta(seconds=20)
    store = SqliteEffectStore(path, knowledge_clock=lambda: cutoff)
    entry, _projection, _decision, _lease_value = _open_position(store, path)
    if unsealed:
        with sqlite3.connect(path) as connection:
            connection.execute("UPDATE effect_transitions_v1 SET visible_at=NULL")
    with sqlite3.connect(path) as connection:
        before = tuple(connection.iterdump())
    with pytest.raises(ApprovalConflict, match="unsealed|newer|future"):
        store.read_execution_order_identity(entry.client_order_id,
            as_of=cutoff if unsealed else cutoff - timedelta(seconds=1))
    with sqlite3.connect(path) as connection:
        assert tuple(connection.iterdump()) == before


def _flatten_order(entry_order, projection, *, client_order_id: str):
    approval = ManagementApproval(
        management_approval_id=f"flatten-{client_order_id}",
        position_ref=PositionRef(
            entry_order.scenario_id,
            entry_order.leg_id,
            entry_order.symbol,
            entry_order.side,
        ),
        action=OrderAction.REDUCE,
        quantity=projection.cumulative_filled_quantity,
        close_position=True,
        stop_price=None,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    return build_reduce_order(approval, projection, client_order_id=client_order_id, close_reason="manage:test")


def _protective_order(entry_order, projection, *, client_order_id: str, stop_price: float):
    approval = ManagementApproval(
        management_approval_id=f"protect-{client_order_id}",
        position_ref=PositionRef(
            entry_order.scenario_id,
            entry_order.leg_id,
            entry_order.symbol,
            entry_order.side,
        ),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=stop_price,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    return build_protective_order(approval, projection, client_order_id=client_order_id)


def _arm(store, protective_order, lease, *, event_id: str, sequence: int):
    """Record the protective order as working at the venue (status NEW) — the app's arm step."""
    return store.record_execution(
        ExecutionEvent(
            event_id=event_id,
            client_order_id=protective_order.client_order_id,
            exchange_order_id=f"exchange:{protective_order.client_order_id}",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=sequence,
            observed_at=NOW + timedelta(seconds=sequence),
        ),
        lease,
    )


def _add_order_and_reservation(decision, client_order_id: str, *, fraction: float = 0.1):
    """A risk-INCREASING ADD sized to fit under the caps the entry already consumed.

    The entry holds most of the group cap, so the ADD carries its OWN reservation identity at
    ``fraction`` of the entry envelope (all four scalars scaled together so the approval's
    notional/risk/margin consistency invariants hold).
    """
    from tests.auto_trade.execution.test_models_approval import _decision_and_intent

    _unused, intent = _decision_and_intent()
    approval = replace(
        decision.approval,
        approval_id="approval-add-1",
        intent_id="add-intent-1",
        intent_payload_digest="add-digest-1",
        reservation_id="res-add-1",
        quantity=decision.approval.quantity * fraction,
        notional=decision.approval.notional * fraction,
        risk_cash=decision.approval.risk_cash * fraction,
        initial_margin=decision.approval.initial_margin * fraction,
    )
    reservation = replace(
        decision.reservation,
        reservation_id="res-add-1",
        intent_id="add-intent-1",
        intent_payload_digest="add-digest-1",
        risk_cash=decision.reservation.risk_cash * fraction,
        notional=decision.reservation.notional * fraction,
        initial_margin=decision.reservation.initial_margin * fraction,
    )
    order = build_add_approved_order(
        approval=approval,
        decision_id=intent.decision_id,
        scenario_id=intent.scenario_id,
        cell_key=intent.cell_key,
        client_order_id=client_order_id,
        quantity=approval.quantity,
    )
    return order, reservation


# ------------------------------------------------------------------- declared schema


def test_pending_exit_schema_is_a_declared_legal_table():
    terminal = {
        ExecutionStatus.FILLED,
        ExecutionStatus.CANCELED,
        ExecutionStatus.REJECTED,
        ExecutionStatus.EXPIRED,
    }
    for (state, status), (disposition, in_flight) in _PENDING_EXIT_SCHEMA.items():
        assert isinstance(state, EffectState)
        assert isinstance(status, ExecutionStatus)
        # A settled / denied / terminal cell is never a pending state.
        assert status not in terminal
        assert state not in {EffectState.DENIED, EffectState.TERMINAL}
        assert disposition.strip()
        assert isinstance(in_flight, bool)
    # Only the settled-partial cells are non-in-flight (the shadow venue fills synchronously, so a
    # recorded partial has nothing working at the venue).
    non_in_flight = {
        key for key, value in _PENDING_EXIT_SCHEMA.items() if not value[1]
    }
    assert non_in_flight == {
        (EffectState.READY, ExecutionStatus.PARTIALLY_FILLED),
        (EffectState.CLAIMED, ExecutionStatus.PARTIALLY_FILLED),
    }


def test_an_undeclared_schema_cell_is_loud_and_not_pending(tmp_path, caplog) -> None:
    # Item 6: a cell that is neither declared-pending NOR declared-settled is SCHEMA DRIFT (a new
    # EffectState/ExecutionStatus this table never covered). It must not be read as an in-flight exit
    # and must not pass silently — the comment used to claim "fail-closed" while the code simply fell
    # through. Simulated by writing an out-of-band outbox state, which is exactly what drift looks like.
    import logging

    path = tmp_path / "schema-drift.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    reduce_order = _reduce(
        entry_order, entry_projection, quantity=entry_order.quantity * 0.5,
        client_order_id="mng-reduce:drift",
    )
    store.prepare_management(reduce_order)
    with sqlite3.connect(path) as connection:
        # A state value the schema table does not declare (and that is not a settled state either).
        connection.execute(
            "UPDATE effect_outbox SET state = ? WHERE client_order_id = ?",
            ("ready", reduce_order.client_order_id),
        )
    # Sanity: the DECLARED cell is pending …
    assert _pending(store, entry_order) is not None

    original = dict(_PENDING_EXIT_SCHEMA)
    _PENDING_EXIT_SCHEMA.clear()  # simulate the table drifting behind the enums
    try:
        with caplog.at_level(logging.WARNING):
            assert _pending(store, entry_order) is None  # never invents an in-flight exit
        assert any("pending-exit schema gap" in record.message for record in caplog.records)
    finally:
        _PENDING_EXIT_SCHEMA.clear()
        _PENDING_EXIT_SCHEMA.update(original)

    # A DECLARED-settled cell (a terminal projection) stays silent — that is a normal state.
    caplog.clear()
    store.record_execution(
        _fill(reduce_order, event_id="drift-fill", price=entry_order.reference_price, sequence=6),
        lease,
    )
    with caplog.at_level(logging.WARNING):
        assert _pending(store, entry_order) is None
    assert not [r for r in caplog.records if "pending-exit schema gap" in r.message]


# ------------------------------------------------------------- restart state generator


# (claim?, event status, expected disposition, expected in_flight) — the generated restart matrix.
# ``None`` disposition = NOT pending (a settled/terminal cell the schema deliberately omits).
_RESTART_MATRIX = (
    (False, None, PENDING_EXIT_PREPARED, True),
    (True, None, PENDING_EXIT_CLAIMED_UNFILLED, True),
    (True, ExecutionStatus.NEW, PENDING_EXIT_RESTING, True),
    (True, ExecutionStatus.UNKNOWN, PENDING_EXIT_UNKNOWN, True),
    (True, ExecutionStatus.PARTIALLY_FILLED, PENDING_EXIT_PARTIALLY_SETTLED, False),
    (True, ExecutionStatus.FILLED, None, False),
    (True, ExecutionStatus.CANCELED, None, False),
    (True, ExecutionStatus.REJECTED, None, False),
    (True, ExecutionStatus.EXPIRED, None, False),
)


@pytest.mark.parametrize("claim,status,disposition,in_flight", _RESTART_MATRIX)
def test_restart_restores_every_legal_pending_state(
    tmp_path, claim, status, disposition, in_flight
):
    label = "none" if status is None else status.value
    path = tmp_path / f"pending-{label}-{claim}.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    open_after_entry = _open_quantity(store)
    reduce_quantity = entry_order.quantity * 0.5
    reduce_order = _reduce(
        entry_order,
        entry_projection,
        quantity=reduce_quantity,
        client_order_id=f"mng-reduce:{label}",
    )
    store.prepare_management(reduce_order)
    if claim:
        assert store.claim(reduce_order, _reduce_context(reduce_order), lease).acquired
    if status is not None:
        filled = {
            ExecutionStatus.PARTIALLY_FILLED: reduce_quantity * 0.5,
            ExecutionStatus.FILLED: reduce_quantity,
        }.get(status, 0.0)
        store.record_execution(
            ExecutionEvent(
                event_id=f"reduce-{label}",
                client_order_id=reduce_order.client_order_id,
                exchange_order_id=f"shadow-mng:{label}",
                status=status,
                cumulative_filled_quantity=filled,
                average_fill_price=(
                    entry_order.reference_price if filled > 0 else None
                ),
                source_sequence=5,
                observed_at=NOW + timedelta(seconds=30),
            ),
            lease,
        )

    # --- RESTART: a brand-new store handle over the same durable file (new process). ---
    resumed = SqliteEffectStore(path, shadow_fee_rate=0.0)
    pending = _pending(resumed, entry_order)
    if disposition is None:
        assert pending is None  # settled/terminal is not a pending state
    else:
        assert pending is not None
        assert pending.disposition == disposition
        assert pending.in_flight is in_flight
        assert pending.action == OrderAction.REDUCE.value
        assert pending.client_order_id == reduce_order.client_order_id
        assert pending.effect_state is (
            EffectState.CLAIMED if claim else EffectState.READY
        )

    # A restart never increases exposure and never invents a fill: the open quantity is exactly the
    # post-entry quantity minus whatever was DURABLY filled, and the reduce is recorded at most once.
    expected_open = open_after_entry - (
        pending.filled_quantity if pending is not None else 0.0
    )
    if status is ExecutionStatus.FILLED:
        expected_open = open_after_entry - reduce_quantity
    assert _open_quantity(resumed) == pytest.approx(expected_open)
    assert _fill_count(path, reduce_order.client_order_id) <= 1
    # Protection credit can never exceed the open quantity (protection parity).
    assert resumed.total_protection_debt_quantity() >= 0.0


def test_pending_selection_prefers_in_flight_then_deterministic_order(tmp_path):
    path = tmp_path / "pending-order.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    quantity = entry_order.quantity * 0.2

    settled = _reduce(
        entry_order, entry_projection, quantity=quantity, client_order_id="mng-reduce:a-settled"
    )
    store.prepare_management(settled)
    assert store.claim(settled, _reduce_context(settled), lease).acquired
    store.record_execution(
        ExecutionEvent(
            event_id="reduce-partial",
            client_order_id=settled.client_order_id,
            exchange_order_id="shadow-mng:a",
            status=ExecutionStatus.PARTIALLY_FILLED,
            cumulative_filled_quantity=quantity * 0.5,
            average_fill_price=entry_order.reference_price,
            source_sequence=5,
            observed_at=NOW + timedelta(seconds=30),
        ),
        lease,
    )
    in_flight = _reduce(
        entry_order, entry_projection, quantity=quantity, client_order_id="mng-reduce:z-inflight"
    )
    store.prepare_management(in_flight)

    # The in-flight (claimed/prepared, unfilled) effect wins over the settled-partial one even though
    # its client_order_id sorts LAST — the ordering is by pending semantics, not alphabetically.
    resumed = SqliteEffectStore(path, shadow_fee_rate=0.0)
    selected = _pending(resumed, entry_order)
    assert selected is not None
    assert selected.client_order_id == in_flight.client_order_id
    assert selected.in_flight is True
    # Deterministic: repeated reads (and a second handle) resolve identically.
    assert _pending(resumed, entry_order) == selected
    assert _pending(SqliteEffectStore(path, shadow_fee_rate=0.0), entry_order) == selected


def test_a_stale_in_flight_reduce_never_masks_a_fresh_one(tmp_path) -> None:
    """HF-2 item 2 (measured): the oldest-first selection let an ORPHAN hide the live exit.

    With a stale claim (-31s, past the protection window) and a fresh one (-1s) both in flight, the
    read returned the STALE row, its consumer computed ``exit_pending_fresh=False``, and a THIRD partial
    exit was admitted while the second was still working. The selection is now freshest-in-flight, so
    the row that answers "is an exit working right now" is the one the gate sees.
    """
    path = tmp_path / "stale-masks-fresh.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    quantity = entry_order.quantity * 0.2

    stale_at = NOW - timedelta(seconds=31)
    fresh_at = NOW - timedelta(seconds=1)
    # ``a-stale`` sorts FIRST alphabetically and is the OLDEST — under either previous tiebreak it won.
    stale = _reduce(
        entry_order, entry_projection, quantity=quantity, client_order_id="mng-reduce:a-stale"
    )
    store.prepare_management(stale)
    assert store.claim(stale, replace(_reduce_context(stale), now=stale_at), lease).acquired
    fresh = _reduce(
        entry_order, entry_projection, quantity=quantity, client_order_id="mng-reduce:z-fresh"
    )
    store.prepare_management(fresh)
    assert store.claim(fresh, replace(_reduce_context(fresh), now=fresh_at), lease).acquired

    selected = _pending(SqliteEffectStore(path, shadow_fee_rate=0.0), entry_order)
    assert selected is not None
    assert selected.in_flight is True
    assert selected.client_order_id == fresh.client_order_id
    assert selected.since == fresh_at
    # Deterministic across handles and repeated reads.
    assert _pending(store, entry_order) == selected


def test_a_naive_durable_instant_is_normalized_not_propagated(tmp_path) -> None:
    """HF-2 item 3: a naive stored instant must not reach a consumer's aware arithmetic.

    ``now - since`` with a naive operand raises TypeError, and on the manage tick's main path that
    fault aborts the WHOLE position tick — the kill exit and the protective lane with it. The store
    interprets a naive value in UTC (its own write convention) and degrades an unparseable one to
    ``None`` = unknown age.
    """
    path = tmp_path / "naive-instant.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    reduce_order = _reduce(
        entry_order, entry_projection, quantity=entry_order.quantity * 0.5,
        client_order_id="mng-reduce:naive",
    )
    store.prepare_management(reduce_order)
    assert store.claim(reduce_order, _reduce_context(reduce_order), lease).acquired
    naive = NOW.replace(tzinfo=None)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE effect_outbox SET claimed_at = ? WHERE client_order_id = ?",
            (naive.isoformat(), reduce_order.client_order_id),
        )

    pending = _pending(SqliteEffectStore(path, shadow_fee_rate=0.0), entry_order)
    assert pending is not None
    assert pending.since is not None
    assert pending.since.tzinfo is not None  # aware, so consumer arithmetic cannot raise
    assert pending.since == NOW
    assert (NOW - pending.since).total_seconds() == 0.0

    # An unparseable instant degrades to unknown age (never a crash, never a guess).
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE effect_outbox SET claimed_at = ? WHERE client_order_id = ?",
            ("not-a-timestamp", reduce_order.client_order_id),
        )
    degraded = _pending(SqliteEffectStore(path, shadow_fee_rate=0.0), entry_order)
    assert degraded is not None
    assert degraded.since is None


def test_a_protective_leg_is_never_read_as_an_in_flight_exit(tmp_path):
    # §3-J lock: a resting PROTECT order sits in NEW for the whole life of the position. Counting it
    # as a pending exit would pin every protected position at EXIT_PENDING forever.
    path = tmp_path / "protect-not-pending.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    stop = _protective_order(
        entry_order,
        entry_projection,
        client_order_id="mng-stop:1",
        stop_price=entry_order.reference_price * 0.95,
    )
    store.prepare_management(stop)
    assert store.claim(stop, _reduce_context(stop), lease).acquired
    _arm(store, stop, lease, event_id="protect-new", sequence=3)
    store.record_protection(
        ProtectionEvent(
            event_id="protect-ack",
            client_order_id=entry_order.client_order_id,
            protective_client_order_id=stop.client_order_id,
            kind=ProtectionEventKind.ACKNOWLEDGED,
            protected_quantity=entry_projection.cumulative_filled_quantity,
            observed_at=NOW + timedelta(seconds=10),
        ),
        lease,
    )
    assert _pending(SqliteEffectStore(path, shadow_fee_rate=0.0), entry_order) is None


# --------------------------------------------------- S0-1: the duplicate-exit defect itself


def test_a_second_frames_partial_reduce_duplicates_the_exit(tmp_path) -> None:
    """MEASURED defect the M10 gate exists for — the store alone does NOT prevent it.

    A crash between a partial reduce's claim and its fill leaves a CLAIMED+PREPARED effect. The next
    frame is a NEW decision_id, so ``_market_reduce`` mints a NEW ``mng-reduce:<idempotency_key>``
    coid: a DIFFERENT effect, which the store's residual guard cannot deny because it compares against
    the CURRENT open — and the first reduce has not moved it. Both then fill and the position is
    FLATTENED although each frame only ever asked for half.

    This is deliberately an ASSERTION OF THE DEFECT (not of a fix): it is the evidence that the guard
    belongs one layer up (manage decides, one in-flight exit at a time) and it is the regression that
    proves the store-level CAS invariants — which hold — do not cover this case.

    2026-08-05: that one-layer-up guard now EXISTS — the manage tick's recovery sweep seals a stale
    orphan via ``abandon_stale_management_exit`` before a second frame can mint its partial
    (``test_stale_exit_sweep_seals_the_orphan_before_a_second_frame`` below). This test stays as the
    store-scope truth it always was.
    """
    path = tmp_path / "duplicate-exit.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    open_before = _open_quantity(store)
    half = entry_order.quantity * 0.5

    first = _reduce(entry_order, entry_projection, quantity=half, client_order_id="mng-reduce:frame1")
    store.prepare_management(first)
    assert store.claim(first, _reduce_context(first), lease).acquired
    # (this is exactly the state the restart matrix labels ``exit_claimed_unfilled`` / in-flight)
    pending = _pending(store, entry_order)
    assert pending is not None and pending.in_flight
    assert pending.disposition == PENDING_EXIT_CLAIMED_UNFILLED
    # M10 prerequisite: the in-flight claim now carries a DURABLE instant, so its age — and hence
    # whether it is plausibly still working — is measurable. Without it a duplicate guard could not
    # distinguish "working now" from "orphaned days ago" and would have to seal exits.
    assert pending.since is not None

    # A different frame's identical 50% intent: a DIFFERENT effect, claimed and filled successfully.
    second = _reduce(entry_order, entry_projection, quantity=half, client_order_id="mng-reduce:frame2")
    store.prepare_management(second)
    assert store.claim(second, _reduce_context(second), lease).acquired
    store.record_execution(
        _fill(second, event_id="frame2-fill", price=entry_order.reference_price, sequence=6),
        lease,
    )
    assert _open_quantity(store) == pytest.approx(open_before - half)

    # The stale first reduce then resumes and fills too -> the position is flat off two half-intents.
    store.record_execution(
        _fill(first, event_id="frame1-fill", price=entry_order.reference_price, sequence=7),
        lease,
    )
    assert _open_quantity(store) == pytest.approx(0.0)
    assert _fill_count(path, first.client_order_id) == 1
    assert _fill_count(path, second.client_order_id) == 1


def test_a_claimed_reduce_records_a_durable_instant(tmp_path) -> None:
    # The gate's prerequisite, pinned on its own: a REDUCE claim persists ``claimed_at`` (M10), while a
    # PROTECT claim deliberately does not (a resting order has no meaningful claim age, and the
    # entry-rate kill metric is guarded by its own action filter, not by this NULL).
    path = tmp_path / "claim-instant.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    reduce_order = _reduce(
        entry_order, entry_projection, quantity=entry_order.quantity * 0.5,
        client_order_id="mng-reduce:instant",
    )
    store.prepare_management(reduce_order)
    context = _reduce_context(reduce_order)
    assert store.claim(reduce_order, context, lease).acquired
    protect = _protective_order(
        entry_order, entry_projection, client_order_id="mng-stop:instant",
        stop_price=entry_order.reference_price * 0.95,
    )
    store.prepare_management(protect)
    assert store.claim(protect, _reduce_context(protect), lease).acquired
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        rows = {
            row["client_order_id"]: row["claimed_at"]
            for row in connection.execute(
                "SELECT client_order_id, claimed_at FROM effect_outbox"
            )
        }
    assert rows[reduce_order.client_order_id] == context.now.isoformat()
    assert rows[protect.client_order_id] is None
    # The pending read surfaces it as the effect's age anchor.
    pending = _pending(store, entry_order)
    assert pending is not None and pending.since == context.now


@pytest.mark.parametrize("close_position", [False, True])
def test_orphan_reduce_sweep_seals_prepared_claim_when_position_is_gone(
    tmp_path, close_position
) -> None:
    """A REDUCE with no economic target cannot remain resumable forever."""
    path = tmp_path / f"orphan-reduce-{int(close_position)}.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    quantity = entry_order.quantity if close_position else entry_order.quantity * 0.5
    reduce_order = (
        _flatten_order(entry_order, entry_projection, client_order_id="mng-reduce:orphan")
        if close_position
        else _reduce(
            entry_order,
            entry_projection,
            quantity=quantity,
            client_order_id="mng-reduce:orphan",
        )
    )
    store.prepare_management(reduce_order)
    assert store.claim(reduce_order, _reduce_context(reduce_order), lease).acquired
    with sqlite3.connect(path) as connection:
        connection.execute(
            "DELETE FROM shadow_account_positions WHERE position_id = ?",
            (_position_id(entry_order),),
        )

    assert store.terminalize_orphaned_management_exits() == 1
    assert store.outbox_state(reduce_order.client_order_id) is EffectState.DENIED
    assert store.terminalize_orphaned_management_exits() == 0


def test_orphan_reduce_sweep_never_touches_a_live_position(tmp_path) -> None:
    path = tmp_path / "live-reduce.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    reduce_order = _reduce(
        entry_order,
        entry_projection,
        quantity=entry_order.quantity * 0.5,
        client_order_id="mng-reduce:live",
    )
    store.prepare_management(reduce_order)
    assert store.claim(reduce_order, _reduce_context(reduce_order), lease).acquired

    assert store.terminalize_orphaned_management_exits() == 0
    assert store.outbox_state(reduce_order.client_order_id) is EffectState.CLAIMED


def test_orphan_reduce_sweep_covers_ready_and_preserves_economic_ledger(tmp_path) -> None:
    path = tmp_path / "ready-orphan-reduce.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, _lease = _open_position(store, path)
    reduce_order = _reduce(
        entry_order,
        entry_projection,
        quantity=entry_order.quantity * 0.5,
        client_order_id="mng-reduce:ready-orphan",
    )
    store.prepare_management(reduce_order)  # READY, never claimed
    projection_before = store.read_projection(reduce_order.client_order_id)
    with sqlite3.connect(path) as connection:
        fills_before = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(fee_quote), 0) FROM shadow_account_fills"
        ).fetchone()
        connection.execute(
            "DELETE FROM shadow_account_positions WHERE position_id = ?",
            (_position_id(entry_order),),
        )

    assert store.terminalize_orphaned_management_exits() == 1
    assert store.outbox_state(reduce_order.client_order_id) is EffectState.DENIED
    assert store.read_projection(reduce_order.client_order_id) == projection_before
    with sqlite3.connect(path) as connection:
        fills_after = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(fee_quote), 0) FROM shadow_account_fills"
        ).fetchone()
    assert fills_after == fills_before


def test_orphan_reduce_sweep_rolls_back_if_approval_row_is_missing(tmp_path) -> None:
    path = tmp_path / "orphan-reduce-integrity.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    reduce_order = _reduce(
        entry_order,
        entry_projection,
        quantity=entry_order.quantity * 0.5,
        client_order_id="mng-reduce:broken-approval",
    )
    store.prepare_management(reduce_order)
    assert store.claim(reduce_order, _reduce_context(reduce_order), lease).acquired
    with sqlite3.connect(path) as connection:
        connection.execute(
            "DELETE FROM shadow_account_positions WHERE position_id = ?",
            (_position_id(entry_order),),
        )
        connection.execute(
            "DELETE FROM effect_approvals WHERE approval_id = ?",
            (reduce_order.approval_id,),
        )

    with pytest.raises(RuntimeError, match="approval"):
        store.terminalize_orphaned_management_exits()
    assert store.outbox_state(reduce_order.client_order_id) is EffectState.CLAIMED


def test_the_position_lookup_index_exists(tmp_path) -> None:
    # S2-e: ``execution_order_facts`` / ``effect_outbox`` are append-only and unbounded, and every
    # per-position read (pending exit on EVERY manage tick, unknown-order count, funded parents,
    # filled add rungs) filters on this 4-tuple. Without the index each is an O(rows) scan per
    # position per tick — the class of degradation that stalled the bot via scenario_store on 07-25.
    path = tmp_path / "index.sqlite3"
    SqliteEffectStore(path, shadow_fee_rate=0.0)
    with sqlite3.connect(path) as connection:
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' "
                "AND tbl_name = 'execution_order_facts'"
            )
        }
        plan = "\n".join(
            str(row)
            for row in connection.execute(
                "EXPLAIN QUERY PLAN "
                "SELECT 1 FROM execution_order_facts "
                "WHERE scenario_id = ? AND leg_id = ? AND symbol = ? AND position_side = ?",
                ("s", "l", "BTCUSDT", "long"),
            )
        )
    assert "idx_order_facts_position" in indexes
    assert "SCAN" not in plan.upper()  # index-driven, not a full table scan
    # Idempotent DDL: a second construction over the same file re-adds nothing.
    SqliteEffectStore(path, shadow_fee_rate=0.0)


# ------------------------------------------------------------------- action CAS matrix


def _race(callables):
    """Run callables concurrently; return (outcome | exception) per callable."""
    barrier = threading.Barrier(len(callables))

    def _runner(fn):
        barrier.wait(timeout=10)
        try:
            return fn()
        except Exception as exc:  # a loser may fail closed with a typed conflict — captured
            return exc

    with ThreadPoolExecutor(max_workers=len(callables)) as pool:
        return list(pool.map(_runner, callables))


def _claimed(results):
    return [r for r in results if getattr(r, "acquired", False)]


def _denied(results):
    return [r for r in results if getattr(r, "acquired", None) is False]


def test_cas_full_exit_versus_add(tmp_path):
    path = tmp_path / "cas-flatten-add.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, decision, lease = _open_position(store, path)
    position_id = _position_id(entry_order)
    open_before = _open_quantity(store)

    flatten = _flatten_order(entry_order, entry_projection, client_order_id="mng-reduce:flat")
    store.prepare_management(flatten)
    add, add_reservation = _add_order_and_reservation(decision, "mng-add:rung-1")
    store.prepare(add, add_reservation, planned_add_leg_id="add-leg-1")

    results = _race(
        [
            lambda: SqliteEffectStore(path, shadow_fee_rate=0.0).claim(
                flatten, _reduce_context(flatten), lease
            ),
            lambda: SqliteEffectStore(path, shadow_fee_rate=0.0).claim(
                add, _context(decision, reservation_version=add_reservation.version), lease
            ),
        ]
    )
    # Each effect is claimed at most once; a loser fails CLOSED (a typed conflict), never as success.
    for result in results:
        assert not isinstance(result, BaseException) or isinstance(result, ApprovalConflict)
    for result in results:
        if getattr(result, "acquired", None) is False:
            assert result.reason.strip()  # typed denial
    assert len(_claimed(results)) <= 2  # distinct effects, one claim each at most

    # The flatten settles exactly once. The ADD then CANNOT fill onto the closed position: its
    # resume gate denies the risk increase (no exposure may be recreated by a raced add).
    store.record_execution(
        _fill(flatten, event_id="flatten-fill", price=entry_order.reference_price, sequence=6),
        lease,
    )
    assert _open_quantity(store) == pytest.approx(0.0)
    assert _fill_count(path, flatten.client_order_id) == 1
    assert open_before > 0.0
    assert _position_version(path, position_id) == 0  # the flattened position row is gone

    resumed = SqliteEffectStore(path, shadow_fee_rate=0.0)
    add_state = resumed.outbox_state(add.client_order_id)
    if add_state is EffectState.CLAIMED:
        # A claimed-but-unfilled add is resumable only through the durable gate; whatever it
        # returns, the add must not have created exposure while the flatten was settling.
        resumed.resume_entry_or_abandon(add.client_order_id, NOW + timedelta(seconds=40), lease)
    assert _fill_count(path, add.client_order_id) == 0
    assert _open_quantity(resumed) == pytest.approx(0.0)


def test_cas_partial_exit_versus_tighten(tmp_path):
    path = tmp_path / "cas-partial-tighten.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    position_id = _position_id(entry_order)
    version_before = _position_version(path, position_id)

    partial = _reduce(
        entry_order,
        entry_projection,
        quantity=entry_order.quantity * 0.5,
        client_order_id="mng-reduce:partial",
    )
    store.prepare_management(partial)
    tighten = _protective_order(
        entry_order,
        entry_projection,
        client_order_id="mng-stop:tight",
        stop_price=entry_order.reference_price * 0.97,
    )
    store.prepare_management(tighten)

    results = _race(
        [
            lambda: SqliteEffectStore(path, shadow_fee_rate=0.0).claim(
                partial, _reduce_context(partial), lease
            ),
            lambda: SqliteEffectStore(path, shadow_fee_rate=0.0).claim(
                tighten, _reduce_context(tighten), lease
            ),
        ]
    )
    for result in results:
        assert not isinstance(result, BaseException)
    # A reduce and a protective move are orthogonal effects, so both may claim — but each exactly
    # once, and the protective claim never reduces exposure by itself.
    assert len(_claimed(results)) == 2
    assert _open_quantity(store) == pytest.approx(entry_order.quantity)
    assert _position_version(path, position_id) == version_before
    # The pending exit is now visible to a restart (claimed-unfilled), and the protective leg is not.
    pending = _pending(SqliteEffectStore(path, shadow_fee_rate=0.0), entry_order)
    assert pending is not None
    assert pending.client_order_id == partial.client_order_id
    assert pending.disposition == PENDING_EXIT_CLAIMED_UNFILLED


def test_cas_same_reduce_claimed_twice_has_one_winner(tmp_path):
    # The pure CAS invariant: two workers claiming the SAME effect -> exactly one acquires, the other
    # observes the durable CLAIMED state (never two claims, never a duplicate reduce).
    path = tmp_path / "cas-reduce-twice.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    reduce_order = _reduce(
        entry_order,
        entry_projection,
        quantity=entry_order.quantity * 0.5,
        client_order_id="mng-reduce:race",
    )
    store.prepare_management(reduce_order)

    results = _race(
        [
            lambda: SqliteEffectStore(path, shadow_fee_rate=0.0).claim(
                reduce_order, _reduce_context(reduce_order), lease
            )
        ]
        * 2
    )
    for result in results:
        assert not isinstance(result, BaseException)
    assert len(_claimed(results)) == 1
    assert {r.state for r in results} == {EffectState.CLAIMED}
    assert _fill_count(path, reduce_order.client_order_id) == 0


def test_cas_add_versus_add_is_one_claim(tmp_path):
    path = tmp_path / "cas-add-add.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)

    results = _race(
        [
            lambda: SqliteEffectStore(path, shadow_fee_rate=0.0).claim(
                entry_order, _context(decision), lease
            )
        ]
        * 2
    )
    for result in results:
        assert not isinstance(result, BaseException)
    # Already claimed by the setup: neither racer may acquire it a second time.
    assert _claimed(results) == []
    assert {r.state for r in results} == {EffectState.CLAIMED}


def test_cas_cancel_versus_fill_keeps_protection_parity(tmp_path):
    # A protective leg being retired (CONSUMED) while its close fill is recorded. Whoever wins, the
    # durable end state must carry exactly one fill and a non-negative, parity-preserving debt.
    path = tmp_path / "cas-cancel-fill.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    stop = _protective_order(
        entry_order,
        entry_projection,
        client_order_id="mng-stop:cancel-race",
        stop_price=entry_order.reference_price * 0.95,
    )
    store.prepare_management(stop)
    assert store.claim(stop, _reduce_context(stop), lease).acquired
    _arm(store, stop, lease, event_id="stop-new", sequence=3)
    store.record_protection(
        ProtectionEvent(
            event_id="ack-1",
            client_order_id=entry_order.client_order_id,
            protective_client_order_id=stop.client_order_id,
            kind=ProtectionEventKind.ACKNOWLEDGED,
            protected_quantity=entry_projection.cumulative_filled_quantity,
            observed_at=NOW + timedelta(seconds=10),
        ),
        lease,
    )

    def _lose_protection():
        return SqliteEffectStore(path, shadow_fee_rate=0.0).record_protection(
            ProtectionEvent(
                event_id="lost-1",
                client_order_id=entry_order.client_order_id,
                protective_client_order_id=stop.client_order_id,
                kind=ProtectionEventKind.LOST,
                protected_quantity=entry_projection.cumulative_filled_quantity,
                observed_at=NOW + timedelta(seconds=20),
            ),
            lease,
        )

    def _fill_stop():
        return SqliteEffectStore(path, shadow_fee_rate=0.0).record_execution(
            ExecutionEvent(
                event_id="stop-fill",
                client_order_id=stop.client_order_id,
                exchange_order_id="shadow-stop:1",
                status=ExecutionStatus.FILLED,
                cumulative_filled_quantity=entry_projection.cumulative_filled_quantity,
                average_fill_price=entry_order.reference_price * 0.95,
                source_sequence=9,
                observed_at=NOW + timedelta(seconds=21),
            ),
            lease,
        )

    _race([_lose_protection, _fill_stop])
    resumed = SqliteEffectStore(path, shadow_fee_rate=0.0)
    assert _fill_count(path, stop.client_order_id) <= 1
    assert resumed.total_protection_debt_quantity() >= 0.0
    assert _open_quantity(resumed) >= 0.0
    # Whatever the interleaving, the protective leg is never both active and consumed.
    projection = resumed.read_projection(entry_order.client_order_id)
    active = dict(projection.active_protection_quantities)
    assert not (
        stop.client_order_id in active
        and stop.client_order_id in projection.retired_protection_ids
    )


def test_cas_rearm_versus_full_exit(tmp_path):
    path = tmp_path / "cas-rearm-flatten.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    position_id = _position_id(entry_order)
    version_before = _position_version(path, position_id)

    rearm = _protective_order(
        entry_order,
        entry_projection,
        client_order_id="mng-stop:rearm",
        stop_price=entry_order.reference_price * 0.96,
    )
    store.prepare_management(rearm)
    flatten = _flatten_order(entry_order, entry_projection, client_order_id="mng-reduce:flat2")
    store.prepare_management(flatten)

    results = _race(
        [
            lambda: SqliteEffectStore(path, shadow_fee_rate=0.0).claim(
                rearm, _reduce_context(rearm), lease
            ),
            lambda: SqliteEffectStore(path, shadow_fee_rate=0.0).claim(
                flatten, _reduce_context(flatten), lease
            ),
        ]
    )
    for result in results:
        assert not isinstance(result, BaseException)
    assert len(_claimed(results)) == 2  # orthogonal effects, one claim each
    # Neither claim mutated the position, so its version is monotone (unchanged) through the race.
    assert _position_version(path, position_id) == version_before

    # The flatten then settles exactly once; a stale second reduce claim is a TYPED denial.
    store.record_execution(
        _fill(flatten, event_id="flat2-fill", price=entry_order.reference_price, sequence=7),
        lease,
    )
    assert _open_quantity(store) == pytest.approx(0.0)
    stale = _reduce(
        entry_order,
        entry_projection,
        quantity=entry_order.quantity * 0.5,
        client_order_id="mng-reduce:stale-after-flat",
    )
    store.prepare_management(stale)
    outcome = store.claim(stale, _reduce_context(stale), lease)
    assert outcome.acquired is False
    assert outcome.reason == "position_not_open"
    assert _fill_count(path, flatten.client_order_id) == 1


# ------------------------------------------------------- statement-boundary crash injection


class _CrashingConnection:
    """A sqlite3 connection proxy that raises after the Nth ``execute`` (statement boundary)."""

    def __init__(self, connection: sqlite3.Connection, fail_after: int) -> None:
        self._connection = connection
        self._fail_after = fail_after
        self._count = 0

    def execute(self, *args, **kwargs):
        self._count += 1
        if self._count > self._fail_after:
            raise RuntimeError("injected crash at statement boundary")
        return self._connection.execute(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._connection, name)


@pytest.mark.parametrize("fail_after", tuple(range(1, 9)))
def test_a_crash_at_any_statement_boundary_leaves_a_legal_pending_state(
    tmp_path, fail_after
):
    path = tmp_path / f"crash-{fail_after}.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    open_before = _open_quantity(store)
    reduce_quantity = entry_order.quantity * 0.5
    reduce_order = _reduce(
        entry_order,
        entry_projection,
        quantity=reduce_quantity,
        client_order_id="mng-reduce:crash",
    )
    store.prepare_management(reduce_order)
    assert store.claim(reduce_order, _reduce_context(reduce_order), lease).acquired

    fill_event = ExecutionEvent(
        event_id="reduce-crash-fill",
        client_order_id=reduce_order.client_order_id,
        exchange_order_id="shadow-mng:crash",
        status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=reduce_quantity,
        average_fill_price=entry_order.reference_price,
        source_sequence=5,
        observed_at=NOW + timedelta(seconds=30),
    )

    crashing = SqliteEffectStore(path, shadow_fee_rate=0.0)
    real_connect = crashing._connect
    crashing._connect = lambda: _CrashingConnection(real_connect(), fail_after)
    with pytest.raises(RuntimeError):
        crashing.record_execution(fill_event, lease)

    # --- RESTART: the durable state must be all-or-nothing and legally pending. ---
    resumed = SqliteEffectStore(path, shadow_fee_rate=0.0)
    open_after = _open_quantity(resumed)
    assert open_after in (
        pytest.approx(open_before),
        pytest.approx(open_before - reduce_quantity),
    )
    assert _fill_count(path, reduce_order.client_order_id) <= 1
    assert resumed.total_protection_debt_quantity() >= 0.0
    pending = _pending(resumed, entry_order)
    projection = resumed.read_projection(reduce_order.client_order_id)
    if projection.terminal:
        assert pending is None  # the fill committed before the crash point
        assert open_after == pytest.approx(open_before - reduce_quantity)
    else:
        assert pending is not None
        assert (pending.effect_state, pending.projection_status) in _PENDING_EXIT_SCHEMA
        assert open_after == pytest.approx(open_before)

    # The retry completes exactly once (no double reduce) from the restored state.
    if not projection.terminal:
        resumed.record_execution(fill_event, lease)
        assert _fill_count(path, reduce_order.client_order_id) == 1
        assert _open_quantity(resumed) == pytest.approx(open_before - reduce_quantity)
        assert _pending(resumed, entry_order) is None


# ------------------------------------------- S0-1 recovery sweep (2026-08-05 T4 투어 봉합)


def test_stale_exit_sweep_seals_the_orphan_before_a_second_frame(tmp_path) -> None:
    """``abandon_stale_management_exit`` = 위 결함 테스트가 요구하던 "한 층 위의 가드"의 원장
    프리미티브. 봉인 후: outbox=DENIED(사유) → pending 없음 → 새 프레임의 partial 만 채워지고,
    봉인된 orphan 은 production resume 게이트(``_market_reduce``: DENIED→"denied")가 fill 전에
    끊는다 — 두 half-intent 로 전량 청산되던 경로가 닫힌다."""
    path = tmp_path / "sweep.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    open_before = _open_quantity(store)
    half = entry_order.quantity * 0.5

    first = _reduce(entry_order, entry_projection, quantity=half, client_order_id="mng-reduce:frame1")
    store.prepare_management(first)
    assert store.claim(first, _reduce_context(first), lease).acquired
    assert _pending(store, entry_order) is not None
    from auto_trade.storage.exposure_targets import _book
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        assert [row["client_order_id"] for row in _book(connection)["orders"]] == [first.client_order_id]

    sealed = store.abandon_stale_management_exit(
        first.client_order_id, NOW + timedelta(seconds=6), lease, reason="stale_exit_swept"
    )
    assert sealed is True
    assert store.outbox_state(first.client_order_id) is EffectState.DENIED
    assert _pending(store, entry_order) is None  # DENIED 는 pending 스키마에 부재 = 봉인 완료
    # The projection remains PREPARED, but the authoritative effect can never
    # execute it. Joint targets/campaign R must agree with the pending reader.
    assert store.read_projection(first.client_order_id).status is ExecutionStatus.PREPARED
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        book = _book(connection)
        assert book["orders"] == []
        assert sum(row["quantity"] for row in book["positions"]) == open_before
    # 멱등: 이미 terminal 인 행의 재봉인은 False(재기록 없음)
    assert (
        store.abandon_stale_management_exit(
            first.client_order_id, NOW + timedelta(seconds=7), lease, reason="stale_exit_swept"
        )
        is False
    )

    # 새 프레임의 동일 50% intent 만 정상 체결 — 초과 청산 없음
    second = _reduce(entry_order, entry_projection, quantity=half, client_order_id="mng-reduce:frame2")
    store.prepare_management(second)
    assert store.claim(second, _reduce_context(second), lease).acquired
    store.record_execution(
        _fill(second, event_id="frame2-fill", price=entry_order.reference_price, sequence=6),
        lease,
    )
    assert _open_quantity(store) == pytest.approx(open_before - half)


def test_stale_exit_sweep_never_rewrites_economics_or_non_reduce_effects(tmp_path) -> None:
    """봉인 범위 잠금: 체결이 기록된 reduce(경제 효과 실재)와 PROTECT 는 봉인 불가."""
    path = tmp_path / "sweep-scope.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)

    filled = _reduce(
        entry_order, entry_projection,
        quantity=entry_order.quantity * 0.25, client_order_id="mng-reduce:filled",
    )
    store.prepare_management(filled)
    assert store.claim(filled, _reduce_context(filled), lease).acquired
    store.record_execution(
        _fill(filled, event_id="filled-fill", price=entry_order.reference_price, sequence=6),
        lease,
    )
    assert (
        store.abandon_stale_management_exit(
            filled.client_order_id, NOW + timedelta(seconds=8), lease, reason="stale_exit_swept"
        )
        is False  # 경제 효과가 기록된 행은 절대 DENIED 로 재기록하지 않는다
    )

    protect = _protective_order(
        entry_order, entry_projection, client_order_id="mng-stop:sweep",
        stop_price=entry_order.reference_price * 0.95,
    )
    store.prepare_management(protect)
    assert store.claim(protect, _reduce_context(protect), lease).acquired
    with pytest.raises(ApprovalConflict):
        store.abandon_stale_management_exit(
            protect.client_order_id, NOW + timedelta(seconds=9), lease, reason="stale_exit_swept"
        )


def test_sealed_reduce_refuses_an_economic_fill_at_the_store(tmp_path) -> None:
    """grok REFUTE S2(2026-08-05): DENIED 봉인은 앱 resume 게이트만이 아니라 **원장 불변식**이어야
    한다 — 봉인 후 record_execution 의 경제 이벤트(FILLED/PARTIAL)는 원장이 직접 거부한다."""
    path = tmp_path / "sealed-fill.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    orphan = _reduce(
        entry_order, entry_projection,
        quantity=entry_order.quantity * 0.5, client_order_id="mng-reduce:sealed",
    )
    store.prepare_management(orphan)
    assert store.claim(orphan, _reduce_context(orphan), lease).acquired
    assert store.abandon_stale_management_exit(
        orphan.client_order_id, NOW + timedelta(seconds=6), lease, reason="stale_exit_swept"
    )
    open_before = _open_quantity(store)
    with pytest.raises(ApprovalConflict, match="sealed"):
        store.record_execution(
            _fill(orphan, event_id="sealed-fill", price=entry_order.reference_price, sequence=6),
            lease,
        )
    assert _open_quantity(store) == pytest.approx(open_before)  # 원장 무변


def test_full_flatten_reduce_is_exempt_from_the_sweep(tmp_path) -> None:
    """close_position(전량/kill flatten) orphan 은 봉인 대상이 아니다 — 중복 flatten 은 무해하고
    (두 번째는 닫을 것이 없다) 봉인은 동결 프레임에서 kill/full exit 만 지연시킨다."""
    path = tmp_path / "flatten-exempt.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, _decision, lease = _open_position(store, path)
    flatten = _flatten_order(
        entry_order, entry_projection, client_order_id="mng-reduce:flatten-orphan"
    )
    store.prepare_management(flatten)
    assert store.claim(flatten, _reduce_context(flatten), lease).acquired
    assert (
        store.abandon_stale_management_exit(
            flatten.client_order_id, NOW + timedelta(seconds=6), lease, reason="stale_exit_swept"
        )
        is False
    )
    assert store.outbox_state(flatten.client_order_id) is EffectState.CLAIMED  # 봉인 안 됨
