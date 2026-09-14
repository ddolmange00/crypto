"""Entry evidence durability and knowledge-time boundaries, using isolated temporary DBs."""

import json
import sqlite3
from dataclasses import replace
from datetime import timedelta, timezone

import pytest

from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.entry.lifecycle import reduce_leg
from auto_trade.storage.scenario_store import (
    SqliteScenarioStore,
    read_entry_evidence,
    serialize_candidate,
    serialize_intent,
    serialize_runtime,
    validate_entry_evidence,
)
from .test_scenario_store import NOW, _approach, _candidate, _intent_for


def _us(value):
    # Fixture dates are close to epoch precision limits only in explicit malformed-row cases.
    from datetime import datetime
    delta = value - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


@pytest.fixture
def birth(tmp_path):
    path = tmp_path / "source.db"
    clock = [NOW + timedelta(minutes=2)]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    waiting = store.read_leg(candidate.scenario_id, intent.leg_id).runtime
    advanced = reduce_leg(waiting, _approach())
    yield store, path, clock, candidate, intent, waiting, advanced
    store.close()


def _apply(birth, intent=None):
    store, _, _, candidate, original, _, advanced = birth
    return store.apply_leg_event(
        candidate.scenario_id, original.leg_id, advanced, expected_revision=0,
        intent=original if intent is None else intent,
    )


def _row(path, intent_id):
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM entry_evidence WHERE intent_id=?", (intent_id,)
        ).fetchone()
        return None if row is None else dict(row)


def _reset_leg(birth):
    _, path, _, candidate, intent, waiting, _ = birth
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE scenario_legs SET runtime_json=?, revision=0 WHERE scenario_id=? AND leg_id=?",
            (serialize_runtime(waiting), candidate.scenario_id, intent.leg_id),
        )


def _assert_rolled_back(birth):
    store, path, _, candidate, intent, _, _ = birth
    assert store.read_leg(candidate.scenario_id, intent.leg_id).revision == 0
    assert store.read_ready_intents() == ()
    assert _row(path, intent.intent_id) is None


def test_new_intent_preserves_exact_raw_candidate_and_canonical_intent(birth):
    store, path, clock, candidate, intent, _, _ = birth
    # Raw text must survive, including formatting/default fields a decode/re-encode loses.
    raw = json.dumps(json.loads(serialize_candidate(candidate)), ensure_ascii=False, indent=2)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE scenarios SET candidate_json=?", (raw,))
    assert _apply(birth) is True
    row = read_entry_evidence(path, intent.intent_id, as_of=clock[0])
    assert row == {
        "intent_id": intent.intent_id, "decision_id": intent.decision_id,
        "scenario_id": candidate.scenario_id, "intent_payload_digest": intent.payload_digest,
        "scenario_digest": candidate.input_digest, "candidate_json": raw,
        "intent_json": serialize_intent(intent), "recorded_at_us": _us(clock[0]),
        "visible_at_us": _us(clock[0]), "schema_version": 1,
    }
    assert store.read_ready_intents() == (intent,)


def test_cas_loss_writes_neither_outbox_nor_archive(birth):
    store, path, _, candidate, intent, _, advanced = birth
    assert store.apply_leg_event(candidate.scenario_id, intent.leg_id, advanced, expected_revision=0)
    assert _apply(birth) is False
    assert _row(path, intent.intent_id) is None
    assert store.read_ready_intents() == ()


@pytest.mark.parametrize("failure", ["archive_insert", "source_commit"])
def test_source_and_archive_rollback_together(birth, failure, monkeypatch):
    store, path, _, _, _, _, _ = birth
    with sqlite3.connect(path) as connection:
        if failure == "archive_insert":
            connection.executescript("""
                CREATE TRIGGER fail_archive BEFORE INSERT ON entry_evidence
                BEGIN SELECT RAISE(ABORT, 'archive failure'); END;
            """)
        else:
            # Deferred FK fails at the real source COMMIT, after CAS/outbox/archive inserts.
            connection.executescript("""
                CREATE TABLE parent(id INTEGER PRIMARY KEY);
                CREATE TABLE commit_failure(id INTEGER REFERENCES parent(id)
                    DEFERRABLE INITIALLY DEFERRED);
                CREATE TRIGGER fail_commit AFTER INSERT ON entry_evidence
                BEGIN INSERT INTO commit_failure VALUES (1); END;
            """)
            connect = store._connect

            def foreign_keys_connection():
                result = connect()
                result.execute("PRAGMA foreign_keys=ON")
                return result

            monkeypatch.setattr(store, "_connect", foreign_keys_connection)
    with pytest.raises(sqlite3.IntegrityError):
        _apply(birth)
    _assert_rolled_back(birth)


