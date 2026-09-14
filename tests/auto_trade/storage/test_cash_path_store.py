"""Source-WAL book/economics binding and historical visibility, using temporary stores only."""
from datetime import timedelta
from dataclasses import replace
import json
import sqlite3

import pytest

from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.shadow import ShadowBook, ShadowLevel
from auto_trade.storage.capture_receipts import CapturePlane, CaptureReceiptIntent
from auto_trade.storage.effect_store import SqliteEffectStore, cash_path_digest
from auto_trade.research.learn.attribution import derive_cash_path_capture
from auto_trade.market_data.models import FundingScheduleFact
from tests.auto_trade.storage.test_funding_accrual import _open_position, _full_reduce
from tests.auto_trade.storage.test_shadow_account_ledger import NOW, _position_id, _fill


def _book(at, price=120, qty=100):
    return ShadowBook(bids=(ShadowLevel(price, qty),), asks=(ShadowLevel(price + 1, qty),),
                      source_frame_id=f"cash-test:{at.isoformat()}", as_of=at)


def _observe(store, position_id, at, *, book=None, expectation=None):
    return store.record_cash_observation(
        position_id, attempted_at=at, book=book,
        sampling_interval_seconds=5, taker_fee_rate=0, latency_adverse_move_bps=0,
        capture_expectation=expectation,
    )


def test_cash_observation_source_clock_survives_regressed_seal_and_restart(tmp_path):
    path = tmp_path / "cash-clock.db"
    store = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    instants = iter((NOW+timedelta(seconds=20), NOW+timedelta(seconds=1)))
    store._knowledge_clock = lambda: next(instants)
    with pytest.raises(ValueError, match="regressed"):
        _observe(store, "unopened-parent", NOW)
    cutoff = NOW+timedelta(seconds=5)
    assert store.read_cash_path("unopened-parent", as_of=cutoff).observations == ()
    store._knowledge_clock = lambda: cutoff
    with pytest.raises(ValueError, match="regressed"):
        _observe(store, "unopened-parent", cutoff)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM position_cash_observations_v1").fetchone() == (1,)
        assert connection.execute("SELECT visible_at FROM position_cash_observations_v1").fetchone() == (None,)
    store.close()
    store = SqliteEffectStore(path, knowledge_clock=lambda: NOW+timedelta(seconds=25))
    _observe(store, "unopened-parent", NOW)  # retry seals the committed original, not a new observation
    assert store.read_cash_path("unopened-parent", as_of=cutoff).observations == ()
    assert len(store.read_cash_path("unopened-parent", as_of=NOW+timedelta(seconds=25)).observations) == 1
    store.close()


def _closed_cash_store(tmp_path):
    db = tmp_path / "effects.sqlite3"
    clock = [NOW]
    store, lease, order, projection = _open_position(db, knowledge_clock=lambda: clock[0])
    position_id = _position_id(order)
    for seconds in (1, 6):
        clock[0] = NOW + timedelta(seconds=seconds)
        _observe(store, position_id, clock[0], book=_book(clock[0]))
    close_at = NOW + timedelta(seconds=10)
    clock[0] = close_at
    close = _full_reduce(order, projection, quantity=10, client_order_id="cash-close")
    store.prepare_management(close)
    store.record_execution(
        _fill(close, event_id="cash-close-fill", price=110, sequence=2,
              observed_at=close_at, available_at=close_at), lease,
        funding_schedule=FundingScheduleFact(
            interval_hours=8, anchor_settlement_at=NOW.replace(hour=8, minute=0, second=0),
            available_at=close_at,
        ), funding_schedule_checked=True,
    )
    return db, store, position_id, clock


