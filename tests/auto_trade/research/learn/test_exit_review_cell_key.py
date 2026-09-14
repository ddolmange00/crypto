"""P2-D0-c: the exit review carries its position's BIRTH attribution cell (손익 귀속 사슬 봉합).

Measured defect (2026-07-26, live ledger): ``exit_reviews`` held no ``strategy_id`` / cell axes, and the
``scenarios`` rows a post-hoc join would need are REAPED by the Layer-0 dead-scenario reaper — 0 of 108
reviews were joinable to a surviving scenario. So "which weapon made this loss" was unanswerable: the 33
``structural_invalidation`` closes that produced 122% of the loss could not be traced to a weapon.

The fix reads the axes from the fills the review ALREADY has (every fill carries its order's
``strategy_id`` / ``regime`` / ``position_side`` / ``style``, joined from the immutable
``execution_order_facts``) at the moment the verdict is minted — no post-hoc join, no reaper race.

Pinned here: birth (ENTRY-only) derivation, ADD cannot relabel, fail-soft absence, sparse payload
(legacy rows byte-identical + still readable), and that the axes are the point-in-time BIRTH facts.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.research.learn.exit_review import (
    ExitReviewRecord,
    SqliteExitReviewStore,
    birth_cell_key,
)
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 26, 10, tzinfo=timezone.utc)
POSITION_ID = "scenario-1:leg1:BTCUSDT:long"


def _fill(
    event_id: str,
    action: OrderAction,
    observed_at: datetime,
    *,
    price: float,
    quantity: float = 1.0,
    net_pnl: float | None = None,
    net_r: float | None = None,
    strategy_id: str | None = "A6_breakdown_short_swing",
    regime: str | None = "trend",
    position_side: Side | None = Side.LONG,
    style: str | None = "swing",
    position_id: str = POSITION_ID,
) -> ShadowFillRecord:
    return ShadowFillRecord(
        event_id=event_id,
        client_order_id=f"order-{event_id}",
        position_id=position_id,
        action=action,
        side=Side.LONG,
        strategy_id=strategy_id,
        regime=regime,
        position_side=position_side,
        style=style,
        correlation_cluster="crypto-majors",
        quantity=quantity,
        price=price,
        realized_pnl=0.0 if net_pnl is None else net_pnl,
        fee_quote=0.0,
        initial_risk_cash=100.0,
        allocated_entry_fee_quote=0.0,
        net_pnl=net_pnl,
        net_r=net_r,
        observed_at=observed_at,
        available_at=observed_at,
        funding_complete=True,
    )


def _closed(exit_at: datetime, *entry_overrides_list, **entry_overrides):
    """ENTRY(s) + one reconciling REDUCE close. Overrides apply to the single ENTRY fill."""
    entries = [_fill("e1", OrderAction.ENTRY, NOW, price=100.0, **entry_overrides)]
    for index, overrides in enumerate(entry_overrides_list, start=2):
        entries.append(
            _fill(f"e{index}", OrderAction.ENTRY, NOW, price=100.0, **overrides)
        )
    quantity = float(len(entries))
    return tuple(entries) + (
        _fill(
            "x1",
            OrderAction.REDUCE,
            exit_at,
            price=140.0,
            quantity=quantity,
            net_pnl=40.0,
            net_r=0.4,
        ),
    )


class _FillReader:
    def __init__(self, fills) -> None:
        self._fills = fills

    def read_shadow_fills(self, *, as_of: datetime):
        return tuple(f for f in self._fills if f.observed_at <= as_of)


class _DecisionReader:
    def records_for_position(self, position_id: str, *, as_of: datetime):
        return ()


class _EmptyMarkReader:
    def marks_after(self, symbol, after, *, until=None, observed_until=None):
        return ()


def _store(tmp_path) -> SqliteExitReviewStore:
    return SqliteExitReviewStore(
        tmp_path / "learning.sqlite3", horizon_bars=2, wait_deadline_seconds=60.0
    )


def _review(tmp_path, fills):
    """Run one matured review (no marks -> honest UNEVALUABLE) and return the stored record."""
    store = _store(tmp_path)
    exit_at = NOW + timedelta(minutes=30)
    written = store.review_matured_positions(
        fill_reader=_FillReader(fills),
        decision_reader=_DecisionReader(),
        mark_reader=_EmptyMarkReader(),
        now=exit_at + timedelta(minutes=5),
    )
    assert written == 1
    return store, store.read(POSITION_ID)


# --------------------------------------------------------------------- pure birth-cell derivation


def test_birth_cell_key_reads_the_entry_fill_axes():
    exit_at = NOW + timedelta(minutes=30)
    assert birth_cell_key(_closed(exit_at)) == CellKey(
        strategy_id="A6_breakdown_short_swing",
        regime="trend",
        side=Side.LONG,
        style="swing",
    )


def test_an_add_filled_in_a_different_regime_cannot_relabel_the_birth_cell():
    # An 08 ADD is re-approved against the CURRENT market regime, so its own key may legitimately
    # differ. Attribution is fixed by the ENTRY facts (the same rule the calibration store's birth
    # attribution uses) — otherwise a late ADD would silently move the loss to another cell.
    exit_at = NOW + timedelta(minutes=30)
    fills = _closed(exit_at) + (
        _fill(
            "a1",
            OrderAction.ADD,
            NOW + timedelta(minutes=10),
            price=110.0,
            regime="range",
            strategy_id="RF3_crowd_fade_scalp",
            style="scalp",
        ),
    )
    assert birth_cell_key(fills).regime == "trend"
    assert birth_cell_key(fills).strategy_id == "A6_breakdown_short_swing"


@pytest.mark.parametrize(
    "overrides",
    [
        dict(strategy_id=None),
        dict(regime=None),
        dict(position_side=None),
        dict(style=None),
        dict(strategy_id="   "),
    ],
)
def test_an_incomplete_entry_axis_abstains_rather_than_inventing_a_cell(overrides):
    exit_at = NOW + timedelta(minutes=30)
    assert birth_cell_key(_closed(exit_at, **overrides)) is None


def test_conflicting_multi_fragment_entry_axes_abstain():
    # A multi-fill ENTRY is attributable only when every fragment agrees on ONE cell.
    exit_at = NOW + timedelta(minutes=30)
    fills = _closed(exit_at, dict(strategy_id="A5_htf_day_pullback"))
    assert birth_cell_key(fills) is None


def test_no_entry_fill_abstains():
    exit_at = NOW + timedelta(minutes=30)
    assert birth_cell_key((_fill("x1", OrderAction.REDUCE, exit_at, price=140.0),)) is None


# --------------------------------------------------------------------- durable persistence


def test_the_verdict_persists_the_birth_cell_axes(tmp_path):
    store, review = _review(tmp_path, _closed(NOW + timedelta(minutes=30)))
    assert review.cell_strategy_id == "A6_breakdown_short_swing"
    assert review.cell_regime == "trend"
    assert review.cell_side == "long"
    assert review.cell_style == "swing"
    # And they are IN the durable payload (the consumer reads it without any join).
    with sqlite3.connect(tmp_path / "learning.sqlite3") as connection:
        payload = json.loads(
            connection.execute(
                "SELECT payload_json FROM exit_reviews WHERE position_id = ?",
                (POSITION_ID,),
            ).fetchone()[0]
        )
    assert payload["cell_strategy_id"] == "A6_breakdown_short_swing"
    assert payload["cell_side"] == "long"


def test_an_unresolvable_cell_leaves_the_axes_absent_and_the_payload_pre_slice_shaped(tmp_path):
    store, review = _review(
        tmp_path, _closed(NOW + timedelta(minutes=30), strategy_id=None)
    )
    assert review.cell_strategy_id is None
    assert review.cell_regime is None
    assert review.cell_side is None
    assert review.cell_style is None
    with sqlite3.connect(tmp_path / "learning.sqlite3") as connection:
        payload = json.loads(
            connection.execute(
                "SELECT payload_json FROM exit_reviews WHERE position_id = ?",
                (POSITION_ID,),
            ).fetchone()[0]
        )
    # SPARSE: an absent axis is not even a null key, so the row is byte-identical to a pre-slice one
    # (no false ExitReviewConflict against a payload written before this slice).
    for key in ("cell_strategy_id", "cell_regime", "cell_side", "cell_style"):
        assert key not in payload


def test_a_legacy_row_without_cell_axes_still_reads_back(tmp_path):
    # The live cohort: 108 rows persisted before this slice. They must rehydrate with None axes
    # (not invented), and a re-record of that same payload stays idempotent.
    store = _store(tmp_path)
    legacy = ExitReviewRecord(
        position_id=POSITION_ID,
        symbol="BTCUSDT",
        side="long",
        opened_at=NOW,
        closed_at=NOW + timedelta(minutes=30),
        reviewed_at=NOW + timedelta(minutes=35),
        holding_seconds=1800.0,
        decision_count=0,
        exit_channel="reduce",
        realized_net_r=0.4,
        cost_r=0.02,
        markout_evaluable=False,
        markout_final_r=None,
        markout_horizon_bars=2,
        regret_kind="unevaluable",
        regret_threshold_r=0.25,
        verdict="unevaluable",
        reason="markout unavailable",
        terminal_situation=None,
        terminal_action=None,
        terminal_reason=None,
    )
    assert store.record(legacy) is True
    stored = store.read(POSITION_ID)
    assert stored.cell_strategy_id is None
    assert stored == legacy
    assert store.record(legacy) is False
