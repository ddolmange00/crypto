"""M9-a durable store: append-only, idempotent, conflict-detecting decision journal."""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.decision_journal import (
    DecisionJournalConflict,
    DecisionJournalCorruption,
    SqliteDecisionJournal,
)
from auto_trade.position.journal import ManageDecisionRecord


T0 = datetime(2026, 7, 20, 12, tzinfo=timezone.utc)
T1 = datetime(2026, 7, 20, 13, tzinfo=timezone.utc)


def _record(decision_id="manage-abc123", position_id="scn-1:leg-1:BTCUSDT:long", **overrides):
    base = dict(
        decision_id=decision_id,
        position_id=position_id,
        frame_id="manage:frame-1",
        observed_at=T0,
        available_at=T0,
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


def test_abstain_reasons_round_trip_and_empty_value_preserves_digest(tmp_path):
    import hashlib
    import json

    from auto_trade.position.journal import decision_record_digest, serialize_decision_record

    empty = _record()
    empty_json = serialize_decision_record(empty)
    empty_digest = decision_record_digest(empty)
    assert "abstain_reasons" not in json.loads(empty_json)
    legacy_payload = json.loads(empty_json)
    legacy_payload.pop("available_at")
    legacy_digest = hashlib.sha256(
        json.dumps(
            legacy_payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    assert empty_digest == legacy_digest
    assert serialize_decision_record(replace(empty, abstain_reasons=())) == empty_json
    assert decision_record_digest(replace(empty, abstain_reasons=())) == empty_digest

    path = tmp_path / "abstain.sqlite3"
    journal = SqliteDecisionJournal(path)
    record = _record(
        abstain_reasons=(
            "no_stop_candidate:floor_no_improvement",
            "add_lane_deferred_42i:no_permission",
        )
    )
    assert journal.record(record) is True
    with sqlite3.connect(path) as connection:
        record_json = connection.execute(
            "SELECT record_json FROM manage_decisions WHERE decision_id = ?",
            (record.decision_id,),
        ).fetchone()[0]
    assert json.loads(record_json)["abstain_reasons"] == list(record.abstain_reasons)
    assert journal.read(record.decision_id) == record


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


def test_records_for_position_as_of_excludes_later_available_decision(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    known = _record(decision_id="manage-known", position_id="pos-1")
    future = _record(
        decision_id="manage-future",
        position_id="pos-1",
        observed_at=known.observed_at,
        available_at=known.available_at + timedelta(minutes=10),
    )
    journal.record(known)
    journal.record(future)
    assert journal.records_for_position(
        "pos-1", as_of=known.available_at + timedelta(minutes=5)
    ) == (known,)


def test_latest_record_for_position_reads_the_newest_in_durable_order(tmp_path):
    # M10 lifecycle restore: the bounded per-position read (durable ``seq`` order, not the clock —
    # several manage ticks share one frame watermark, so ``observed_at`` cannot order them).
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    first = _record(decision_id="manage-p1a", position_id="pos-1")
    other = _record(decision_id="manage-p2", position_id="pos-2")
    second = _record(decision_id="manage-p1b", position_id="pos-1", observed_at=T0, available_at=T0)
    journal.record(first)
    journal.record(other)
    journal.record(second)
    assert journal.latest_record_for_position("pos-1").decision_id == "manage-p1b"
    assert journal.latest_record_for_position("pos-2").decision_id == "manage-p2"
    assert journal.latest_record_for_position("absent") is None


def test_latest_record_for_position_excludes_the_current_frame(tmp_path):
    # FRAME IDENTITY, not the clock, decides what "previous" means: manage re-ticks one frozen frame
    # several times per scan and those re-ticks are the same observation being re-processed. Without
    # the filter a re-record of one tick would restore its own lifecycle_after and present a divergent
    # payload under the same decision_id.
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    earlier = _record(
        decision_id="manage-t0",
        position_id="pos-1",
        frame_id="manage:frame-0",
        observed_at=T0,
        available_at=T0,
    )
    current = _record(
        decision_id="manage-t1",
        position_id="pos-1",
        frame_id="manage:frame-1",
        observed_at=T1,
        available_at=T1,
    )
    journal.record(earlier)
    journal.record(current)
    # Excluding the CURRENT frame restores the previous frame's record …
    assert (
        journal.latest_record_for_position(
            "pos-1", exclude_frame_id="manage:frame-1", not_after_observed_at=T1
        ).decision_id
        == "manage-t0"
    )
    # … excluding every present frame restores nothing (an honest "no prior", never a guess) …
    assert (
        journal.latest_record_for_position(
            "pos-1", exclude_frame_id="manage:frame-0", not_after_observed_at=T0
        )
        is None
    )
    # … and the PIT guard drops a record observed AFTER the current frame (out-of-order publication).
    assert (
        journal.latest_record_for_position(
            "pos-1", exclude_frame_id="manage:frame-1", not_after_observed_at=T0 - timedelta(hours=1)
        )
        is None
    )
    with pytest.raises(ValueError):
        journal.latest_record_for_position(
            "pos-1", not_after_observed_at=datetime(2026, 7, 20, 12)
        )
    with pytest.raises(ValueError):
        journal.latest_record_for_position("pos-1", scan_limit=0)


def test_prior_restore_normalizes_offsets_instead_of_comparing_strings(tmp_path):
    # S0-3 (codex-reproduced): the PIT guard used a raw TEXT compare, and ISO strings do not sort by
    # instant across offsets — '...T02:30:00-05:00' (12:30 UTC, the FUTURE) sorts BEFORE
    # '...T07:30:00+00:00'. Such a row was therefore selected as "prior", seeding the reducer with
    # evidence from the future of the frame. julianday() on both sides normalizes the comparison.
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    watermark = datetime(2026, 7, 20, 12, tzinfo=timezone.utc)
    future_in_western_offset = datetime(
        2026, 7, 20, 8, 30, tzinfo=timezone(timedelta(hours=-5))
    )  # == 13:30 UTC, one hour AFTER the watermark
    assert future_in_western_offset.isoformat() < watermark.isoformat()  # the string-sort trap
    assert future_in_western_offset > watermark  # the true instant order
    journal.record(
        _record(
            decision_id="manage-future",
            position_id="pos-1",
            frame_id="manage:frame-future",
            observed_at=future_in_western_offset,
            available_at=future_in_western_offset,
        )
    )
    assert (
        journal.latest_record_for_position(
            "pos-1",
            exclude_frame_id="manage:frame-now",
            not_after_observed_at=watermark,
        )
        is None
    )


def test_a_new_observation_is_a_new_frame_identity(tmp_path):
    # WHY the watermark filter is sufficient (the dependency this restore rests on): the observe
    # builder folds captured_at + watermark into ``frame_id``, and ``decision_id`` folds ``frame_id``.
    # So a genuinely NEW observation is always a NEW decision identity, and a re-record under an
    # EXISTING decision_id can only come from the SAME observation — whose restored prior the filter
    # holds invariant. If this coupling ever changed, the lifecycle payload would start diverging on
    # crash-replay, so it is pinned here rather than assumed.
    from datetime import timedelta as _timedelta

    from auto_trade.market_data.builder import build_symbol_snapshot
    from auto_trade.market_data.health import FieldRequirement
    from auto_trade.market_data.models import (
        CandleBar,
        MarketConditionSet,
        MarketRegime,
        Timeframe,
    )
    from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed

    captured_at = T0
    meta = FieldMeta(
        source="journal-test",
        event_time=captured_at - _timedelta(seconds=1),
        received_time=captured_at - _timedelta(seconds=1),
        received_monotonic=1.0,
        sequence=1,
        quality=FieldQuality.VALID,
    )
    bar = CandleBar(
        open_time=captured_at - _timedelta(hours=1),
        close_time=captured_at - _timedelta(minutes=30),
        open=1.0,
        high=2.0,
        low=0.5,
        close=1.5,
        volume=10.0,
    )
    values = dict(
        symbol="BTCUSDT",
        fields={"mark": Observed(value=101.0, meta=meta)},
        candles={Timeframe.H1: (bar,)},
        requirements=(FieldRequirement("mark", 5, 5),),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("journal-test",), captured_at, 1
        ),
        captured_at=captured_at,
        monotonic_now=2.0,
    )
    first = build_symbol_snapshot(**values)
    later_meta = replace(
        meta,
        event_time=captured_at + _timedelta(seconds=59),
        received_time=captured_at + _timedelta(seconds=59),
    )
    later = build_symbol_snapshot(
        **{
            **values,
            "captured_at": captured_at + _timedelta(minutes=1),
            "fields": {"mark": Observed(value=101.0, meta=later_meta)},
        }
    )
    assert later.coherent_watermark > first.coherent_watermark
    assert later.frame_id != first.frame_id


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


# ---------------------------------------------- Slice-10 available_at migration (legacy pre-Slice-10 db)


def _write_legacy_row(path, record) -> str:
    """Create a PRE-Slice-10 db: the manage_decisions table has NO ``available_at`` column and the
    stored record_json / payload_digest predate the record's ``available_at`` field. Returns the
    legacy digest (over the stripped payload)."""
    import hashlib
    import json

    from auto_trade.position.journal import serialize_decision_record

    payload = json.loads(serialize_decision_record(record))
    payload.pop("available_at")  # a legacy payload never had it
    legacy_json = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    legacy_digest = hashlib.sha256(legacy_json.encode()).hexdigest()
    connection = sqlite3.connect(str(path), isolation_level=None)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        """
        CREATE TABLE manage_decisions (
            decision_id TEXT PRIMARY KEY,
            position_id TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            payload_digest TEXT NOT NULL,
            record_json TEXT NOT NULL,
            seq INTEGER
        )
        """
    )
    connection.execute("CREATE TABLE manage_decisions_seq (id INTEGER PRIMARY KEY AUTOINCREMENT)")
    connection.execute(
        "INSERT INTO manage_decisions (decision_id, position_id, observed_at, payload_digest, "
        "record_json, seq) VALUES (?, ?, ?, ?, ?, ?)",
        (
            record.decision_id,
            record.position_id,
            record.observed_at.isoformat(),
            legacy_digest,
            legacy_json,
            1,
        ),
    )
    connection.close()
    return legacy_digest


def test_legacy_rows_survive_migration_without_being_rewritten(tmp_path):
    # Slice-11: a pre-Slice-10 row (no available_at column, legacy record_json + digest) must read
    # clean AND stay BYTE-IDENTICAL. The digest excludes available_at, so the legacy digest still
    # cross-checks — no rewrite is needed, which is what keeps the 09 ledger's record_digest links
    # valid across the upgrade. The unknown availability is reported as unverified, not invented.
    path = tmp_path / "runtime.sqlite3"
    original = _record(decision_id="legacy-1")
    legacy_digest = _write_legacy_row(path, original)

    journal = SqliteDecisionJournal(path)  # migration runs at construction

    read_back = journal.read("legacy-1")
    assert read_back is not None
    assert read_back.available_at == read_back.observed_at == T0  # conservative placeholder
    assert read_back.available_at_verified is False  # 미확인 — never claimed as measured
    assert read_back == replace(original, available_at=T0, available_at_verified=False)
    # The row was NOT touched: same digest (so any existing 09 digest reference still resolves) and
    # the column stays NULL (the honest "unknown", not an invented observed_at backfill).
    with sqlite3.connect(str(path)) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT payload_digest, available_at, record_json FROM manage_decisions "
            "WHERE decision_id = ?",
            ("legacy-1",),
        ).fetchone()
    assert row["payload_digest"] == legacy_digest
    assert row["available_at"] is None
    assert "available_at" not in json.loads(row["record_json"])
    # Idempotent: reopening the (now-migrated) db is a clean no-op and still reads.
    assert SqliteDecisionJournal(path).read("legacy-1") == read_back


def test_migration_does_not_launder_a_tampered_legacy_row(tmp_path):
    # Slice-11 (S2): the old migration rewrote every legacy row WITHOUT verifying the digest it was
    # replacing, so an out-of-band tampered row came out re-stamped and readable. The read guard must
    # keep rejecting it after construction.
    path = tmp_path / "tampered.sqlite3"
    original = _record(decision_id="legacy-1")
    _write_legacy_row(path, original)
    with sqlite3.connect(str(path)) as connection:
        payload = json.loads(
            connection.execute(
                "SELECT record_json FROM manage_decisions WHERE decision_id = ?", ("legacy-1",)
            ).fetchone()[0]
        )
        payload["reason"] = "TAMPERED_OUT_OF_BAND"
        connection.execute(
            "UPDATE manage_decisions SET record_json = ? WHERE decision_id = ?",
            (json.dumps(payload, sort_keys=True, separators=(",", ":")), "legacy-1"),
        )

    journal = SqliteDecisionJournal(path)  # construction must not repair/relaunder the row

    with pytest.raises(DecisionJournalCorruption):
        journal.read("legacy-1")


def test_available_at_column_tamper_is_rejected(tmp_path):
    # available_at sits OUTSIDE the digest, so its integrity comes from agreeing with its own column.
    # Editing either side alone must fail closed rather than hand back a mismatched availability.
    path = tmp_path / "avail.sqlite3"
    journal = SqliteDecisionJournal(path)
    assert journal.record(_record(available_at=T1)) is True
    with sqlite3.connect(str(path)) as connection:
        connection.execute(
            "UPDATE manage_decisions SET available_at = ?", (T0.isoformat(),)
        )
    with pytest.raises(DecisionJournalCorruption):
        SqliteDecisionJournal(path).read("manage-abc123")


def test_same_content_with_a_different_available_at_is_a_conflict(tmp_path):
    # Excluding available_at from the digest must not weaken divergence detection: the store compares
    # the stored availability column too, so a replay presenting identical content under a DIFFERENT
    # availability is still a conflict, never a silent idempotent no-op.
    path = tmp_path / "divergent.sqlite3"
    journal = SqliteDecisionJournal(path)
    assert journal.record(_record(available_at=T0)) is True
    assert journal.record(_record(available_at=T0)) is False  # true idempotent replay
    with pytest.raises(DecisionJournalConflict):
        journal.record(_record(available_at=T1))


def _write_slice10_era_row(path, record) -> str:
    """Create a row exactly as SLICE-10 code committed it: record_json WITH ``available_at`` and a
    payload_digest computed over that INCLUSIVE payload. Returns the inclusive digest."""
    import hashlib

    from auto_trade.position.journal import serialize_decision_record

    encoded = serialize_decision_record(record)
    inclusive_digest = hashlib.sha256(encoded.encode()).hexdigest()
    journal = SqliteDecisionJournal(path)  # create the current schema
    with sqlite3.connect(str(path)) as connection:
        connection.execute("INSERT INTO manage_decisions_seq DEFAULT VALUES")
        connection.execute(
            "INSERT INTO manage_decisions (decision_id, position_id, observed_at, available_at, "
            "payload_digest, record_json, seq) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                record.decision_id,
                record.position_id,
                record.observed_at.isoformat(),
                record.available_at.isoformat(),
                inclusive_digest,
                encoded,
                1,
            ),
        )
    del journal
    return inclusive_digest


