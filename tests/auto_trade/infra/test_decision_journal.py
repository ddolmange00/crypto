"""M9-a durable store: append-only, idempotent, conflict-detecting decision journal."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from auto_trade.infra.decision_journal import (
    DecisionJournalConflict,
    DecisionJournalCorruption,
    SqliteDecisionJournal,
)
from auto_trade.manage.journal import ManageDecisionRecord


T0 = datetime(2026, 7, 20, 12, tzinfo=timezone.utc)


def _record(decision_id="manage-abc123", position_id="scn-1:leg-1:BTCUSDT:long", **overrides):
    base = dict(
        decision_id=decision_id,
        position_id=position_id,
        frame_id="manage:frame-1",
        observed_at=T0,
        position_version=3,
        situation="tp1_reached",
        action="partial_exit",
        route="risk_reduce",
        reason="accepted",
        suppressed_situations=("regime_transition",),
        favorable_r=1.4,
        max_favorable_r=2.1,
    )
    base.update(overrides)
    return ManageDecisionRecord(**base)


def test_record_round_trips_through_the_durable_store(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    record = _record()
    assert journal.record(record) is True
    assert journal.read("manage-abc123") == record
    assert journal.records() == (record,)


def test_same_decision_reinsert_is_idempotent_no_op(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    record = _record()
    assert journal.record(record) is True
    assert journal.record(record) is False  # idempotent no-op (crash-resume of the same tick)
    assert journal.records() == (record,)  # not duplicated


def test_divergent_payload_under_same_decision_id_is_rejected(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    journal.record(_record())
    forged = replace(_record(), favorable_r=9.9)  # same decision_id, different content
    with pytest.raises(DecisionJournalConflict, match="different payload"):
        journal.record(forged)
    # The original attributed decision is never overwritten.
    assert journal.read("manage-abc123").favorable_r == 1.4


def test_records_are_returned_in_durable_append_order(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    first = _record(decision_id="manage-001")
    second = _record(decision_id="manage-002")
    third = _record(decision_id="manage-003")
    journal.record(second)
    journal.record(first)
    journal.record(third)
    # Append order (insertion), NOT decision_id sort order.
    assert [r.decision_id for r in journal.records()] == [
        "manage-002",
        "manage-001",
        "manage-003",
    ]


def test_records_for_position_filters_and_preserves_order(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    p1a = _record(decision_id="manage-p1a", position_id="pos-1")
    p2 = _record(decision_id="manage-p2", position_id="pos-2")
    p1b = _record(decision_id="manage-p1b", position_id="pos-1")
    journal.record(p1a)
    journal.record(p2)
    journal.record(p1b)
    assert [r.decision_id for r in journal.records_for_position("pos-1")] == [
        "manage-p1a",
        "manage-p1b",
    ]
    assert journal.records_for_position("absent") == ()


def test_records_survive_a_reopen_of_the_store(tmp_path):
    path = tmp_path / "runtime.sqlite3"
    SqliteDecisionJournal(path).record(_record())
    # A fresh handle to the same file reads the durably-persisted record.
    reopened = SqliteDecisionJournal(path)
    assert reopened.read("manage-abc123") is not None
    assert reopened.record(_record()) is False  # still idempotent across the reopen


def test_read_absent_decision_returns_none(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    assert journal.read("missing") is None
    assert journal.records() == ()


# --------------------------------------------------------------------------- S1-1 short timeout


def test_write_fails_fast_under_a_held_lock_instead_of_hanging(tmp_path):
    """A locked learning db must fail-soft in ~timeout, NOT block the manage tick for the sqlite
    default (grok S1-1). A short connect_timeout is the bound; fail-soft is the caller's swallow.
    """
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path, connect_timeout=0.2)
    # Hold the write lock from an independent connection (BEGIN IMMEDIATE + a write).
    blocker = sqlite3.connect(str(path), isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    blocker.execute("INSERT INTO manage_decisions_seq DEFAULT VALUES")
    try:
        start = time.monotonic()
        with pytest.raises(sqlite3.OperationalError):
            journal.record(_record())
        elapsed = time.monotonic() - start
        # Bounded by the short timeout — nowhere near the 10s sqlite default the tick would inherit.
        assert elapsed < 3.0
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()


# --------------------------------------------------------------------------- S2-d tamper detection


def test_out_of_band_row_tamper_is_detected_on_read(tmp_path):
    """An append-only-bypass edit (row content changed without its committed digest) must be caught
    on read, never handed silently to replay / attribution (grok S2)."""
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    journal.record(_record())
    # Corrupt the row out of band: change the stored digest so it no longer matches record_json.
    connection = sqlite3.connect(str(path), isolation_level=None)
    connection.execute(
        "UPDATE manage_decisions SET payload_digest = ? WHERE decision_id = ?",
        ("deadbeef", "manage-abc123"),
    )
    connection.close()
    with pytest.raises(DecisionJournalCorruption, match="digest mismatch"):
        journal.read("manage-abc123")
    with pytest.raises(DecisionJournalCorruption):
        journal.records()
