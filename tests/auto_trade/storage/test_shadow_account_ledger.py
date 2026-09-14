from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.execution.models import (
    ManagementApproval,
    OrderAction,
    OrderKind,
    PositionRef,
    build_approved_order,
    build_protective_order,
    build_reduce_order,
)
from auto_trade.storage.effect_store import PositionMarker, SqliteEffectStore
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import RiskLimits
from auto_trade.setup.models import PriceBand
from auto_trade.strategies.models import Side
from tests.auto_trade.entry.test_models_idempotency import _cell_key, _evidence, _scenario
from tests.auto_trade.execution.test_models_approval import (
    NOW,
    _context,
    _decision_and_intent,
    _order,
)
from tests.auto_trade.risk.test_engine import _bracket, _edge, _feasibility, _portfolio


def _all_shadow_fills(store: SqliteEffectStore):
    # This helper means "all facts known to this test process", not a historical PIT cut.  The
    # physical visibility clock is deliberately independent from the fixtures' July event clock.
    return store.read_shadow_fills(as_of=datetime.now(timezone.utc) + timedelta(days=1))


def _lease(path):
    return SqliteOwnershipStore(path).acquire(
        "effect-outbox", "shadow-account-test", NOW, timedelta(minutes=10)
    )


def _claim_entry(store, order, decision, lease) -> None:
    """Claim a prepared entry (priming the durable authority to its versions) so the entry
    fill carries the claim-time kill epoch the record_execution TOCTOU guard requires.

    The production entry lane always claims before filling; a direct prepare->fill now fails
    closed (정책3). The durable authority row is otherwise unused by these ledger tests, so
    priming it is transparent to every fee/net-r/account assertion.
    """
    authority = store.authority_store()
    authority.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    authority.clear()
    assert store.claim(order, _context(decision), lease).acquired


def _fill(
    order,
    *,
    event_id: str,
    price: float,
    sequence: int = 1,
    observed_at=None,
    available_at=None,
):
    return ExecutionEvent(
        event_id=event_id,
        client_order_id=order.client_order_id,
        exchange_order_id=f"exchange:{order.client_order_id}",
        status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=order.quantity,
        average_fill_price=price,
        source_sequence=sequence,
        observed_at=(
            observed_at if observed_at is not None else NOW + timedelta(seconds=sequence)
        ),
        available_at=available_at,
    )


def _protective_close(entry_order, projection, *, stop_price: float):
    approval = ManagementApproval(
        management_approval_id="account-stop-close",
        position_ref=PositionRef(
            scenario_id=entry_order.scenario_id,
            leg_id=entry_order.leg_id,
            symbol=entry_order.symbol,
            side=entry_order.side,
        ),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=stop_price,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    return build_protective_order(
        approval,
        projection,
        client_order_id="account-stop-order",
    )


def _entry_order_qty_10(client_order_id: str):
    # A controlled LONG entry of exactly 10 units at reference 100 (notional 1000,
    # risk_cash 50 — both within the shared reservation's 1800/90 envelope) so the
    # fee-identity and delta-vs-cumulative pins can assert quant hand-calc figures
    # against round numbers instead of the sizing-derived default quantity.
    decision, intent = _decision_and_intent()
    order = build_approved_order(
        intent=intent,
        approval=decision.approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id=client_order_id,
        quantity=10.0,
    )
    return order, decision


def _take_profit_close(entry_order, projection, *, take_profit_price: float):
    approval = ManagementApproval(
        management_approval_id="account-tp-close",
        position_ref=PositionRef(
            scenario_id=entry_order.scenario_id,
            leg_id=entry_order.leg_id,
            symbol=entry_order.symbol,
            side=entry_order.side,
        ),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=None,
        take_profit_price=take_profit_price,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    return build_protective_order(
        approval,
        projection,
        client_order_id="account-tp-order",
    )


def _reduce(entry_order, projection, *, quantity: float, client_order_id: str):
    approval = ManagementApproval(
        management_approval_id=f"reduce-{client_order_id}",
        position_ref=PositionRef(
            scenario_id=entry_order.scenario_id,
            leg_id=entry_order.leg_id,
            symbol=entry_order.symbol,
            side=entry_order.side,
        ),
        action=OrderAction.REDUCE,
        quantity=quantity,
        close_position=False,
        stop_price=None,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    return build_reduce_order(
        approval,
        projection,
        client_order_id=client_order_id,
        close_reason="manage:test",
    )


def _entry_order_for_side(side: Side):
    if side is Side.LONG:
        return _order()
    base = _scenario()
    scenario = replace(
        base,
        input_digest="scenario-short-digest",
        side=Side.SHORT,
        invalidation=replace(base.invalidation, boundary=105.0),
        payoff=replace(
            base.payoff,
            targets=(
                replace(
                    base.payoff.targets[0],
                    band=PriceBand(89.0, 91.0, 90.0),
                ),
            ),
        ),
    )
    intent = build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        decision_id="decision-short",
        cell_key=_cell_key(side=Side.SHORT),
    )
    decision = evaluate_entry_intent(
        intent,
        _edge(side=Side.SHORT),
        _feasibility(
            as_of=NOW - timedelta(seconds=1),
            expires_at=NOW + timedelta(seconds=30),
        ),
        _portfolio(as_of=NOW),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    return (
        build_approved_order(
            intent=intent,
            approval=decision.approval,
            action=OrderAction.ENTRY,
            order_kind=OrderKind.MARKET,
            client_order_id="v3-approval-short",
            quantity=decision.approval.quantity,
        ),
        decision,
    )


def _activate_protective(store, order, lease, *, observed_at=NOW + timedelta(seconds=1)):
    return store.record_execution(
        ExecutionEvent(
            event_id=f"new:{order.client_order_id}",
            client_order_id=order.client_order_id,
            exchange_order_id=f"shadow:{order.client_order_id}",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=observed_at,
        ),
        lease,
    )


def _protective_position(entry_order, *, quantity=None):
    from auto_trade.execution.shadow import ProtectivePositionSnapshot

    return ProtectivePositionSnapshot(
        entry_order.scenario_id,
        entry_order.leg_id,
        entry_order.symbol,
        entry_order.side,
        entry_order.quantity if quantity is None else quantity,
    )


def _position_id(order) -> str:
    return f"{order.scenario_id}:{order.leg_id}:{order.symbol}:{order.side.value}"


def _position_row(path, position_id):
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            "SELECT * FROM shadow_account_positions WHERE position_id = ?",
            (position_id,),
        ).fetchone()


# ============================ 42i-a R/MFE ledger ============================


def test_position_version_and_peak_track_each_fill(tmp_path) -> None:
    # A fill advances the mutation counter (the CAS token) and folds a favorable price into the
    # monotonic peak: the entry opens at version 1 seeded at the fill price; a partial reduce at a
    # higher price advances to version 2 and lifts the peak.
    path = tmp_path / "version-peak.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _entry_order_qty_10("vp-entry")
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="vp-entry-fill", price=100.0), lease
    )
    position_id = _position_id(entry_order)
    opened = _position_row(path, position_id)
    assert opened["position_version"] == 1
    assert opened["peak_favorable_price"] == pytest.approx(100.0)

    reduce_order = _reduce(
        entry_order, entry_projection, quantity=4.0, client_order_id="vp-reduce"
    )
    store.prepare_management(reduce_order)
    store.record_execution(
        _fill(reduce_order, event_id="vp-reduce-fill", price=120.0, sequence=2), lease
    )
    reduced = _position_row(path, position_id)
    assert reduced["position_version"] == 2
    assert reduced["peak_favorable_price"] == pytest.approx(120.0)  # max(100, 120)


