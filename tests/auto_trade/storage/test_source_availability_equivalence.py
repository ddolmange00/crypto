"""Adversarial semantic revision / physical receipt boundaries; tiny temp DBs."""
from dataclasses import replace
from datetime import timedelta
import pytest

from auto_trade.storage.source_availability import SourceAvailabilityStore, source_revision_id
from tests.auto_trade.storage.test_source_availability import NOW, RAW, DOMAIN, Clock, append, counts, fact, identity


def semantic(*, raw=RAW, value=0, domain=DOMAIN, **kwargs):
    row = fact(raw=raw, domain=domain, **kwargs)
    return replace(row, revision_id=source_revision_id(row, value=value, coverage_domain=domain))


def visible_raws(store, cutoff):
    with store.read_only_connection() as con:
        return [bytes(row[0]) for row in con.execute("""SELECT raw.raw_payload FROM source_receipts r
            JOIN source_receipt_visibility v USING(receipt_id)
            JOIN source_raw raw ON raw.raw_digest=json_extract(r.receipt_json,'$.raw_digest')
            WHERE v.available_at<=? ORDER BY r.rowid""", (cutoff.isoformat(timespec="microseconds"),))]


def test_raw_variants_share_one_semantic_revision_but_each_receipt_has_own_visibility(tmp_path):
    clock = Clock(NOW + timedelta(seconds=1))
    store = SourceAvailabilityStore(tmp_path / "raw.db", clock=clock)
    first = append(store, semantic())
    later_raw = b'{ "unrelated": 42, "count": 0 }\n'
    clock.now = NOW + timedelta(seconds=10)
    later = semantic(raw=later_raw, receipt_id="second", received_at=NOW + timedelta(seconds=8),
                     available_at=NOW + timedelta(seconds=8), expires_at=NOW + timedelta(days=10))
    assert later.revision_id == first.revision_id
    assert append(store, later, raw=later_raw) == first
    assert counts(store) == (2, 1, 2, 1)
    assert visible_raws(store, NOW + timedelta(seconds=6)) == [RAW]
    assert visible_raws(store, clock.now) == [RAW, later_raw]
    store.close()
    reader = SourceAvailabilityStore(store.path, read_only=True)
    result = reader.latest(identity(), decision_at=NOW + timedelta(hours=2))
    assert result.status == "stale" and result.value is None and result.recorded_value == 0
    assert result.availability == first


def test_same_receipt_cannot_change_raw_even_when_point_semantics_are_equal(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "collision.db", clock=Clock())
    append(store, semantic())
    with pytest.raises(ValueError, match="receipt_id collision"):
        append(store, semantic(raw=b' {"count":0}'), raw=b' {"count":0}')
    assert counts(store) == (1, 1, 1, 1)


@pytest.mark.parametrize("changes", [
    {"published_at": NOW - timedelta(seconds=1)}, {"computed_at": NOW - timedelta(seconds=1)},
    {"computation_admissibility": "partial"}, {"coverage_numerator": 1},
    {"exhaustive": False}, {"status": "invalid"},
    {"measurement_start": NOW - timedelta(minutes=6)}, {"historical_visibility": "pit_archive"},
])
def test_semantic_metadata_change_is_a_true_unordered_revision(tmp_path, changes):
    store = SourceAvailabilityStore(tmp_path / "metadata.db", clock=Clock())
    first = semantic()
    second = semantic(receipt_id="changed", **changes)
    assert first.revision_id != second.revision_id
    append(store, first)
    append(store, second)
    result = store.latest(identity(), decision_at=NOW)
    assert result.status == "unknown" and result.value is None


def test_legacy_aliases_keep_all_visible_proofs_without_rewriting_past_cutoffs(tmp_path):
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "aliases.db", clock=clock)
    first = append(store, fact(revision_id="old-raw-hash", receipt_id="old"), value=1)
    clock.now += timedelta(seconds=1)
    append(store, fact(revision_id="real-new", receipt_id="new", supersedes_revision_id="format-alias"), value=2)
    unresolved_cutoff = clock.now
    assert store.latest(identity(), decision_at=unresolved_cutoff).status == "unknown"
    clock.now += timedelta(seconds=1)
    other_raw = b'{"other-envelope":true}'
    alias = fact(raw=other_raw, revision_id="format-alias", receipt_id="alias",
                 received_at=clock.now, available_at=clock.now, expires_at=NOW + timedelta(days=30))
    assert append(store, alias, raw=other_raw, value=1) == first
    assert store.latest(identity(), decision_at=clock.now).value == 2
    assert store.latest(identity(), decision_at=unresolved_cutoff).status == "unknown"
    assert visible_raws(store, unresolved_cutoff) == [RAW, RAW]
    store.close()
    reader = SourceAvailabilityStore(store.path, read_only=True)
    assert reader.latest(identity(), decision_at=clock.now).value == 2
    assert reader.latest(identity(), decision_at=unresolved_cutoff).status == "unknown"


