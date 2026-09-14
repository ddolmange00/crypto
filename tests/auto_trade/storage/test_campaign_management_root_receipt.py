"""Root succession must follow zero-cash funding completion, not just the close.

Only temporary fixture databases are used. Lifecycle, fills, funding coverage,
candidate receipts and seals are produced through existing store APIs. Explicit
fault cases alter only an already-produced receipt in that fixture database.
No app runtime or hand-built terminal/root rows are required.
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from auto_trade.entry.lifecycle import EntryEvent, EntryEventType, reduce_leg
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.market_data.models import FundingScheduleFact
from tests.auto_trade.execution.test_models_approval import NOW, _context
from tests.auto_trade.storage.test_campaign_root_lifecycle import (
    _public_capacity,
    prepared,
    query,
    refreshed,
)
from tests.auto_trade.storage.test_funding_accrual import _full_reduce
from tests.auto_trade.storage.test_shadow_account_ledger import _fill


def _rows(path, sql, parameters=()):
    connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return connection.execute(sql, parameters).fetchall()
    finally:
        connection.close()


def _schedule(at):
    return FundingScheduleFact(interval_hours=8,
        anchor_settlement_at=NOW.replace(hour=8, minute=0, second=0, microsecond=0),
        available_at=at)


@contextmanager
def _closed_root(tmp_path, *, base_complete=False):
    clock, scenarios, effects, candidate, entry, approval = prepared(tmp_path)
    try:
        original, original_capacity = query(effects, candidate, NOW)
        lease = SqliteOwnershipStore(effects._path).acquire(
            "effect-outbox", "root-receipt-test", NOW, timedelta(minutes=5)
        )
        assert effects.claim(entry, _context(approval), lease).acquired
        clock[0] = NOW + timedelta(seconds=1)
        projection = effects.record_execution(
            _fill(entry, event_id="root-receipt-entry", price=entry.reference_price,
                  observed_at=clock[0], available_at=clock[0]), lease
        )

        clock[0] = NOW + timedelta(seconds=2)
        close = _full_reduce(entry, projection, quantity=entry.quantity,
                             client_order_id="root-receipt-close")
        effects.prepare_management(close)
        effects.record_execution(
            _fill(close, event_id="root-receipt-close-fill", price=99.0, sequence=2,
                  observed_at=clock[0], available_at=clock[0]), lease,
            funding_schedule=_schedule(clock[0]) if base_complete else None,
            funding_schedule_checked=base_complete,
        )
        leg = scenarios.read_leg(candidate.scenario_id, candidate.legs[0].leg_id).runtime
        event = EntryEvent("root-receipt-invalidated", candidate.scenario_id, leg.leg_id,
                           EntryEventType.INVALIDATED, leg.revision + 1, clock[0])
        assert scenarios.apply_leg_event(candidate.scenario_id, leg.leg_id,
            reduce_leg(leg, event), expected_revision=leg.revision)
        assert _rows(effects._path, "SELECT COUNT(*) FROM shadow_account_positions WHERE quantity>0") == [(0,)]
        cash_before = _rows(effects._path, "SELECT * FROM campaign_cash_events_v1 ORDER BY sequence")
        assert len(cash_before) == 2
        assert _rows(effects._path,
            "SELECT funding_complete,base_funding_complete FROM shadow_account_fills WHERE event_id=?",
            ("root-receipt-close-fill",)) == [(int(base_complete), int(base_complete))]
        yield SimpleNamespace(clock=clock, scenarios=scenarios, effects=effects,
            candidate=candidate, entry=entry, original=original,
            original_capacity=original_capacity, cash_before=cash_before)
    finally:
        scenarios.close()
        effects.close()


@pytest.fixture
def closed_root(tmp_path):
    with _closed_root(tmp_path) as state:
        yield state


def _complete_zero_cash_funding(state):
    # One-second holding period within one funding window: the late schedule
    # proves no cash was due, but completion still acquires a new receipt.
    completion_at = NOW + timedelta(seconds=6)
    state.clock[0] = completion_at
    schedule = _schedule(completion_at)
    assert schedule.expected_between(NOW + timedelta(seconds=1), NOW + timedelta(seconds=2)) == ()
    assert state.effects.reconcile_exact_funding_for_symbol(state.entry.symbol,
        settlements=(), schedule=schedule, now=completion_at) == 1
    assert _rows(state.effects._path, "SELECT * FROM campaign_cash_events_v1 ORDER BY sequence") == state.cash_before
    assert _rows(state.effects._path, "SELECT COUNT(*) FROM shadow_funding_settlements") == [(0,)]
    assert _rows(state.effects._path,
        "SELECT funding_complete,base_funding_complete FROM shadow_account_fills WHERE event_id=?",
        ("root-receipt-close-fill",)) == [(1, 0)]
    receipt, = _rows(state.effects._path,
        "SELECT funding_complete,allocated_funding_quote,available_at,written_at,visible_at "
        "FROM shadow_fill_economics_revisions_v1 WHERE event_id=?",
        ("root-receipt-close-fill",))
    assert receipt == (1, 0.0, completion_at.isoformat(), completion_at.isoformat(), completion_at.timestamp())
    coverage, = _rows(state.effects._path,
        "SELECT complete,expected_grids_json,updated_at,visible_at FROM shadow_funding_coverage_v1")
    assert coverage == (1, "[]", completion_at.isoformat(), completion_at.timestamp())
    return completion_at


def _write_setup(state, second):
    state.clock[0] = NOW + timedelta(seconds=second)
    revised = refreshed(state.candidate, at=state.clock[0])
    state.scenarios.write_candidate(revised)
    return revised


def _oracle(state, revised):
    identity, capacity = query(state.effects, revised, state.clock[0])
    public = _public_capacity(state.effects, revised, state.clock[0])
    assert public.availability == capacity.availability
    assert public.thesis_root_id == capacity.thesis_root_id
    return identity, public


def _assert_old_root(state, revised):
    identity, capacity = _oracle(state, revised)
    assert identity.campaign_id == state.original.campaign_id
    assert identity.predecessor_id is None
    assert capacity.availability == "known"
    assert capacity.initial_risk_budget_cash == state.original_capacity.initial_risk_budget_cash


@pytest.mark.parametrize("setup_second", [3, 6, 7])
def test_root_setup_must_follow_zero_cash_funding_completion_receipt(closed_root, setup_second):
    state = closed_root
    if setup_second <= 6:
        revised = _write_setup(state, setup_second)
        _assert_old_root(state, revised)
    completion_at = _complete_zero_cash_funding(state)
    if setup_second > 6:
        revised = _write_setup(state, setup_second)
    identity, public_capacity = _oracle(state, revised)
    proof = None if identity.succession_proof_json is None else json.loads(identity.succession_proof_json)
    print("ROOT_RECEIPT_ORACLE " + json.dumps(dict(setup_second=setup_second,
        completion_second=6, successor=identity.predecessor_id is not None,
        availability=public_capacity.availability,
        proof_closed_second=None if proof is None else proof["closed_at"] - NOW.timestamp()), sort_keys=True))
    if setup_second <= 6:
        _assert_old_root(state, revised)
    else:
        assert identity.predecessor_id == state.original.campaign_id
        assert public_capacity.availability == "new"
        assert proof["closed_at"] == completion_at.timestamp()
        funding, = proof["funding_proofs"]
        assert funding["event_id"] == "root-receipt-close-fill"
        assert funding["funding_complete"] == 1
        assert funding["allocated_funding_quote"] == 0.0
        assert funding["available_at"] == funding["written_at"] == completion_at.isoformat()
        assert funding["visible_at"] == completion_at.timestamp()


def _alter_fixture_receipt(state, sql, parameters=()):
    """Fault injection into a real receipt in THIS test's temporary database."""
    connection = sqlite3.connect(state.effects._path)
    try:
        with connection:
            assert connection.execute(sql, parameters).rowcount == 1
    finally:
        connection.close()