def test_slice10_era_rows_stay_readable_under_the_new_digest_formula(tmp_path):
    # §3-K class closure: excluding available_at from the digest orphans rows committed WHILE
    # Slice-10 was live (their stored digest covers the inclusive payload). The store must accept
    # BOTH formulas — otherwise those rows raise DecisionJournalCorruption forever and the 09
    # references minted in that window dangle: the same defect one cohort over.
    path = tmp_path / "slice10.sqlite3"
    record = _record(decision_id="s10-1", available_at=T1)
    inclusive_digest = _write_slice10_era_row(path, record)

    journal = SqliteDecisionJournal(path)

    assert journal.read("s10-1") == record  # readable, not "corrupt"
    assert journal.records() == (record,)
    assert journal.records_for_position(record.position_id) == (record,)
    # A crash-resume of the SAME decision is still an idempotent no-op, not a false conflict.
    assert journal.record(record) is False
    # The stored digest is left exactly as committed, so its existing 09 links keep resolving.
    with sqlite3.connect(str(path)) as connection:
        stored = connection.execute(
            "SELECT payload_digest FROM manage_decisions WHERE decision_id = ?", ("s10-1",)
        ).fetchone()[0]
    assert stored == inclusive_digest
    # Tamper detection still holds for that cohort: neither formula admits a content edit.
    with sqlite3.connect(str(path)) as connection:
        payload = json.loads(
            connection.execute(
                "SELECT record_json FROM manage_decisions WHERE decision_id = ?", ("s10-1",)
            ).fetchone()[0]
        )
        payload["reason"] = "TAMPERED"
        connection.execute(
            "UPDATE manage_decisions SET record_json = ? WHERE decision_id = ?",
            (json.dumps(payload, sort_keys=True, separators=(",", ":")), "s10-1"),
        )
    with pytest.raises(DecisionJournalCorruption):
        SqliteDecisionJournal(path).read("s10-1")


