"""Source-store contracts with fixed clocks and temporary databases only."""

import hashlib
import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.source_availability import (
    SourceAvailabilityStore,
    read_only_source_connection,
)
from auto_trade.market_data.models import SourceAvailability, SourceMetricIdentity, eligible_for_decision


NOW = datetime(2026, 9, 11, tzinfo=timezone.utc)
RAW = b'{"count":0}'
DOMAIN = {"population": ["a", "b"], "missing": []}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def identity(**changes):
    return replace(SourceMetricIdentity(
        "fixture", "netflow", "BTC", "bitcoin", None, "addresses", "labels-1",
        "5m", "query-1", "BTC", "method-1",
    ), **changes)


def fact(*, raw=RAW, domain=DOMAIN, **changes):
    return replace(SourceAvailability(
        identity=identity(), observation_key="window-1", evidence_kind="observation",
        measurement_start=NOW-timedelta(minutes=5), measurement_end=NOW,
        model_issued_at=None, forecast_target_start=None, forecast_target_end=None,
        computed_at=None, published_at=None, received_at=NOW, available_at=NOW,
        revision_id="r1", supersedes_revision_id=None, revision_order=None,
        receipt_id="receipt-1", raw_digest=hashlib.sha256(raw).hexdigest(), status="current",
        coverage_basis="expected_intervals", coverage_domain_digest=digest(domain),
        coverage_numerator=2, coverage_denominator=2, exhaustive=True,
        proxy_definition_digest=None, computation_admissibility="usable",
        admissibility_reason="complete", expires_at=NOW+timedelta(hours=1),
    ), **changes)


class Clock:
    def __init__(self, now=NOW):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


def append(store, availability=None, *, raw=RAW, value=0, domain=DOMAIN):
    return store.append(availability or fact(raw=raw, domain=domain), raw_payload=raw,
                        value=value, coverage_domain=domain)


def counts(store):
    with store.read_only_connection() as connection:
        return tuple(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                     for table in ("source_raw", "source_revisions", "source_receipts", "source_visibility"))


def test_raw_and_normalized_commit_before_clock_and_separate_visibility_seal(tmp_path):
    path = tmp_path / "source.sqlite3"
    calls = []

    def committed_clock():
        with read_only_source_connection(path) as connection:
            row = connection.execute("SELECT raw_payload FROM source_raw").fetchone()
            assert bytes(row[0]) == RAW
            assert json.loads(connection.execute("SELECT value_json FROM source_revisions").fetchone()[0]) == 0
            assert connection.execute("SELECT COUNT(*) FROM source_visibility").fetchone()[0] == 0
        calls.append(True)
        return NOW+timedelta(seconds=3)

    store = SourceAvailabilityStore(path, clock=committed_clock)
    sealed = append(store)
    assert calls == [True]
    assert sealed.available_at == NOW+timedelta(seconds=3)
    assert store.latest(identity(), decision_at=NOW).status == "missing"
    result = store.latest(identity(), decision_at=sealed.available_at)
    assert result.availability == sealed
    assert result.status == "current" and result.value == 0
    assert eligible_for_decision(result.availability, sealed.available_at)


def test_readonly_catalog_preserves_historical_value_without_admitting_stale_data(tmp_path):
    path = tmp_path / "readonly.db"
    writer = SourceAvailabilityStore(path, clock=Clock())
    append(writer, value={"actual_zero": 0})
    writer.close()
    before = path.read_bytes()
    reader = SourceAvailabilityStore(path, read_only=True, clock=lambda: pytest.fail("read invoked clock"))
    latest = reader.latest(identity(), decision_at=NOW+timedelta(hours=2))
    assert latest.status == "stale" and latest.value is None
    assert latest.recorded_value == {"actual_zero": 0}
    assert reader.history(identity(), decision_at=NOW+timedelta(hours=2)) == (latest,)
    assert reader.catalog(decision_at=NOW+timedelta(hours=2)) == (latest,)
    with pytest.raises(ValueError, match="read-only"):
        append(reader)
    assert path.read_bytes() == before
    missing = tmp_path / "uncreated" / "missing.db"
    absent = SourceAvailabilityStore(missing, read_only=True)
    with pytest.raises(sqlite3.OperationalError):
        absent.catalog(decision_at=NOW)
    assert not missing.parent.exists()


