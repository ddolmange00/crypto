"""42i-h flow-observation history store: point-in-time append, idempotency, bucket dedup, prune.

Locks the durable producer contract the manage-tick reader depends on: one point-in-time row per
scan tick keyed at the coherent watermark, idempotent on ``(symbol, observed_at)`` (crash-replay
no-op), windowed reads that ceiling on ``observed_at`` (no lookahead) and dedup taker/funding to their
distinct source buckets, and retention that deletes only rows older than the rolling-window floor.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import sqlite3

import pytest

from auto_trade.infra.flow_observations import SqliteFlowObservationStore

T = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)


def _store(tmp_path) -> SqliteFlowObservationStore:
    return SqliteFlowObservationStore(tmp_path / "obs.sqlite3")


def test_record_is_point_in_time_and_idempotent(tmp_path) -> None:
    store = _store(tmp_path)
    source_time = T - timedelta(seconds=7)
    # symbol is normalized to upper, so "btcusdt" and "BTCUSDT" are one row.
    assert store.record(
        "btcusdt",
        T,
        open_interest=1000.0,
        open_interest_event_time=source_time,
        mark_price=64000.0,
    ) is True
    assert store.record(
        "BTCUSDT",
        T,
        open_interest=1000.0,
        open_interest_event_time=source_time,
        mark_price=64000.0,
    ) is False
    rows = store.oi_price_samples("BTCUSDT", T - timedelta(hours=1), T + timedelta(hours=1))
    # observed_at stored as the exact watermark epoch (point-in-time).
    assert rows == [(T.timestamp(), 1000.0, 64000.0)]
    window = store.read_window_snapshot(
        "BTCUSDT",
        oi_since=T - timedelta(hours=1),
        taker_since=T - timedelta(hours=1),
        funding_since=T - timedelta(days=1),
        as_of=T,
    )
    assert window.oi == ((source_time.timestamp(), 1000.0),)
    assert window.mark == ((T.timestamp(), 64000.0),)


def test_append_only_across_watermarks_is_ascending(tmp_path) -> None:
    store = _store(tmp_path)
    store.record("BTCUSDT", T, mark_price=100.0)
    store.record("BTCUSDT", T + timedelta(seconds=30), mark_price=101.0)
    rows = store.oi_price_samples("BTCUSDT", T - timedelta(hours=1), T + timedelta(hours=1))
    assert [epoch for epoch, _, _ in rows] == [
        T.timestamp(),
        (T + timedelta(seconds=30)).timestamp(),
    ]


def test_oi_price_window_ceilings_on_as_of_no_lookahead(tmp_path) -> None:
    store = _store(tmp_path)
    store.record("BTCUSDT", T, mark_price=100.0)
    store.record("BTCUSDT", T + timedelta(seconds=60), mark_price=999.0)  # future vs as_of == T
    rows = store.oi_price_samples("BTCUSDT", T - timedelta(hours=1), T)
    assert rows == [(T.timestamp(), None, 100.0)]  # the later observation is excluded


def test_mark_samples_use_available_at_as_the_pit_coordinate(tmp_path) -> None:
    store = _store(tmp_path)
    first_available = T + timedelta(seconds=5)
    late_available = T + timedelta(minutes=2)
    store.record("BTCUSDT", T, mark_price=100.0, available_at=first_available)
    # Old coherent watermark, learned only after the query ceiling: this must stay invisible.
    store.record(
        "BTCUSDT",
        T + timedelta(seconds=30),
        mark_price=101.0,
        available_at=late_available,
    )

    rows = store.mark_samples_known_between(
        "BTCUSDT", T - timedelta(minutes=1), T + timedelta(minutes=1)
    )

    assert rows == [(first_available, 100.0)]


def test_taker_dedup_by_5m_bucket(tmp_path) -> None:
    store = _store(tmp_path)
    bucket_a = T - timedelta(minutes=5)
    # three ~30s scan ticks observe the SAME completed 5m taker bucket (event_time is the 5m boundary).
    for i in range(3):
        store.record(
            "BTCUSDT", T + timedelta(seconds=30 * i), taker_ratio=0.8, taker_event_time=bucket_a
        )
    bucket_b = T + timedelta(minutes=5)
    store.record("BTCUSDT", T + timedelta(minutes=6), taker_ratio=1.2, taker_event_time=bucket_b)
    taker = store.taker_buckets("BTCUSDT", T - timedelta(days=1), T + timedelta(days=1))
    # 2 distinct 5m buckets, not the 4 stored rows.
    assert taker == [(bucket_a.timestamp(), 0.8), (bucket_b.timestamp(), 1.2)]


def test_funding_dedup_by_8h_settlement_grid_takes_latest_representative(tmp_path) -> None:
    store = _store(tmp_path)
    # two dense reads in the SAME 8h window (T=12:00 UTC -> [08:00,16:00)); funding rides a continuous
    # event_time, so the LATER observation (0.015) represents that settlement window.
    store.record("BTCUSDT", T, funding_rate=0.010, funding_event_time=T)
    store.record(
        "BTCUSDT",
        T + timedelta(minutes=30),
        funding_rate=0.015,
        funding_event_time=T + timedelta(minutes=30),
    )
    # a distinct earlier 8h window (T-9h = 03:00 UTC -> [00:00,08:00)).
    earlier = T - timedelta(hours=9)
    store.record("BTCUSDT", earlier, funding_rate=0.02, funding_event_time=earlier)

    funding = store.funding_settlements("BTCUSDT", T - timedelta(days=30), T + timedelta(days=1))
    grid_earlier = math.floor(earlier.timestamp() / 28800) * 28800
    grid_current = math.floor(T.timestamp() / 28800) * 28800
    # two distinct settlement windows (ascending); the T window's representative is the latest (0.015).
    assert funding == [(float(grid_earlier), 0.02), (float(grid_current), 0.015)]


def test_value_without_event_time_is_not_a_flow_sample(tmp_path) -> None:
    store = _store(tmp_path)
    # a taker/funding value with no event_time cannot be deduped, so it is stored NULL/NULL.
    store.record(
        "BTCUSDT",
        T,
        open_interest=1000.0,
        taker_ratio=0.9,
        taker_event_time=None,
    )
    assert store.taker_buckets("BTCUSDT", T - timedelta(days=1), T + timedelta(days=1)) == []
    snapshot = store.read_window_snapshot(
        "BTCUSDT",
        oi_since=T - timedelta(days=1),
        taker_since=T - timedelta(days=1),
        funding_since=T - timedelta(days=1),
        as_of=T,
    )
    assert snapshot.oi == ()


def test_non_finite_values_are_dropped_to_null(tmp_path) -> None:
    store = _store(tmp_path)
    store.record("BTCUSDT", T, open_interest=float("nan"), mark_price=float("inf"))
    rows = store.oi_price_samples("BTCUSDT", T - timedelta(hours=1), T + timedelta(hours=1))
    assert rows == [(T.timestamp(), None, None)]


def test_prune_deletes_only_older_than_cutoff(tmp_path) -> None:
    store = _store(tmp_path)
    store.record("BTCUSDT", T - timedelta(seconds=100), mark_price=100.0)
    store.record("BTCUSDT", T, mark_price=101.0)
    assert store.prune(T - timedelta(seconds=50)) == 1
    rows = store.oi_price_samples("BTCUSDT", T - timedelta(hours=1), T + timedelta(hours=1))
    assert rows == [(T.timestamp(), None, 101.0)]


def test_maybe_prune_is_rate_limited(tmp_path) -> None:
    store = _store(tmp_path)
    store.record("BTCUSDT", T - timedelta(seconds=100), mark_price=100.0)
    assert store.maybe_prune(T, now_monotonic=1000.0, min_interval_seconds=3600.0) is True
    assert store.maybe_prune(T, now_monotonic=1010.0, min_interval_seconds=3600.0) is False
    assert store.maybe_prune(T, now_monotonic=4601.0, min_interval_seconds=3600.0) is True


def test_record_rejects_naive_datetime(tmp_path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError):
        store.record("BTCUSDT", datetime(2026, 7, 19, 12, 0), mark_price=100.0)


@pytest.mark.parametrize(
    ("value_key", "time_key"),
    (
        ("open_interest", "open_interest_event_time"),
        ("taker_ratio", "taker_event_time"),
        ("funding_rate", "funding_event_time"),
    ),
)
def test_record_rejects_flow_event_beyond_availability(tmp_path, value_key, time_key) -> None:
    store = _store(tmp_path)
    kwargs = {value_key: 0.8, time_key: T + timedelta(minutes=1)}
    with pytest.raises(ValueError, match="future-skew boundary"):
        store.record("BTCUSDT", T, available_at=T, **kwargs)


def test_bucket_reads_enforce_source_event_window_for_legacy_corruption(tmp_path) -> None:
    path = tmp_path / "obs.sqlite3"
    store = SqliteFlowObservationStore(path)
    since = T - timedelta(hours=1)
    with sqlite3.connect(path) as connection:
        connection.executemany(
            """
            INSERT INTO flow_observations (
                symbol, observed_at, taker_ratio, taker_event_time,
                funding_rate, funding_event_time, available_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (
                    "BTCUSDT", T.timestamp(), 0.8, (T + timedelta(hours=1)).timestamp(),
                    None, None, T.timestamp(),
                ),
                (
                    "BTCUSDT", (T - timedelta(minutes=1)).timestamp(), 0.7,
                    (since - timedelta(minutes=1)).timestamp(), None, None,
                    (T - timedelta(minutes=1)).timestamp(),
                ),
                (
                    "BTCUSDT", (T - timedelta(minutes=2)).timestamp(), None, None, 0.01,
                    (T + timedelta(hours=8)).timestamp(), (T - timedelta(minutes=2)).timestamp(),
                ),
                (
                    "BTCUSDT", (T - timedelta(minutes=3)).timestamp(), None, None, 0.02,
                    (since - timedelta(minutes=1)).timestamp(),
                    (T - timedelta(minutes=3)).timestamp(),
                ),
            ),
        )
    snapshot = store.read_window_snapshot(
        "BTCUSDT", oi_since=since, taker_since=since, funding_since=since, as_of=T
    )
    assert snapshot.taker == ()
    assert snapshot.funding == ()
    assert store.taker_buckets("BTCUSDT", since, T) == []
    assert store.funding_settlements("BTCUSDT", since, T) == []