def test_note_position_mark_tracks_long_high_water_mark(tmp_path) -> None:
    path = tmp_path / "peak-long.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    order, decision = _order()
    store.prepare(order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, order, decision, lease)
    store.record_execution(_fill(order, event_id="pm-long-entry", price=100.0), lease)
    position_id = _position_id(order)

    store.note_position_mark(position_id, 110.0)
    store.note_position_mark(position_id, 105.0)  # a lower mark never rewinds the peak
    assert _position_row(path, position_id)["peak_favorable_price"] == pytest.approx(110.0)
    store.note_position_mark(position_id, 115.0)  # a higher mark advances it
    assert _position_row(path, position_id)["peak_favorable_price"] == pytest.approx(115.0)

    with pytest.raises(ValueError, match="finite and positive"):
        store.note_position_mark(position_id, 0.0)


def test_note_position_mark_tracks_short_low_water_mark(tmp_path) -> None:
    path = tmp_path / "peak-short.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    order, decision = _entry_order_for_side(Side.SHORT)
    store.prepare(order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, order, decision, lease)
    store.record_execution(_fill(order, event_id="pm-short-entry", price=100.0), lease)
    position_id = _position_id(order)

    store.note_position_mark(position_id, 95.0)
    store.note_position_mark(position_id, 97.0)  # a higher mark is adverse for a short — ignored
    assert _position_row(path, position_id)["peak_favorable_price"] == pytest.approx(95.0)
    store.note_position_mark(position_id, 90.0)  # a lower mark is favorable — advances
    assert _position_row(path, position_id)["peak_favorable_price"] == pytest.approx(90.0)


def test_note_position_mark_scopes_by_position_id_not_symbol(tmp_path) -> None:
    # F3: two positions on the SAME symbol must not share a peak (a symbol-scoped update bled one
    # position's mark into the other). Scoping by position_id isolates them.
    path = tmp_path / "peak-isolation.sqlite3"
    store = SqliteEffectStore(path)
    first_id = "s1:leg:BTCUSDT:long"
    second_id = "s2:leg:BTCUSDT:long"
    with sqlite3.connect(path) as connection:
        for position_id in (first_id, second_id):
            connection.execute(
                "INSERT INTO shadow_account_positions (position_id, symbol, side, quantity, "
                "average_entry_price, position_version, peak_favorable_price) "
                "VALUES (?, 'BTCUSDT', 'long', 1.0, 100.0, 1, 100.0)",
                (position_id,),
            )

    store.note_position_mark(first_id, 130.0)

    assert _position_row(path, first_id)["peak_favorable_price"] == pytest.approx(130.0)
    assert _position_row(path, second_id)["peak_favorable_price"] == pytest.approx(100.0)


def test_position_marker_commits_atomically_with_the_fill(tmp_path, monkeypatch) -> None:
    # F1: a tp1_consumed marker rides the reduce fill's transaction. Both persist together, a
    # marker-apply failure rolls back the fill too, and a replay stays idempotent.
    path = tmp_path / "atomic-marker.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _entry_order_qty_10("marker-entry")
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="marker-entry-fill", price=100.0), lease
    )
    position_id = _position_id(entry_order)
    reduce_order = _reduce(
        entry_order, entry_projection, quantity=4.0, client_order_id="marker-reduce"
    )
    store.prepare_management(reduce_order)
    reduce_fill = _fill(reduce_order, event_id="marker-reduce-fill", price=120.0, sequence=2)
    marker = PositionMarker(position_id, "tp1_consumed", NOW + timedelta(seconds=5))

    # A marker-application failure rolls back the whole batch — the fill does NOT persist.
    def _boom(*_args, **_kwargs):
        raise RuntimeError("marker boom")

    monkeypatch.setattr(store, "_apply_position_marker", _boom)
    with pytest.raises(RuntimeError, match="marker boom"):
        store.record_execution_batch((reduce_fill,), lease, position_markers=(marker,))
    assert _position_row(path, position_id)["quantity"] == pytest.approx(10.0)  # un-reduced
    assert _position_row(path, position_id)["tp1_consumed_at"] is None
    assert store.read_projection("marker-reduce").status is ExecutionStatus.PREPARED

    # Without the failure: fill + marker commit together.
    monkeypatch.undo()
    store.record_execution_batch((reduce_fill,), lease, position_markers=(marker,))
    row = _position_row(path, position_id)
    assert row["quantity"] == pytest.approx(6.0)  # reduced
    assert row["tp1_consumed_at"] == marker.at.isoformat()

    # Replay is idempotent — no double reduce, marker unchanged.
    store.record_execution_batch((reduce_fill,), lease, position_markers=(marker,))
    row = _position_row(path, position_id)
    assert row["quantity"] == pytest.approx(6.0)
    assert row["tp1_consumed_at"] == marker.at.isoformat()


def test_position_marker_rejects_unknown_kind_and_naive_time() -> None:
    with pytest.raises(ValueError, match="unknown position marker kind"):
        PositionMarker("s:leg:BTCUSDT:long", "not_a_kind", NOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        PositionMarker("s:leg:BTCUSDT:long", "tp1_consumed", NOW.replace(tzinfo=None))


def test_legacy_shadow_positions_migrate_preserving_data(tmp_path) -> None:
    # A pre-42i-a DB (5-column shadow_account_positions) opened by the new code gains the three
    # R/MFE columns at their conservative defaults, and the existing position row is preserved.
    path = tmp_path / "legacy-positions.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE shadow_account_positions (
                position_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                quantity REAL NOT NULL,
                average_entry_price REAL NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO shadow_account_positions VALUES "
            "('legacy:leg:BTCUSDT:long', 'BTCUSDT', 'long', 3.0, 100.0)"
        )

    SqliteEffectStore(path)

    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(shadow_account_positions)")
        }
        row = connection.execute(
            "SELECT * FROM shadow_account_positions "
            "WHERE position_id = 'legacy:leg:BTCUSDT:long'"
        ).fetchone()
    assert {"position_version", "peak_favorable_price", "tp1_consumed_at"} <= columns
    assert row["quantity"] == pytest.approx(3.0)  # existing data untouched
    assert row["average_entry_price"] == pytest.approx(100.0)
    assert row["position_version"] == 0  # conservative default (pre-CAS position)
    assert row["peak_favorable_price"] is None
    assert row["tp1_consumed_at"] is None


def test_open_protected_position_exposes_r_mfe_ledger_fields(tmp_path) -> None:
    path = tmp_path / "opp-fields.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_fill = _fill(entry_order, event_id="opp-entry", price=entry_order.reference_price)
    entry_projection = store.record_execution(entry_fill, lease)
    protective = _protective_close(
        entry_order, entry_projection, stop_price=entry_order.reference_price * 0.99
    )
    store.prepare_management(protective)
    _activate_protective(store, protective, lease)  # STOP leg NEW -> position is now readable

    (pos,) = store.read_open_protective_positions()
    # initial_risk_cash / initial_quantity are JOINED from the entry order fact (no dual on the
    # position row); their ratio is the favorable-R denominator.
    assert pos.initial_risk_cash == pytest.approx(entry_order.risk_cash)
    assert pos.initial_quantity == pytest.approx(entry_order.quantity)
    assert pos.first_fill_at == entry_fill.observed_at  # the position-open instant
    assert pos.position_version == 1
    assert pos.peak_favorable_price == pytest.approx(entry_order.reference_price)
    assert pos.tp1_consumed is False

    # A mark move (position-id scoped) and a tp1_consumed marker on a partial reduce both round-trip.
    store.note_position_mark(_position_id(entry_order), entry_order.reference_price * 1.05)
    reduce_order = _reduce(
        entry_order,
        entry_projection,
        quantity=entry_order.quantity * 0.4,
        client_order_id="opp-reduce",
    )
    store.prepare_management(reduce_order)
    store.record_execution_batch(
        (
            _fill(
                reduce_order,
                event_id="opp-reduce-fill",
                price=entry_order.reference_price * 1.05,
                sequence=2,
            ),
        ),
        lease,
        position_markers=(
            PositionMarker(_position_id(entry_order), "tp1_consumed", NOW + timedelta(seconds=10)),
        ),
    )
    (updated,) = store.read_open_protective_positions()
    assert updated.peak_favorable_price == pytest.approx(entry_order.reference_price * 1.05)
    assert updated.tp1_consumed is True
    # initial_quantity stays the ORIGINAL entry qty (denominator is partial-invariant).
    assert updated.initial_quantity == pytest.approx(entry_order.quantity)


