"""The mark-path average-entry SCHEDULE must account for reduces (astra A2 #3, S0).

``_average_entry_schedule`` feeds :func:`derive_mark_path_excursion`: every mark is priced against
the running average entry price in the SAME EntryR unit ``app/manage_execution._favorable_r`` uses.
The defect this file pins: the schedule folded ENTRY/ADD fills only, so a REDUCE between them left
its quantity in the running denominator and a later ADD was averaged against a position size that
no longer existed.

Reviewer counter-example (reproduced below): ``ENTRY 2@100 -> REDUCE 1 -> ADD 1@130`` is an average
entry of **115**, not 110 — reducing does not change the average cost per unit, it lowers the
remaining quantity the next ADD blends against. With 110 the position looks +0.5R at a mark of 115
when it is in fact flat, so MFE is inflated by exactly the basis error.

The accounting rule is NOT invented here: it is the physical average-cost schedule
``infra/trade_campaign_ledger.campaign_projection`` already runs over a parent's fills
(``remaining_accounting_cost_cash`` = remaining quantity * that basis) — a reduce subtracts
quantity and leaves the basis alone; an ENTRY/ADD folds in as
``(qty * basis + amount * price) / (qty + amount)``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.research.learn.excursion_stats import derive_mark_path_excursion
from auto_trade.research.learn.exit_review import (
    _average_entry_schedule,
    _entry_per_unit_risk,
)
from auto_trade.strategies.models import Side


NOW = datetime(2026, 9, 13, 10, tzinfo=timezone.utc)


def _fill(
    event_id: str,
    action: OrderAction,
    quantity: float,
    minute: int,
    *,
    price: float,
    side: Side = Side.LONG,
    initial_risk_cash: float = 10.0,
) -> ShadowFillRecord:
    """One fill of a single position; only action/quantity/price/time are load-bearing here."""
    return ShadowFillRecord(
        event_id=event_id,
        client_order_id=f"order-{event_id}",
        position_id="scenario-1:leg1:BTCUSDT:LONG",
        action=action,
        side=side,
        strategy_id="A_pullback_swing",
        regime="trend",
        position_side=side,
        style="swing",
        correlation_cluster="btc-beta",
        quantity=quantity,
        price=price,
        realized_pnl=0.0,
        fee_quote=0.0,
        initial_risk_cash=initial_risk_cash,
        allocated_entry_fee_quote=0.0,
        net_pnl=None,
        net_r=None,
        observed_at=NOW + timedelta(minutes=minute),
        available_at=NOW + timedelta(minutes=minute),
        funding_complete=True,
    )


def _reduce_then_add_long():
    """``ENTRY 2@100 -> REDUCE 1 -> ADD 1@130`` — the reviewer's counter-example, LONG."""
    return (
        _fill("e1", OrderAction.ENTRY, 2.0, 0, price=100.0, initial_risk_cash=20.0),
        _fill("r1", OrderAction.REDUCE, 1.0, 10, price=120.0, side=Side.SHORT),
        _fill("a1", OrderAction.ADD, 1.0, 20, price=130.0, initial_risk_cash=10.0),
    )


def test_reduce_lowers_the_quantity_a_later_add_averages_against_long():
    """Hand calculation: 2@100, reduce 1 (basis stays 100, qty 1), add 1@130 -> (100+130)/2 = 115."""
    schedule = _average_entry_schedule(_reduce_then_add_long())

    assert [price for _, price in schedule] == pytest.approx([100.0, 115.0])
    assert [when for when, _ in schedule] == [
        NOW,
        NOW + timedelta(minutes=20),
    ]


def test_inflated_basis_after_a_reduce_inflates_mark_path_mfe():
    """The economic consequence the basis error produces, priced in R.

    Original ENTRY risk = 20 cash over quantity 2 = **10 price per R**. At a mark of 115 the
    position is exactly flat against the true 115 basis (0R); against the dropped-reduce basis of
    110 it reads +0.5R — a fabricated half-R of favorable excursion.
    """
    fills = _reduce_then_add_long()
    per_unit_risk = _entry_per_unit_risk(fills)
    assert per_unit_risk == pytest.approx(10.0)

    measures = derive_mark_path_excursion(
        ((NOW + timedelta(minutes=25), 115.0),),
        side="long",
        per_unit_risk_price=per_unit_risk,
        entry_basis=_average_entry_schedule(fills),
        opened_at=NOW,
        closed_at=NOW + timedelta(minutes=30),
    )

    assert measures.mfe_r == pytest.approx(0.0)
    assert measures.mae_r == pytest.approx(0.0)