def test_late_insert_is_not_backdated_into_an_earlier_pit_read(tmp_path) -> None:
    store = _store(tmp_path)
    available_at = T + timedelta(minutes=2)
    store.record("BTCUSDT", T, mark_price=100.0, available_at=available_at)
    early = store.read_window_snapshot(
        "BTCUSDT",
        oi_since=T - timedelta(hours=1),
        taker_since=T - timedelta(hours=1),
        funding_since=T - timedelta(days=1),
        as_of=T + timedelta(minutes=1),
    )
    assert early.oi == () and early.mark == ()
    visible = store.read_window_snapshot(
        "BTCUSDT",
        oi_since=T - timedelta(hours=1),
        taker_since=T - timedelta(hours=1),
        funding_since=T - timedelta(days=1),
        as_of=available_at,
    )
    assert visible.oi == ()
    assert visible.mark == ((T.timestamp(), 100.0),)
    assert visible.mark_available_at == available_at.timestamp()


def test_legacy_row_with_unknown_availability_stays_excluded(tmp_path) -> None:
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE flow_observations (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                observed_at REAL NOT NULL,
                open_interest REAL,
                mark_price REAL,
                taker_ratio REAL,
                taker_event_time REAL,
                funding_rate REAL,
                funding_event_time REAL,
                UNIQUE (symbol, observed_at)
            )
            """
        )
        connection.execute(
            "INSERT INTO flow_observations (symbol, observed_at, mark_price) VALUES (?, ?, ?)",
            ("BTCUSDT", T.timestamp(), 100.0),
        )
    store = SqliteFlowObservationStore(path)
    assert store.oi_price_samples(
        "BTCUSDT", T - timedelta(minutes=1), T + timedelta(minutes=1)
    ) == []


def test_legacy_oi_is_not_backfilled_with_the_scan_watermark(tmp_path) -> None:
    path = tmp_path / "legacy-oi.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE flow_observations (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                observed_at REAL NOT NULL,
                open_interest REAL,
                mark_price REAL,
                taker_ratio REAL,
                taker_event_time REAL,
                funding_rate REAL,
                funding_event_time REAL,
                available_at REAL,
                UNIQUE (symbol, observed_at)
            )
            """
        )
        connection.execute(
            "INSERT INTO flow_observations "
            "(symbol, observed_at, open_interest, available_at) VALUES (?, ?, ?, ?)",
            ("BTCUSDT", T.timestamp(), 1000.0, T.timestamp()),
        )
    store = SqliteFlowObservationStore(path)
    snapshot = store.read_window_snapshot(
        "BTCUSDT",
        oi_since=T - timedelta(minutes=1),
        taker_since=T - timedelta(minutes=1),
        funding_since=T - timedelta(days=1),
        as_of=T,
    )
    assert snapshot.oi == ()
    with sqlite3.connect(path) as connection:
        value = connection.execute(
            "SELECT open_interest_event_time FROM flow_observations"
        ).fetchone()[0]
    assert value is None



