"""Bounded source-query semantics; small temporary SQLite stores, no runtime I/O."""

import json
from datetime import timedelta

import pytest

from auto_trade.storage import source_availability as source_module
from auto_trade.storage.source_availability import SourceAvailabilityStore
from tests.auto_trade.storage.test_source_availability import Clock, NOW, append, fact, identity


@pytest.fixture
def source_store(tmp_path):
    clock = Clock(NOW)
    store = SourceAvailabilityStore(tmp_path / "source_queries.sqlite3", clock=clock)
    try:
        yield store, clock
    finally:
        store.close()


def _put(store, clock, group, event_seconds, value, *, series=None, revision="r1", supersedes=None):
    series = series if series is not None else identity()
    event = NOW + timedelta(seconds=event_seconds)
    raw = json.dumps({"group": group, "revision": revision, "value": value},
                     sort_keys=True, separators=(",", ":")).encode()
    metadata = fact(
        raw=raw, identity=series, observation_key=group, revision_id=revision,
        supersedes_revision_id=supersedes,
        receipt_id=f"{series.digest}:{group}:{revision}",
        measurement_start=event - timedelta(seconds=1), measurement_end=event,
        received_at=clock.now, available_at=clock.now, expires_at=None,
    )
    return append(store, metadata, raw=raw, value=value)


def _known_groups(store, clock):
    # Deliberately oppose insertion/lexical order and event chronology. The
    # newest group alone has more revision rows than the small group limit.
    _put(store, clock, "a-newest", -10, "payload:newest-old")
    _put(store, clock, "z-oldest", -40, "payload:oldest")
    _put(store, clock, "b-middle", -20, "payload:middle-old")
    _put(store, clock, "y-second", -30, "payload:second")
    _put(store, clock, "a-newest", -10, "payload:newest-middle", revision="r2", supersedes="r1")
    _put(store, clock, "b-middle", -20, "payload:middle", revision="r2", supersedes="r1")
    _put(store, clock, "a-newest", -10, "payload:newest", revision="r3", supersedes="r2")


@pytest.mark.parametrize("limit", [None, 2, 360])
def test_history_limits_observation_groups_and_returns_ascending_chronology(source_store, limit):
    store, clock = source_store
    _known_groups(store, clock)
    complete = store.history(identity(), decision_at=clock.now)
    assert [reading.value for reading in complete] == [
        "payload:oldest", "payload:second", "payload:middle", "payload:newest",
    ]
    retained = store.history(identity(), decision_at=clock.now, limit=limit)
    assert retained == (complete[-2:] if limit == 2 else complete)
    assert [reading.availability.measurement_end for reading in retained] == sorted(
        reading.availability.measurement_end for reading in retained
    )
    assert retained[-1].availability.revision_id == "r3"


def test_unknown_observation_counts_once_and_keeps_every_competing_revision(source_store):
    store, clock = source_store
    _put(store, clock, "old", -30, "payload:old")
    _put(store, clock, "middle", -20, "payload:middle")
    # Dropping the rival or taking the last row would invent a known latest fact.
    _put(store, clock, "new", -10, "payload:rival", revision="rival")
    _put(store, clock, "new", -10, "payload:ancestor")
    _put(store, clock, "new", -10, "payload:replacement", revision="r2", supersedes="r1")
    complete = store.history(identity(), decision_at=clock.now)
    assert len(complete) == 3
    assert complete[-1].status == "unknown"
    assert complete[-1].reason == "incomparable_maximal_revisions"
    assert complete[-1].availability is None and complete[-1].value is None
    assert store.history(identity(), decision_at=clock.now, limit=2) == complete[-2:]
    assert store.history(identity(), decision_at=clock.now, limit=1) == complete[-1:]
    assert store.history(identity(), decision_at=clock.now, limit=360) == complete
    assert store.latest(identity(), decision_at=clock.now) == complete[-1]


def test_later_receipt_of_older_event_does_not_win_latest_or_bounded_history(source_store):
    store, clock = source_store
    newest = _put(store, clock, "new-event", -10, "payload:newest")
    clock.now += timedelta(seconds=5)
    oldest = _put(store, clock, "late-old-event", -40, "payload:late-old")
    assert oldest.received_at > newest.received_at
    latest = store.latest(identity(), decision_at=clock.now)
    assert latest.availability == newest and latest.value == "payload:newest"
    assert store.history(identity(), decision_at=clock.now, limit=1) == (latest,)
    assert [reading.value for reading in store.history(identity(), decision_at=clock.now, limit=2)] == [
        "payload:late-old", "payload:newest",
    ]


def test_superseding_revision_moving_backward_cannot_win_by_group_upper_bound(source_store):
    store, clock = source_store
    _put(store, clock, "oldest", -40, "payload:oldest")
    competing = _put(store, clock, "competing", -10, "payload:competing")
    original = _put(store, clock, "corrected", -5, "payload:original")
    assert store.latest(identity(), decision_at=NOW).availability == original
    clock.now += timedelta(seconds=1)
    corrected = _put(store, clock, "corrected", -20, "payload:corrected",
                     revision="r2", supersedes="r1")
    # MAX(event time) of the corrected group is still -5, but its selected
    # revision is -20. A descending-index probe must continue to the -10 group.
    latest = store.latest(identity(), decision_at=clock.now)
    assert latest.availability == competing and latest.value == "payload:competing"
    assert store.history(identity(), decision_at=clock.now, limit=1) == (latest,)
    retained = store.history(identity(), decision_at=clock.now, limit=2)
    assert [reading.availability for reading in retained] == [corrected, competing]
    assert [reading.value for reading in retained] == ["payload:corrected", "payload:competing"]
    assert store.latest(identity(), decision_at=NOW).availability == original
    assert store.history(identity(), decision_at=NOW, limit=1)[0].availability == original


