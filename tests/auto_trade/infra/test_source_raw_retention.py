"""U10-1: raw REST payload retention — what it removes, and everything it must NOT.

The store's contract is that the point-in-time evidence (revision + receipt + visibility seal +
digests) is permanent and only the raw bytes age out. These tests hold that line from both sides:
the removal must free the payload, and it must leave every PIT read byte-identical.
"""

import hashlib
import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.infra.source_availability import (
    DEFAULT_SOURCE_RAW_RETENTION_DAYS,
    SourceAvailabilityStore,
)
from auto_trade.observe.models import SourceAvailability, SourceMetricIdentity


NOW = datetime(2026, 9, 11, tzinfo=timezone.utc)
RAW = b'{"count":0,"padding":"' + b"x" * 4096 + b'"}'
DOMAIN = {"population": ["a", "b"], "missing": []}


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def identity(**changes):
    return replace(
        SourceMetricIdentity(
            "fixture", "netflow", "BTC", "bitcoin", None, "addresses", "labels-1",
            "5m", "query-1", "BTC", "method-1",
        ),
        **changes,
    )


def fact(*, raw=RAW, domain=DOMAIN, at=NOW, **changes):
    return replace(
        SourceAvailability(
            identity=identity(), observation_key="window-1", evidence_kind="observation",
            measurement_start=at - timedelta(minutes=5), measurement_end=at,
            model_issued_at=None, forecast_target_start=None, forecast_target_end=None,
            computed_at=None, published_at=None, received_at=at, available_at=at,
            revision_id="r1", supersedes_revision_id=None, revision_order=None,
            receipt_id="receipt-1", raw_digest=hashlib.sha256(raw).hexdigest(), status="current",
            coverage_basis="expected_intervals", coverage_domain_digest=digest(domain),
            coverage_numerator=2, coverage_denominator=2, exhaustive=True,
            proxy_definition_digest=None, computation_admissibility="usable",
            admissibility_reason="complete", expires_at=at + timedelta(days=365),
        ),
        **changes,
    )


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def counts(store):
    with store.read_only_connection() as connection:
        return tuple(
            connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("source_raw", "source_revisions", "source_receipts", "source_visibility")
        )


def payload_bytes(store):
    with store.read_only_connection() as connection:
        return connection.execute(
            "SELECT COALESCE(SUM(LENGTH(raw_payload)), 0) FROM source_raw"
        ).fetchone()[0]


def build(tmp_path, *, samples=6, clock=None):
    """A store with ``samples`` revisions, one per day, each with its own raw payload."""
    clock = clock or Clock()
    store = SourceAvailabilityStore(tmp_path / "source.sqlite3", clock=clock)
    written = []
    for index in range(samples):
        at = NOW + timedelta(days=index)
        clock.now = at
        raw = RAW + str(index).encode()
        availability = fact(
            raw=raw, at=at,
            observation_key=f"window-{index}",
            revision_id=f"r{index}",
            receipt_id=f"receipt-{index}",
        )
        store.append(availability, raw_payload=raw, value=index, coverage_domain=DOMAIN)
        written.append((availability, raw))
    return store, clock, written


def test_retention_frees_payload_bytes_and_leaves_every_pit_row_intact(tmp_path):
    store, clock, written = build(tmp_path)
    before_counts = counts(store)
    before_bytes = payload_bytes(store)
    # Read every reading BEFORE the removal so the comparison is against real answers.
    clock.now = NOW + timedelta(days=10)
    before_history = store.history(identity(), decision_at=clock.now)
    assert len(before_history) == len(written)

    result = store.prune_raw_payloads(before=NOW + timedelta(days=3), limit=100)

    assert result.removed > 0, "a store with revisions older than the cutoff must remove some"
    assert result.bytes_removed > 0
    # THE CONTRACT: only raw bytes go. Row counts of every PIT table are unchanged.
    assert counts(store) == before_counts
    assert payload_bytes(store) == before_bytes - result.bytes_removed
    after_history = store.history(identity(), decision_at=clock.now)
    assert [(item.status, item.reason, item.recorded_value) for item in after_history] == [
        (item.status, item.reason, item.recorded_value) for item in before_history
    ]
    assert [item.availability.revision_id for item in after_history] == [
        item.availability.revision_id for item in before_history
    ]


def test_removal_writes_a_durable_receipt_naming_what_when_and_why(tmp_path):
    store, clock, _written = build(tmp_path)
    clock.now = NOW + timedelta(days=10)
    result = store.prune_raw_payloads(before=NOW + timedelta(days=3), limit=100,
                                      reason="unit_test_retention")
    removals, bytes_removed = store.raw_retention_totals()
    assert (removals, bytes_removed) == (result.removed, result.bytes_removed)
    with store.read_only_connection() as connection:
        rows = connection.execute(
            "SELECT raw_digest, removed_at, reason, byte_length FROM source_raw_removals"
        ).fetchall()
    assert len(rows) == result.removed
    assert {row["reason"] for row in rows} == {"unit_test_retention"}
    assert all(row["byte_length"] > 0 for row in rows)
    assert all(row["removed_at"].startswith("2026-09-21") for row in rows)


