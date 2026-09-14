"""GEX observation store: idempotency, lookahead ceiling, DEAD-row audit trail, retention."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.gex_observations import (
    SqliteGexObservationStore,
    utc_from_epoch,
)


NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)


def _store(tmp_path) -> SqliteGexObservationStore:
    return SqliteGexObservationStore(tmp_path / "gex.sqlite3")


def _record(store, *, at=NOW, currency="BTC", **overrides) -> bool:
    payload = dict(
        observed_at=at,
        currency=currency,
        sign_convention="dealer_long_call_short_put",
        freshness="FRESH",
        spot=64_340.63,
        gex_total=1.374e8,
        gamma_notional_total=4.086e8,
        gamma_flip_level=62_216.5,
        max_pain=64_000.0,
        max_pain_expiry=at + timedelta(hours=20),
        max_pain_open_interest=21.0,
        call_wall=72_000.0,
        put_wall=60_000.0,
        walls=[{"strike": 70_000.0, "call_oi": 41_546.8, "put_oi": 0.0, "gamma_notional": 1.0}],
        instrument_count=721,
        expiry_count=12,
        snapshot_at=at - timedelta(seconds=30),
    )
    payload.update(overrides)
    return store.record(**payload)


def test_record_round_trips_every_field(tmp_path) -> None:
    store = _store(tmp_path)
    assert _record(store) is True
    rows = store.latest_as_of(NOW)
    assert len(rows) == 1
    row = rows[0]
    assert row.currency == "BTC"
    assert row.spot == pytest.approx(64_340.63)
    assert row.gex_total == pytest.approx(1.374e8)
    assert row.gamma_notional_total == pytest.approx(4.086e8)
    assert row.sign_convention == "dealer_long_call_short_put"
    assert row.gamma_flip_level == pytest.approx(62_216.5)
    assert row.max_pain == pytest.approx(64_000.0)
    assert utc_from_epoch(row.max_pain_expiry) == NOW + timedelta(hours=20)
    assert row.max_pain_open_interest == pytest.approx(21.0)
    assert row.call_wall == pytest.approx(72_000.0)
    assert row.put_wall == pytest.approx(60_000.0)
    assert row.walls[0]["strike"] == pytest.approx(70_000.0)
    assert (row.instrument_count, row.expiry_count) == (721, 12)
    assert utc_from_epoch(row.snapshot_at) == NOW - timedelta(seconds=30)
    assert row.freshness == "FRESH"


def test_duplicate_currency_instant_is_an_idempotent_no_op(tmp_path) -> None:
    store = _store(tmp_path)
    assert _record(store) is True
    assert _record(store) is False
    assert len(store.history("BTC", NOW - timedelta(days=1), NOW)) == 1


def test_currency_is_normalized_and_case_insensitive_on_read(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store, currency=" eth ")
    assert [row.currency for row in store.latest_as_of(NOW)] == ["ETH"]
    assert len(store.history("eth", NOW - timedelta(minutes=1), NOW)) == 1


def test_a_dead_cycle_is_recorded_so_the_outage_stays_auditable(tmp_path) -> None:
    store = _store(tmp_path)
    assert store.record(
        observed_at=NOW,
        currency="BTC",
        sign_convention="dealer_long_call_short_put",
        freshness="DEAD",
    ) is True
    row = store.latest_as_of(NOW)[0]
    assert row.freshness == "DEAD"
    # "We could not look" must not be storable as "we looked and it was flat".
    assert row.gex_total is None
    assert row.gamma_notional_total is None
    assert row.spot is None
    assert row.walls == ()


def test_latest_as_of_never_surfaces_a_row_recorded_after_the_decision_instant(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store, at=NOW - timedelta(minutes=10), gex_total=-1.0)
    _record(store, at=NOW + timedelta(minutes=10), gex_total=+1.0)
    rows = store.latest_as_of(NOW)
    assert len(rows) == 1
    assert rows[0].gex_total == pytest.approx(-1.0)


def test_latest_as_of_returns_the_newest_row_per_currency(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store, at=NOW - timedelta(minutes=10), currency="BTC", gex_total=1.0)
    _record(store, at=NOW - timedelta(minutes=5), currency="BTC", gex_total=2.0)
    _record(store, at=NOW - timedelta(minutes=7), currency="ETH", gex_total=3.0)
    by_currency = {row.currency: row.gex_total for row in store.latest_as_of(NOW)}
    assert by_currency == {"BTC": pytest.approx(2.0), "ETH": pytest.approx(3.0)}


def test_latest_as_of_accepts_an_explicit_currency_universe(tmp_path) -> None:
    """The scan-lane caller knows its currencies — passing them skips the discovery step."""
    store = _store(tmp_path)
    _record(store, currency="BTC", gex_total=1.0)
    _record(store, currency="ETH", gex_total=2.0)
    by_currency = {
        row.currency: row.gex_total
        for row in store.latest_as_of(NOW, currencies=("eth ", "SOL"))
    }
    # Normalized, filtered, and a currency with no rows is simply absent (never a fabricated row).
    assert by_currency == {"ETH": pytest.approx(2.0)}


def test_latest_as_of_is_two_index_seeks_not_a_table_scan(tmp_path) -> None:
    """Anti-stall lock (2026-07-25 class): read cost must not grow with RETENTION.

    The original correlated ``MAX`` subquery was re-evaluated per candidate row, so a 180-day table
    was walked on every scan tick. The plan is asserted (deterministic) and a coarse wall-clock
    bound backs it up on a table two orders of magnitude larger than the answer.
    """
    import sqlite3
    import time

    store = _store(tmp_path)
    connection = sqlite3.connect(str(tmp_path / "gex.sqlite3"))
    try:
        # Bulk-loaded on ONE connection: the point is the read plan, not the writer's throughput.
        connection.executemany(
            "INSERT OR IGNORE INTO gex_observations "
            "(observed_at, currency, sign_convention, walls, freshness) VALUES (?, ?, ?, '[]', ?)",
            [
                (
                    (NOW - timedelta(seconds=index + 1)).timestamp(),
                    "BTC" if index % 2 else "ETH",
                    "dealer_long_call_short_put",
                    "FRESH",
                )
                for index in range(20_000)
            ],
        )
        connection.commit()
        plan = " ".join(
            str(row)
            for row in connection.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM gex_observations "
                "WHERE currency = ? AND observed_at <= ? ORDER BY observed_at DESC LIMIT 1",
                ("BTC", NOW.timestamp()),
            ).fetchall()
        )
    finally:
        connection.close()
    assert "idx_gex_observations_currency_time" in plan
    assert "SCAN gex_observations" not in plan  # a table scan is the defect this replaced

    started = time.monotonic()
    rows = store.latest_as_of(NOW, currencies=("BTC", "ETH"))
    elapsed = time.monotonic() - started
    assert {row.currency for row in rows} == {"BTC", "ETH"}
    # Generous ceiling: an indexed seek is sub-millisecond, a per-row correlated scan of 20k rows
    # is seconds. This separates the two without being machine-sensitive.
    assert elapsed < 1.0


def test_history_is_window_bounded_and_ascending(tmp_path) -> None:
    store = _store(tmp_path)
    for minutes in (30, 20, 10):
        _record(store, at=NOW - timedelta(minutes=minutes), gex_total=float(minutes))
    rows = store.history("BTC", NOW - timedelta(minutes=25), NOW)
    assert [row.gex_total for row in rows] == [pytest.approx(20.0), pytest.approx(10.0)]


def test_non_finite_values_are_stored_as_absent_not_as_nan(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store, gex_total=float("nan"), gamma_flip_level=float("inf"))
    row = store.latest_as_of(NOW)[0]
    assert row.gex_total is None
    assert row.gamma_flip_level is None


def test_prune_drops_only_rows_older_than_the_cutoff(tmp_path) -> None:
    store = _store(tmp_path)
    _record(store, at=NOW - timedelta(days=30))
    _record(store, at=NOW - timedelta(days=1))
    assert store.prune(NOW - timedelta(days=7)) == 1
    assert len(store.history("BTC", NOW - timedelta(days=60), NOW)) == 1


def test_maybe_prune_is_rate_limited(tmp_path) -> None:
    from auto_trade.storage.gex_observations import SqliteGexObservationStore

    # ``record`` self-prunes, which ARMS the rate limiter on the store's own monotonic source. The
    # clock is therefore injected so this test and that internal sweep share one timeline instead of
    # the test's literals racing a real ``time.monotonic()`` reading.
    ticks = [0.0]
    store = SqliteGexObservationStore(tmp_path / "gex.sqlite3", monotonic=lambda: ticks[0])
    _record(store, at=NOW - timedelta(days=30))
    assert store.maybe_prune(NOW, now_monotonic=100.0, min_interval_seconds=60.0) is True
    assert store.maybe_prune(NOW, now_monotonic=130.0, min_interval_seconds=60.0) is False
    assert store.maybe_prune(NOW, now_monotonic=200.0, min_interval_seconds=60.0) is True


@pytest.mark.parametrize("bad", [{"currency": "  "}, {"sign_convention": " "}])
def test_missing_identity_fields_are_refused(tmp_path, bad) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError):
        _record(store, **bad)


def test_naive_timestamps_are_refused(tmp_path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError, match="timezone-aware"):
        _record(store, at=datetime(2026, 7, 26, 12, 0))


# --- retention wired to the write (safety-lens S3) --------------------------------------


def test_retention_is_wired_to_the_write_so_the_plane_cannot_grow_unbounded(tmp_path) -> None:
    """An append-only table with no sweep is the 2026-07-25 stall again — record() self-prunes."""
    from auto_trade.storage.gex_observations import (
        _PRUNE_MIN_INTERVAL_SECONDS,
        _RETENTION_DAYS,
        SqliteGexObservationStore,
    )

    # The sweep is rate-limited on MONOTONIC time, so the clock is advanced past that interval
    # between the two appends instead of waiting an hour.
    ticks = [0.0]
    store = SqliteGexObservationStore(
        tmp_path / "gex.sqlite3", monotonic=lambda: ticks[0]
    )
    ancient = NOW - timedelta(days=_RETENTION_DAYS + 30)
    _record(store, at=ancient)
    assert len(store.history("BTC", ancient - timedelta(days=1), NOW)) == 1
    # A later append triggers the (rate-limited) sweep, which drops the out-of-retention row.
    ticks[0] += _PRUNE_MIN_INTERVAL_SECONDS + 1.0
    _record(store, at=NOW)
    remaining = store.history("BTC", ancient - timedelta(days=1), NOW)
    assert [row.observed_at for row in remaining] == [NOW.timestamp()]


def test_the_sweep_keeps_everything_inside_the_retention_window(tmp_path) -> None:
    from auto_trade.storage.gex_observations import (
        _PRUNE_MIN_INTERVAL_SECONDS,
        _RETENTION_DAYS,
        SqliteGexObservationStore,
    )

    ticks = [0.0]
    store = SqliteGexObservationStore(
        tmp_path / "gex.sqlite3", monotonic=lambda: ticks[0]
    )
    recent = NOW - timedelta(days=_RETENTION_DAYS - 10)
    _record(store, at=recent)
    ticks[0] += _PRUNE_MIN_INTERVAL_SECONDS + 1.0
    _record(store, at=NOW)
    assert len(store.history("BTC", recent - timedelta(days=1), NOW)) == 2


def test_a_retention_fault_never_costs_the_observation(tmp_path) -> None:
    store = _store(tmp_path)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("prune down")

    store.maybe_prune = _boom  # type: ignore[assignment]
    assert _record(store) is True  # the append still succeeded
    assert len(store.latest_as_of(NOW)) == 1