@pytest.mark.parametrize("rehash", [False, True])
def test_same_id_changed_trigger_facts_are_conflicts_even_after_outbox_pruning(birth, rehash):
    store, path, clock, candidate, intent, _, _ = birth
    assert _apply(birth)
    original = _row(path, intent.intent_id)
    assert store.reap_intents(intent.expires_at + timedelta(seconds=1)) == 1
    _reset_leg(birth)
    forged = replace(intent, trigger_evidence=replace(intent.trigger_evidence, facts={"reclaim": False}))
    if rehash:
        forged = replace(forged, payload_digest=expected_entry_intent_payload_digest(forged))
    with pytest.raises(ValueError, match="payload digest conflict"):
        _apply(birth, forged)
    assert store.read_leg(candidate.scenario_id, intent.leg_id).revision == 0
    assert _row(path, intent.intent_id) == original
    assert store.read_ready_intents() == ()


def test_same_candidate_id_changed_thesis_cannot_rewrite_original(birth):
    _, path, _, candidate, intent, _, _ = birth
    assert _apply(birth)
    original = _row(path, intent.intent_id)
    _reset_leg(birth)
    changed = replace(candidate, thesis_plan=replace(candidate.thesis_plan, claim="rewritten thesis"))
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE scenarios SET candidate_json=?", (serialize_candidate(changed),))
    with pytest.raises(ValueError, match="immutable same-ID"):
        _apply(birth)
    assert _row(path, intent.intent_id) == original


@pytest.mark.parametrize("field,value", [
    ("intent_id", "other-id"), ("scenario_digest", "other-digest"),
    ("thesis_id", "other-thesis"), ("allocation_frac", 0.2),
])
def test_new_intent_must_match_existing_candidate_contract(birth, field, value):
    intent = replace(birth[4], **{field: value})
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    with pytest.raises(ValueError, match="payload digest conflict"):
        _apply(birth, intent)
    _assert_rolled_back(birth)


def test_identical_replay_and_restart_do_not_resample_or_rewrite_archive(birth):
    store, path, clock, _, intent, _, _ = birth
    assert _apply(birth)
    original = _row(path, intent.intent_id)
    _reset_leg(birth)
    clock[0] = NOW.replace(tzinfo=None)  # replay needs no new clock; no original-date fabrication
    assert _apply(birth)
    assert store.seal_entry_evidence(intent.intent_id)
    store.close()
    reopened = SqliteScenarioStore(path)
    try:
        assert _row(path, intent.intent_id) == original
    finally:
        reopened.close()


def test_reapers_and_restart_retain_original_after_both_sources_disappear(birth):
    store, path, clock, candidate, intent, _, _ = birth
    assert _apply(birth)
    original = _row(path, intent.intent_id)
    assert store.reap_intents(intent.expires_at + timedelta(seconds=1)) == 1
    assert store.reap_expired(candidate.expires_at + timedelta(seconds=1)) == 1
    assert store.read_leg(candidate.scenario_id, intent.leg_id) is None
    store.close()
    reopened = SqliteScenarioStore(path)
    try:
        assert read_entry_evidence(path, intent.intent_id, as_of=clock[0]) == original
    finally:
        reopened.close()


@pytest.mark.parametrize("sql", [
    "DELETE FROM entry_evidence", "UPDATE entry_evidence SET decision_id='changed'",
    "UPDATE entry_evidence SET candidate_json='{}'",
    "UPDATE entry_evidence SET visible_at_us=visible_at_us+1",
    "INSERT OR REPLACE INTO entry_evidence SELECT * FROM entry_evidence",
])
def test_sql_mutations_cannot_rewrite_or_remove_sealed_evidence(birth, sql):
    _, path, _, _, intent, _, _ = birth
    assert _apply(birth)
    original = _row(path, intent.intent_id)
    with sqlite3.connect(path) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(sql)
    assert _row(path, intent.intent_id) == original