def test_failed_later_raw_seal_does_not_borrow_original_point_visibility(tmp_path):
    clock = Clock(NOW + timedelta(seconds=10))
    store = SourceAvailabilityStore(tmp_path / "no-backdate.db", clock=clock)
    first = append(store, semantic())
    clock.now = NOW + timedelta(seconds=5)
    new_raw = b' { "count": 0 } '
    row = semantic(raw=new_raw, receipt_id="later-raw", received_at=NOW + timedelta(seconds=4),
                   available_at=NOW + timedelta(seconds=4))
    with pytest.raises(ValueError, match="backdate"):
        append(store, row, raw=new_raw)
    assert store.latest(identity(), decision_at=NOW + timedelta(seconds=6)).value is None
    assert visible_raws(store, NOW + timedelta(seconds=20)) == [RAW]
    store.close()
    clock.now = NOW + timedelta(seconds=21)
    writer = SourceAvailabilityStore(store.path, clock=clock)
    assert append(writer, row, raw=new_raw) == first
    assert visible_raws(writer, NOW + timedelta(seconds=20)) == [RAW]
    assert visible_raws(writer, clock.now) == [RAW, new_raw]


def test_unsealed_equivalent_retry_keeps_original_expiry_and_requested_bound(tmp_path):
    clock = Clock(NOW)
    store = SourceAvailabilityStore(tmp_path / "retry.db", clock=clock)
    original = semantic(available_at=NOW + timedelta(seconds=10), expires_at=NOW + timedelta(seconds=12))
    with pytest.raises(ValueError, match="backdate"):
        append(store, original)
    clock.now = NOW + timedelta(seconds=6)
    early_retry = replace(original, available_at=NOW)
    with pytest.raises(ValueError, match="backdate"):
        append(store, early_retry)
    clock.now = NOW + timedelta(seconds=13)
    raw = b'{ "count": 0 }'
    later = semantic(raw=raw, receipt_id="new-receipt", received_at=clock.now, available_at=clock.now,
                     expires_at=NOW + timedelta(days=1))
    sealed = append(store, later, raw=raw)
    assert sealed.expires_at == original.expires_at and sealed.available_at == clock.now
    assert store.latest(identity(), decision_at=NOW + timedelta(seconds=11)).value is None
    assert store.latest(identity(), decision_at=clock.now).status == "stale"


def test_additive_projection_upgrade_and_old_read_only_schema_preserve_evidence(tmp_path):
    store = SourceAvailabilityStore(tmp_path / "legacy.db", clock=Clock())
    saved = append(store, fact(revision_id="legacy-raw-id"), value={"point": 1})
    with store._writer() as con:
        con.execute("DROP INDEX source_observation_time")
        con.execute("DROP INDEX source_equivalent_revision")
        con.execute("ALTER TABLE source_revisions DROP COLUMN observation_time")
        con.execute("ALTER TABLE source_revisions DROP COLUMN semantic_digest")
    before = store.path.read_bytes()
    reader = SourceAvailabilityStore(store.path, read_only=True)
    assert reader.latest(identity(), decision_at=NOW).value == {"point": 1}
    assert store.path.read_bytes() == before
    upgraded = SourceAvailabilityStore(store.path, clock=Clock(NOW + timedelta(seconds=2)))
    raw = b'{"same-point-new-envelope":1}'
    row = semantic(raw=raw, value={"point": 1}, receipt_id="upgraded", received_at=NOW + timedelta(seconds=1),
                   available_at=NOW + timedelta(seconds=1))
    assert append(upgraded, row, raw=raw, value={"point": 1}) == saved
    assert upgraded.latest(identity(), decision_at=NOW).availability == saved
    assert upgraded.latest(identity(), decision_at=NOW + timedelta(seconds=2)).availability == saved