@pytest.mark.parametrize("fault", [
    "missing", "unsealed", "available_at", "written_at", "visible_at",
    "revision_incomplete", "projection_incomplete",
])
def test_missing_unsealed_future_or_incomplete_funding_receipt_retains_root(closed_root, fault):
    state = closed_root
    _complete_zero_cash_funding(state)
    if fault == "missing":
        _alter_fixture_receipt(state, "DELETE FROM shadow_fill_economics_revisions_v1")
    elif fault == "unsealed":
        _alter_fixture_receipt(state, "UPDATE shadow_fill_economics_revisions_v1 SET visible_at=NULL")
    elif fault in {"available_at", "written_at", "visible_at"}:
        at = NOW + timedelta(seconds=9)
        _alter_fixture_receipt(state, f"UPDATE shadow_fill_economics_revisions_v1 SET {fault}=?",
            (at.timestamp() if fault == "visible_at" else at.isoformat(),))
    elif fault == "revision_incomplete":
        _alter_fixture_receipt(state, "UPDATE shadow_fill_economics_revisions_v1 SET funding_complete=0")
    else:
        _alter_fixture_receipt(state, "UPDATE shadow_account_fills SET funding_complete=0 WHERE event_id=?",
            ("root-receipt-close-fill",))
    revised = _write_setup(state, 7)
    _assert_old_root(state, revised)


@pytest.mark.parametrize("clock_field", ["available_at", "written_at", "visible_at"])
def test_proof_closed_time_includes_each_actual_economics_receipt_clock(closed_root, clock_field):
    state = closed_root
    _complete_zero_cash_funding(state)
    at = NOW + timedelta(seconds=8)
    _alter_fixture_receipt(state, f"UPDATE shadow_fill_economics_revisions_v1 SET {clock_field}=?",
        (at.timestamp() if clock_field == "visible_at" else at.isoformat(),))
    revised = _write_setup(state, 9)
    identity, capacity = _oracle(state, revised)
    assert identity.predecessor_id == state.original.campaign_id
    assert capacity.availability == "new"
    proof = json.loads(identity.succession_proof_json)
    assert proof["closed_at"] == at.timestamp()
    funding, = proof["funding_proofs"]
    assert funding[clock_field] == (at.timestamp() if clock_field == "visible_at" else at.isoformat())


def test_initially_complete_funding_uses_original_fill_receipt_without_revision(tmp_path):
    with _closed_root(tmp_path, base_complete=True) as state:
        assert _rows(state.effects._path, "SELECT COUNT(*) FROM shadow_fill_economics_revisions_v1") == [(0,)]
        revised = _write_setup(state, 3)
        identity, capacity = _oracle(state, revised)
        assert identity.predecessor_id == state.original.campaign_id
        assert capacity.availability == "new"
        proof = json.loads(identity.succession_proof_json)
        assert proof["closed_at"] == (NOW + timedelta(seconds=2)).timestamp()
        funding, = proof["funding_proofs"]
        assert funding["event_id"] == "root-receipt-close-fill"
        assert funding["base_funding_complete"] == 1
        assert funding["available_at"] == (NOW + timedelta(seconds=2)).isoformat()
        assert funding["visible_at"] == (NOW + timedelta(seconds=2)).timestamp()