def test_first_fill_at_is_the_earliest_entry_fill(tmp_path) -> None:
    # F4: a multi-fill entry anchors first_fill_at on the EARLIEST fill, distinct from the entry
    # projection's last_observed_at (the LAST fill) — the time-budget must not drift open.
    path = tmp_path / "multi-fill.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _entry_order_qty_10("mf-entry")
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    first_at = NOW + timedelta(seconds=1)
    last_at = NOW + timedelta(seconds=5)
    store.record_execution(
        ExecutionEvent(
            event_id="mf-partial",
            client_order_id=entry_order.client_order_id,
            exchange_order_id=f"exchange:{entry_order.client_order_id}",
            status=ExecutionStatus.PARTIALLY_FILLED,
            cumulative_filled_quantity=4.0,
            average_fill_price=100.0,
            source_sequence=1,
            observed_at=first_at,
        ),
        lease,
    )
    entry_projection = store.record_execution(
        ExecutionEvent(
            event_id="mf-full",
            client_order_id=entry_order.client_order_id,
            exchange_order_id=f"exchange:{entry_order.client_order_id}",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=10.0,
            average_fill_price=100.0,
            source_sequence=2,
            observed_at=last_at,
        ),
        lease,
    )
    protective = _protective_close(entry_order, entry_projection, stop_price=99.0)
    store.prepare_management(protective)
    _activate_protective(store, protective, lease)

    (pos,) = store.read_open_protective_positions()
    assert pos.first_fill_at == first_at  # earliest fill (the true open instant)
    assert pos.entry_projection.last_observed_at == last_at  # contrast: the LAST observation


def test_shadow_fill_as_of_excludes_late_available_backdated_fill(tmp_path) -> None:
    path = tmp_path / "fill-availability.sqlite3"
    available_at = NOW + timedelta(minutes=10)
    store = SqliteEffectStore(
        path, shadow_fee_rate=0.0, knowledge_clock=lambda: available_at
    )
    order, decision = _entry_order_qty_10("late-backfill-entry")
    store.prepare(order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, order, decision, lease)
    event_time = NOW + timedelta(seconds=1)
    store.record_execution(
        _fill(
            order,
            event_id="late-backfill-fill",
            price=100.0,
            observed_at=event_time,
            available_at=available_at,
        ),
        lease,
    )

    assert store.read_shadow_fills(as_of=NOW + timedelta(minutes=5)) == ()
    assert store.read_shadow_fills(as_of=available_at)[0].event_id == "late-backfill-fill"


def test_fill_accounting_is_exactly_once_durable_and_charges_positive_fees(tmp_path) -> None:
    path = tmp_path / "account.sqlite3"
    seed = 1_000.0
    fee_rate = 0.001
    store = SqliteEffectStore(
        path,
        shadow_seed_equity=seed,
        shadow_fee_rate=fee_rate,
        shadow_peak_sanity_max=0.25,
    )
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_price = entry_order.reference_price
    entry_fill = _fill(entry_order, event_id="account-entry-fill", price=entry_price)
    entry_projection = store.record_execution(entry_fill, lease)

    stop_price = entry_price * 0.99
    protective = _protective_close(entry_order, entry_projection, stop_price=stop_price)
    store.prepare_management(protective)
    protective_projection = _activate_protective(store, protective, lease)
    close_fill = replace(
        _fill(
            protective,
            event_id="account-stop-fill",
            price=stop_price,
            sequence=2,
        ),
        exchange_order_id=protective_projection.exchange_order_id,
    )
    store.record_execution(close_fill, lease)

    state = store.read_shadow_account()
    quantity = entry_order.quantity
    expected_realized = (stop_price - entry_price) * quantity
    expected_fees = (
        entry_price * quantity * fee_rate + stop_price * quantity * fee_rate
    )
    assert state.realized_pnl == pytest.approx(expected_realized)
    assert state.fees_paid == pytest.approx(expected_fees)
    assert state.cash_balance == pytest.approx(seed + expected_realized - expected_fees)
    assert state.open_positions == ()

    # Exact event replay after restart must not charge or realize twice.
    restarted = SqliteEffectStore(
        path,
        shadow_seed_equity=seed,
        shadow_fee_rate=fee_rate,
        shadow_peak_sanity_max=0.25,
    )
    assert restarted.record_execution(close_fill, lease) == store.read_projection(
        protective.client_order_id
    )
    assert restarted.read_shadow_account() == state


def _fill_risk_drifts(path):
    with sqlite3.connect(path) as connection:
        return {
            row[0]: row[1]
            for row in connection.execute(
                "SELECT action, fill_risk_drift FROM shadow_account_fills"
            )
        }


def test_risk_increasing_fills_record_their_drift_and_close_side_rows_stay_null(
    tmp_path,
) -> None:
    """계측 (2026-07-28): 진입 리스크-드리프트는 체결과 같은 트랜잭션에 durable 로 남는다.

    The recorded value is the approval's OWN coordinates — the fill price against the stop 06
    approved, over the per-unit risk it sized with (100 / 95 / 5.0 in this fixture) — i.e. exactly
    the ratio the two fill lanes gate on. A close-side row has no entry budget to drift from, so it
    stays NULL rather than being back-filled with a fabricated 1.0.
    """
    path = tmp_path / "drift-metric.sqlite3"
    store = SqliteEffectStore(path, shadow_seed_equity=10_000.0, shadow_fee_rate=0.0)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    # The approval's OWN sizing coordinate (since 2026-09-03 E-1/E-4 this is the adverse band edge /
    # approval-time top-of-book, not the band reference — so derive, never hard-code, the ruler).
    assert entry_order.reference_price == pytest.approx(decision.approval.approved_entry_price)
    assert entry_order.stop_price == pytest.approx(95.0)
    unit_risk = abs(entry_order.reference_price - entry_order.stop_price)
    fill_price = entry_order.reference_price + 1.0
    expected_drift = abs(fill_price - entry_order.stop_price) / unit_risk

    # A fill 1.0 above the approved sizing coordinate drifts by (unit_risk + 1) / unit_risk.
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="drift-entry-fill", price=fill_price), lease
    )
    assert _fill_risk_drifts(path) == {OrderAction.ENTRY.value: pytest.approx(expected_drift)}

    protective = _protective_close(entry_order, entry_projection, stop_price=95.0)
    store.prepare_management(protective)
    protective_projection = _activate_protective(store, protective, lease)
    store.record_execution(
        replace(
            _fill(protective, event_id="drift-stop-fill", price=95.0, sequence=2),
            exchange_order_id=protective_projection.exchange_order_id,
        ),
        lease,
    )
    drifts = _fill_risk_drifts(path)
    assert drifts[OrderAction.ENTRY.value] == pytest.approx(expected_drift)
    assert drifts[OrderAction.PROTECT.value] is None