def test_pending_legacy_equivalent_alias_cannot_extend_first_expiry(tmp_path):
    clock = Clock(NOW)
    store = SourceAvailabilityStore(tmp_path / "pending-legacy.db", clock=clock)
    old = fact(revision_id="legacy-id", available_at=NOW + timedelta(seconds=10),
               expires_at=NOW + timedelta(seconds=12))
    with pytest.raises(ValueError):
        append(store, old)
    store.close()
    clock.now = NOW + timedelta(seconds=13)
    store = SourceAvailabilityStore(store.path, clock=clock)
    raw = b'{ "count" : 0 }'
    new = semantic(raw=raw, receipt_id="alias", received_at=clock.now,
                   available_at=clock.now, expires_at=NOW + timedelta(days=30))
    saved = append(store, new, raw=raw)
    assert saved.expires_at == old.expires_at
    assert store.latest(identity(), decision_at=clock.now).status == "stale"


def test_equal_seal_time_keeps_first_visible_alias_not_first_inserted_revision(tmp_path):
    clock = Clock(NOW)
    store = SourceAvailabilityStore(tmp_path / "equal-seals.db", clock=clock)
    pending = fact(revision_id="inserted-first", available_at=NOW + timedelta(seconds=10),
                   expires_at=NOW + timedelta(seconds=20))
    with pytest.raises(ValueError, match="backdate"):
        append(store, pending)
    clock.now = NOW + timedelta(seconds=10)
    raw = b'{ "count": 0 }'
    alias = fact(raw=raw, revision_id="visible-first", receipt_id="visible-first",
                 received_at=NOW + timedelta(seconds=5), available_at=NOW + timedelta(seconds=5),
                 expires_at=NOW + timedelta(days=30))
    first_visible = append(store, alias, raw=raw)
    assert first_visible.revision_id == "visible-first"
    assert first_visible.expires_at == pending.expires_at
    assert append(store, pending) == first_visible
    reader = SourceAvailabilityStore(store.path, read_only=True)
    assert reader.latest(identity(), decision_at=clock.now).availability == first_visible
    assert reader.history(identity(), decision_at=clock.now)[0].availability == first_visible
    assert reader.latest(identity(), decision_at=NOW + timedelta(seconds=30)).status == "stale"


def test_pending_alias_expiry_cannot_enter_a_cutoff_before_its_original_time_bound(tmp_path):
    clock = Clock(NOW + timedelta(seconds=50))
    store = SourceAvailabilityStore(tmp_path / "future-pending.db", clock=clock)
    future = fact(revision_id="future-original", received_at=NOW + timedelta(seconds=100),
                  available_at=NOW + timedelta(seconds=100), expires_at=NOW + timedelta(seconds=200))
    with pytest.raises(ValueError, match="backdate"):
        append(store, future)
    clock.now = NOW + timedelta(seconds=10)
    alias = fact(revision_id="earlier-alias", receipt_id="earlier-alias", received_at=clock.now,
                 available_at=clock.now, expires_at=NOW + timedelta(seconds=20))
    with pytest.raises(ValueError, match="backdate"):
        append(store, alias)
    assert store.latest(identity(), decision_at=NOW + timedelta(seconds=30)).status == "missing"
    assert visible_raws(store, NOW + timedelta(seconds=99)) == []
    clock.now = NOW + timedelta(seconds=101)
    reopened = SourceAvailabilityStore(store.path, clock=clock)
    sealed = append(reopened, alias)
    assert sealed.expires_at == future.expires_at and sealed.available_at == clock.now
    assert reopened.latest(identity(), decision_at=NOW + timedelta(seconds=99)).status == "missing"


def test_later_receipt_seal_blocks_regression_even_when_revision_seal_is_older(tmp_path):
    clock = Clock(NOW + timedelta(seconds=10))
    store = SourceAvailabilityStore(tmp_path / "receipt-clock.db", clock=clock)
    first = append(store, semantic())
    clock.now = NOW + timedelta(seconds=20)
    alias = semantic(receipt_id="later", received_at=NOW, available_at=NOW)
    assert append(store, alias) == first
    clock.now = NOW + timedelta(seconds=15)
    changed = semantic(value=1, receipt_id="changed", supersedes_revision_id=first.revision_id)
    with pytest.raises(ValueError, match="backdate"):
        append(store, changed, value=1)
    assert store.latest(identity(), decision_at=NOW + timedelta(seconds=16)).value == 0
    clock.now = NOW + timedelta(seconds=21)
    append(store, changed, value=1)
    assert store.latest(identity(), decision_at=clock.now).value == 1