def test_reduce_then_add_then_reduce_schedule_short():
    """SHORT, hand calculated end to end — the basis is side-agnostic, only the R sign is not.

    ``ENTRY 4@200 -> REDUCE 2 -> ADD 2@260 -> REDUCE 1``:
      * entry:   basis (0*0 + 4*200)/4 = 200, qty 4
      * reduce2: qty 2, basis unchanged at 200
      * add2:    basis (2*200 + 2*260)/4 = 230, qty 4
      * reduce1: qty 3, basis unchanged at 230 -> no new schedule entry (the basis did not move)
    """
    fills = (
        _fill("e1", OrderAction.ENTRY, 4.0, 0, price=200.0, side=Side.SHORT, initial_risk_cash=40.0),
        _fill("r1", OrderAction.REDUCE, 2.0, 5, price=190.0, side=Side.LONG),
        _fill("a1", OrderAction.ADD, 2.0, 10, price=260.0, side=Side.SHORT, initial_risk_cash=20.0),
        _fill("r2", OrderAction.PROTECT, 1.0, 15, price=250.0, side=Side.LONG),
    )

    schedule = _average_entry_schedule(fills)

    assert [price for _, price in schedule] == pytest.approx([200.0, 230.0])
    # SHORT: favorable is price BELOW the basis. 1R in price = 40 risk / 4 quantity = 10.
    measures = derive_mark_path_excursion(
        ((NOW + timedelta(minutes=12), 220.0),),
        side="short",
        per_unit_risk_price=_entry_per_unit_risk(fills),
        entry_basis=schedule,
        opened_at=NOW,
        closed_at=NOW + timedelta(minutes=20),
    )
    assert measures.mfe_r == pytest.approx(1.0)  # (230 - 220) / 10


def test_the_last_reduce_before_an_add_is_also_subtracted_short():
    """astra A5 test gap: the existing SHORT case ends on a reduce, so a MISSED LAST subtraction
    would go unnoticed. Here an ADD follows the final reduce, so every decrease must have landed.

    ``ENTRY 4@200 -> REDUCE 2 -> ADD 2@260 -> PROTECT 1 -> ADD 1@270``:
      * entry:    basis 200, qty 4
      * reduce 2: qty 2, basis 200
      * add 2:    basis (2*200 + 2*260)/4 = 230, qty 4
      * protect1: qty 3, basis 230
      * add 1:    basis (3*230 + 1*270)/4 = 240, qty 4
    Dropping only the LAST decrease would give (4*230 + 270)/5 = 238, not 240.
    """
    fills = (
        _fill("e1", OrderAction.ENTRY, 4.0, 0, price=200.0, side=Side.SHORT, initial_risk_cash=40.0),
        _fill("r1", OrderAction.REDUCE, 2.0, 5, price=190.0, side=Side.LONG),
        _fill("a1", OrderAction.ADD, 2.0, 10, price=260.0, side=Side.SHORT, initial_risk_cash=20.0),
        _fill("r2", OrderAction.PROTECT, 1.0, 15, price=250.0, side=Side.LONG),
        _fill("a2", OrderAction.ADD, 1.0, 20, price=270.0, side=Side.SHORT, initial_risk_cash=10.0),
    )

    schedule = _average_entry_schedule(fills)

    assert [price for _, price in schedule] == pytest.approx([200.0, 230.0, 240.0])
    # SHORT, 1R in price = 40 risk / 4 quantity = 10: a mark of 230 against the 240 basis is +1R.
    measures = derive_mark_path_excursion(
        ((NOW + timedelta(minutes=25), 230.0),),
        side="short",
        per_unit_risk_price=_entry_per_unit_risk(fills),
        entry_basis=schedule,
        opened_at=NOW,
        closed_at=NOW + timedelta(minutes=30),
    )
    assert measures.mfe_r == pytest.approx(1.0)


def test_a_full_exit_before_a_re_entry_rebases_the_schedule_to_the_new_fill():
    """Reducing the whole position leaves nothing to blend: the next ADD IS the basis."""
    fills = (
        _fill("e1", OrderAction.ENTRY, 2.0, 0, price=100.0, initial_risk_cash=20.0),
        _fill("r1", OrderAction.REDUCE, 2.0, 5, price=120.0, side=Side.SHORT),
        _fill("a1", OrderAction.ADD, 1.0, 10, price=130.0, initial_risk_cash=10.0),
    )

    assert [price for _, price in _average_entry_schedule(fills)] == pytest.approx(
        [100.0, 130.0]
    )


def test_over_exit_cannot_drive_the_next_add_through_a_negative_quantity():
    """An inconsistent lifecycle (exits beyond the entry) must not produce a nonsense basis.

    Remaining quantity floors at zero — the ledger clamps the same quantity at its consumption
    sites (``max(0.0, open_qty)``); here the clamp has to live on the running state or the very
    next ADD divides by a negative denominator.
    """
    fills = (
        _fill("e1", OrderAction.ENTRY, 1.0, 0, price=100.0),
        _fill("r1", OrderAction.REDUCE, 3.0, 5, price=120.0, side=Side.SHORT),
        _fill("a1", OrderAction.ADD, 1.0, 10, price=130.0),
    )

    assert [price for _, price in _average_entry_schedule(fills)] == pytest.approx(
        [100.0, 130.0]
    )


def test_malformed_reduce_quantities_are_skipped_not_folded():
    """A non-positive / non-finite reduce quantity is not a quantity; it cannot move the basis."""
    fills = (
        _fill("e1", OrderAction.ENTRY, 2.0, 0, price=100.0, initial_risk_cash=20.0),
        _fill("r1", OrderAction.REDUCE, 0.0, 5, price=120.0, side=Side.SHORT),
        _fill("a1", OrderAction.ADD, 2.0, 10, price=140.0, initial_risk_cash=20.0),
    )

    assert [price for _, price in _average_entry_schedule(fills)] == pytest.approx(
        [100.0, 120.0]
    )