@pytest.mark.parametrize("with_prior", [False, True])
@pytest.mark.parametrize("source_offset_us", [-1, 0, 1, 500000])
def test_funding_source_cutoff_precedes_latest_group_selection(tmp_path, with_prior, source_offset_us):
    store = _store(tmp_path)
    prior = T - timedelta(seconds=1)
    if with_prior:
        store.record("BTCUSDT", prior, funding_rate=0.01, funding_event_time=prior)
    event = T + timedelta(microseconds=source_offset_us)
    # The write-side health tolerance still permits the tiny source-clock lead.
    assert store.record("BTCUSDT", T, funding_rate=0.5, funding_event_time=event, available_at=T)
    window = store.read_window_snapshot("BTCUSDT", oi_since=T-timedelta(days=30),
        taker_since=T-timedelta(days=30), funding_since=T-timedelta(days=30), as_of=T)
    grid = float(math.floor(T.timestamp() / 28800) * 28800)
    expected = [(grid, 0.5)] if source_offset_us <= 0 else ([(grid, 0.01)] if with_prior else [])
    assert list(window.funding) == expected
    assert store.funding_settlements("BTCUSDT", T-timedelta(days=30), T) == expected
    expected_clock = event if source_offset_us <= 0 else (prior if with_prior else None)
    assert window.funding_current_event_time == (expected_clock.timestamp() if expected_clock else None)
    assert window.funding_available_at == (T.timestamp() if source_offset_us <= 0 else
                                         prior.timestamp() if with_prior else None)
    if source_offset_us > 0:
        # Inclusive source boundary, same retained row, no recollection/rewrite.
        later = store.read_window_snapshot("BTCUSDT", oi_since=T-timedelta(days=30),
            taker_since=T-timedelta(days=30), funding_since=T-timedelta(days=30), as_of=event)
        assert later.funding == ((grid, 0.5),)
        assert later.funding_current_event_time == event.timestamp()
    store.close()