def test_real_fill_store_cash_samples_close_reconcile(tmp_path):
    db, store, position_id, clock = _closed_cash_store(tmp_path)
    result = derive_cash_path_capture(
        store.read_shadow_fills(as_of=clock[0]), store.read_cash_path(position_id, as_of=clock[0]),
    )
    assert result.status == "available"
    assert result.peak_net_pnl == 200
    assert result.terminal_net_pnl == 100
    assert result.ratio == .5
    readonly = SqliteEffectStore(db, initialize=False, read_only=True)
    assert readonly.read_cash_path(position_id, as_of=clock[0]) == store.read_cash_path(position_id, as_of=clock[0])


def test_exact_accrual_cash_source_waits_for_postcommit_clock(tmp_path):
    from auto_trade.market_data.models import FundingSettlementFact
    db = tmp_path / "accrual-seal.sqlite3"
    store, _, order, _ = _open_position(db)
    position_id = _position_id(order)
    at = NOW.replace(hour=16, minute=0, second=0)
    physical = at + timedelta(seconds=10)
    clocks = iter((at, physical))
    store._knowledge_clock = lambda: next(clocks)
    fact = FundingSettlementFact(settlement_at=at, funding_rate=.0001, mark_price=100,
                                 available_at=at)
    assert store.accrue_exact_position_funding(position_id, settlements=(fact,), now=at) == -.1
    readonly = SqliteEffectStore(db, initialize=False, read_only=True)
    assert readonly.read_cash_path(position_id, as_of=at).settlements == ()
    row, = readonly.read_cash_path(position_id, as_of=physical).settlements
    assert row["written_at"] == at.isoformat() and row["visible_at"] == physical.timestamp()


def test_legacy_funding_visibility_migration_cannot_invent_a_past_seal(tmp_path):
    db, store, position_id, clock = _closed_cash_store(tmp_path)
    cut = clock[0]
    store.close()
    with sqlite3.connect(db) as connection:
        for table in ("shadow_funding_settlements", "shadow_funding_coverage_v1"):
            connection.execute(f"DROP INDEX idx_{table}_unsealed")
            connection.execute(f"ALTER TABLE {table} DROP COLUMN visible_at")
        original = connection.execute("SELECT * FROM shadow_funding_coverage_v1").fetchone()
    readonly = SqliteEffectStore(db, initialize=False, read_only=True)
    assert readonly.read_cash_path(position_id, as_of=cut).funding_schedule is None
    clock[0] += timedelta(seconds=30)
    reopened = SqliteEffectStore(db, knowledge_clock=lambda: clock[0])
    with sqlite3.connect(db) as connection:
        migrated = connection.execute("SELECT * FROM shadow_funding_coverage_v1").fetchone()
    assert migrated[:-1] == original and migrated[-1] is None
    assert readonly.read_cash_path(position_id, as_of=cut).funding_schedule is None
    reopened.read_shadow_fills(as_of=clock[0])
    assert readonly.read_cash_path(position_id, as_of=cut).funding_schedule is None
    assert readonly.read_cash_path(position_id, as_of=clock[0]).funding_schedule["complete"] == 1


def test_cross_vintage_missing_future_and_duplicate_preserve_source(tmp_path):
    clock = [NOW]
    store, _, order, _ = _open_position(tmp_path / "cash.sqlite3", knowledge_clock=lambda: clock[0])
    position_id = _position_id(order)
    at = NOW + timedelta(seconds=2)
    clock[0] = at
    book = _book(NOW - timedelta(seconds=1))
    _observe(store, position_id, at, book=book)
    _observe(store, position_id, at, book=book)
    row = store.read_cash_path(position_id, as_of=at).observations[0]
    assert row["reason"] == "book_cross_vintage"
    with pytest.raises(ApprovalConflict):
        _observe(store, position_id, at, book=_book(at))
    _observe(store, position_id, at + timedelta(seconds=1), book=_book(at + timedelta(seconds=3)))
    _observe(store, position_id, at + timedelta(seconds=2))
    reasons = [o["reason"] for o in store.read_cash_path(position_id, as_of=at + timedelta(seconds=4)).observations]
    assert reasons == ["book_cross_vintage", "book_future", "book_unavailable"]


