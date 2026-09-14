"""Slice-5 perpetual-funding settlement accrual (paper-shadow economics).

Covers the funding lifecycle end to end: the 8h-boundary accrual sign convention (LONG pays a
positive rate, SHORT receives it — all four quadrants), the first-observation baseline (no
back-billing), per-boundary idempotency (crash/replay safe), multi-window catch-up, and the folding
of realized signed funding into the closing fill's ``net_pnl`` / ``net_r`` (with the fee-only path
kept byte-identical when nothing settled). Reuses the ledger harness helpers so the funding path is
exercised on exactly the production open/close flow.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import timedelta

import pytest

from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.models import (
    ManagementApproval,
    OrderAction,
    PositionRef,
    build_reduce_order,
)
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.market_data.models import FundingScheduleFact, FundingSettlementFact
from auto_trade.strategies.models import Side
from tests.auto_trade.storage.test_shadow_account_ledger import (
    NOW,
    _all_shadow_fills,
    _claim_entry,
    _entry_order_for_side,
    _entry_order_qty_10,
    _fill,
    _lease,
    _position_id,
    _position_row,
    _reduce,
)

# NOW = 2026-07-16 12:03 UTC is inside the [08:00, 16:00) settlement window. +5h = 17:03 crosses the
# 16:00 boundary exactly once; +13h = next-day 01:03 crosses 16:00 and 00:00 (two boundaries).
_ONE_BOUNDARY = timedelta(hours=5)
_TWO_BOUNDARIES = timedelta(hours=13)


def _exact_funding(at, *, rate, mark, available_delay=timedelta(minutes=1)):
    return FundingSettlementFact(
        settlement_at=at,
        funding_rate=rate,
        mark_price=mark,
        available_at=at + available_delay,
    )


def _lease_through(path, duration):
    # A lease long enough to fence a close observed AT/AFTER a funding settlement (the live case: manage
    # accrues funding up to wall-now and flattens at wall-now — the 8h boundary and the close share one
    # tick). The harness NOW anchor + 10-min lease compresses time, so renew the fence to that instant
    # here (same owner → renewal, higher fencing token; the entry stays committed under the prior lease).
    return SqliteOwnershipStore(path).acquire(
        "effect-outbox", "shadow-account-test", NOW, duration
    )


def _funding_pnl(path) -> float:
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        return float(
            connection.execute(
                "SELECT funding_pnl FROM shadow_account_state WHERE singleton_id = 1"
            ).fetchone()["funding_pnl"]
        )


def _settlement_rows(path, position_id):
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            "SELECT * FROM shadow_funding_settlements WHERE position_id = ? "
            "ORDER BY settlement_grid",
            (position_id,),
        ).fetchall()


def _allocated_funding(path, position_id):
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        return [
            float(row["allocated_funding_quote"])
            for row in connection.execute(
                "SELECT allocated_funding_quote FROM shadow_account_fills "
                "WHERE position_id = ? AND action IN (?, ?) ORDER BY observed_at",
                (position_id, OrderAction.REDUCE.value, OrderAction.PROTECT.value),
            ).fetchall()
        ]


def _full_reduce(entry_order, projection, *, quantity, client_order_id):
    """A single close_position REDUCE that flattens the whole open (F2 flatten path)."""
    approval = ManagementApproval(
        management_approval_id=f"full-{client_order_id}",
        position_ref=PositionRef(
            scenario_id=entry_order.scenario_id,
            leg_id=entry_order.leg_id,
            symbol=entry_order.symbol,
            side=entry_order.side,
        ),
        action=OrderAction.REDUCE,
        quantity=quantity,
        close_position=True,
        stop_price=None,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    return build_reduce_order(approval, projection, client_order_id=client_order_id, close_reason="manage:test")


def _open_position(
    path,
    *,
    side=Side.LONG,
    fee_rate=0.0,
    entry_price=100.0,
    knowledge_clock=None,
):
    if side is Side.LONG:
        order, decision = _entry_order_qty_10("funding-entry")
    else:
        order, decision = _entry_order_for_side(Side.SHORT)
    store = SqliteEffectStore(
        path,
        shadow_fee_rate=fee_rate,
        knowledge_clock=knowledge_clock or (lambda: NOW),
    )
    store.prepare(order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, order, decision, lease)
    projection = store.record_execution(
        _fill(order, event_id="funding-entry-fill", price=entry_price), lease
    )
    return store, lease, order, projection


# ============================ baseline / no back-billing ============================


def test_first_observation_establishes_baseline_and_accrues_nothing(tmp_path) -> None:
    path = tmp_path / "baseline.sqlite3"
    store, _, order, _ = _open_position(path)
    position_id = _position_id(order)

    # First observation only pins the baseline window — a position opened mid-window (or a hold that
    # predates this feature) is never charged for the boundary at the window it was first seen in.
    accrued = store.accrue_position_funding(
        position_id, mark=100.0, funding_rate=0.0001, now=NOW
    )
    assert accrued == 0.0
    assert _funding_pnl(path) == pytest.approx(0.0)
    assert _settlement_rows(path, position_id) == []
    # A second observation still inside the baseline window accrues nothing.
    assert (
        store.accrue_position_funding(
            position_id, mark=100.0, funding_rate=0.0001, now=NOW + timedelta(hours=1)
        )
        == 0.0
    )
    assert _funding_pnl(path) == pytest.approx(0.0)


# ============================ sign convention (4 quadrants) ============================


@pytest.mark.parametrize(
    "side,rate,expect_sign",
    [
        (Side.LONG, 0.0001, -1.0),  # long pays a positive funding rate
        (Side.LONG, -0.0001, 1.0),  # long receives a negative rate
        (Side.SHORT, 0.0001, 1.0),  # short receives a positive rate
        (Side.SHORT, -0.0001, -1.0),  # short pays a negative rate
    ],
)
def test_signed_funding_four_quadrant(tmp_path, side, rate, expect_sign) -> None:
    path = tmp_path / "quadrant.sqlite3"
    store, _, order, _ = _open_position(path, side=side)
    position_id = _position_id(order)
    mark = 100.0

    store.accrue_position_funding(position_id, mark=mark, funding_rate=rate, now=NOW)
    accrued = store.accrue_position_funding(
        position_id, mark=mark, funding_rate=rate, now=NOW + _ONE_BOUNDARY
    )

    quantity = float(_position_row(path, position_id)["quantity"])
    signed_qty = quantity if side is Side.LONG else -quantity
    expected = -signed_qty * mark * rate
    assert accrued == pytest.approx(expected)
    assert math.copysign(1.0, accrued) == expect_sign
    assert _funding_pnl(path) == pytest.approx(expected)
    rows = _settlement_rows(path, position_id)
    assert len(rows) == 1
    assert float(rows[0]["funding_amount"]) == pytest.approx(expected)


# ============================ idempotency ============================


def test_settlement_is_idempotent_per_boundary(tmp_path) -> None:
    path = tmp_path / "idempotent.sqlite3"
    store, _, order, _ = _open_position(path)
    position_id = _position_id(order)

    store.accrue_position_funding(position_id, mark=100.0, funding_rate=0.0001, now=NOW)
    first = store.accrue_position_funding(
        position_id, mark=100.0, funding_rate=0.0001, now=NOW + _ONE_BOUNDARY
    )
    assert first == pytest.approx(-0.1)  # -10 * 100 * 0.0001

    # Re-observing the SAME crossed boundary (even at a different mark/rate) is a no-op: the boundary
    # is already settled, so funding_pnl never moves and no duplicate row is written.
    again = store.accrue_position_funding(
        position_id, mark=250.0, funding_rate=0.05, now=NOW + _ONE_BOUNDARY + timedelta(minutes=30)
    )
    assert again == 0.0
    assert _funding_pnl(path) == pytest.approx(-0.1)
    assert len(_settlement_rows(path, position_id)) == 1


# ============================ multi-window catch-up ============================


def test_multiple_boundaries_accrue_once_each(tmp_path) -> None:
    path = tmp_path / "catchup.sqlite3"
    store, _, order, _ = _open_position(path)
    position_id = _position_id(order)

    store.accrue_position_funding(position_id, mark=100.0, funding_rate=0.0001, now=NOW)
    # A ~13h gap (downtime / sparse ticks) crosses two settlement boundaries — both accrue with the
    # current mark/rate, one row each, exactly once.
    accrued = store.accrue_position_funding(
        position_id, mark=100.0, funding_rate=0.0001, now=NOW + _TWO_BOUNDARIES
    )
    assert accrued == pytest.approx(-0.2)  # two boundaries x -0.1
    assert _funding_pnl(path) == pytest.approx(-0.2)
    rows = _settlement_rows(path, position_id)
    assert len(rows) == 2
    assert [float(row["funding_amount"]) for row in rows] == pytest.approx([-0.1, -0.1])


def test_exact_history_uses_each_boundary_rate_and_mark_without_current_value_backfill(tmp_path) -> None:
    path = tmp_path / "exact-history.sqlite3"
    store, _, order, _ = _open_position(path)
    position_id = _position_id(order)
    first_at = NOW.replace(hour=16, minute=0, second=0, microsecond=0)
    second_at = (NOW + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    facts = (
        _exact_funding(first_at, rate=0.0001, mark=100.0),
        _exact_funding(second_at, rate=-0.0002, mark=120.0),
    )

    accrued = store.accrue_exact_position_funding(
        position_id,
        settlements=facts,
        now=second_at + timedelta(minutes=2),
    )

    assert accrued == pytest.approx((-10 * 100 * 0.0001) + (-10 * 120 * -0.0002))
    rows = _settlement_rows(path, position_id)
    assert [float(row["mark"]) for row in rows] == pytest.approx([100.0, 120.0])
    assert [float(row["funding_rate"]) for row in rows] == pytest.approx([0.0001, -0.0002])
    assert all(row["source_digest"] and row["written_at"] for row in rows)


def test_exact_history_does_not_backdate_a_late_available_settlement(tmp_path) -> None:
    path = tmp_path / "exact-late.sqlite3"
    store, _, order, _ = _open_position(path)
    position_id = _position_id(order)
    boundary = NOW.replace(hour=16, minute=0, second=0, microsecond=0)
    fact = _exact_funding(
        boundary,
        rate=0.0001,
        mark=100.0,
        available_delay=timedelta(hours=1),
    )

    assert store.accrue_exact_position_funding(
        position_id,
        settlements=(fact,),
        now=boundary + timedelta(minutes=5),
    ) == 0.0
    assert _settlement_rows(path, position_id) == []
    assert store.accrue_exact_position_funding(
        position_id,
        settlements=(fact,),
        now=boundary + timedelta(hours=1),
    ) == pytest.approx(-0.1)


def test_exact_history_rejects_a_different_source_for_the_same_grid(tmp_path) -> None:
    path = tmp_path / "exact-grid-conflict.sqlite3"
    store, _, order, _ = _open_position(path)
    position_id = _position_id(order)
    boundary = NOW.replace(hour=16, minute=0, second=0, microsecond=0)
    first = _exact_funding(boundary, rate=0.0001, mark=100.0)
    revised = _exact_funding(boundary, rate=0.0002, mark=100.0)
    known_at = boundary + timedelta(minutes=2)

    assert store.accrue_exact_position_funding(
        position_id, settlements=(first,), now=known_at
    ) == pytest.approx(-0.1)
    with pytest.raises(ApprovalConflict, match="different exact source digest"):
        store.accrue_exact_position_funding(
            position_id, settlements=(revised,), now=known_at
        )
    rows = _settlement_rows(path, position_id)
    assert len(rows) == 1
    assert rows[0]["source_digest"] == first.digest


# ============================ guards ============================


def test_missing_or_invalid_inputs_defer_accrual(tmp_path) -> None:
    path = tmp_path / "guards.sqlite3"
    store, _, order, _ = _open_position(path)
    position_id = _position_id(order)
    store.accrue_position_funding(position_id, mark=100.0, funding_rate=0.0001, now=NOW)

    later = NOW + _ONE_BOUNDARY
    assert (
        store.accrue_position_funding(position_id, mark=100.0, funding_rate=None, now=later)
        == 0.0
    )
    assert (
        store.accrue_position_funding(
            position_id, mark=100.0, funding_rate=float("nan"), now=later
        )
        == 0.0
    )
    assert (
        store.accrue_position_funding(position_id, mark=0.0, funding_rate=0.0001, now=later)
        == 0.0
    )
    assert _funding_pnl(path) == pytest.approx(0.0)
    assert _settlement_rows(path, position_id) == []


def test_no_accrual_after_full_close(tmp_path) -> None:
    path = tmp_path / "closed.sqlite3"
    store, lease, order, projection = _open_position(path)
    position_id = _position_id(order)
    store.accrue_position_funding(position_id, mark=100.0, funding_rate=0.0001, now=NOW)

    close = _full_reduce(order, projection, quantity=10.0, client_order_id="funding-close")
    store.prepare_management(close)
    store.record_execution(
        _fill(close, event_id="funding-close-fill", price=110.0, sequence=2), lease
    )
    assert store.read_shadow_account().open_positions == ()

    # The position row is gone — a stray late tick cannot fabricate a settlement on a closed hold.
    assert (
        store.accrue_position_funding(
            position_id, mark=100.0, funding_rate=0.0001, now=NOW + _TWO_BOUNDARIES
        )
        == 0.0
    )


def test_late_exact_fact_revises_a_closed_fill_and_releases_learning_coverage(tmp_path) -> None:
    path = tmp_path / "late-closed-exact.sqlite3"
    physical_clock = [NOW]
    store, _, order, projection = _open_position(
        path, fee_rate=0.0, knowledge_clock=lambda: physical_clock[0]
    )
    position_id = _position_id(order)
    boundary = NOW.replace(hour=16, minute=0, second=0, microsecond=0)
    close_at = boundary + timedelta(minutes=1)
    schedule = FundingScheduleFact(
        interval_hours=8,
        anchor_settlement_at=boundary - timedelta(hours=8),
        available_at=close_at,
    )
    close = _full_reduce(order, projection, quantity=10.0, client_order_id="late-close")
    store.prepare_management(close)
    lease = _lease_through(path, timedelta(hours=5))

    store.record_execution(
        _fill(
            close,
            event_id="late-close-fill",
            price=110.0,
            sequence=2,
            observed_at=close_at,
            available_at=close_at,
        ),
        lease,
        funding_schedule=schedule,
        funding_schedule_checked=True,
    )

    before = next(fill for fill in store.read_shadow_fills(as_of=close_at) if fill.action is OrderAction.REDUCE)
    assert before.funding_complete is False
    assert before.allocated_funding_quote == 0.0
    fact = FundingSettlementFact(
        settlement_at=boundary,
        funding_rate=0.0001,
        mark_price=100.0,
        available_at=boundary + timedelta(minutes=10),
    )

    future_schedule = FundingScheduleFact(
        interval_hours=8,
        anchor_settlement_at=boundary,
        available_at=close_at + timedelta(days=1),
    )
    revision_visible_at = fact.available_at + timedelta(minutes=5)
    physical_clock[0] = revision_visible_at
    assert store.reconcile_exact_funding_for_symbol(
        order.symbol,
        settlements=(),
        schedule=future_schedule,
        now=close_at,
    ) == 0
    still_incomplete = next(
        fill
        for fill in store.read_shadow_fills(as_of=close_at)
        if fill.action is OrderAction.REDUCE
    )
    assert still_incomplete.funding_complete is False

    assert store.reconcile_exact_funding_for_symbol(
        order.symbol,
        settlements=(fact,),
        schedule=FundingScheduleFact(
            interval_hours=8,
            anchor_settlement_at=boundary,
            available_at=fact.available_at,
        ),
        now=fact.available_at,
    ) == 1

    historical = next(
        fill
        for fill in store.read_shadow_fills(as_of=close_at)
        if fill.action is OrderAction.REDUCE
    )
    assert historical.funding_complete is False
    assert historical.allocated_funding_quote == 0.0
    assert historical.net_pnl == pytest.approx(100.0)

    before_commit_visibility = next(
        fill
        for fill in store.read_shadow_fills(as_of=fact.available_at)
        if fill.action is OrderAction.REDUCE
    )
    assert before_commit_visibility.funding_complete is False
    assert before_commit_visibility.allocated_funding_quote == 0.0

    after = next(
        fill
        for fill in store.read_shadow_fills(as_of=revision_visible_at)
        if fill.action is OrderAction.REDUCE
    )
    assert after.funding_complete is True
    assert after.allocated_funding_quote == pytest.approx(-0.1)
    assert after.net_pnl == pytest.approx(99.9)

    # A corrupt/out-of-order revision cannot become PIT-visible before its physical write clock.
    written_later = revision_visible_at + timedelta(hours=1)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE shadow_fill_economics_revisions_v1 SET written_at = ?",
            (written_later.isoformat(),),
        )
    before_write = next(
        fill
        for fill in store.read_shadow_fills(as_of=fact.available_at)
        if fill.action is OrderAction.REDUCE
    )
    assert before_write.funding_complete is False
    assert before_write.allocated_funding_quote == 0.0
    after_write = next(
        fill
        for fill in store.read_shadow_fills(as_of=written_later)
        if fill.action is OrderAction.REDUCE
    )
    assert after_write.funding_complete is True
    assert after_write.allocated_funding_quote == pytest.approx(-0.1)
    assert _funding_pnl(path) == pytest.approx(-0.1)
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM shadow_fill_economics_revisions_v1"
        ).fetchone()[0] == 1


# ============================ close attribution (net_pnl / net_r) ============================


def test_full_close_folds_signed_funding_into_net_pnl_and_net_r(tmp_path) -> None:
    path = tmp_path / "close-net.sqlite3"
    store, lease, order, projection = _open_position(path)
    position_id = _position_id(order)

    store.accrue_position_funding(position_id, mark=100.0, funding_rate=0.0001, now=NOW)
    funding = store.accrue_position_funding(
        position_id, mark=100.0, funding_rate=0.0001, now=NOW + _ONE_BOUNDARY
    )
    assert funding == pytest.approx(-0.1)

    close = _full_reduce(order, projection, quantity=10.0, client_order_id="close-net")
    store.prepare_management(close)
    # The close is observed AT/AFTER the funding settlement (the live case: manage flattens at
    # wall-now after accruing funding up to wall-now), so the settled funding legitimately folds in.
    lease = _lease_through(path, _ONE_BOUNDARY + timedelta(minutes=5))
    store.record_execution(
        _fill(
            close,
            event_id="close-net-fill",
            price=110.0,
            sequence=2,
            observed_at=NOW + _ONE_BOUNDARY + timedelta(seconds=1),
        ),
        lease,
    )

    fill = next(
        item for item in _all_shadow_fills(store) if item.event_id == "close-net-fill"
    )
    realized = (110.0 - 100.0) * 10.0  # LONG, fee_rate 0
    # net = realized - fees(0) + signed_funding
    assert fill.net_pnl == pytest.approx(realized - 0.1)
    # The per-fill net-R identity the calibration store asserts (net_r == net_pnl / risk) must hold
    # with funding folded in.
    assert fill.net_r == pytest.approx(fill.net_pnl / fill.initial_risk_cash)
    assert _allocated_funding(path, position_id) == pytest.approx([-0.1])
    # The mutable cursor is retired, while the per-grid source remains for economic replay.
    rows = _settlement_rows(path, position_id)
    assert len(rows) == 1
    assert rows[0]["settlement_at"] is not None
    assert rows[0]["available_at"] is not None


def test_backdated_close_excludes_future_funding_from_net_pnl_and_equity(tmp_path) -> None:
    # S0 no-lookahead: funding settles at NOW+5h (equity funding_pnl advances -0.1), but the position
    # is closed by a protective bar BACKDATED to NOW+2s (exit_execution replays a past M3 close_time).
    # That funding settled AFTER the close instant, so it must enter NEITHER the closing fill's net_pnl
    # (learning) NOR funding_pnl (equity) — it is reversed out of equity on the full close.
    path = tmp_path / "backdated.sqlite3"
    store, lease, order, projection = _open_position(path)
    position_id = _position_id(order)

    store.accrue_position_funding(position_id, mark=100.0, funding_rate=0.0001, now=NOW)
    settled = store.accrue_position_funding(
        position_id, mark=100.0, funding_rate=0.0001, now=NOW + _ONE_BOUNDARY
    )
    assert settled == pytest.approx(-0.1)
    assert _funding_pnl(path) == pytest.approx(-0.1)  # equity advanced at accrual time

    close = _full_reduce(order, projection, quantity=10.0, client_order_id="backdated")
    store.prepare_management(close)
    # Backdated close: observed_at = NOW+2s, strictly BEFORE the NOW+5h funding settlement.
    store.record_execution(
        _fill(
            close,
            event_id="backdated-fill",
            price=110.0,
            sequence=2,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )

    fill = next(
        item for item in _all_shadow_fills(store) if item.event_id == "backdated-fill"
    )
    realized = (110.0 - 100.0) * 10.0  # LONG, fee_rate 0
    # Future funding EXCLUDED from net_pnl (pre-fix folded `realized - 0.1` = lookahead).
    assert fill.net_pnl == pytest.approx(realized)
    assert fill.net_r == pytest.approx(fill.net_pnl / fill.initial_risk_cash)
    assert _allocated_funding(path, position_id) == pytest.approx([0.0])
    # And reversed out of equity on the full close (no double book, no residual lookahead).
    assert _funding_pnl(path) == pytest.approx(0.0)
    # The later-known settlement remains as provenance but was excluded from this fill/equity cut.
    rows = _settlement_rows(path, position_id)
    assert len(rows) == 1
    assert rows[0]["available_at"] is not None


def test_baseline_anchors_to_entry_fill_not_first_observation(tmp_path) -> None:
    # S1: the entry fills at NOW+1s (inside [08:00, 16:00)); price then crosses the 16:00 boundary and
    # the FIRST funding observation lands at NOW+5h. Anchoring the baseline to the ENTRY-FILL grid (not
    # the first-observation grid) means that crossed boundary settles on this first observation instead
    # of being silently lost (a baseline pinned to grid_now would skip it forever).
    path = tmp_path / "anchor.sqlite3"
    store, _, order, _ = _open_position(path)  # entry fill at NOW+1s
    position_id = _position_id(order)

    accrued = store.accrue_position_funding(
        position_id, mark=100.0, funding_rate=0.0001, now=NOW + _ONE_BOUNDARY
    )
    # The 16:00 boundary crossed between entry and the first observation is NOT lost (pre-fix: 0.0).
    assert accrued == pytest.approx(-0.1)
    assert len(_settlement_rows(path, position_id)) == 1
    assert _funding_pnl(path) == pytest.approx(-0.1)


def test_partial_close_allocates_funding_by_fraction_conserving_total(tmp_path) -> None:
    path = tmp_path / "close-partial.sqlite3"
    store, lease, order, projection = _open_position(path)
    position_id = _position_id(order)

    store.accrue_position_funding(position_id, mark=100.0, funding_rate=0.0001, now=NOW)
    store.accrue_position_funding(
        position_id, mark=100.0, funding_rate=0.0001, now=NOW + _ONE_BOUNDARY
    )  # total funding -0.1 on the full 10-unit position

    # Both reduces are observed AT/AFTER the funding settlement (the live wall-now case), so each
    # telescoped close carries its quantity-weighted share of the settled funding.
    lease = _lease_through(path, _ONE_BOUNDARY + timedelta(minutes=5))
    reduce_first = _reduce(order, projection, quantity=4.0, client_order_id="partial-1")
    store.prepare_management(reduce_first)
    store.record_execution(
        _fill(
            reduce_first,
            event_id="partial-1-fill",
            price=120.0,
            sequence=2,
            observed_at=NOW + _ONE_BOUNDARY + timedelta(seconds=1),
        ),
        lease,
    )
    reduce_second = _reduce(order, projection, quantity=6.0, client_order_id="partial-2")
    store.prepare_management(reduce_second)
    store.record_execution(
        _fill(
            reduce_second,
            event_id="partial-2-fill",
            price=110.0,
            sequence=3,
            observed_at=NOW + _ONE_BOUNDARY + timedelta(seconds=2),
        ),
        lease,
    )

    allocations = _allocated_funding(path, position_id)
    # 4/10 of -0.1 = -0.04 on the first reduce; the remaining -0.06 on the closing reduce.
    assert allocations == pytest.approx([-0.04, -0.06])
    # Funding is charged exactly once across the telescoped closes.
    assert sum(allocations) == pytest.approx(-0.1)
    assert store.read_shadow_account().open_positions == ()


def test_fee_only_close_is_byte_identical_when_no_funding_accrued(tmp_path) -> None:
    # No accrual call at all -> the settlements ledger is empty -> allocated_funding is 0 and net_pnl
    # is the pure fee-only identity (the pre-Slice-5 behavior), with funding_pnl untouched.
    path = tmp_path / "no-funding.sqlite3"
    fee_rate = 0.001
    store, lease, order, projection = _open_position(
        path, fee_rate=fee_rate, entry_price=100.0
    )
    position_id = _position_id(order)

    close = _full_reduce(order, projection, quantity=10.0, client_order_id="nofund-close")
    store.prepare_management(close)
    store.record_execution(
        _fill(close, event_id="nofund-close-fill", price=110.0, sequence=2), lease
    )

    fill = next(
        item for item in _all_shadow_fills(store) if item.event_id == "nofund-close-fill"
    )
    realized = (110.0 - 100.0) * 10.0
    entry_fee = 100.0 * 10.0 * fee_rate
    exit_fee = 110.0 * 10.0 * fee_rate
    assert fill.net_pnl == pytest.approx(realized - entry_fee - exit_fee)
    # Missing schedule proof is not proof that the hold crossed no funding boundary.  The fill is
    # readable for operations, but remains ineligible for promotion-grade learning until exact
    # venue history closes the interval.
    assert fill.funding_complete is False
    assert _funding_pnl(path) == pytest.approx(0.0)
    assert _allocated_funding(path, position_id) == pytest.approx([0.0])


# ============================ S1: boundary-time exposure (not current qty) ============================


def test_catch_up_uses_boundary_time_quantity_not_current(tmp_path) -> None:
    # S1: a boundary crossed BEFORE a partial reduce must settle on the qty the position held AT the
    # boundary (reconstructed from the fills), NOT the smaller CURRENT qty. Pre-fix the accrual read
    # the live post-reduce quantity and under-charged the boundary.
    from tests.auto_trade.storage.test_shadow_account_ledger import _reduce

    path = tmp_path / "boundary-qty.sqlite3"
    store, _lease0, order, projection = _open_position(path)  # entry qty 10 at NOW (12:03 UTC)
    position_id = _position_id(order)
    # Establish the baseline window (accrues nothing).
    store.accrue_position_funding(position_id, mark=100.0, funding_rate=0.0001, now=NOW)

    # A partial reduce 10 -> 6 recorded AT 16:33 UTC — AFTER the 16:00 settlement boundary. At the
    # boundary the position still held the full 10.
    lease = _lease_through(path, timedelta(hours=6))
    reduce_order = _reduce(
        order, projection, quantity=4.0, client_order_id="funding-boundary-reduce"
    )
    store.prepare_management(reduce_order)
    store.record_execution(
        _fill(
            reduce_order,
            event_id="funding-boundary-reduce-fill",
            price=100.0,
            sequence=2,
            observed_at=NOW + timedelta(hours=4, minutes=30),
        ),
        lease,
    )
    assert float(_position_row(path, position_id)["quantity"]) == pytest.approx(6.0)

    # Catch-up accrual at 17:03 settles the 16:00 boundary. Correct exposure = 10 (held through the
    # boundary), NOT the current 6. Pre-fix this returned -0.06 (qty 6).
    accrued = store.accrue_position_funding(
        position_id, mark=100.0, funding_rate=0.0001, now=NOW + _ONE_BOUNDARY
    )
    assert accrued == pytest.approx(-0.1)  # -10 * 100 * 0.0001
    rows = _settlement_rows(path, position_id)
    assert len(rows) == 1
    assert float(rows[0]["funding_amount"]) == pytest.approx(-0.1)