def test_fill_risk_drift_column_is_added_by_migration_without_touching_existing_rows(
    tmp_path,
) -> None:
    """A pre-slice live database gains the column on the next boot; its old rows read NULL."""
    path = tmp_path / "drift-migration.sqlite3"
    store = SqliteEffectStore(path, shadow_seed_equity=10_000.0, shadow_fee_rate=0.0)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    store.record_execution(
        _fill(entry_order, event_id="migration-entry-fill", price=100.0), lease
    )
    before = store.read_shadow_account()

    # Rewind the schema to its pre-slice shape, then re-open exactly as a restart would.
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE shadow_account_fills DROP COLUMN fill_risk_drift")
        assert "fill_risk_drift" not in {
            row[1]
            for row in connection.execute("PRAGMA table_info(shadow_account_fills)")
        }

    restarted = SqliteEffectStore(path, shadow_seed_equity=10_000.0, shadow_fee_rate=0.0)
    assert restarted.read_shadow_account() == before
    assert _fill_risk_drifts(path) == {OrderAction.ENTRY.value: None}


def test_simulated_protective_fill_records_fee_inclusive_net_r_exactly_once(tmp_path) -> None:
    from auto_trade.execution.shadow import PublicTrade, simulate_protective_triggers

    path = tmp_path / "net-r.sqlite3"
    fee_rate = 0.001
    store = SqliteEffectStore(path, shadow_fee_rate=fee_rate)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_fill = _fill(
        entry_order,
        event_id="net-r-entry-fill",
        price=entry_order.reference_price,
    )
    entry_projection = store.record_execution(entry_fill, lease)
    stop_price = entry_order.reference_price * 0.99
    protective = _protective_close(entry_order, entry_projection, stop_price=stop_price)
    store.prepare_management(protective)
    protective_projection = _activate_protective(store, protective, lease)

    events = simulate_protective_triggers(
        (protective,),
        PublicTrade(
            entry_order.symbol,
            "net-r-stop-trade",
            stop_price,
            entry_order.quantity,
            NOW + timedelta(seconds=2),
            2,
        ),
        projections=(protective_projection,),
        position=_protective_position(entry_order),
        taker_fee_rate=fee_rate,
        latency_adverse_move_bps=0.0,
    )
    assert len(events) == 1
    close_projection = store.record_execution(events[0], lease)

    assert close_projection.status is ExecutionStatus.FILLED
    before_close = store.read_shadow_fills(as_of=NOW + timedelta(seconds=1))
    assert all(item.event_id != events[0].event_id for item in before_close)
    fills = _all_shadow_fills(store)
    close = next(item for item in fills if item.event_id == events[0].event_id)
    assert close.strategy_id == entry_order.cell_key.strategy_id
    assert close.regime == entry_order.cell_key.regime
    assert close.position_side is entry_order.cell_key.side
    assert close.style == entry_order.cell_key.style
    assert close.correlation_cluster == decision.reservation.correlation_cluster
    realized = (stop_price - entry_order.reference_price) * entry_order.quantity
    entry_fee = entry_order.reference_price * entry_order.quantity * fee_rate
    exit_fee = stop_price * entry_order.quantity * fee_rate
    expected_net_r = (realized - entry_fee - exit_fee) / entry_order.risk_cash
    assert close.initial_risk_cash == pytest.approx(entry_order.risk_cash)
    assert close.net_pnl == pytest.approx(realized - entry_fee - exit_fee)
    assert close.net_r == pytest.approx(expected_net_r)
    assert close.net_r < 0
    assert close.slippage_bps == pytest.approx(0.0)
    assert close.source_frame_id == "trade:net-r-stop-trade"
    assert close.book_observed_at == NOW + timedelta(seconds=2)
    assert close.economics_digest is not None
    assert len(close.economics_digest) == 64
    assert close.allocated_funding_quote == pytest.approx(0.0)

    with pytest.raises(ValueError, match="as_of must be timezone-aware"):
        store.read_shadow_fills(as_of=NOW.replace(tzinfo=None))

    before = store.read_shadow_account()
    assert store.record_execution(events[0], lease) == close_projection
    assert store.read_shadow_account() == before
    assert _all_shadow_fills(
        SqliteEffectStore(path, shadow_fee_rate=fee_rate)
    ) == fills


def test_same_bar_bracket_fill_and_sibling_cancel_commit_atomically(tmp_path) -> None:
    from auto_trade.execution.approval import ApprovalConflict
    from auto_trade.execution.protection import protection_ack_event
    from auto_trade.execution.shadow import PublicCandle, simulate_protective_triggers
    from auto_trade.market_data.models import CandleBar

    path = tmp_path / "atomic-protective-bracket.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="atomic-bracket-entry", price=100.0),
        lease,
    )
    stop = _protective_close(entry_order, entry_projection, stop_price=90.0)
    take_profit = build_protective_order(
        ManagementApproval(
            management_approval_id="atomic-take-profit-approval",
            position_ref=PositionRef(
                entry_order.scenario_id,
                entry_order.leg_id,
                entry_order.symbol,
                entry_order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=None,
            take_profit_price=110.0,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        entry_projection,
        client_order_id="atomic-take-profit-order",
    )
    store.prepare_management(stop)
    store.prepare_management(take_profit)
    stop_projection = _activate_protective(
        store, stop, lease, observed_at=NOW + timedelta(seconds=1)
    )
    take_profit_projection = _activate_protective(
        store, take_profit, lease, observed_at=NOW + timedelta(seconds=1)
    )
    protected_parent = store.record_protection(
        protection_ack_event(
            entry_projection,
            stop,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )
    source = PublicCandle(
        entry_order.symbol,
        "atomic-both-touched",
        CandleBar(
            open_time=NOW + timedelta(seconds=3),
            close_time=NOW + timedelta(minutes=1),
            open=100.0,
            high=111.0,
            low=89.0,
            close=100.0,
            volume=10.0,
        ),
        NOW + timedelta(minutes=1),
        3,
    )
    events = simulate_protective_triggers(
        (take_profit, stop),
        source,
        projections=(take_profit_projection, stop_projection),
        position=_protective_position(entry_order),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )
    assert [event.status for event in events] == [
        ExecutionStatus.FILLED,
        ExecutionStatus.CANCELED,
    ]
    assert events[0].client_order_id == stop.client_order_id

    with pytest.raises(ApprovalConflict, match="complete active bracket"):
        store.record_execution(events[0], lease)
    assert store.read_projection(stop.client_order_id) == stop_projection
    assert store.read_projection(take_profit.client_order_id) == take_profit_projection
    assert store.read_projection(entry_order.client_order_id) == protected_parent
    assert store.read_shadow_account().open_positions

    bad_events = (events[0], replace(events[1], exchange_order_id="wrong-sibling-id"))
    with pytest.raises(ValueError, match="exchange order id"):
        store.record_execution_batch(bad_events, lease)
    assert store.read_projection(stop.client_order_id) == stop_projection
    assert store.read_projection(take_profit.client_order_id) == take_profit_projection
    assert store.read_projection(entry_order.client_order_id) == protected_parent
    assert store.read_shadow_account().open_positions

    terminal = store.record_execution_batch(events, lease)
    assert terminal[0].status is ExecutionStatus.FILLED
    assert terminal[1].status is ExecutionStatus.CANCELED
    assert store.read_shadow_account().open_positions == ()
    retired_parent = store.read_projection(entry_order.client_order_id)
    assert retired_parent.active_protection_quantities == ()
    assert stop.client_order_id in retired_parent.retired_protection_ids

    restarted = SqliteEffectStore(path, shadow_fee_rate=0.0)
    assert restarted.record_execution_batch(events, lease) == terminal
    assert restarted.read_projection(entry_order.client_order_id) == retired_parent
    assert restarted.read_shadow_account().open_positions == ()


def test_canceled_unfilled_stop_produces_durable_protection_loss(tmp_path) -> None:
    from auto_trade.execution.protection import protection_ack_event

    path = tmp_path / "protection-loss.sqlite3"
    store = SqliteEffectStore(path)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="loss-entry-fill", price=entry_order.reference_price),
        lease,
    )
    stop_price = entry_order.reference_price * 0.99
    protective = _protective_close(entry_order, entry_projection, stop_price=stop_price)
    store.prepare_management(protective)
    working = store.record_execution(
        ExecutionEvent(
            event_id="loss-stop-new",
            client_order_id=protective.client_order_id,
            exchange_order_id="shadow-loss-stop",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )
    entry_projection = store.record_protection(
        protection_ack_event(
            entry_projection,
            protective,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=3),
        ),
        lease,
    )
    assert entry_projection.protection_debt_quantity == 0.0
    canceled = store.record_execution(
        ExecutionEvent(
            event_id="loss-stop-canceled",
            client_order_id=protective.client_order_id,
            exchange_order_id=working.exchange_order_id,
            status=ExecutionStatus.CANCELED,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=4),
        ),
        lease,
    )

    updated = store.read_projection(entry_order.client_order_id)
    assert updated.protected_quantity == 0.0
    assert updated.protection_debt_quantity == pytest.approx(entry_order.quantity)
    restarted = SqliteEffectStore(path)
    assert restarted.read_projection(entry_order.client_order_id) == updated
    assert restarted.total_protection_debt_quantity() == pytest.approx(entry_order.quantity)