def test_a_removed_payload_reads_as_refused_not_as_empty(tmp_path):
    store, clock, written = build(tmp_path)
    clock.now = NOW + timedelta(days=10)
    kept_availability, kept_raw = written[-1]
    removed_availability, _removed_raw = written[0]
    store.prune_raw_payloads(before=NOW + timedelta(days=3), limit=100)

    kept = store.read_raw_payload(kept_availability.raw_digest)
    assert (kept.retained, kept.payload) == (True, kept_raw)
    gone = store.read_raw_payload(removed_availability.raw_digest)
    assert gone.retained is False
    assert gone.payload is None, "an absent payload is never an empty bytes object"
    assert gone.reason.startswith("raw_payload_removed_by_retention:")
    unknown = store.read_raw_payload("0" * 64)
    assert (unknown.retained, unknown.reason) == (False, "raw_digest_unknown")


def test_an_originally_empty_response_is_not_reported_as_removed(tmp_path):
    """The whole point of the marker: 'no bytes' must not collapse into 'we deleted the bytes'."""
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "source.sqlite3", clock=clock)
    empty = fact(raw=b"", observation_key="empty", revision_id="r-empty", receipt_id="receipt-empty")
    store.append(empty, raw_payload=b"", value=0, coverage_domain=DOMAIN)
    clock.now = NOW + timedelta(days=30)
    store.prune_raw_payloads(before=NOW + timedelta(days=20), limit=100)

    read = store.read_raw_payload(empty.raw_digest)
    assert (read.retained, read.payload, read.reason) == (True, b"", "raw_payload_retained")
    assert store.latest(identity(), decision_at=clock.now).raw_retained is True


def test_reading_a_removed_revision_reports_raw_retained_false(tmp_path):
    store, clock, _ = build(tmp_path, samples=2)
    clock.now = NOW + timedelta(days=10)
    assert store.latest(identity(), decision_at=clock.now).raw_retained is True
    store.prune_raw_payloads(before=NOW + timedelta(days=10), limit=100)
    history = store.history(identity(), decision_at=clock.now)
    assert history and all(item.raw_retained is False for item in history)


def test_a_payload_still_referenced_by_a_recent_revision_is_kept(tmp_path):
    """The cutoff is the LAST visible revision of a digest, never the first."""
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "source.sqlite3", clock=clock)
    shared = RAW + b"shared"
    old = fact(raw=shared, at=NOW, observation_key="old", revision_id="r-old", receipt_id="rc-old")
    store.append(old, raw_payload=shared, value=1, coverage_domain=DOMAIN)
    clock.now = NOW + timedelta(days=9)
    recent = fact(raw=shared, at=clock.now, observation_key="new",
                  revision_id="r-new", receipt_id="rc-new")
    store.append(recent, raw_payload=shared, value=2, coverage_domain=DOMAIN)

    clock.now = NOW + timedelta(days=10)
    result = store.prune_raw_payloads(before=NOW + timedelta(days=5), limit=100)
    assert result.removed == 0
    assert store.read_raw_payload(old.raw_digest).retained is True


def test_the_budget_bounds_one_pass_and_says_so(tmp_path):
    store, clock, _ = build(tmp_path, samples=6)
    clock.now = NOW + timedelta(days=30)
    first = store.prune_raw_payloads(before=clock.now, limit=2)
    assert (first.removed, first.budget_exhausted) == (2, True)
    second = store.prune_raw_payloads(before=clock.now, limit=2)
    assert second.removed == 2
    rest = store.prune_raw_payloads(before=clock.now, limit=100)
    assert rest.removed == 2 and rest.budget_exhausted is False
    assert store.prune_raw_payloads(before=clock.now, limit=100).removed == 0


def test_maybe_prune_raw_runs_at_most_once_per_interval(tmp_path):
    store, clock, _ = build(tmp_path, samples=4)
    clock.now = NOW + timedelta(days=30)
    first = store.maybe_prune_raw(now_monotonic=1000.0, min_interval_seconds=3600.0,
                                  retention_days=1.0, limit=1)
    assert first is not None and first.removed == 1
    assert store.maybe_prune_raw(now_monotonic=1100.0, min_interval_seconds=3600.0,
                                 retention_days=1.0, limit=1) is None
    later = store.maybe_prune_raw(now_monotonic=5000.0, min_interval_seconds=3600.0,
                                  retention_days=1.0, limit=1)
    assert later is not None and later.removed == 1


def test_the_default_retention_window_is_the_registered_dial_default():
    from auto_trade.infra.config import NUMERIC_TUNING_BOUNDS, SOURCE_RAW_RETENTION_DAYS_KEY

    low, high = NUMERIC_TUNING_BOUNDS[SOURCE_RAW_RETENTION_DAYS_KEY]
    assert low < DEFAULT_SOURCE_RAW_RETENTION_DAYS <= high


