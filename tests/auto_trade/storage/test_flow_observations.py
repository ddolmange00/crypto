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

from auto_trade.storage.flow_observations import SqliteFlowObservationStore
from auto_trade.market_data.models import LiquidationPrint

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


# ── U4 청산 프린트 평면 ────────────────────────────────────────────────────────────────────────
#
# 인메모리 1분 버킷은 캐스케이드를 **판정**하기에 충분하고 **연구**하기엔 아무 것도 남기지 않는다
# (가격 좌표가 프로세스와 함께 사라진다). 아래는 그 내구 평면의 계약이다.


def _print(
    *,
    event_time_ms: int,
    side: str = "SELL",
    price: float = 64000.0,
    quantity: float = 0.5,
    received_at: datetime = T,
    digest: str = "d0",
    status: str | None = "FILLED",
) -> LiquidationPrint:
    return LiquidationPrint(
        symbol="BTCUSDT",
        event_time_ms=event_time_ms,
        received_at=received_at,
        side=side,
        price=price,
        quantity=quantity,
        payload_digest=digest,
        order_status=status,
    )


def test_liquidation_print_carries_notional_and_names_the_liquidated_side() -> None:
    sell = _print(event_time_ms=int(T.timestamp() * 1000))
    buy = _print(event_time_ms=int(T.timestamp() * 1000), side="BUY")
    assert sell.notional_usdt == pytest.approx(64000.0 * 0.5)
    # A SELL force-order closes a LONG position; the mirror for BUY.
    assert sell.liquidated_side == "long"
    assert buy.liquidated_side == "short"
    assert sell.event_time == datetime.fromtimestamp(sell.event_time_ms / 1000, tz=timezone.utc)


def test_liquidation_prints_dedup_on_the_source_message_identity(tmp_path) -> None:
    """Identity = the five coordinates AND the body digest (A3 #4 corrected this contract).

    The first shape keyed only the five coordinates, so a redelivery with a different BODY was
    discarded as a duplicate — and so was a genuinely different message that happened to agree on
    them. Content decides: the same body is one message however often it arrives, a different body
    is a different message whose economic relationship to the first this plane does not judge.
    """
    store = _store(tmp_path)
    stamp = int(T.timestamp() * 1000)
    assert store.record_liquidation_prints([_print(event_time_ms=stamp)], available_at=T) == 1
    same_body_again = _print(event_time_ms=stamp, received_at=T + timedelta(seconds=5))
    assert store.record_liquidation_prints(
        [same_body_again], available_at=T + timedelta(seconds=5)
    ) == 0
    other_body = _print(event_time_ms=stamp, digest="d1", received_at=T + timedelta(seconds=5))
    assert store.record_liquidation_prints(
        [other_body], available_at=T + timedelta(seconds=5)
    ) == 1
    rows = store.liquidation_prints(
        "BTCUSDT", since=T - timedelta(minutes=5), until=T + timedelta(minutes=5),
        decision_at=T + timedelta(minutes=5),
    )
    assert sorted(row.payload_digest for row in rows) == ["d0", "d1"]


def test_a_distinct_print_in_the_same_minute_is_kept(tmp_path) -> None:
    store = _store(tmp_path)
    stamp = int(T.timestamp() * 1000)
    assert store.record_liquidation_prints(
        [
            _print(event_time_ms=stamp, price=64000.0, digest="a"),
            _print(event_time_ms=stamp, price=63990.0, digest="b"),
            _print(event_time_ms=stamp, side="BUY", price=64000.0, digest="c"),
        ],
        available_at=T,
    ) == 3
    rows = store.liquidation_prints(
        "BTCUSDT", since=T - timedelta(minutes=1), until=T + timedelta(minutes=1), decision_at=T,
    )
    assert len(rows) == 3
    assert {row.price for row in rows} == {64000.0, 63990.0}