@pytest.mark.parametrize("bad_clock", [NOW.replace(tzinfo=None), NOW - timedelta(seconds=1), "yesterday"])
def test_invalid_recording_clock_rolls_back_source(birth, bad_clock):
    birth[2][0] = bad_clock
    with pytest.raises(ValueError):
        _apply(birth)
    _assert_rolled_back(birth)


@pytest.mark.parametrize("bad_seal", [NOW.replace(tzinfo=None), NOW])
def test_failed_seal_reports_source_success_and_recovery_seals_only_at_present(birth, monkeypatch, caplog, bad_seal):
    store, path, clock, _, intent, _, _ = birth
    recorded = clock[0]
    values = iter([recorded, bad_seal])
    monkeypatch.setattr(store, "_knowledge_clock", lambda: next(values))
    assert _apply(birth) is True
    row = _row(path, intent.intent_id)
    assert row["visible_at_us"] is None
    assert row["recorded_at_us"] == _us(recorded)
    assert store.read_ready_intents() == (intent,)
    assert "CAS succeeded" in caplog.text
    future = recorded + timedelta(hours=1)
    assert read_entry_evidence(path, intent.intent_id, as_of=future) is None
    monkeypatch.setattr(store, "_knowledge_clock", lambda: future)
    assert store.seal_entry_evidence(intent.intent_id) is True
    assert read_entry_evidence(path, intent.intent_id, as_of=recorded) is None
    sealed = read_entry_evidence(path, intent.intent_id, as_of=future)
    assert sealed["recorded_at_us"] == _us(recorded)
    assert sealed["visible_at_us"] == _us(future)


@pytest.mark.parametrize("at_commit", [False, True])
def test_seal_sql_failure_leaves_unsealed_row_without_false_cas_failure(birth, caplog, monkeypatch, at_commit):
    store, path, _, _, intent, _, _ = birth
    with sqlite3.connect(path) as connection:
        if at_commit:
            connection.executescript("""
                CREATE TABLE seal_parent(id INTEGER PRIMARY KEY);
                CREATE TABLE seal_commit_failure(id INTEGER REFERENCES seal_parent(id)
                    DEFERRABLE INITIALLY DEFERRED);
                CREATE TRIGGER fail_seal AFTER UPDATE ON entry_evidence
                BEGIN INSERT INTO seal_commit_failure VALUES (1); END;
            """)
            connect = store._connect

            def foreign_keys_connection():
                result = connect()
                result.execute("PRAGMA foreign_keys=ON")
                return result

            monkeypatch.setattr(store, "_connect", foreign_keys_connection)
        else:
            connection.executescript("""
                CREATE TRIGGER fail_seal BEFORE UPDATE ON entry_evidence
                BEGIN SELECT RAISE(ABORT, 'seal failure'); END;
            """)
    assert _apply(birth) is True
    assert _row(path, intent.intent_id)["visible_at_us"] is None
    assert store.read_ready_intents() == (intent,)
    assert "seal failed after source COMMIT" in caplog.text


def test_recorded_clock_cannot_precede_source_leg_event(birth):
    store, _, clock, candidate, intent, _, advanced = birth
    advanced = replace(advanced, last_occurred_at=clock[0] + timedelta(minutes=1))
    with pytest.raises(ValueError, match="source leg event"):
        store.apply_leg_event(candidate.scenario_id, intent.leg_id, advanced,
                              expected_revision=0, intent=intent)
    _assert_rolled_back(birth)


def test_failed_warning_handler_cannot_misreport_committed_cas(birth, monkeypatch):
    from auto_trade.storage import scenario_store
    store, path, _, _, intent, _, _ = birth

    def fail(*args, **kwargs):
        raise OSError("injected logging/seal failure")

    monkeypatch.setattr(store, "seal_entry_evidence", fail)
    monkeypatch.setattr(scenario_store._LOG, "warning", fail)
    assert _apply(birth) is True
    assert store.read_ready_intents() == (intent,)
    assert _row(path, intent.intent_id)["visible_at_us"] is None