def test_read_only_store_refuses_to_remove(tmp_path):
    store, clock, _ = build(tmp_path, samples=2)
    reader = SourceAvailabilityStore(tmp_path / "source.sqlite3", clock=clock, read_only=True)
    with pytest.raises(ValueError, match="read-only"):
        reader.prune_raw_payloads(before=NOW + timedelta(days=30), limit=10)


def test_a_store_without_the_removal_table_reads_every_payload_as_retained(tmp_path):
    """An old database is not migrated by a reader; absence of removals means nothing was removed."""
    store, clock, _ = build(tmp_path, samples=2)
    clock.now = NOW + timedelta(days=10)
    with sqlite3.connect(tmp_path / "source.sqlite3") as connection:
        connection.execute("DROP TABLE source_raw_removals")
    reader = SourceAvailabilityStore(tmp_path / "source.sqlite3", clock=clock, read_only=True)
    assert reader.latest(identity(), decision_at=clock.now).raw_retained is True
    assert reader.read_raw_payload(
        hashlib.sha256(RAW + b"0").hexdigest()
    ).retained is True
    assert reader.raw_retention_totals() == (0, 0)


def test_a_re_delivered_payload_is_refilled_and_its_removal_receipt_retired(tmp_path):
    """A vendor that returns byte-identical text again must not inherit an emptied row.

    ``source_raw`` is keyed by digest and inserted with ``INSERT OR IGNORE``, so a re-delivery of a
    previously removed payload would otherwise be born reading ``raw_retained=False`` — a fresh
    capture claiming its own bytes are gone.
    """
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "source.sqlite3", clock=clock)
    raw = RAW + b"stable"
    first = fact(raw=raw, at=NOW, observation_key="w1", revision_id="r1", receipt_id="rc1")
    store.append(first, raw_payload=raw, value=1, coverage_domain=DOMAIN)

    clock.now = NOW + timedelta(days=30)
    removed = store.prune_raw_payloads(before=clock.now, limit=10)
    assert removed.removed == 1
    assert store.read_raw_payload(first.raw_digest).retained is False

    again = fact(raw=raw, at=clock.now, observation_key="w2", revision_id="r2", receipt_id="rc2")
    store.append(again, raw_payload=raw, value=2, coverage_domain=DOMAIN)

    read = store.read_raw_payload(first.raw_digest)
    assert (read.retained, read.payload) == (True, raw)
    assert store.raw_retention_totals() == (0, 0), "the retired receipt must not double-count"
    assert store.latest(identity(), decision_at=clock.now).raw_retained is True


def test_candidate_discovery_never_blocks_a_concurrent_capture_append(tmp_path, monkeypatch):
    """Hot-fix 8 (live 2026-09-14): the first cut discovered candidates INSIDE ``BEGIN IMMEDIATE``
    over a 1.8 GB store and the capture threads lost 19 receipts to ``database is locked``. Here
    discovery is slowed to 1.5 s (the append's own busy budget is 2 s, so a held write lock would
    surface as a failure) and an append on another thread must still land while it runs."""
    import threading
    import time
    
    store, clock, written = build(tmp_path)
    original = SourceAvailabilityStore._discover_raw_candidates

    def slow_discovery(connection, cutoff, limit):
        time.sleep(1.5)
        return original(connection, cutoff, limit)

    monkeypatch.setattr(SourceAvailabilityStore, "_discover_raw_candidates", staticmethod(slow_discovery))
    clock.now = NOW + timedelta(days=10)
    outcome = {}

    def prune():
        outcome["result"] = store.prune_raw_payloads(before=NOW + timedelta(days=3), limit=100)

    worker = threading.Thread(target=prune)
    worker.start()
    time.sleep(0.3)  # discovery is now in flight
    started = time.perf_counter()
    at = NOW + timedelta(days=9)
    raw = RAW + b"hf8-concurrent"
    store.append(
        fact(raw=raw, at=at, observation_key="window-hf8", revision_id="r-hf8", receipt_id="receipt-hf8"),
        raw_payload=raw, value=99, coverage_domain=DOMAIN,
    )
    append_seconds = time.perf_counter() - started
    worker.join(timeout=30)
    assert "result" in outcome and outcome["result"].removed > 0
    assert append_seconds < 1.0, f"append waited {append_seconds:.2f}s behind the discovery read"


def test_a_store_younger_than_the_window_skips_discovery(tmp_path, monkeypatch):
    
    store, clock, written = build(tmp_path)
    calls = []
    monkeypatch.setattr(
        SourceAvailabilityStore, "_discover_raw_candidates",
        staticmethod(lambda connection, cutoff, limit: calls.append(cutoff) or []),
    )
    result = store.prune_raw_payloads(before=NOW - timedelta(days=30), limit=100)
    assert result.removed == 0 and result.examined == 0
    assert calls == [], "a store whose oldest visibility is newer than the cutoff must not run discovery"


def test_the_store_runs_in_wal_mode_so_readers_never_block_the_capture_writer(tmp_path):
    store, clock, written = build(tmp_path)
    with store.read_only_connection() as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