def test_close_reopen_preserves_cutoff_domain_raw_and_expiry(tmp_path):
    path = tmp_path / "#source %.sqlite3"
    store = SourceAvailabilityStore(path, clock=Clock(NOW+timedelta(seconds=1)))
    sealed = append(store, value={"zero": 0, "unknown": None, "unicode": "원천"})
    store.close()
    reopened = SourceAvailabilityStore(path, clock=lambda: pytest.fail("reader must not call clock"))
    assert reopened.latest(identity(), decision_at=NOW).availability is None
    assert reopened.latest(identity(), decision_at=sealed.available_at).value["unknown"] is None
    assert reopened.latest(identity(), decision_at=sealed.available_at).availability == sealed
    with reopened.read_only_connection() as connection:
        assert json.loads(connection.execute("SELECT coverage_domain_json FROM source_revisions").fetchone()[0]) == DOMAIN
        assert bytes(connection.execute("SELECT raw_payload FROM source_raw").fetchone()[0]) == RAW


def test_duplicate_receipts_do_not_refresh_fact_visibility_or_expiry(tmp_path):
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=clock)
    first = append(store)
    assert append(store, first) == first
    clock.now += timedelta(hours=2)
    later = replace(first, receipt_id="receipt-2", received_at=clock.now, available_at=clock.now,
                    expires_at=clock.now+timedelta(hours=1))
    assert append(store, later) == first
    assert append(store, later) == first
    assert counts(store) == (1, 1, 2, 1)
    assert clock.calls == 2  # point keeps its first seal; each new receipt seals separately
    reading = store.latest(identity(), decision_at=clock.now)
    assert reading.status == "stale" and reading.value is None
    assert reading.availability.expires_at == first.expires_at


@pytest.mark.parametrize("delta, expected", [(-1, "current"), (0, "stale"), (1, "stale")])
def test_expiry_exact_boundary(tmp_path, delta, expected):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    saved = append(store)
    reading = store.latest(identity(), decision_at=saved.expires_at+timedelta(microseconds=delta))
    assert reading.status == expected
    assert reading.value == (0 if expected == "current" else None)


@pytest.mark.parametrize("changes", [
    {"receipt_id": "receipt-1", "revision_id": "different"},
    {"received_at": NOW+timedelta(seconds=1), "available_at": NOW+timedelta(seconds=1)},
    {"identity": identity(period="15m")},
    {"observation_key": "different"},
])
def test_receipt_id_collision_rolls_back_without_new_raw_or_series(tmp_path, changes):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    append(store)
    with pytest.raises(ValueError, match="receipt_id collision"):
        append(store, fact(**changes))
    assert counts(store) == (1, 1, 1, 1)
    with store.read_only_connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM source_series").fetchone()[0] == 1


@pytest.mark.parametrize("field", ["value", "domain", "metadata"])
def test_revision_id_conflict_is_not_silently_ignored(tmp_path, field):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    append(store)
    raw = b"changed" if field == "raw" else RAW
    domain = {"missing": ["a"]} if field == "domain" else DOMAIN
    incoming = fact(raw=raw, domain=domain, receipt_id="receipt-2",
                    revision_order=2 if field == "metadata" else None)
    with pytest.raises(ValueError, match="revision_id"):
        append(store, incoming, raw=raw, domain=domain, value=1 if field == "value" else 0)
    assert counts(store) == (1, 1, 1, 1)


@pytest.mark.parametrize("field", ["raw_digest", "coverage_domain_digest"])
def test_digest_mismatch_rejected_before_persistence(tmp_path, field):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    with pytest.raises(ValueError, match="digest mismatch"):
        append(store, fact(**{field: "0"*64}))
    assert counts(store) == (0, 0, 0, 0)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf"), {"a": [float("nan")]},
                                 {1: "integer-key"}, (1, 2)])
@pytest.mark.parametrize("field", ["value", "domain"])
def test_invalid_json_rejected_without_partial_write(tmp_path, bad, field):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    kwargs = {field: bad}
    with pytest.raises(ValueError, match="JSON"):
        append(store, fact(), **kwargs)
    assert counts(store) == (0, 0, 0, 0)