@pytest.mark.parametrize("side", (Side.LONG, Side.SHORT))
@pytest.mark.parametrize("outcome", ("stop", "take_profit"))
def test_stop_and_take_profit_net_r_are_symmetric_for_long_and_short(
    tmp_path, side, outcome
) -> None:
    from auto_trade.execution.shadow import PublicTrade, simulate_protective_triggers

    path = tmp_path / f"net-r-{side.value}-{outcome}.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _entry_order_for_side(side)
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(
            entry_order,
            event_id=f"entry-{side.value}-{outcome}",
            price=entry_order.reference_price,
        ),
        lease,
    )
    risk_per_unit = entry_order.risk_cash / entry_order.quantity
    if outcome == "stop":
        exit_price = entry_order.stop_price
        stop_price = exit_price
        take_profit_price = None
        expected_net_r = -1.0
    else:
        direction = 1.0 if side is Side.LONG else -1.0
        exit_price = entry_order.reference_price + direction * 2.0 * risk_per_unit
        stop_price = None
        take_profit_price = exit_price
        expected_net_r = 2.0
    protective = build_protective_order(
        ManagementApproval(
            management_approval_id=f"approval-{side.value}-{outcome}",
            position_ref=PositionRef(
                entry_order.scenario_id,
                entry_order.leg_id,
                entry_order.symbol,
                side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=stop_price,
            take_profit_price=take_profit_price,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        entry_projection,
        client_order_id=f"protective-{side.value}-{outcome}",
    )
    store.prepare_management(protective)
    protective_projection = _activate_protective(store, protective, lease)
    event = simulate_protective_triggers(
        (protective,),
        PublicTrade(
            entry_order.symbol,
            f"trigger-{side.value}-{outcome}",
            exit_price,
            entry_order.quantity,
            NOW + timedelta(seconds=2),
            2,
        ),
        projections=(protective_projection,),
        position=_protective_position(entry_order),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )[0]

    store.record_execution(event, lease)

    close = next(
        item for item in _all_shadow_fills(store) if item.event_id == event.event_id
    )
    assert close.net_r == pytest.approx(expected_net_r)
    assert store.read_shadow_account().open_positions == ()


def test_mark_price_rejection_persists_working_type_without_account_mutation(
    tmp_path,
) -> None:
    import sqlite3

    from auto_trade.execution.approval import ApprovalConflict
    from auto_trade.execution.models import WorkingType
    from auto_trade.execution.shadow import PublicTrade, simulate_protective_triggers

    path = tmp_path / "mark-reject.sqlite3"
    store = SqliteEffectStore(path)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="mark-entry-fill", price=entry_order.reference_price),
        lease,
    )
    protective = build_protective_order(
        ManagementApproval(
            management_approval_id="mark-stop-approval",
            position_ref=PositionRef(
                entry_order.scenario_id,
                entry_order.leg_id,
                entry_order.symbol,
                entry_order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=entry_order.stop_price,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        entry_projection,
        client_order_id="mark-stop-order",
        working_type=WorkingType.MARK_PRICE,
    )
    store.prepare_management(protective)
    replay = store.prepare_management(protective)
    assert not replay.acquired
    protective_projection = store.read_projection(protective.client_order_id)
    before_account = store.read_shadow_account()
    before_fills = _all_shadow_fills(store)

    with pytest.raises(ApprovalConflict, match="MARK_PRICE"):
        store.record_execution(
            _fill(
                protective,
                event_id="forged-mark-fill",
                price=protective.stop_price,
            ),
            lease,
        )

    rejected = simulate_protective_triggers(
        (protective,),
        PublicTrade(
            entry_order.symbol,
            "contract-through-mark-order",
            entry_order.stop_price * 0.99,
            entry_order.quantity,
            NOW + timedelta(seconds=2),
            2,
        ),
        projections=(protective_projection,),
        position=_protective_position(entry_order),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )[0]
    projection = store.record_execution(rejected, lease)

    assert projection.status is ExecutionStatus.REJECTED
    assert store.read_shadow_account() == before_account
    assert _all_shadow_fills(store) == before_fills
    with sqlite3.connect(path) as connection:
        persisted = connection.execute(
            "SELECT working_type FROM execution_order_facts WHERE client_order_id = ?",
            (protective.client_order_id,),
        ).fetchone()[0]
    assert persisted == WorkingType.MARK_PRICE.value
    assert SqliteEffectStore(path).read_projection(protective.client_order_id) == projection


def test_mixed_working_type_bracket_rejects_mark_leg_and_fills_contract_leg(
    tmp_path,
) -> None:
    from auto_trade.execution.approval import ApprovalConflict
    from auto_trade.execution.models import WorkingType
    from auto_trade.execution.shadow import PublicTrade, simulate_protective_triggers

    path = tmp_path / "mixed-working-type-bracket.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="mixed-working-entry", price=100.0),
        lease,
    )
    mark_stop = build_protective_order(
        ManagementApproval(
            management_approval_id="mixed-mark-stop-approval",
            position_ref=PositionRef(
                entry_order.scenario_id,
                entry_order.leg_id,
                entry_order.symbol,
                entry_order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=95.0,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        entry_projection,
        client_order_id="mixed-mark-stop",
        working_type=WorkingType.MARK_PRICE,
    )
    contract_take_profit = build_protective_order(
        ManagementApproval(
            management_approval_id="mixed-contract-tp-approval",
            position_ref=PositionRef(
                entry_order.scenario_id,
                entry_order.leg_id,
                entry_order.symbol,
                entry_order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=None,
            take_profit_price=105.0,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        entry_projection,
        client_order_id="mixed-contract-tp",
    )
    store.prepare_management(mark_stop)
    store.prepare_management(contract_take_profit)
    contract_projection = _activate_protective(
        store,
        contract_take_profit,
        lease,
        observed_at=NOW + timedelta(seconds=1),
    )
    events = simulate_protective_triggers(
        (mark_stop, contract_take_profit),
        PublicTrade(
            entry_order.symbol,
            "mixed-working-trigger",
            105.0,
            entry_order.quantity,
            NOW + timedelta(seconds=2),
            2,
        ),
        projections=(
            store.read_projection(mark_stop.client_order_id),
            contract_projection,
        ),
        position=_protective_position(entry_order),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )
    assert [(event.client_order_id, event.status) for event in events] == [
        (contract_take_profit.client_order_id, ExecutionStatus.FILLED),
        (mark_stop.client_order_id, ExecutionStatus.REJECTED),
    ]

    with pytest.raises(ApprovalConflict, match="MARK_PRICE"):
        store.record_execution_batch((events[0],), lease)
    store.record_execution_batch(events, lease)

    assert store.read_projection(contract_take_profit.client_order_id).status is ExecutionStatus.FILLED
    assert store.read_projection(mark_stop.client_order_id).status is ExecutionStatus.REJECTED
    assert store.read_shadow_account().open_positions == ()


def test_protection_ack_rejects_cross_position_order_facts(tmp_path) -> None:
    from auto_trade.execution.approval import ApprovalConflict
    from auto_trade.execution.protection import protection_ack_event

    path = tmp_path / "cross-position-protection.sqlite3"
    store = SqliteEffectStore(path)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="cross-position-entry", price=entry_order.reference_price),
        lease,
    )
    wrong_position_stop = build_protective_order(
        ManagementApproval(
            management_approval_id="cross-position-stop-approval",
            position_ref=PositionRef(
                "different-scenario",
                entry_order.leg_id,
                entry_order.symbol,
                entry_order.side,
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
        client_order_id="cross-position-stop",
    )
    with pytest.raises(ApprovalConflict, match="position identity"):
        store.prepare_management(wrong_position_stop)


def test_protective_execution_rejects_parent_position_identity_mismatch(
    tmp_path,
) -> None:
    from auto_trade.execution.approval import ApprovalConflict

    path = tmp_path / "cross-parent-execution.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    long_order, long_decision = _order()
    short_order, short_decision = _entry_order_for_side(Side.SHORT)
    store.prepare(
        long_order,
        # Margin headroom on BOTH legs (inverted sizing, 2026-07-21): the policy notional is 1.0x
        # equity, so two prepared orders trip the snapshot margin cap. This test is about protective
        # parent-identity validation, not margin policy.
        replace(long_decision.reservation, portfolio_margin_cap_cash=1_000_000.0),
    )
    store.prepare(
        short_order,
        replace(
            short_decision.reservation,
            group_id="reserve-scenario-short-cross-parent",
            correlation_cluster="cluster-short-cross-parent",
            # Margin headroom (inverted sizing, 2026-07-21): the policy notional is 1.0x equity, so
            # a SECOND prepared order trips the snapshot margin cap. This test is about protective
            # parent-identity validation, not margin policy.
            portfolio_margin_cap_cash=1_000_000.0,
        ),
    )
    lease = _lease(path)
    _claim_entry(store, long_order, long_decision, lease)
    # The short entry is built against a divergent test portfolio (different kill_epoch/
    # versions), but in production both entries share the ONE live authority. Rather than
    # route it through a version-mismatched claim, stamp its claim-time kill epoch to the
    # single (cleared) authority the long claim just published so its fill clears the same
    # record_execution TOCTOU guard.
    import sqlite3

    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE effect_outbox SET kill_epoch = ? WHERE client_order_id = ?",
            (long_order.kill_epoch, short_order.client_order_id),
        )
    long_projection = store.record_execution(
        _fill(long_order, event_id="cross-parent-long-entry", price=100.0),
        lease,
    )
    store.record_execution(
        _fill(short_order, event_id="cross-parent-short-entry", price=100.0),
        lease,
    )
    wrong_parent_stop = build_protective_order(
        ManagementApproval(
            management_approval_id="cross-parent-stop-approval",
            position_ref=PositionRef(
                short_order.scenario_id,
                short_order.leg_id,
                short_order.symbol,
                short_order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=105.0,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        long_projection,
        client_order_id="cross-parent-stop",
    )
    before_account = store.read_shadow_account()

    with pytest.raises(ApprovalConflict, match="position identity"):
        store.prepare_management(wrong_parent_stop)

    with pytest.raises(KeyError, match="unknown client_order_id"):
        store.read_projection(wrong_parent_stop.client_order_id)
    assert store.read_shadow_account() == before_account


def test_store_rejects_forged_take_profit_as_stop_protection_credit(tmp_path) -> None:
    from auto_trade.execution.approval import ApprovalConflict
    from auto_trade.execution.lifecycle import ProtectionEvent, ProtectionEventKind

    path = tmp_path / "forged-tp-protection.sqlite3"
    store = SqliteEffectStore(path)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="forged-tp-entry", price=entry_order.reference_price),
        lease,
    )
    take_profit = build_protective_order(
        ManagementApproval(
            management_approval_id="forged-tp-approval",
            position_ref=PositionRef(
                entry_order.scenario_id,
                entry_order.leg_id,
                entry_order.symbol,
                entry_order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=None,
            take_profit_price=entry_order.reference_price * 1.01,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        entry_projection,
        client_order_id="forged-tp-order",
    )
    store.prepare_management(take_profit)
    forged = ProtectionEvent(
        event_id="forged-tp-ack",
        client_order_id=entry_order.client_order_id,
        protective_client_order_id=take_profit.client_order_id,
        kind=ProtectionEventKind.ACKNOWLEDGED,
        protected_quantity=take_profit.quantity,
        observed_at=NOW + timedelta(seconds=2),
    )

    with pytest.raises(ApprovalConflict, match="stop-side"):
        store.record_protection(forged, lease)


def test_store_rejects_protection_credit_without_durable_stop_identity(tmp_path) -> None:
    from auto_trade.execution.approval import ApprovalConflict
    from auto_trade.execution.lifecycle import ProtectionEvent

    path = tmp_path / "missing-stop-identity.sqlite3"
    store = SqliteEffectStore(path)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    store.record_execution(
        _fill(entry_order, event_id="missing-stop-entry", price=entry_order.reference_price),
        lease,
    )

    with pytest.raises(ApprovalConflict, match="durable stop identity"):
        store.record_protection(
            ProtectionEvent(
                event_id="missing-stop-ack",
                client_order_id=entry_order.client_order_id,
                protected_quantity=entry_order.quantity,
                observed_at=NOW + timedelta(seconds=2),
            ),
            lease,
        )


def test_store_requires_new_stop_before_protection_ack(tmp_path) -> None:
    from auto_trade.execution.approval import ApprovalConflict
    from auto_trade.execution.protection import protection_ack_event

    path = tmp_path / "prepared-stop-ack.sqlite3"
    store = SqliteEffectStore(path)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="prepared-stop-entry", price=entry_order.reference_price),
        lease,
    )
    protective = _protective_close(
        entry_order,
        entry_projection,
        stop_price=entry_order.reference_price * 0.99,
    )
    store.prepare_management(protective)
    ack = protection_ack_event(
        entry_projection,
        protective,
        source_sequence=2,
        observed_at=NOW + timedelta(seconds=2),
    )

    with pytest.raises(ApprovalConflict, match="active NEW stop"):
        store.record_protection(ack, lease)

    _activate_protective(store, protective, lease)
    updated = store.record_protection(ack, lease)
    assert updated.protection_debt_quantity == 0.0


def test_close_position_stop_after_reduce_closes_current_quantity_and_records_net_r(
    tmp_path,
) -> None:
    from auto_trade.execution.shadow import PublicTrade, simulate_protective_triggers

    path = tmp_path / "close-position-after-reduce.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="reduce-first-entry", price=entry_order.reference_price),
        lease,
    )
    protective = _protective_close(
        entry_order,
        entry_projection,
        stop_price=entry_order.reference_price * 0.99,
    )
    store.prepare_management(protective)
    protective_projection = _activate_protective(store, protective, lease)
    reduce_quantity = entry_order.quantity * 0.4
    reduce_order = build_reduce_order(
        ManagementApproval(
            management_approval_id="reduce-before-stop-approval",
            position_ref=PositionRef(
                entry_order.scenario_id,
                entry_order.leg_id,
                entry_order.symbol,
                entry_order.side,
            ),
            action=OrderAction.REDUCE,
            quantity=reduce_quantity,
            close_position=False,
            stop_price=None,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=5),
        ),
        entry_projection,
        client_order_id="reduce-before-stop-order",
        close_reason="manage:test",
    )
    store.prepare_management(reduce_order)
    store.record_execution(
        _fill(
            reduce_order,
            event_id="reduce-before-stop-fill",
            price=entry_order.reference_price,
        ),
        lease,
    )
    remaining = entry_order.quantity - reduce_quantity
    stop_event = simulate_protective_triggers(
        (protective,),
        PublicTrade(
            entry_order.symbol,
            "stop-after-reduce",
            protective.stop_price,
            remaining,
            NOW + timedelta(seconds=2),
            99,
        ),
        projections=(protective_projection,),
        position=_protective_position(entry_order, quantity=remaining),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )[0]

    closed = store.record_execution(stop_event, lease)

    assert closed.cumulative_filled_quantity == pytest.approx(remaining)
    assert store.read_shadow_account().open_positions == ()
    stop_fill = next(
        fill for fill in _all_shadow_fills(store) if fill.event_id == stop_event.event_id
    )
    assert stop_fill.quantity == pytest.approx(remaining)
    assert stop_fill.net_r is not None and stop_fill.net_r < 0


def test_store_rejects_stale_low_close_position_snapshot_without_partial_close(
    tmp_path,
) -> None:
    from auto_trade.execution.shadow import PublicTrade, simulate_protective_triggers

    path = tmp_path / "stale-close-position.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="stale-close-entry", price=entry_order.reference_price),
        lease,
    )
    protective = _protective_close(
        entry_order,
        entry_projection,
        stop_price=entry_order.reference_price * 0.99,
    )
    store.prepare_management(protective)
    protective_projection = _activate_protective(store, protective, lease)
    source = PublicTrade(
        entry_order.symbol,
        "stale-close-trigger",
        protective.stop_price,
        entry_order.quantity,
        NOW + timedelta(seconds=2),
        2,
    )
    stale_event = simulate_protective_triggers(
        (protective,),
        source,
        projections=(protective_projection,),
        position=_protective_position(
            entry_order,
            quantity=entry_order.quantity * 0.6,
        ),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )[0]

    with pytest.raises(ValueError, match="full current position"):
        store.record_execution(stale_event, lease)
    assert store.read_projection(protective.client_order_id) == protective_projection
    assert store.read_shadow_account().open_positions[0].quantity == pytest.approx(
        entry_order.quantity
    )

    exact_event = simulate_protective_triggers(
        (protective,),
        source,
        projections=(protective_projection,),
        position=_protective_position(entry_order),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )[0]
    store.record_execution(exact_event, lease)
    assert store.read_shadow_account().open_positions == ()


def test_legacy_open_position_without_immutable_risk_still_closes_with_null_net_r(
    tmp_path,
) -> None:
    import sqlite3

    path = tmp_path / "legacy-risk-unavailable.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="legacy-risk-entry", price=entry_order.reference_price),
        lease,
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE shadow_account_fills SET initial_risk_cash = 0 WHERE event_id = ?",
            ("legacy-risk-entry",),
        )
    protective = _protective_close(
        entry_order,
        entry_projection,
        stop_price=entry_order.reference_price * 0.99,
    )
    store.prepare_management(protective)
    protective_projection = _activate_protective(store, protective, lease)

    closed = store.record_execution(
        replace(
            _fill(
                protective,
                event_id="legacy-risk-stop",
                price=protective.stop_price,
                sequence=2,
            ),
            exchange_order_id=protective_projection.exchange_order_id,
        ),
        lease,
    )

    assert closed.status is ExecutionStatus.FILLED
    assert store.read_shadow_account().open_positions == ()
    close_fill = next(
        fill for fill in _all_shadow_fills(store) if fill.event_id == "legacy-risk-stop"
    )
    assert close_fill.net_pnl is not None
    assert close_fill.initial_risk_cash == 0.0
    assert close_fill.net_r is None


