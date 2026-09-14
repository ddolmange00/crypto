"""MODEL observation persistence: no runtime paths or economic stores are used."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from threading import Event

import pytest

from auto_trade.execution.passive_measurement import (
    advance_passive_measurement, passive_measurement_sample, start_passive_measurement,
    PassiveMeasurementExpectation, PassiveMeasurementSpec,
)
from auto_trade.execution.shadow import ShadowBook, ShadowLevel
from auto_trade.storage.passive_measurement_store import SqlitePassiveMeasurementStore
from auto_trade.market_data.models import PublicAggregateTrade
from auto_trade.strategies.models import Side


NOW = datetime(2026, 9, 9, 10, 0, 0, 123456, tzinfo=timezone.utc)
DEADLINE = NOW + timedelta(seconds=10)
CONTEXT = "BTCUSDT:LONG:trigger-A:10s:fee-policy-v1:paper_queue_model_v1"


def book(at=NOW, *, bid=100.0, ask=101.0, bid_size=2.0, ask_size=10.0, source="depth-1"):
    return ShadowBook(
        (ShadowLevel(bid, bid_size),), (ShadowLevel(ask, ask_size),), source, at,
    )


def spec(**changes):
    return replace(PassiveMeasurementSpec(
        observation_id="candidate-1", symbol="BTCUSDT", side=Side.LONG,
        requested_quantity=3.0, limit_price=100.0, accepted_at=NOW, deadline=DEADLINE,
        decision_book=book(), context_key=CONTEXT,
        taker_fee_rate=0.0005, maker_fee_rate=0.0002, latency_adverse_move_bps=0.0,
    ), **changes)


def trade(aggregate_id=1, *, seconds=1, quantity=5.0, price=100.0, available_at=None):
    at = NOW + timedelta(seconds=seconds)
    return PublicAggregateTrade(
        "BTCUSDT", aggregate_id, aggregate_id * 2, aggregate_id * 2 + 1,
        price, quantity, at, True, available_at=available_at,
    )


def test_aggregate_codec_preserves_normal_quantity_and_legacy_bytes():
    from auto_trade.storage.passive_measurement_store import _dumps, _loads
    raw = trade()
    legacy = _dumps(raw)
    assert "normal_quantity" not in legacy
    assert _dumps(_loads(legacy)) == legacy
    for volume in (0.0, 2.0):
        current = replace(raw, normal_quantity=volume)
        assert _loads(_dumps(current)) == current
        assert _dumps(current) != legacy
    archived = replace(raw, reception_basis="archive_event_time_assumed")
    assert _loads(_dumps(archived)) == archived
    assert "reception_basis" not in legacy


@pytest.mark.parametrize("root_state", ["absent", "future_visible", "conflict", "matching", "matching_offset", "legacy_absent"])
def test_enrollment_qa_reconciles_missing_unseen_and_conflicting_roots(stores, root_state):
    create, clock, _ = stores
    store = create()
    original = spec()
    expected = PassiveMeasurementExpectation(
        original.observation_id, None if root_state == "legacy_absent" else original,
    )
    if root_state == "matching_offset":
        offset = timezone(timedelta(hours=9))
        expected = PassiveMeasurementExpectation(original.observation_id, replace(
            original, accepted_at=original.accepted_at.astimezone(offset),
            deadline=original.deadline.astimezone(offset),
            decision_book=replace(original.decision_book, as_of=original.decision_book.as_of.astimezone(offset)),
        ))
    if root_state not in ("absent", "legacy_absent"):
        actual = replace(original, maker_fee_rate=0.0003) if root_state == "conflict" else original
        clock[0] = DEADLINE + timedelta(seconds=1) if root_state == "future_visible" else NOW
        store.open(actual, NOW)
        clock[0] = max(clock[0], DEADLINE)
        assert finish(store)
    reader = create(read_only=True)
    before = reader.sample_cohort(CONTEXT, DEADLINE - timedelta(microseconds=1), expectations=(expected,))
    if root_state != "legacy_absent":
        assert before.unmeasured_observation_ids == ()
    cohort = reader.sample_cohort(CONTEXT, DEADLINE, expectations=(expected,))
    assert cohort.unmeasured_observation_ids == (() if root_state in ("matching", "matching_offset") else (original.observation_id,))
    if root_state in ("matching", "matching_offset"):
        assert len(cohort.samples) == 1
    elif root_state in ("absent", "future_visible", "legacy_absent"):
        assert cohort.samples == ()


def test_enrollment_qa_legacy_identity_resolves_original_root_and_deadline(stores):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    expected = (PassiveMeasurementExpectation("candidate-1", None),)
    assert store.sample_cohort(CONTEXT, DEADLINE - timedelta(microseconds=1), expectations=expected).unmeasured_observation_ids == ()
    assert store.sample_cohort(CONTEXT, DEADLINE, expectations=expected).unmeasured_observation_ids == ("candidate-1",)
    clock[0] = DEADLINE
    assert finish(store)
    cohort = create(read_only=True).sample_cohort(CONTEXT, DEADLINE, expectations=expected)
    assert len(cohort.samples) == 1 and cohort.unmeasured_observation_ids == ()


@pytest.fixture
def stores(tmp_path):
    instances = []
    clock = [NOW]

    def create(name="measurements.sqlite3", *, read_only=False, knowledge_clock=None):
        store = SqlitePassiveMeasurementStore(
            tmp_path / name, read_only=read_only,
            knowledge_clock=knowledge_clock or (lambda: clock[0]),
        )
        instances.append(store)
        return store

    yield create, clock, tmp_path / "measurements.sqlite3"
    for store in instances:
        store.close()


def finish(store, *, filled=3.0, version=0, observation_id="candidate-1", as_of=DEADLINE):
    aggregates = () if filled == 0 else (trade(quantity=2.0 + filled),)
    completion = book(DEADLINE, bid=101.0, ask=102.0, source="depth-finish") if filled < 3 else None
    return store.advance(
        observation_id, version, aggregates, as_of, completion, available_at=as_of,
    )


def test_open_exact_duplicate_conflict_and_immutable_original(stores):
    create, _, path = stores
    store = create()
    original = spec()
    assert store.open(original, NOW)
    assert not store.open(original, NOW + timedelta(days=1))
    for changed in (
        replace(original, requested_quantity=2.0),
        replace(original, context_key="different"),
        replace(original, maker_fee_rate=0.0003),
        replace(original, decision_book=book(source="other-source")),
    ):
        with pytest.raises(ValueError, match="immutable spec"):
            store.open(changed, NOW)
    stored = store.read(original.observation_id)
    assert stored.state.spec == original
    assert stored.version == 0 and stored.status == "pending"
    assert stored.available_at == NOW
    assert len(store.pending()) == len(store.revisions(original.observation_id)) == 1
    assert store.read("missing") is None
    assert store.revisions("missing") == ()
    with sqlite3.connect(path) as connection:
        tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables == {"passive_measurements_v1", "passive_measurement_revisions_v1"}
        payload = connection.execute("SELECT spec_json FROM passive_measurements_v1").fetchone()[0]
    assert json.loads(payload)["payload"]["provenance"] == "MODEL"


def test_unmeasured_residuals_cannot_be_dropped_from_mature_cost_cohort(stores):
    create, clock, _ = stores
    store = create()
    for index in range(14):
        observation_id = f"cohort-{index:02d}"
        store.open(spec(observation_id=observation_id), NOW)
    clock[0] = DEADLINE
    for index in range(7):
        finish(store, observation_id=f"cohort-{index:02d}")
    for index in range(7, 14):
        assert store.advance(
            f"cohort-{index:02d}", 0, (), DEADLINE,
            book(DEADLINE, ask_size=1.0), available_at=DEADLINE,
        )
        assert store.read(f"cohort-{index:02d}").status == "unmeasured"
    # Previously this returned seven full fills (p=1), hiding seven unknown
    # residual costs. No point estimate is licensed by that selected subset.
    assert store.samples(CONTEXT, DEADLINE) == ()
    cohort = store.sample_cohort(CONTEXT, DEADLINE)
    assert len(cohort.samples) == 7
    assert cohort.unmeasured_observation_ids == tuple(f"cohort-{i:02d}" for i in range(7, 14))


@pytest.mark.parametrize("status", ["pending", "mark_unmeasured", "fail", "thin_initial"])
def test_missing_members_join_only_at_original_horizon(stores, status):
    create, clock, _ = stores
    store = create()
    original = spec(decision_book=book(ask_size=0.1)) if status == "thin_initial" else spec()
    store.open(original, NOW)
    if status in ("mark_unmeasured", "fail"):
        getattr(store, status)("candidate-1", 0, "missing raw tape", available_at=NOW)
    before = store.sample_cohort(CONTEXT, DEADLINE - timedelta(microseconds=1))
    assert before.samples == before.unmeasured_observation_ids == ()
    clock[0] = DEADLINE
    at_horizon = store.sample_cohort(CONTEXT, DEADLINE)
    assert at_horizon.samples == ()
    assert at_horizon.unmeasured_observation_ids == ("candidate-1",)


def test_future_completion_cannot_erase_known_backlog_from_past_cohort(stores):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    before = store.sample_cohort(CONTEXT, DEADLINE)
    received = DEADLINE + timedelta(seconds=20)
    clock[0] = received
    finish(store, as_of=received)
    reader = create(read_only=True)
    assert reader.sample_cohort(CONTEXT, DEADLINE) == before
    assert before.unmeasured_observation_ids == ("candidate-1",)
    assert len(reader.samples(CONTEXT, received)) == 1


def test_candidate_with_future_birth_knowledge_does_not_censor_past_cohort(stores):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    clock[0] = DEADLINE
    finish(store)
    before = store.sample_cohort(CONTEXT, DEADLINE)
    later = DEADLINE + timedelta(seconds=1)
    clock[0] = later
    store.open(spec(observation_id="late-known"), later)
    assert store.sample_cohort(CONTEXT, DEADLINE) == before
    assert len(before.samples) == 1 and before.unmeasured_observation_ids == ()
    assert store.sample_cohort(CONTEXT, later).unmeasured_observation_ids == ("late-known",)


def test_other_context_missing_member_cannot_censor_requested_cohort(stores):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    store.open(spec(observation_id="other", context_key="other-context"), NOW)
    clock[0] = DEADLINE
    finish(store)
    cohort = store.sample_cohort(CONTEXT, DEADLINE)
    assert len(cohort.samples) == 1 and cohort.unmeasured_observation_ids == ()


@pytest.mark.parametrize("offset_hours", [9, -7])
def test_equivalent_offset_spec_is_idempotent_and_precision_is_exact(stores, offset_hours):
    create, _, _ = stores
    store = create()
    local = timezone(timedelta(hours=offset_hours))
    original = spec()
    assert store.open(original, NOW)
    equivalent = replace(
        original, accepted_at=NOW.astimezone(local), deadline=DEADLINE.astimezone(local),
        decision_book=replace(original.decision_book, as_of=NOW.astimezone(local)),
    )
    assert not store.open(equivalent, NOW.astimezone(local))
    row = store.read(original.observation_id)
    assert row.state.spec.accepted_at.tzinfo is timezone.utc
    assert row.state.spec.accepted_at.microsecond == row.written_at.microsecond == 123456


@pytest.mark.parametrize("filled", [0.0, 1.0, 3.0])
def test_zero_partial_full_completion_and_all_terminal_paths_frozen(stores, filled):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    clock[0] = DEADLINE
    assert finish(store, filled=filled)
    terminal = store.read("candidate-1")
    assert terminal.status == "completed" and terminal.state.closed
    assert terminal.sample.filled_quantity == filled
    assert terminal.sample.cost_basis == "decision_mid_incremental"
    assert store.pending() == ()
    assert store.samples(CONTEXT, DEADLINE) == (terminal.sample,)
    assert store.samples(CONTEXT, DEADLINE - timedelta(microseconds=1)) == ()
    assert not finish(store, filled=filled, version=terminal.version)
    assert not store.fail("candidate-1", terminal.version, "late error", available_at=DEADLINE)
    assert not store.mark_unmeasured("candidate-1", terminal.version, "late gap", available_at=DEADLINE)
    assert store.read("candidate-1") == terminal
    assert len(store.revisions("candidate-1")) == 2


def test_full_fill_does_not_stop_fixed_horizon_measurement(stores):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    assert store.advance("candidate-1", 0, (trade(),), NOW + timedelta(seconds=1), available_at=NOW + timedelta(seconds=1))
    assert store.read("candidate-1").state.tape_state.filled_quantity == 3
    assert store.read("candidate-1").status == "pending"
    assert store.samples(CONTEXT, DEADLINE) == ()
    clock[0] = DEADLINE
    assert store.advance("candidate-1", 1, (trade(2, seconds=5, price=98.0),), DEADLINE, available_at=DEADLINE)
    sample = store.samples(CONTEXT, DEADLINE)[0]
    assert sample.worst_markout_bps == pytest.approx(-200.0)


def test_restart_retains_original_book_raw_tape_and_replay_outputs(stores):
    create, clock, _ = stores
    store = create()
    original = spec()
    store.open(original, NOW)
    first = (trade(quantity=3.0),)
    first_at = NOW + timedelta(seconds=2)
    assert store.advance("candidate-1", 0, first, first_at, available_at=first_at)
    before = store.read("candidate-1")
    store.close()
    restarted = create()
    assert restarted.read("candidate-1") == before
    tail = (trade(2, seconds=9, price=99.0, quantity=0.5),)
    closing_book = book(DEADLINE, bid=101.0, ask=102.0, source="actual-received-depth")
    clock[0] = DEADLINE
    assert restarted.advance("candidate-1", 1, tail, DEADLINE, closing_book, available_at=DEADLINE)
    revisions = restarted.revisions("candidate-1")
    assert tuple(row.version for row in revisions) == (0, 1, 2)
    assert revisions[0].state.spec.decision_book == original.decision_book
    assert revisions[1].aggregates == first and revisions[2].aggregates == tail
    assert revisions[2].completion_book == closing_book
    assert all(len(row.code_digest) == 64 for row in revisions)
    replay = start_passive_measurement(revisions[0].state.spec)
    for row in revisions[1:]:
        replay = advance_passive_measurement(replay, row.aggregates, row.as_of, row.completion_book)
        assert replay == row.state
    assert passive_measurement_sample(replay) == revisions[-1].sample


def test_cas_between_restarted_writers_keeps_raw_evidence_atomic(stores):
    create, _, _ = stores
    one, two = create(), create()
    one.open(spec(), NOW)
    batch = (trade(quantity=3.0),)
    at = NOW + timedelta(seconds=2)
    assert one.advance("candidate-1", 0, batch, at, available_at=at)
    assert not two.advance("candidate-1", 0, batch, at, available_at=at)
    assert not two.advance("missing", 0, (), at, available_at=at)
    assert len(one.revisions("candidate-1")) == 2
    assert two.read("candidate-1").version == 1
    with pytest.raises(ValueError):
        two.advance("candidate-1", 1, (trade(3, seconds=3),), DEADLINE, available_at=DEADLINE)
    assert len(one.revisions("candidate-1")) == 2  # Gap rolled back, head unchanged.


@pytest.mark.parametrize("method,status", [("mark_unmeasured", "unmeasured"), ("fail", "failed")])
def test_gap_and_failure_freeze_explicit_reason_without_sample(stores, method, status):
    create, _, _ = stores
    store = create()
    store.open(spec(), NOW)
    with pytest.raises(ValueError, match="reason"):
        getattr(store, method)("candidate-1", 0, " ", available_at=NOW)
    assert getattr(store, method)("candidate-1", 0, "public tape gap: 41..43", available_at=NOW)
    row = store.read("candidate-1")
    assert row.status == status and row.reason == "public tape gap: 41..43"
    assert row.state == start_passive_measurement(spec())
    assert row.sample is None and store.pending() == ()
    assert store.samples(CONTEXT, DEADLINE) == ()
    assert not finish(store, version=1)
    assert not getattr(store, method)("candidate-1", 1, "retry", available_at=NOW)


def test_missing_book_waits_and_first_thin_book_freezes_unevaluable(stores):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    clock[0] = DEADLINE
    assert store.advance("candidate-1", 0, (), DEADLINE, available_at=DEADLINE)
    pending = store.read("candidate-1")
    assert pending.status == "pending" and pending.reason == "completion_book_missing"
    assert store.samples(CONTEXT, DEADLINE) == ()
    thin = book(DEADLINE, ask_size=0.1)
    assert store.advance("candidate-1", 1, (), DEADLINE, thin, available_at=DEADLINE)
    row = store.read("candidate-1")
    assert row.status == "unmeasured" and row.reason == "residual_taker_unmeasured"
    assert row.completion_book == thin
    assert not finish(store, filled=0, version=2)
    assert store.samples(CONTEXT, DEADLINE + timedelta(days=1)) == ()


def test_initial_thin_depth_is_durable_unevaluable(stores):
    create, _, _ = stores
    store = create()
    original = spec(decision_book=book(ask_size=0.1))
    assert store.open(original, NOW)
    row = store.read("candidate-1")
    assert row.state.spec == original
    assert row.status == "unmeasured" and row.reason == "initial_taker_unmeasured"
    assert row.sample is None and store.pending() == ()


@pytest.mark.parametrize("clock_column", ["available_at", "written_at", "visible_at", "coverage_at", "evaluation_at"])
def test_each_future_terminal_clock_is_excluded_to_exact_microsecond(stores, clock_column):
    create, clock, path = stores
    store = create()
    store.open(spec(), NOW)
    clock[0] = DEADLINE
    finish(store)
    later = DEADLINE + timedelta(microseconds=1)
    with sqlite3.connect(path) as connection:
        stamp = connection.execute("SELECT visible_at FROM passive_measurement_revisions_v1 WHERE version=1").fetchone()[0]
        assert isinstance(stamp, int)
        connection.execute(f"UPDATE passive_measurement_revisions_v1 SET {clock_column}=? WHERE version=1", (stamp + 1,))
    reader = create(read_only=True)
    assert reader.samples(CONTEXT, DEADLINE) == ()
    assert len(reader.samples(CONTEXT, later)) == 1


@pytest.mark.parametrize("offset_hours", [9, -7])
def test_late_offset_availability_and_write_are_not_backdated(stores, offset_hours):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    local = timezone(timedelta(hours=offset_hours))
    later = DEADLINE + timedelta(microseconds=1)
    clock[0] = later.astimezone(local)
    assert store.advance("candidate-1", 0, (trade(),), DEADLINE.astimezone(local), available_at=later.astimezone(local))
    assert store.samples(CONTEXT, DEADLINE) == ()
    assert len(store.samples(CONTEXT, later.astimezone(local))) == 1
    row = store.read("candidate-1")
    assert row.available_at == later and row.written_at == later and row.visible_at == later


@pytest.mark.parametrize("clock_column", ["available_at", "written_at", "coverage_at", "evaluation_at"])
def test_missing_legacy_clocks_are_never_backfilled(stores, clock_column):
    create, clock, path = stores
    store = create()
    store.open(spec(), NOW)
    clock[0] = DEADLINE
    finish(store)
    with sqlite3.connect(path) as connection:
        connection.execute(f"UPDATE passive_measurement_revisions_v1 SET {clock_column}=NULL WHERE version=1")
    clock[0] += timedelta(days=1)
    recovered = create()
    assert recovered.samples(CONTEXT, clock[0]) == ()
    with sqlite3.connect(path) as connection:
        assert connection.execute(f"SELECT {clock_column} FROM passive_measurement_revisions_v1 WHERE version=1").fetchone()[0] is None


def test_readonly_missing_schema_never_migrates_or_creates_file(stores, tmp_path):
    create, clock, path = stores
    store = create()
    store.open(spec(), NOW)
    clock[0] = DEADLINE
    finish(store)
    store.close()
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE passive_measurement_revisions_v1 DROP COLUMN evaluation_at")
    before = path.read_bytes()
    reader = create(read_only=True)
    assert reader.samples(CONTEXT, DEADLINE) == ()
    reader.close()
    assert path.read_bytes() == before
    missing = create("nonexistent.sqlite3", read_only=True)
    with pytest.raises(sqlite3.OperationalError):
        missing.pending()
    assert not (tmp_path / "nonexistent.sqlite3").exists()
    recovered = create()
    assert recovered.samples(CONTEXT, DEADLINE + timedelta(days=1)) == ()


def test_unsealed_source_commit_readonly_exclusion_and_conservative_crash_recovery(stores, monkeypatch):
    create, clock, path = stores
    store = create()
    store.open(spec(), NOW)
    monkeypatch.setattr(store, "_seal_after_commit", lambda *_: None)
    clock[0] = DEADLINE
    finish(store)
    reader = create(read_only=True)
    assert reader.read("candidate-1").status == "completed"
    assert reader.read("candidate-1").visible_at is None
    assert reader.samples(CONTEXT, DEADLINE + timedelta(days=1)) == ()
    clock[0] += timedelta(seconds=10)
    recovered = create()
    assert recovered.samples(CONTEXT, clock[0] - timedelta(microseconds=1)) == ()
    assert len(reader.samples(CONTEXT, clock[0])) == 1
    assert recovered.read("candidate-1").visible_at == clock[0]
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM passive_measurement_revisions_v1").fetchone()[0] == 2


def test_seal_failure_reports_committed_source_and_recovers(stores, monkeypatch, caplog):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    def broken(_):
        raise sqlite3.OperationalError("injected sealing failure")
    monkeypatch.setattr(store, "_seal_visibility", broken)
    clock[0] = DEADLINE
    assert finish(store)
    assert "committed but visibility remains unsealed" in caplog.text
    assert store.read("candidate-1").version == 1
    clock[0] += timedelta(seconds=1)
    assert len(create().samples(CONTEXT, clock[0])) == 1


def test_actual_source_commit_and_competing_sealer_read_clock_after_lock(stores, monkeypatch):
    create, clock, path = stores
    store = create()
    store.open(spec(), NOW)
    writer_ready, release_commit, sealer_attempt = Event(), Event(), Event()
    seal_clock_calls = []
    def seal_clock():
        seal_clock_calls.append(clock[0])
        return clock[0]
    sealer_store = create(knowledge_clock=seal_clock)
    seal_clock_calls.clear()

    class DelayedCommit(sqlite3.Connection):
        def commit(self):
            writer_ready.set()
            if not release_commit.wait(5):
                raise TimeoutError("test never released source COMMIT")
            return super().commit()

    def writer_connect():
        connection = sqlite3.connect(path, factory=DelayedCommit)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(store, "_connect", writer_connect)
    monkeypatch.setattr(store, "_seal_after_commit", lambda *_: None)
    sealer = sqlite3.connect(path, check_same_thread=False)
    sealer.row_factory = sqlite3.Row
    sealer.set_trace_callback(lambda sql: sealer_attempt.set() if sql == "BEGIN IMMEDIATE" else None)
    reader = create(read_only=True)
    clock[0] = DEADLINE + timedelta(seconds=1)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            writer_future = pool.submit(finish, store)
            try:
                assert writer_ready.wait(5)
                assert reader.read("candidate-1").version == 0
                assert len(reader.revisions("candidate-1")) == 1
                seal_future = pool.submit(sealer_store._seal_visibility, sealer)
                assert sealer_attempt.wait(5), "sealer never attempted held write fence"
                assert seal_clock_calls == [], "clock read before source COMMIT/write-lock acquisition"
                clock[0] = DEADLINE + timedelta(seconds=2)
            finally:
                release_commit.set()
            assert writer_future.result(timeout=10)
            seal_future.result(timeout=10)
        assert reader.samples(CONTEXT, DEADLINE + timedelta(seconds=1.5)) == ()
        assert len(reader.samples(CONTEXT, clock[0])) == 1
        assert seal_clock_calls == [clock[0]]
    finally:
        release_commit.set()
        sealer.close()


def test_strict_context_and_model_identity(stores):
    create, clock, path = stores
    store = create()
    store.open(spec(), NOW)
    clock[0] = DEADLINE
    finish(store)
    assert store.samples(CONTEXT + ":other-policy", DEADLINE) == ()
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE passive_measurements_v1 SET model_version='other_model'")
    assert store.samples(CONTEXT, DEADLINE) == ()


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_raw_evidence_rolls_back_without_revision(stores, bad):
    create, _, _ = stores
    store = create()
    store.open(spec(), NOW)
    # Bypass a producer's validation to prove persistence itself rejects poison.
    poisoned = trade()
    object.__setattr__(poisoned, "quantity", bad)
    with pytest.raises(ValueError):
        store.advance("candidate-1", 0, (poisoned,), DEADLINE, available_at=DEADLINE)
    assert store.read("candidate-1").version == 0
    assert len(store.revisions("candidate-1")) == 1


def test_naive_future_and_regressing_inputs_rejected(stores):
    create, _, _ = stores
    store = create()
    with pytest.raises(ValueError, match="timezone-aware"):
        store.open(spec(), NOW.replace(tzinfo=None))
    store.open(spec(), NOW)
    with pytest.raises(ValueError):
        store.advance("candidate-1", 0, (trade(seconds=11),), DEADLINE, available_at=DEADLINE)
    with pytest.raises(ValueError):
        store.advance("candidate-1", 0, (), DEADLINE, available_at=NOW)
    with pytest.raises(ValueError):
        store.advance("candidate-1", 0, (), NOW - timedelta(seconds=1), available_at=NOW)
    with pytest.raises(ValueError):
        store.advance("candidate-1", 0, (), DEADLINE, book(DEADLINE + timedelta(seconds=1)), available_at=DEADLINE)
    assert store.read("candidate-1").version == 0
    with pytest.raises(ValueError, match="timezone-aware"):
        store.samples(CONTEXT, DEADLINE.replace(tzinfo=None))


def test_readonly_all_mutators_fail_before_writes(stores):
    create, _, _ = stores
    store = create()
    store.open(spec(), NOW)
    reader = create(read_only=True)
    for mutate in (
        lambda: reader.open(spec(), NOW),
        lambda: finish(reader),
        lambda: reader.fail("candidate-1", 0, "error", available_at=NOW),
        lambda: reader.mark_unmeasured("candidate-1", 0, "gap", available_at=NOW),
    ):
        with pytest.raises(PermissionError):
            mutate()
    assert len(reader.revisions("candidate-1")) == 1


@pytest.mark.parametrize("thin", [False, True])
def test_first_book_staged_through_backlog_empty_poll_and_restart(stores, thin):
    create, clock, _ = stores
    store = create()
    original = spec()
    store.open(original, NOW)
    received = DEADLINE + timedelta(seconds=3)
    first_book = book(DEADLINE + timedelta(seconds=1), ask_size=0.1 if thin else 10.0)
    clock[0] = received
    raw = (trade(quantity=2.0, available_at=received),)
    coverage = NOW + timedelta(seconds=1)
    assert store.advance(
        "candidate-1", 0, raw, coverage, first_book,
        available_at=received, evaluation_at=received, coverage_complete=False,
    )
    staged = store.read("candidate-1")
    assert staged.completion_book == staged.input_completion_book == first_book
    assert staged.state.completion_book is None
    assert staged.state.coverage_as_of == coverage and staged.as_of == coverage
    assert not staged.coverage_complete and staged.evaluation_at == received
    assert staged.aggregates[0].available_at == received
    # A later empty polling revision must not erase the first captured book or
    # convert a full-page boundary into proof that its same-timestamp tail ended.
    assert store.advance(
        "candidate-1", 1, (), coverage, available_at=received, coverage_complete=False,
    )
    assert store.read("candidate-1").completion_book == first_book
    assert store.read("candidate-1").input_completion_book is None
    store.close()
    restarted = create()
    assert restarted.pending()[0].completion_book == first_book
    assert not restarted.pending()[0].coverage_complete
    with pytest.raises(ValueError, match="first completion book is immutable"):
        restarted.advance(
            "candidate-1", 2, (), coverage, book(received), available_at=received,
            coverage_complete=False,
        )
    assert restarted.read("candidate-1").version == 2
    # A full page at the deadline still cannot evaluate the residual; its
    # same-timestamp tail must be explicitly proved complete first.
    assert restarted.advance(
        "candidate-1", 2, (), DEADLINE, available_at=received, coverage_complete=False,
    )
    assert restarted.read("candidate-1").status == "pending"
    assert restarted.read("candidate-1").completion_book == first_book
    assert restarted.advance("candidate-1", 3, (), DEADLINE, available_at=received)
    terminal = restarted.read("candidate-1")
    assert terminal.status == ("unmeasured" if thin else "completed")
    assert terminal.state.completion_book == terminal.completion_book == first_book
    assert terminal.state.coverage_as_of == DEADLINE < first_book.as_of
    assert terminal.input_completion_book is None
    assert restarted.samples(CONTEXT, received - timedelta(microseconds=1)) == ()
    assert len(restarted.samples(CONTEXT, received)) == (0 if thin else 1)
    replay = start_passive_measurement(original)
    for row in restarted.revisions("candidate-1")[1:]:
        ready = row.completion_book if row.coverage_complete and row.as_of >= original.deadline else None
        replay = advance_passive_measurement(
            replay, row.aggregates, row.as_of, ready,
            coverage_complete=row.coverage_complete, evaluation_as_of=row.evaluation_at,
        )
        assert replay == row.state


def test_inclusive_deadline_full_page_flag_is_durable_until_tail_drained(stores):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    clock[0] = DEADLINE + timedelta(seconds=1)
    first = trade(seconds=10, quantity=3.0, available_at=clock[0])
    assert store.advance(
        "candidate-1", 0, (first,), DEADLINE, book(DEADLINE),
        available_at=clock[0], coverage_complete=False,
    )
    row = store.read("candidate-1")
    assert row.status == "pending" and not row.coverage_complete
    assert store.samples(CONTEXT, clock[0]) == ()
    store.close()
    restarted = create()
    assert not restarted.pending()[0].coverage_complete
    tail = trade(2, seconds=10, quantity=2.0, available_at=clock[0])
    assert restarted.advance(
        "candidate-1", 1, (tail,), DEADLINE,
        available_at=clock[0], coverage_complete=True,
    )
    terminal = restarted.read("candidate-1")
    assert terminal.coverage_complete and terminal.status == "completed"
    assert terminal.sample.filled_quantity == 3.0
    assert terminal.state.tape_state.last_aggregate_id == 2


def test_original_revision_knowledge_cannot_leak_through_terminal_clock(stores):
    create, clock, path = stores
    store = create()
    clock[0] = DEADLINE + timedelta(seconds=10)
    store.open(spec(), NOW)
    clock[0] = DEADLINE
    finish(store)
    assert store.samples(CONTEXT, DEADLINE) == ()
    clock[0] += timedelta(seconds=10)
    assert len(store.samples(CONTEXT, clock[0])) == 1
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE passive_measurement_revisions_v1 SET written_at=NULL WHERE version=0")
    assert store.samples(CONTEXT, clock[0]) == ()


def test_strict_codec_rejects_missing_fields_duplicate_keys_and_nonfinite_json(stores):
    create, _, path = stores
    store = create()
    store.open(spec(), NOW)
    with sqlite3.connect(path) as connection:
        original = connection.execute("SELECT state_json FROM passive_measurement_revisions_v1").fetchone()[0]
    payload = json.loads(original)
    del payload["payload"]["coverage_as_of"]
    poison = [json.dumps(payload), original.replace('"closed":false', '"closed":false,"closed":false')]
    poison.append(original.replace('"filled_quantity":0.0', '"filled_quantity":NaN'))
    for data in poison:
        assert data != original
        with sqlite3.connect(path) as connection:
            connection.execute("UPDATE passive_measurement_revisions_v1 SET state_json=?", (data,))
        with pytest.raises(ValueError):
            store.read("candidate-1")


def test_failed_source_transaction_rolls_back_identity_and_evidence(stores, monkeypatch):
    create, _, _ = stores
    store = create()
    append = store._append_revision
    def fail_after_append(*args, **kwargs):
        append(*args, **kwargs)
        raise sqlite3.OperationalError("source transaction interrupted")
    monkeypatch.setattr(store, "_append_revision", fail_after_append)
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        store.open(spec(), NOW)
    assert store.read("candidate-1") is None and store.revisions("candidate-1") == ()
    monkeypatch.setattr(store, "_append_revision", append)
    assert store.open(spec(), NOW)
    monkeypatch.setattr(store, "_append_revision", fail_after_append)
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        finish(store)
    assert store.read("candidate-1").version == 0
    assert len(store.revisions("candidate-1")) == 1


@pytest.mark.parametrize("column,version", [
    ("coverage_at", 1), ("evaluation_at", 1), ("available_at", 0),
    ("written_at", 0), ("visible_at", 0), ("as_of", 0),
])
def test_corrupt_noninteger_clock_is_never_pit_evidence(stores, column, version):
    create, clock, path = stores
    store = create()
    store.open(spec(), NOW)
    clock[0] = DEADLINE
    finish(store)
    with sqlite3.connect(path) as connection:
        connection.execute(
            f"UPDATE passive_measurement_revisions_v1 SET {column}=1.5 WHERE version=?",
            (version,),
        )
    reader = create(read_only=True)
    assert reader.samples(CONTEXT, DEADLINE) == ()


def test_late_completion_book_evaluates_without_inventing_tape_coverage(stores):
    create, clock, _ = stores
    store = create()
    store.open(spec(), NOW)
    coverage = NOW + timedelta(seconds=20)
    evaluation = NOW + timedelta(seconds=30)
    late_book = book(evaluation, source="depth-actually-received-at-30")
    clock[0] = evaluation
    assert store.advance(
        "candidate-1", 0, (), coverage, late_book,
        available_at=evaluation, evaluation_at=evaluation, coverage_complete=True,
    )
    row = store.read("candidate-1")
    assert row.status == "completed" and row.state.closed
    assert row.state.coverage_as_of == row.as_of == coverage
    assert row.state.completion_book == row.completion_book == late_book
    assert row.evaluation_at == row.available_at == evaluation
    assert row.completion_book.as_of > row.state.coverage_as_of
    assert store.samples(CONTEXT, evaluation - timedelta(microseconds=1)) == ()
    assert len(store.samples(CONTEXT, evaluation)) == 1