def test_equal_latest_event_times_in_distinct_groups_remain_unknown(source_store):
    store, clock = source_store
    _put(store, clock, "old", -30, "payload:old")
    left = _put(store, clock, "left", -10, "payload:left")
    right = _put(store, clock, "right", -10, "payload:right")
    latest = store.latest(identity(), decision_at=clock.now)
    assert (latest.status, latest.reason) == ("unknown", "incomparable_observation_coordinates")
    assert latest.availability is None and latest.value is None
    retained = store.history(identity(), decision_at=clock.now, limit=2)
    assert {reading.availability for reading in retained} == {left, right}
    assert len(retained) == 2
    # Filters must retain a matching series even when no revision can be chosen.
    assert store.catalog(decision_at=clock.now, asset="BTC", metric="netflow") == (latest,)


def test_future_visibility_is_excluded_before_group_limiting_and_series_filtering(source_store):
    store, clock = source_store
    visible = _put(store, clock, "visible", -20, "payload:visible")
    clock.now += timedelta(seconds=20)
    future = _put(store, clock, "future-receipt", -1, "payload:future")
    other = identity(asset="ETH", chain="ethereum", unit="ETH")
    _put(store, clock, "future-series", -1, "payload:future-series", series=other)
    cutoff = NOW + timedelta(seconds=10)
    assert future.measurement_end < cutoff < future.available_at
    latest = store.latest(identity(), decision_at=cutoff)
    assert latest.availability == visible
    assert store.history(identity(), decision_at=cutoff, limit=2) == (latest,)
    assert store.history(identity(), decision_at=cutoff, limit=360) == (latest,)
    assert store.catalog(decision_at=cutoff) == (latest,)
    assert store.catalog(decision_at=cutoff, asset="ETH") == ()
    assert store.catalog(decision_at=cutoff, asset="BTC", metric="netflow") == (latest,)
    assert store.latest(identity(), decision_at=future.available_at).availability == future
    assert [reading.value for reading in store.history(identity(), decision_at=clock.now, limit=2)] == [
        "payload:visible", "payload:future",
    ]


def test_catalog_asset_metric_filters_intersect_without_collapsing_distinct_series(source_store):
    store, clock = source_store
    btc_flow = identity()
    btc_other_flow = identity(provider="other-fixture", period="1h", query_definition_digest="query-2")
    btc_reserve = identity(metric="reserve")
    eth_flow = identity(asset="ETH", chain="ethereum", unit="ETH")
    eth_reserve = identity(asset="ETH", chain="ethereum", unit="ETH", metric="reserve")
    series = (btc_flow, btc_other_flow, btc_reserve, eth_flow, eth_reserve)
    _put(store, clock, "old", -30, "payload:old", series=btc_flow)
    for index, metric_identity in enumerate(series):
        _put(store, clock, "shared-observation-key", -10, index, series=metric_identity)
    expected_values = {item.digest: index for index, item in enumerate(series)}
    for filters, selected in (
        ({}, series),
        ({"asset": None, "metric": None}, series),
        ({"asset": "BTC"}, (btc_flow, btc_other_flow, btc_reserve)),
        ({"metric": "netflow"}, (btc_flow, btc_other_flow, eth_flow)),
        ({"asset": "BTC", "metric": "netflow"}, (btc_flow, btc_other_flow)),
        ({"asset": "ETH", "metric": "reserve"}, (eth_reserve,)),
        ({"asset": "SOL"}, ()),
        ({"metric": "absent"}, ()),
        ({"asset": "BTC' OR 1=1 --", "metric": "netflow"}, ()),
    ):
        readings = store.catalog(decision_at=clock.now, **filters)
        assert isinstance(readings, tuple)
        assert {reading.availability.identity.digest: reading.value for reading in readings} == {
            item.digest: expected_values[item.digest] for item in selected
        }


def _record_value_decodes(monkeypatch):
    decoded = []
    real_loads = source_module.json.loads

    def loads(document, *args, **kwargs):
        result = real_loads(document, *args, **kwargs)
        if isinstance(result, str) and result.startswith("payload:"):
            decoded.append(result)
        return result

    monkeypatch.setattr(source_module.json, "loads", loads)
    return decoded


def test_latest_decodes_only_selected_value_not_older_or_superseded_values(source_store, monkeypatch):
    store, clock = source_store
    _known_groups(store, clock)
    decoded = _record_value_decodes(monkeypatch)
    latest = store.latest(identity(), decision_at=clock.now)
    assert latest.value == "payload:newest"
    assert decoded == ["payload:newest"]


def test_limited_history_decodes_only_retained_selected_values(source_store, monkeypatch):
    store, clock = source_store
    _known_groups(store, clock)
    decoded = _record_value_decodes(monkeypatch)
    retained = store.history(identity(), decision_at=clock.now, limit=2)
    assert [reading.value for reading in retained] == ["payload:middle", "payload:newest"]
    assert sorted(decoded) == ["payload:middle", "payload:newest"]


def test_latest_backward_revision_selection_does_not_load_rejected_group_values(source_store, monkeypatch):
    store, clock = source_store
    _put(store, clock, "competing", -10, "payload:competing")
    _put(store, clock, "corrected", -5, "payload:original")
    _put(store, clock, "corrected", -20, "payload:corrected", revision="r2", supersedes="r1")
    decoded = _record_value_decodes(monkeypatch)
    assert store.latest(identity(), decision_at=clock.now).value == "payload:competing"
    assert decoded == ["payload:competing"]