@pytest.mark.parametrize("reopen", [False, True])
def test_funding_source_and_availability_ceilings_survive_reopen(tmp_path, reopen):
    path = tmp_path / "funding.sqlite3"
    store = SqliteFlowObservationStore(path)
    prior = T - timedelta(seconds=1)
    store.record("BTCUSDT", prior, funding_rate=0.01, funding_event_time=prior)
    visible = T + timedelta(seconds=0.5)
    store.record("BTCUSDT", T, funding_rate=0.5, funding_event_time=T, available_at=visible)
    if reopen:
        store.close()
        store = SqliteFlowObservationStore(path)
    grid = float(math.floor(T.timestamp() / 28800) * 28800)
    for as_of, expected in [(T, 0.01), (visible, 0.5)]:
        window = store.read_window_snapshot("BTCUSDT", oi_since=T-timedelta(days=30),
            taker_since=T-timedelta(days=30), funding_since=T-timedelta(days=30), as_of=as_of)
        assert window.funding == ((grid, expected),)
        assert store.funding_settlements("BTCUSDT", T-timedelta(days=30), as_of) == [(grid, expected)]
    store.close()



@pytest.mark.parametrize("hour", [0, 8, 16])
@pytest.mark.parametrize("with_prior", [False, True])
def test_funding_eight_hour_rollover_does_not_create_future_grid(tmp_path, hour, with_prior):
    store = _store(tmp_path)
    boundary = T.replace(hour=hour)
    cutoff = boundary - timedelta(microseconds=1)
    prior = boundary - timedelta(seconds=1)
    if with_prior:
        store.record("BTCUSDT", prior, funding_rate=0.01, funding_event_time=prior)
    store.record("BTCUSDT", cutoff, funding_rate=0.5, funding_event_time=boundary, available_at=cutoff)
    since = boundary-timedelta(days=30)
    old_grid = float(math.floor(prior.timestamp()/28800)*28800)
    expected = [(old_grid, 0.01)] if with_prior else []
    assert store.funding_settlements("BTCUSDT", since, cutoff) == expected
    window = store.read_window_snapshot("BTCUSDT", oi_since=since, taker_since=since,
        funding_since=since, as_of=cutoff)
    assert list(window.funding) == expected
    assert store.funding_settlements("BTCUSDT", since, boundary) == expected + [(boundary.timestamp(), 0.5)]
    store.close()