def test_a_print_written_after_the_decision_instant_is_invisible(tmp_path) -> None:
    path = tmp_path / "obs.sqlite3"
    store = SqliteFlowObservationStore(path)
    stamp = int((T - timedelta(minutes=1)).timestamp() * 1000)
    late = T + timedelta(seconds=30)
    store.record_liquidation_prints(
        [_print(event_time_ms=stamp, received_at=late)], available_at=late
    )
    store.close()
    # Reopen: the row is committed, but a decision taken BEFORE the write could not know it.
    reopened = SqliteFlowObservationStore(path)
    window = dict(since=T - timedelta(minutes=5), until=T + timedelta(minutes=5))
    assert reopened.liquidation_prints("BTCUSDT", decision_at=T, **window) == []
    assert len(reopened.liquidation_prints("BTCUSDT", decision_at=late, **window)) == 1


def test_a_print_from_the_future_of_its_own_write_is_refused(tmp_path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError):
        store.record_liquidation_prints(
            [_print(event_time_ms=int(T.timestamp() * 1000), received_at=T + timedelta(hours=1))],
            available_at=T,
        )


def test_the_market_window_bounds_prints_independently_of_the_knowledge_cut(tmp_path) -> None:
    store = _store(tmp_path)
    old = int((T - timedelta(hours=2)).timestamp() * 1000)
    recent = int((T - timedelta(minutes=1)).timestamp() * 1000)
    store.record_liquidation_prints(
        [_print(event_time_ms=old, digest="old"), _print(event_time_ms=recent, digest="new")],
        available_at=T,
    )
    rows = store.liquidation_prints(
        "BTCUSDT", since=T - timedelta(minutes=10), until=T, decision_at=T,
    )
    assert [row.payload_digest for row in rows] == ["new"]


def test_prints_are_pruned_on_the_shared_retention_floor(tmp_path) -> None:
    store = _store(tmp_path)
    store.record_liquidation_prints(
        [
            _print(event_time_ms=int((T - timedelta(days=2)).timestamp() * 1000), digest="old"),
            _print(event_time_ms=int(T.timestamp() * 1000), digest="new"),
        ],
        available_at=T,
    )
    store.prune(T - timedelta(days=1))
    rows = store.liquidation_prints(
        "BTCUSDT", since=T - timedelta(days=5), until=T + timedelta(days=1), decision_at=T,
    )
    assert [row.payload_digest for row in rows] == ["new"]


def test_the_estimated_funding_series_is_not_collapsed_onto_the_settlement_grid(tmp_path) -> None:
    store = _store(tmp_path)
    # Four premiumIndex snapshots inside ONE 8h settlement window, each a distinct source instant.
    for index in range(4):
        moment = T + timedelta(minutes=30 * index)
        store.record(
            "BTCUSDT",
            moment,
            funding_rate=0.0001 * (index + 1),
            funding_event_time=moment,
            available_at=moment,
        )
    as_of = T + timedelta(hours=3)
    estimated = store.funding_snapshot_samples("BTCUSDT", T - timedelta(hours=1), as_of)
    settled = store.funding_settlements("BTCUSDT", T - timedelta(hours=1), as_of)
    # The grid view keeps ONE representative for the window; the estimate keeps every observation,
    # which is precisely the intra-window drift a velocity is meant to measure.
    assert len(estimated) == 4
    assert len(settled) == 1


# ══════════════════════════════════════════════════════════════════════════════════════════════
# A3 독립검수(astra xhigh) findings — 청산 평면
# ══════════════════════════════════════════════════════════════════════════════════════════════


def test_distinct_source_messages_are_all_preserved(tmp_path) -> None:
    """A3 #4 repro: same five coordinates, different body digest and order status.

    ``UNIQUE(symbol, event_time_ms, side, price, quantity)`` stored 1 of 2 and threw the other body
    away permanently. The five coordinates prove the two messages are DIFFERENT; they do not prove
    whether they are one economic fill reported twice. Preservation and economic dedup are separate
    judgments, and only the first is safe to make at write time.
    """
    store = _store(tmp_path)
    stamp = int(T.timestamp() * 1000)
    assert store.record_liquidation_prints(
        [
            _print(event_time_ms=stamp, digest="body-a", status="PARTIALLY_FILLED"),
            _print(event_time_ms=stamp, digest="body-b", status="FILLED"),
        ],
        available_at=T,
    ) == 2
    rows = store.liquidation_prints(
        "BTCUSDT", since=T - timedelta(minutes=1), until=T + timedelta(minutes=1), decision_at=T,
    )
    assert [row.payload_digest for row in rows] == ["body-a", "body-b"]
    assert {row.order_status for row in rows} == {"PARTIALLY_FILLED", "FILLED"}