def test_simulated_maker_fee_flows_through_instead_of_blended_recompute(tmp_path) -> None:
    path = tmp_path / "maker-fee.sqlite3"
    blended_rate = 0.001
    store = SqliteEffectStore(path, shadow_fee_rate=blended_rate)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_price = entry_order.reference_price
    quantity = entry_order.quantity
    # A maker fill priced at a rate distinct from the store's blended rate.
    maker_fee = entry_price * quantity * 0.0002
    entry_fill = replace(
        _fill(entry_order, event_id="maker-entry-fill", price=entry_price),
        fee_quote=maker_fee,
        liquidity_role="maker",
    )
    store.record_execution(entry_fill, lease)

    entry = next(
        item for item in _all_shadow_fills(store) if item.event_id == "maker-entry-fill"
    )
    assert entry.fee_quote == pytest.approx(maker_fee)
    assert entry.fee_quote != pytest.approx(entry_price * quantity * blended_rate)
    assert entry.liquidity_role == "maker"
    assert entry.simulated_fee_quote == pytest.approx(maker_fee)
    # Account fees reflect the maker fee that flowed through, not a re-derived rate.
    assert store.read_shadow_account().fees_paid == pytest.approx(maker_fee)


def test_fill_without_simulated_fee_falls_back_to_blended_rate(tmp_path) -> None:
    path = tmp_path / "blended-fallback.sqlite3"
    blended_rate = 0.001
    store = SqliteEffectStore(path, shadow_fee_rate=blended_rate)
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_price = entry_order.reference_price
    quantity = entry_order.quantity
    store.record_execution(
        _fill(entry_order, event_id="blended-entry-fill", price=entry_price), lease
    )

    entry = next(
        item for item in _all_shadow_fills(store) if item.event_id == "blended-entry-fill"
    )
    assert entry.fee_quote == pytest.approx(entry_price * quantity * blended_rate)
    assert entry.liquidity_role is None
    assert entry.simulated_fee_quote is None