def test_canonical_json_key_order_is_not_a_new_revision(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    original = append(store, value={"b": 2, "a": 1})
    assert append(store, value={"a": 1, "b": 2}, domain={"missing": [], "population": ["a", "b"]}) == original
    assert counts(store) == (1, 1, 1, 1)


@pytest.mark.parametrize("field", ["measurement_start", "measurement_end", "computed_at", "published_at"])
def test_visible_future_actual_input_is_not_a_value(tmp_path, field):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    updates = {field: NOW+timedelta(minutes=1)}
    if field == "measurement_start":
        updates["measurement_end"] = NOW+timedelta(minutes=2)
    append(store, fact(**updates))
    reading = store.latest(identity(), decision_at=NOW)
    assert reading.value is None and reading.status == "missing"
    assert not eligible_for_decision(reading.availability, NOW)


def test_future_forecast_target_allowed_but_unissued_model_is_not(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    model = fact(evidence_kind="model", model_issued_at=NOW,
                 forecast_target_start=NOW+timedelta(hours=1), forecast_target_end=NOW+timedelta(days=1))
    append(store, model, value={"estimate": 7})
    assert store.latest(identity(), decision_at=NOW).value == {"estimate": 7}
    append(store, replace(model, revision_id="r2", receipt_id="receipt-2", revision_order=2,
                          supersedes_revision_id="r1", model_issued_at=None), value={"estimate": 9})
    result = store.latest(identity(), decision_at=NOW)
    assert result.value is None and result.status == "missing"


@pytest.mark.parametrize("status", ["missing", "unsupported", "auth_required", "rate_limited", "invalid", "error"])
def test_latest_error_revision_does_not_resurrect_an_old_good_value(tmp_path, status):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    append(store)
    append(store, fact(revision_id="r2", receipt_id="receipt-2", supersedes_revision_id="r1", status=status))
    result = store.latest(identity(), decision_at=NOW)
    assert result.status == status and result.value is None
    assert result.availability.revision_id == "r2"


def test_partial_coverage_stays_visible_but_not_computable(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    append(store, fact(coverage_numerator=1, computation_admissibility="partial", admissibility_reason="gap:a"))
    result = store.latest(identity(), decision_at=NOW)
    assert result.availability.coverage_numerator == 1
    assert result.status == "unknown" and result.reason == "gap:a" and result.value is None


@pytest.mark.parametrize("changes", [{"period": "15m"}, {"population_version": "labels-2"},
                                     {"unit": "USDT"}, {"query_definition_digest": "query-2"}])
def test_series_identity_isolation_history_and_catalog(tmp_path, changes):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    append(store, value=1)
    other = identity(**changes)
    append(store, fact(identity=other, receipt_id="receipt-other"), value=2)
    assert store.latest(identity(), decision_at=NOW).value == 1
    assert store.latest(other, decision_at=NOW).value == 2
    assert len(store.history(identity(), decision_at=NOW)) == 1
    assert len(store.catalog(decision_at=NOW)) == 2
    assert store.catalog(decision_at=NOW-timedelta(microseconds=1)) == ()


@pytest.mark.parametrize("mode", ["order", "supersedes", "both"])
@pytest.mark.parametrize("reverse_delivery", [False, True])
def test_proven_revision_order_wins_even_if_old_payload_arrives_late(tmp_path, mode, reverse_delivery):
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=clock)
    old = fact(revision_id="lexical-z", revision_order=1 if mode != "supersedes" else None)
    new = fact(revision_id="lexical-a", receipt_id="receipt-2", revision_order=2 if mode != "supersedes" else None,
               supersedes_revision_id="lexical-z" if mode != "order" else None)
    ordered = [(old, 1), (new, 2)]
    if reverse_delivery:
        ordered.reverse()
    for incoming, value in ordered:
        append(store, incoming, value=value)
        clock.now += timedelta(seconds=1)
    assert store.latest(identity(), decision_at=clock.now).value == 2
    if not reverse_delivery:
        assert store.latest(identity(), decision_at=NOW).value == 1
    assert len(store.history(identity(), decision_at=clock.now)) == 1


def test_cutoff_precedes_revision_ranking_and_future_proof_cannot_resolve_past(tmp_path):
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=clock)
    append(store, fact(revision_id="a"), value=1)
    append(store, fact(revision_id="c", receipt_id="c", supersedes_revision_id="b"), value=3)
    assert store.latest(identity(), decision_at=NOW).status == "unknown"
    clock.now += timedelta(seconds=1)
    append(store, fact(revision_id="b", receipt_id="b", supersedes_revision_id="a"), value=2)
    assert store.latest(identity(), decision_at=clock.now).value == 3
    assert store.latest(identity(), decision_at=NOW).status == "unknown"


@pytest.mark.parametrize("order", [None, 1])
def test_incomparable_maximal_is_unknown_not_lexical_or_delivery_latest(tmp_path, order):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    append(store, fact(revision_order=order), value=1)
    append(store, fact(revision_id="zz", receipt_id="zz", revision_order=order), value=2)
    reading = store.latest(identity(), decision_at=NOW)
    assert reading.availability is None and reading.value is None and reading.status == "unknown"
    assert reading.reason == "incomparable_maximal_revisions"


def test_contradictory_revision_proofs_are_unknown(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    append(store, fact(revision_order=1, supersedes_revision_id="r2"))
    append(store, fact(revision_id="r2", receipt_id="r2", revision_order=2), value=2)
    assert store.latest(identity(), decision_at=NOW).reason == "contradictory_revision_order"


def test_late_old_observation_does_not_replace_a_newer_market_window(tmp_path):
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=clock)
    append(store, fact(observation_key="a-newer"), value=2)
    clock.now += timedelta(seconds=1)
    append(store, fact(observation_key="z-older", receipt_id="old", measurement_start=NOW-timedelta(minutes=10),
                       measurement_end=NOW-timedelta(minutes=5)), value=1)
    assert store.latest(identity(), decision_at=clock.now).value == 2
    assert [row.value for row in store.history(identity(), decision_at=clock.now)] == [1, 2]


def test_equal_time_different_observation_keys_are_not_arbitrarily_ordered(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    append(store)
    append(store, fact(observation_key="another-cell", receipt_id="another"), value=1)
    assert store.latest(identity(), decision_at=NOW).reason == "incomparable_observation_coordinates"


def test_clock_failure_leaves_unsealed_data_invisible_and_retry_seals_at_retry_time(tmp_path):
    path = tmp_path / "source.db"

    def failure():
        raise RuntimeError("clock failed after raw commit")

    store = SourceAvailabilityStore(path, clock=failure)
    with pytest.raises(RuntimeError, match="clock failed"):
        append(store)
    assert counts(store) == (1, 1, 1, 0)
    assert store.latest(identity(), decision_at=NOW+timedelta(days=10)).status == "missing"
    assert store.history(identity(), decision_at=NOW+timedelta(days=10)) == ()
    assert store.catalog(decision_at=NOW+timedelta(days=10)) == ()
    store.close()
    retry_time = NOW+timedelta(minutes=2)
    reopened = SourceAvailabilityStore(path, clock=Clock(retry_time))
    assert reopened.catalog(decision_at=retry_time) == ()  # opening never seals
    saved = append(reopened)
    assert saved.available_at == retry_time
    assert saved.expires_at == fact().expires_at
    assert reopened.latest(identity(), decision_at=retry_time-timedelta(microseconds=1)).value is None
    assert reopened.latest(identity(), decision_at=retry_time).value == 0
    assert counts(reopened) == (1, 1, 1, 1)


@pytest.mark.parametrize("bad_clock", [NOW-timedelta(microseconds=1), NOW.replace(tzinfo=None), None])
def test_bad_clock_cannot_backdate_visibility(tmp_path, bad_clock):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=lambda: bad_clock)
    with pytest.raises(ValueError, match="clock"):
        append(store)
    assert counts(store) == (1, 1, 1, 0)


def test_future_received_at_and_requested_availability_cannot_be_backdated(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    with pytest.raises(ValueError, match="backdate"):
        append(store, fact(received_at=NOW+timedelta(seconds=1), available_at=NOW+timedelta(seconds=1)))
    assert store.latest(identity(), decision_at=NOW).value is None


def test_crash_before_seal_and_new_receipt_recovery_keep_first_expiry(tmp_path, monkeypatch):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())

    def crash(*_args, **_kwargs):
        raise RuntimeError("crash between transactions")

    monkeypatch.setattr(store, "_seal", crash)
    with pytest.raises(RuntimeError, match="crash"):
        append(store)
    retry_time = NOW+timedelta(hours=2)
    reopened = SourceAvailabilityStore(store.path, clock=Clock(retry_time))
    recovered = append(reopened, fact(receipt_id="new-delivery", received_at=retry_time, available_at=retry_time,
                                      expires_at=retry_time+timedelta(hours=1)))
    assert recovered.available_at == retry_time
    assert recovered.expires_at == fact().expires_at
    assert reopened.latest(identity(), decision_at=retry_time).status == "stale"
    assert counts(reopened) == (1, 1, 2, 1)


def test_seal_transaction_failure_rolls_back_visibility_only(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    with sqlite3.connect(store.path) as connection:
        connection.execute("CREATE TRIGGER reject_seal BEFORE INSERT ON source_visibility BEGIN SELECT RAISE(ABORT, 'seal failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="seal failure"):
        append(store)
    assert counts(store) == (1, 1, 1, 0)


def test_raw_transaction_failure_leaves_no_partial_capture(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    with sqlite3.connect(store.path) as connection:
        connection.execute("CREATE TRIGGER reject_receipt BEFORE INSERT ON source_receipts BEGIN SELECT RAISE(ABORT, 'receipt failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="receipt failure"):
        append(store)
    assert counts(store) == (0, 0, 0, 0)


def test_read_only_helper_prohibits_mutation_and_does_not_create_missing_database(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    append(store)
    before = store.path.read_bytes()
    with store.read_only_connection() as connection:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("DELETE FROM source_revisions")
    store.latest(identity(), decision_at=NOW)
    store.history(identity(), decision_at=NOW)
    store.catalog(decision_at=NOW)
    assert store.path.read_bytes() == before
    missing = tmp_path / "missing.db"
    with pytest.raises(sqlite3.OperationalError):
        with read_only_source_connection(missing):
            pytest.fail("missing database must not open")
    assert not missing.exists()


@pytest.mark.parametrize("method", ["latest", "history", "catalog"])
def test_naive_decision_clock_is_rejected(tmp_path, method):
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    with pytest.raises(ValueError, match="clock"):
        getattr(store, method)(*(() if method == "catalog" else (identity(),)), decision_at=NOW.replace(tzinfo=None))


def test_clock_regression_cannot_publish_a_new_revision_into_past_cutoffs(tmp_path):
    clock = Clock(NOW+timedelta(seconds=10))
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=clock)
    append(store)
    clock.now = NOW+timedelta(seconds=5)
    with pytest.raises(ValueError, match="backdate"):
        append(store, fact(revision_id="r2", receipt_id="r2", supersedes_revision_id="r1"), value=2)
    assert counts(store) == (1, 2, 2, 1)
    assert store.latest(identity(), decision_at=NOW+timedelta(seconds=20)).value == 0
    clock.now = NOW+timedelta(seconds=11)
    append(store, fact(revision_id="r2", receipt_id="r2", supersedes_revision_id="r1"), value=2)
    assert store.latest(identity(), decision_at=NOW+timedelta(seconds=10)).value == 0
    assert store.latest(identity(), decision_at=clock.now).value == 2


def test_duplicate_concurrent_delivery_has_one_fact_and_one_seal(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    clock = Clock(NOW+timedelta(seconds=5))
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=clock)
    other = SourceAvailabilityStore(store.path, clock=clock)
    barrier = Barrier(2)

    def deliver(instance):
        barrier.wait(timeout=5)
        return append(instance)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(deliver, (store, other)))
    assert results[0] == results[1]
    assert counts(store) == (1, 1, 1, 1)
    assert clock.calls == 1


def test_same_revision_expiry_survives_later_unsealed_retry_with_earlier_input_bound(tmp_path):
    future = NOW+timedelta(seconds=10)
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    with pytest.raises(ValueError, match="backdate"):
        append(store, fact(available_at=future))
    reopened = SourceAvailabilityStore(store.path, clock=Clock(NOW+timedelta(seconds=5)))
    with pytest.raises(ValueError, match="backdate"):
        append(reopened)
    assert counts(store) == (1, 1, 1, 0)


def test_read_only_connection_is_a_stable_snapshot(tmp_path):
    # WAL here is a test arrangement to permit a concurrent writer while proving
    # that the public helper holds one snapshot across multiple projection reads.
    store = SourceAvailabilityStore(tmp_path / "source.db", clock=Clock())
    with sqlite3.connect(store.path) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
    append(store)
    with store.read_only_connection() as reader:
        assert reader.execute("SELECT COUNT(*) FROM source_receipts").fetchone()[0] == 1
        append(store, fact(receipt_id="second-delivery"))
        assert reader.execute("SELECT COUNT(*) FROM source_receipts").fetchone()[0] == 1
    assert counts(store)[2] == 2