def test_recording_an_unverified_placeholder_is_rejected(tmp_path):
    # 0-A: a legacy record's available_at is a placeholder. Serializing it would emit the key and so
    # launder "unknown" into "measured" on a fresh row — reject by construction.
    from auto_trade.position.journal import deserialize_decision_record, serialize_decision_record

    legacy_payload = json.loads(serialize_decision_record(_record()))
    legacy_payload.pop("available_at")
    legacy_record = deserialize_decision_record(json.dumps(legacy_payload))
    assert legacy_record.available_at_verified is False

    journal = SqliteDecisionJournal(tmp_path / "reject.sqlite3")
    with pytest.raises(ValueError, match="unverified"):
        journal.record(legacy_record)


def test_migration_is_a_no_op_on_a_fresh_db(tmp_path):
    # A fresh db already has the available_at column from the CREATE DDL; the migration touches nothing
    # and a normal record round-trips (its available_at is preserved).
    path = tmp_path / "fresh.sqlite3"
    journal = SqliteDecisionJournal(path)
    record = _record(available_at=T0)
    assert journal.record(record) is True
    assert journal.read("manage-abc123") == record


# ── L2 blob 질의 인덱스 (2026-08-17) — record_json 안의 필드가 SQL 로 걸러지게 한다 ──