def test_unsealed_original_cannot_mutate_during_first_seal(birth, monkeypatch):
    store, path, clock, _, intent, _, _ = birth
    monkeypatch.setattr(store, "seal_entry_evidence", lambda _: None)  # crash window after source COMMIT
    assert _apply(birth)
    original = _row(path, intent.intent_id)
    assert original["visible_at_us"] is None
    with sqlite3.connect(path) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE entry_evidence SET candidate_json='{}', visible_at_us=?", (_us(clock[0]),))
    assert _row(path, intent.intent_id) == original


def test_restart_recovery_after_both_sources_pruned_uses_new_knowledge_time(birth, monkeypatch):
    store, path, clock, candidate, intent, _, _ = birth
    monkeypatch.setattr(store, "seal_entry_evidence", lambda _: None)
    assert _apply(birth)
    original = _row(path, intent.intent_id)
    assert store.reap_intents(intent.expires_at + timedelta(seconds=1)) == 1
    assert store.reap_expired(candidate.expires_at + timedelta(seconds=1)) == 1
    store.close()
    present = clock[0] + timedelta(days=1)
    reopened = SqliteScenarioStore(path, knowledge_clock=lambda: present)
    try:
        assert _row(path, intent.intent_id) == original  # restart itself never seals/backfills
        assert reopened.seal_entry_evidence(intent.intent_id)
        assert read_entry_evidence(path, intent.intent_id, as_of=clock[0]) is None
        row = read_entry_evidence(path, intent.intent_id, as_of=present)
        assert row["candidate_json"] == original["candidate_json"]
        assert row["visible_at_us"] == _us(present)
    finally:
        reopened.close()


def test_late_source_commit_and_seal_lock_define_visibility(birth, monkeypatch):
    store, path, clock, _, intent, _, _ = birth
    recorded = clock[0]
    visible = recorded + timedelta(minutes=5)
    connect = store._connect
    commits = []
    samples = []

    def knowledge_clock():
        # Real second SQLite writer must be excluded during BOTH clock samples.
        with sqlite3.connect(path, timeout=0) as other:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("BEGIN IMMEDIATE")
        samples.append(clock[0])
        return clock[0]

    class DelayedCommit:
        def __init__(self, connection):
            self.connection = connection

        def __getattr__(self, name):
            return getattr(self.connection, name)

        def execute(self, sql, *args):
            if sql == "COMMIT" and not commits:
                # No other reader can see the archive before the source COMMIT.
                assert _row(path, intent.intent_id) is None
                clock[0] = visible
                result = self.connection.execute(sql, *args)
                commits.append("source")
                assert _row(path, intent.intent_id)["visible_at_us"] is None
                assert read_entry_evidence(path, intent.intent_id, as_of=visible) is None
                return result
            return self.connection.execute(sql, *args)

    monkeypatch.setattr(store, "_connect", lambda: DelayedCommit(connect()))
    monkeypatch.setattr(store, "_knowledge_clock", knowledge_clock)
    assert _apply(birth)
    # One in-transaction observation, then one seal per durable artifact this CAS produced:
    # the entry evidence archive and the leg runtime receipt, both sealed after the source COMMIT.
    assert samples == [recorded, visible, visible]
    assert read_entry_evidence(path, intent.intent_id, as_of=visible - timedelta(microseconds=1)) is None
    assert read_entry_evidence(path, intent.intent_id, as_of=visible)["recorded_at_us"] == _us(recorded)


@pytest.mark.parametrize("field,value", [
    ("recorded_at_us", True), ("recorded_at_us", "1"), ("recorded_at_us", 1.5),
    ("recorded_at_us", _us(NOW)), ("visible_at_us", False),
    ("visible_at_us", "9999999999999999"), ("visible_at_us", 1.0),
    ("visible_at_us", _us(NOW)), ("visible_at_us", 10**30),
    ("visible_at_us", None), ("schema_version", True), ("schema_version", 2),
    ("scenario_digest", "tampered"), ("intent_payload_digest", "tampered"),
])
def test_validator_rejects_tampered_clocks_and_identity(birth, field, value):
    _, path, clock, _, intent, _, _ = birth
    assert _apply(birth)
    row = _row(path, intent.intent_id)
    row[field] = value
    with pytest.raises(ValueError):
        validate_entry_evidence(row, as_of=clock[0])