def test_cumulative_fee_on_filled_event_double_counts_the_partial_delta(tmp_path) -> None:
    # DOCUMENTATION PIN for the ExecutionEvent.fee_quote contract (delta, not
    # cumulative). An entry fills in two steps: PARTIALLY_FILLED (4 of 10) then
    # FILLED (10). The ledger SUMS fee_quote across an order's fills, so each event
    # must carry only its incremental fee. Loading the FILLED event with the whole
    # order's cumulative fee re-charges the first partial's 4 units — the exact
    # footgun the field docstring warns about. This pins the correct delta path
    # (fees_paid == notional*rate) against the mis-count so a future producer that
    # emits cumulative fees fails here instead of silently over-charging the account.
    maker_rate = 0.0002

    def _run(filled_event_fee: float) -> float:
        path = tmp_path / f"delta-fee-{filled_event_fee}.sqlite3"
        store = SqliteEffectStore(path, shadow_fee_rate=0.0004)
        entry_order, decision = _entry_order_qty_10(f"delta-fee-entry-{filled_event_fee}")
        store.prepare(entry_order, decision.reservation)
        lease = _lease(path)
        _claim_entry(store, entry_order, decision, lease)
        client_order_id = entry_order.client_order_id
        store.record_execution(
            ExecutionEvent(
                event_id=f"partial-{filled_event_fee}",
                client_order_id=client_order_id,
                exchange_order_id=f"exchange:{client_order_id}",
                status=ExecutionStatus.PARTIALLY_FILLED,
                cumulative_filled_quantity=4.0,
                average_fill_price=100.0,
                source_sequence=1,
                observed_at=NOW + timedelta(seconds=1),
                fee_quote=4.0 * 100.0 * maker_rate,  # 0.08 delta for the first 4 units
                liquidity_role="maker",
            ),
            lease,
        )
        store.record_execution(
            ExecutionEvent(
                event_id=f"filled-{filled_event_fee}",
                client_order_id=client_order_id,
                exchange_order_id=f"exchange:{client_order_id}",
                status=ExecutionStatus.FILLED,
                cumulative_filled_quantity=10.0,
                average_fill_price=100.0,
                source_sequence=2,
                observed_at=NOW + timedelta(seconds=2),
                fee_quote=filled_event_fee,
                liquidity_role="maker",
            ),
            lease,
        )
        return store.read_shadow_account().fees_paid

    # Correct: FILLED carries only the remaining 6 units' delta fee (0.12).
    correct_fees = _run(6.0 * 100.0 * maker_rate)
    # Footgun: FILLED carries the whole order's cumulative fee (0.20) — the partial's
    # 4 units are charged twice.
    over_charged_fees = _run(10.0 * 100.0 * maker_rate)

    assert correct_fees == pytest.approx(10.0 * 100.0 * maker_rate)  # 0.20 == notional*rate
    assert over_charged_fees == pytest.approx(0.28)  # 0.08 partial + 0.20 cumulative
    assert over_charged_fees > correct_fees