def test_source_receipt_atomic_and_physical_visibility_not_backdated(tmp_path):
    db = tmp_path / "cash.sqlite3"
    physical = [NOW]
    store, _, order, _ = _open_position(db, knowledge_clock=lambda: physical[0])
    position_id = _position_id(order)
    attempted = NOW + timedelta(seconds=2)
    physical[0] = attempted + timedelta(seconds=3)
    key = cash_path_digest([position_id, attempted.isoformat()])
    expectation = CaptureReceiptIntent(
        attempt_id="cash-attempt", plane=CapturePlane.CASH_PATH, source_store=store.capture_source_store,
        scope_key=key, expected=1, expectation_digest=key,
    )
    receipt = _observe(store, position_id, attempted, book=_book(attempted), expectation=expectation)
    assert receipt.written == 1
    assert _observe(store, position_id, attempted, book=_book(attempted),
                    expectation=expectation) == receipt
    assert not store.read_cash_path(position_id, as_of=attempted).observations
    assert len(store.read_cash_path(position_id, as_of=physical[0]).observations) == 1
    # Corrupt input cannot leave an unpaired observation behind.
    with pytest.raises(ValueError):
        _observe(store, position_id, attempted + timedelta(seconds=1), book=_book(attempted),
                 expectation=replace(expectation, scope_key="wrong"))
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT count(*) FROM position_cash_observations_v1").fetchone()[0] == 1


def test_recovery_proof_preserves_archive_reception_basis(tmp_path):
    from tests.auto_trade.app.test_passive_conflict_resolution import (
        _store, _accept, _freeze_gap, _stage_gap_recovery, _agg, _FakeSource, TAPE_NOW,
        PassiveTapeCollector, passive_recovery_proof_digest, COID,
    )
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _stage_gap_recovery(store)
    tape = tuple(replace(_agg(index, seconds=seconds), normal_quantity=0.0,
                         reception_basis="archive_event_time_assumed")
                 for index, seconds in ((6, 1.5), (7, 2)))
    PassiveTapeCollector(effect_store=store, source=_FakeSource([list(tape)])).collect_once(
        TAPE_NOW + timedelta(seconds=25))
    proof = store.passive_recovery_proof(request.command_id)
    assert [item.reception_basis for item in proof.aggregates] == ["archive_event_time_assumed"] * 2
    args = dict(client_order_id=COID, base_version=request.expected_version,
                base_coverage_state=request.expected_coverage_state, target_aggregate_id=7)
    assert passive_recovery_proof_digest(**args, aggregates=proof.aggregates) == proof.proof_digest
    legacy = tuple(replace(item, reception_basis="request_response") for item in proof.aggregates)
    assert passive_recovery_proof_digest(**args, aggregates=legacy) != proof.proof_digest
    assert not store.record_passive_recovery_proof(proof)