def test_initialize_installs_the_kst_day_situation_expression_index(tmp_path):
    """추가 전용 DDL: 표현식 인덱스가 _initialize 에서 멱등하게 생긴다."""
    path = tmp_path / "learning.sqlite3"
    SqliteDecisionJournal(path)
    SqliteDecisionJournal(path)  # 재구성해도 CREATE INDEX IF NOT EXISTS = 무해 no-op

    with sqlite3.connect(path) as connection:
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='manage_decisions'"
            )
        }
    assert "idx_manage_decisions_kst_day_situation" in indexes
    assert "idx_manage_decisions_position_seq" in indexes  # 기존 인덱스 보존


def test_the_kst_day_slice_query_uses_the_index_instead_of_scanning(tmp_path):
    """소비자 질의(오늘 slice + situation/action 집계)가 실제로 그 인덱스를 탄다."""
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    journal.record(_record())

    day_expr = "substr(datetime(observed_at,'+9 hours'),1,10)"
    safe = "iif(json_valid(record_json), record_json, '{}')"
    query = (
        f"SELECT json_extract({safe},'$.situation') AS situation, "
        f"json_extract({safe},'$.action') AS action, COUNT(*) "
        f"FROM manage_decisions WHERE {day_expr} = ? GROUP BY situation, action"
    )
    with sqlite3.connect(path) as connection:
        plan = " ".join(
            str(row[-1]) for row in connection.execute(f"EXPLAIN QUERY PLAN {query}", ("2026-07-20",))
        )
        rows = connection.execute(query, ("2026-07-20",)).fetchall()
    assert "idx_manage_decisions_kst_day_situation" in plan
    assert "SCAN manage_decisions" not in plan
    # T0 = 2026-07-20 12:00Z → KST 2026-07-20 21:00 (같은 날짜 슬라이스)
    assert rows == [("tp1_reached", "partial_exit", 1)]