def _record_qty_10_round_trip(
    tmp_path,
    *,
    tag: str,
    entry_role: str,
    exit_role: str,
    exit_price: float,
):
    # Entry 10 @ 100 LONG, close at exit_price. maker fees flow through explicitly
    # (rate 0.0002); "blended" legs leave fee_quote None and fall back to the store's
    # 0.0004 rate. Returns the closing shadow fill for net-pnl identity assertions.
    path = tmp_path / f"fee-identity-{tag}.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0004)
    entry_order, decision = _entry_order_qty_10(f"fee-identity-entry-{tag}")
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)

    entry_fill = _fill(entry_order, event_id=f"fee-identity-entry-fill-{tag}", price=100.0)
    if entry_role == "maker":
        entry_fill = replace(
            entry_fill, fee_quote=100.0 * 10.0 * 0.0002, liquidity_role="maker"
        )
    entry_projection = store.record_execution(entry_fill, lease)

    protective = _take_profit_close(
        entry_order, entry_projection, take_profit_price=exit_price
    )
    store.prepare_management(protective)
    protective_projection = _activate_protective(store, protective, lease)
    close_fill = replace(
        _fill(protective, event_id=f"fee-identity-close-{tag}", price=exit_price, sequence=2),
        exchange_order_id=protective_projection.exchange_order_id,
    )
    if exit_role == "maker":
        close_fill = replace(
            close_fill, fee_quote=exit_price * 10.0 * 0.0002, liquidity_role="maker"
        )
    store.record_execution(close_fill, lease)
    return next(
        item for item in _all_shadow_fills(store) if item.event_id == close_fill.event_id
    )


@pytest.mark.parametrize(
    "entry_role, exit_role, expected_net_pnl",
    (
        # gross = (110-100)*10 = 100; entry_fee: maker 0.20 / blended 0.40;
        # exit_fee: maker 110*10*0.0002 = 0.22 / blended 110*10*0.0004 = 0.44.
        ("maker", "maker", 99.58),      # 100 - 0.20 - 0.22
        ("maker", "blended", 99.36),    # 100 - 0.20 - 0.44
        ("blended", "maker", 99.38),    # 100 - 0.40 - 0.22
    ),
)
def test_mixed_maker_blended_fee_net_pnl_identity(
    tmp_path, entry_role, exit_role, expected_net_pnl
) -> None:
    # net_pnl == gross - entry_fee - exit_fee held exactly across the maker/blended
    # fee matrix, locked to quant hand-calc figures (entry 100x10 LONG).
    close = _record_qty_10_round_trip(
        tmp_path,
        tag=f"{entry_role}-{exit_role}",
        entry_role=entry_role,
        exit_role=exit_role,
        exit_price=110.0,
    )
    entry_fee = 0.20 if entry_role == "maker" else 0.40
    exit_fee = 0.22 if exit_role == "maker" else 0.44
    gross = (110.0 - 100.0) * 10.0
    assert close.net_pnl == pytest.approx(expected_net_pnl)
    assert close.net_pnl == pytest.approx(gross - entry_fee - exit_fee)
    assert close.allocated_entry_fee_quote == pytest.approx(entry_fee)  # full-close allocation
    assert close.fee_quote == pytest.approx(exit_fee)


def test_partial_close_telescoping_allocates_entry_fee_exactly_once(tmp_path) -> None:
    # Partial-close telescoping: a maker entry (10 @ 100, fee 0.20) is closed in two
    # reduces — 6 @ 120 then 4 @ 110, both blended exits (0.0004 fallback). The entry
    # fee must be allocated across the reduces and sum to exactly 0.20 (charged once),
    # so Σ net_pnl == gross - entry_fee - Σ exit_fee = 160 - 0.20 - 0.464 = 159.336.
    path = tmp_path / "telescope.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0004)
    entry_order, decision = _entry_order_qty_10("telescope-entry")
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)

    entry_fill = replace(
        _fill(entry_order, event_id="telescope-entry-fill", price=100.0),
        fee_quote=0.20,
        liquidity_role="maker",
    )
    entry_projection = store.record_execution(entry_fill, lease)

    reduce_first = _reduce(
        entry_order, entry_projection, quantity=6.0, client_order_id="telescope-reduce-1"
    )
    store.prepare_management(reduce_first)
    store.record_execution(
        _fill(reduce_first, event_id="telescope-reduce-1-fill", price=120.0, sequence=2),
        lease,
    )
    reduce_second = _reduce(
        entry_order, entry_projection, quantity=4.0, client_order_id="telescope-reduce-2"
    )
    store.prepare_management(reduce_second)
    store.record_execution(
        _fill(reduce_second, event_id="telescope-reduce-2-fill", price=110.0, sequence=3),
        lease,
    )

    exits = [
        item for item in _all_shadow_fills(store) if item.action is OrderAction.REDUCE
    ]
    assert [item.event_id for item in exits] == [
        "telescope-reduce-1-fill",
        "telescope-reduce-2-fill",
    ]
    # 6 @ 120: realized 120 - alloc 0.20*0.6=0.12 - exit 720*0.0004=0.288 = 119.592
    # 4 @ 110: realized 40 - alloc (0.20-0.12)*1.0=0.08 - exit 440*0.0004=0.176 = 39.744
    assert exits[0].net_pnl == pytest.approx(119.592)
    assert exits[1].net_pnl == pytest.approx(39.744)
    assert sum(item.allocated_entry_fee_quote for item in exits) == pytest.approx(0.20)
    total_net = sum(item.net_pnl for item in exits)
    gross = (120.0 - 100.0) * 6.0 + (110.0 - 100.0) * 4.0
    exit_fees = 720.0 * 0.0004 + 440.0 * 0.0004
    assert total_net == pytest.approx(159.336)
    assert total_net == pytest.approx(gross - 0.20 - exit_fees)
    assert store.read_shadow_account().open_positions == ()