def test_reader_rejects_naive_cutoff_and_uses_exact_microseconds(birth):
    _, path, clock, _, intent, _, _ = birth
    clock[0] += timedelta(microseconds=17)
    assert _apply(birth)
    with pytest.raises(ValueError, match="timezone-aware"):
        read_entry_evidence(path, intent.intent_id, as_of=NOW.replace(tzinfo=None))
    assert read_entry_evidence(path, intent.intent_id, as_of=clock[0] - timedelta(microseconds=1)) is None
    assert read_entry_evidence(path, intent.intent_id, as_of=clock[0].astimezone(timezone(timedelta(hours=9))))


def test_legacy_replay_and_pruned_legacy_remain_honestly_missing(birth):
    store, path, clock, candidate, intent, _, _ = birth
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO intents(intent_id,intent_json,state,created_at) VALUES(?,?,'ready',?)",
                           (intent.intent_id, serialize_intent(intent), intent.created_at.isoformat()))
    assert _apply(birth)
    assert _row(path, intent.intent_id) is None
    assert not store.seal_entry_evidence(intent.intent_id)
    assert store.reap_intents(intent.expires_at + timedelta(seconds=1)) == 1
    assert store.reap_expired(candidate.expires_at + timedelta(seconds=1)) == 1
    store.close()
    reopened = SqliteScenarioStore(path)
    try:
        assert read_entry_evidence(path, intent.intent_id, as_of=clock[0]) is None
        assert _row(path, intent.intent_id) is None
    finally:
        reopened.close()


def test_read_helper_never_creates_missing_db_or_migrates_legacy(tmp_path):
    missing = tmp_path / "missing.db"
    assert read_entry_evidence(missing, "absent", as_of=NOW) is None
    assert not missing.exists()
    legacy = tmp_path / "legacy.db"
    with sqlite3.connect(legacy) as connection:
        connection.execute("CREATE TABLE intents(intent_id TEXT)")
    before = legacy.read_bytes()
    assert read_entry_evidence(legacy, "absent", as_of=NOW) is None
    assert legacy.read_bytes() == before


def test_a_runtime_event_a_tick_ahead_of_the_raw_clock_still_records_entry_evidence(birth):
    """A5 residual: ``event = raw + 1us`` must not fail the new-intent path.

    ``_record_leg_runtime_receipt`` floors the ROW at ``max(raw, event)`` but returned the RAW
    observation, and ``apply_leg_event`` then refused its own write for preceding the very event it
    had just floored past. The tie is the tick clock's monotonic bump
    (``app/ticks._monotonic_now``), so the runtime event can legitimately sit a microsecond ahead
    of the store clock that records it.

    Contract checked on both sides: the entry-evidence record carries the FLOORED stamp (never
    earlier than the leg event it accompanies), and the physical fence keeps the RAW observation so
    the post-commit seal — reading that same unmoved clock — is not refused as a regression.
    """
    store, path, clock, candidate, intent, _, advanced = birth
    raw = clock[0]
    # The leg event is stamped one tie-break ahead of the clock that will record it.
    advanced = replace(advanced, last_occurred_at=raw + timedelta(microseconds=1))

    outcome = store.apply_leg_event(candidate.scenario_id, intent.leg_id, advanced,
                                    expected_revision=0, intent=intent)

    assert outcome is not None
    record = _row(path, intent.intent_id)
    assert record is not None, "the new intent's entry evidence was refused"
    # The record never predates the leg event it accompanies...
    assert record["recorded_at_us"] >= _us(advanced.last_occurred_at)
    # ...and the receipt row carries the same floor.
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        receipt = connection.execute(
            "SELECT written_at_us, visible_at_us FROM scenario_leg_runtime_receipts_v1 "
            "WHERE scenario_id=? AND leg_id=? ORDER BY revision DESC LIMIT 1",
            (candidate.scenario_id, intent.leg_id)).fetchone()
        fences = {row["scope"]: row["last_observed"] for row in connection.execute(
            "SELECT scope, last_observed FROM visibility_clocks_v1")}
    assert receipt["written_at_us"] >= _us(advanced.last_occurred_at)
    # Every fence keeps the RAW physical observation, never the floored stamp.
    for scope in ("scenario_leg_runtime", "entry_evidence"):
        assert fences[scope] == pytest.approx(raw.timestamp()), scope