def test_a_malformed_blob_row_cannot_break_store_construction(tmp_path):
    """손상 blob 한 행이 부팅을 막지 않는다.

    실측(sqlite 3.49.1): 맨 ``json_extract`` 표현식 인덱스는 손상 JSON 행이 하나만 있어도
    CREATE INDEX 자체가 "malformed JSON" 으로 죽는다 — 그러면 이 저널을 만드는 봇이 뜨지
    못한다. 인덱스 정의의 ``iif(json_valid(...))`` 가 그 경로를 봉한다.
    """
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    journal.record(_record())
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE manage_decisions SET record_json = '{broken' WHERE decision_id = ?",
            ("manage-abc123",),
        )

    SqliteDecisionJournal(path)  # 재구성(=봇 부팅 경로)이 손상 행에도 살아남는다

    safe = "iif(json_valid(record_json), record_json, '{}')"
    with sqlite3.connect(path) as connection:
        rows = connection.execute(
            f"SELECT json_extract({safe},'$.situation'), COUNT(*) FROM manage_decisions "
            "GROUP BY 1"
        ).fetchall()
    assert rows == [(None, 1)]  # 손상은 NULL(판독 불가)로 세어질 뿐 집계를 죽이지 않는다


def test_latest_record_for_position_excludes_every_live_re_tick_of_the_current_scan_frame(tmp_path):
    # Live decision frame (2026-09-05): a quote-anchored re-tick carries ``~live:<ms>`` inside its
    # frame id, so the literal ids of two ticks of ONE scan window differ. "Previous observation" is
    # the previous SCAN window, so the exclusion compares base ids — otherwise tick N would become
    # tick N+1's lifecycle prior (quant REFUTE S2-3).
    journal = SqliteDecisionJournal(tmp_path / "runtime.sqlite3")
    previous_window = _record(
        decision_id="manage-w0",
        position_id="pos-1",
        frame_id="manage:frame-0:pos-1",
        observed_at=T0,
        available_at=T0,
    )
    tick_a = _record(
        decision_id="manage-w1a",
        position_id="pos-1",
        frame_id="manage:frame-1~live:1000:pos-1",
        observed_at=T1,
        available_at=T1,
    )
    tick_b = _record(
        decision_id="manage-w1b",
        position_id="pos-1",
        frame_id="manage:frame-1~live:6000:pos-1",
        observed_at=T1 + timedelta(seconds=5),
        available_at=T1 + timedelta(seconds=5),
    )
    journal.record(previous_window)
    journal.record(tick_a)
    journal.record(tick_b)
    restored = journal.latest_record_for_position(
        "pos-1",
        exclude_frame_id="manage:frame-1~live:6000:pos-1",
        not_after_observed_at=T1 + timedelta(seconds=5),
    )
    assert restored.decision_id == "manage-w0"  # tick_a is the SAME window, not prior evidence