def test_the_same_body_redelivered_is_still_one_row(tmp_path) -> None:
    """The control: identical CONTENT (same digest) is one source message however often it lands."""
    store = _store(tmp_path)
    stamp = int(T.timestamp() * 1000)
    assert store.record_liquidation_prints([_print(event_time_ms=stamp)], available_at=T) == 1
    assert store.record_liquidation_prints(
        [_print(event_time_ms=stamp, received_at=T + timedelta(seconds=5))],
        available_at=T + timedelta(seconds=5),
    ) == 0
    assert len(store.liquidation_prints(
        "BTCUSDT", since=T - timedelta(minutes=1), until=T + timedelta(minutes=1),
        decision_at=T + timedelta(seconds=5),
    )) == 1


def test_a_legacy_narrow_uniqueness_is_widened_without_losing_rows(tmp_path) -> None:
    """An existing store must gain the wider identity on open, keeping every row it already had."""
    path = tmp_path / "obs.sqlite3"
    store = SqliteFlowObservationStore(path)
    stamp = int(T.timestamp() * 1000)
    store.record_liquidation_prints([_print(event_time_ms=stamp, digest="legacy")], available_at=T)
    store.close()
    # Rebuild the pre-A3 narrow constraint underneath the store.
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            ALTER TABLE liquidation_prints_v1 RENAME TO liquidation_prints_old;
            CREATE TABLE liquidation_prints_v1 (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
                event_time_ms INTEGER NOT NULL, received_at REAL NOT NULL,
                available_at REAL NOT NULL, side TEXT NOT NULL, price REAL NOT NULL,
                quantity REAL NOT NULL, notional_usdt REAL NOT NULL, order_status TEXT,
                payload_digest TEXT NOT NULL, schema_version INTEGER NOT NULL,
                UNIQUE (symbol, event_time_ms, side, price, quantity)
            );
            INSERT INTO liquidation_prints_v1 SELECT * FROM liquidation_prints_old;
            DROP TABLE liquidation_prints_old;
            """
        )
    reopened = SqliteFlowObservationStore(path)
    try:
        assert reopened.record_liquidation_prints(
            [_print(event_time_ms=stamp, digest="second-body", status="FILLED")], available_at=T,
        ) == 1
        rows = reopened.liquidation_prints(
            "BTCUSDT", since=T - timedelta(minutes=1), until=T + timedelta(minutes=1),
            decision_at=T,
        )
        assert sorted(row.payload_digest for row in rows) == ["legacy", "second-body"]
    finally:
        reopened.close()


def test_a_receipt_from_after_the_cutoff_is_invisible(tmp_path) -> None:
    """A3 #10 repro: ``available_at=T`` with ``received_at=T+1s`` was returned at cutoff ``T``.

    The writer tolerates a receipt slightly ahead of the commit (clock skew), but the reader bounded
    only the commit clock — so a decision at ``T`` could read a frame the process had not yet
    received. Both clocks are bounded now.
    """
    store = _store(tmp_path)
    stamp = int((T - timedelta(minutes=1)).timestamp() * 1000)
    store.record_liquidation_prints(
        [_print(event_time_ms=stamp, received_at=T + timedelta(seconds=1))], available_at=T,
    )
    window = dict(since=T - timedelta(minutes=5), until=T + timedelta(minutes=5))
    assert store.liquidation_prints("BTCUSDT", decision_at=T, **window) == []
    assert len(store.liquidation_prints(
        "BTCUSDT", decision_at=T + timedelta(seconds=1), **window
    )) == 1