@pytest.mark.parametrize("commit_fault", ("none", "delayed", "unsealed"))
def test_late_exact_funding_revises_cash_and_is_visible_only_after_reconciliation(
    tmp_path, monkeypatch, commit_fault,
):
    from auto_trade.research.learn.exit_review import SqliteExitReviewStore, read_reviews_with_cash_capture
    from auto_trade.market_data.models import FundingSettlementFact
    from tests.auto_trade.storage.test_funding_accrual import _lease_through
    db = tmp_path / "late.sqlite3"
    clock = [NOW]
    store, _, order, projection = _open_position(db, knowledge_clock=lambda: clock[0])
    position_id = _position_id(order)
    boundary = NOW.replace(hour=16, minute=0, second=0, microsecond=0)
    for at in (NOW + timedelta(seconds=1), boundary + timedelta(seconds=10)):
        clock[0] = at
        store.record_cash_observation(
            position_id, attempted_at=at, book=_book(at), sampling_interval_seconds=14400,
            taker_fee_rate=0, latency_adverse_move_bps=0,
        )
    clock[0] = boundary + timedelta(seconds=20)
    close = _full_reduce(order, projection, quantity=10, client_order_id="late-cash-close")
    store.prepare_management(close)
    store.record_execution(
        _fill(close, event_id="late-cash-fill", price=110, sequence=2,
              observed_at=clock[0], available_at=clock[0]),
        _lease_through(db, timedelta(hours=5)),
        funding_schedule=FundingScheduleFact(
            interval_hours=8, anchor_settlement_at=boundary - timedelta(hours=8),
            available_at=clock[0]),
        funding_schedule_checked=True,
    )
    review_db = tmp_path / "late-review.sqlite3"
    reviews = SqliteExitReviewStore(review_db, wait_deadline_seconds=1,
                                   knowledge_clock=lambda: clock[0])
    class Decisions:
        def records_for_position(self, position_id, *, as_of): return ()
    class Marks:
        def marks_after(self, symbol, after, *, until, observed_until=None): return ()
    args = dict(fill_reader=store, decision_reader=Decisions(), mark_reader=Marks(), cash_path_reader=store)
    clock[0] += timedelta(seconds=2)
    before = clock[0]
    assert reviews.review_matured_positions(now=before, **args) == 0
    with sqlite3.connect(db) as c:
        raw_before = c.execute("SELECT payload_json FROM position_cash_observations_v1").fetchall()
    fact = FundingSettlementFact(settlement_at=boundary, funding_rate=.0001, mark_price=100,
                                 available_at=boundary + timedelta(minutes=1))
    clock[0] = fact.available_at + timedelta(seconds=1)
    reconcile_at = clock[0]
    original_seal = store._seal_effect_transition_visibility
    if commit_fault == "delayed":
        clock[0] += timedelta(seconds=10)
    elif commit_fault == "unsealed":
        def crash_before_seal(connection):
            raise OSError("crash after funding commit before visibility seal")
        monkeypatch.setattr(store, "_seal_effect_transition_visibility", crash_before_seal)
    assert store.reconcile_exact_funding_for_symbol(
        order.symbol, settlements=(fact,),
        schedule=FundingScheduleFact(interval_hours=8, anchor_settlement_at=boundary,
                                    available_at=fact.available_at),
        now=reconcile_at,
    ) == 1
    readonly = SqliteEffectStore(db, initialize=False, read_only=True)
    if commit_fault != "none":
        early = readonly.read_cash_path(position_id, as_of=reconcile_at)
        assert early.settlements == ()
        assert early.funding_schedule is None
        assert not readonly.read_shadow_fills(as_of=reconcile_at)[-1].funding_complete
    if commit_fault == "unsealed":
        monkeypatch.setattr(store, "_seal_effect_transition_visibility", original_seal)
        clock[0] += timedelta(seconds=10)
        store.read_shadow_fills(as_of=clock[0])  # existing writable recovery seals committed facts
        assert readonly.read_cash_path(position_id, as_of=reconcile_at).settlements == ()
        assert readonly.read_cash_path(position_id, as_of=reconcile_at).funding_schedule is None
    visible = readonly.read_cash_path(position_id, as_of=clock[0])
    assert len(visible.settlements) == 1 and visible.funding_schedule["complete"] == 1
    assert reviews.review_matured_positions(now=clock[0], **args) == 1
    merged = read_reviews_with_cash_capture(review_db, as_of=clock[0])[0]
    assert merged["capture_status"] == "available"
    assert merged["capture_terminal_net_pnl"] == pytest.approx(99.9)
    assert merged["capture_peak_net_pnl"] == 200
    assert merged["capture_ratio"] == pytest.approx(99.9 / 200)
    assert read_reviews_with_cash_capture(review_db, as_of=before) == ()
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT payload_json FROM position_cash_observations_v1").fetchall() == raw_before
