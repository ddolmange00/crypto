"""Durable macro-observation store (O6 Stage 1) — record, windowed read, lookahead guard."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.macro_observations import SqliteMacroObservationStore


def _utc(y, m, d, hh, mm=0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc)


def _store(tmp_path) -> SqliteMacroObservationStore:
    return SqliteMacroObservationStore(tmp_path / "macro_observations.sqlite3")


def test_legacy_availability_backfill_runs_only_when_the_column_is_added(tmp_path) -> None:
    path = tmp_path / "macro_observations.sqlite3"
    observed_at = _utc(2026, 7, 22, 15, 0).timestamp()
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE macro_observations (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                observed_at REAL NOT NULL,
                kind TEXT NOT NULL,
                symbol TEXT NOT NULL,
                value REAL,
                change_pct REAL,
                prev_close REAL,
                event_time REAL,
                session_state TEXT NOT NULL,
                freshness TEXT NOT NULL,
                UNIQUE (kind, symbol, observed_at)
            );
            """
        )
        connection.execute(
            """
            INSERT INTO macro_observations (
                observed_at, kind, symbol, value, event_time, session_state, freshness
            ) VALUES (?, 'etf', 'SPY', 1.0, ?, 'REGULAR', 'FRESH')
            """,
            (observed_at, observed_at),
        )

    SqliteMacroObservationStore(path)
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT available_at FROM macro_observations"
        ).fetchone()[0] == observed_at
        connection.executescript(
            """
            CREATE TRIGGER reject_repeated_availability_backfill
            BEFORE UPDATE OF available_at ON macro_observations
            BEGIN
                SELECT RAISE(ABORT, 'availability backfill repeated');
            END;
            """
        )

    # Reopening an already-migrated store must not scan/update the table again.
    SqliteMacroObservationStore(path)


def test_record_and_latest_as_of(tmp_path) -> None:
    store = _store(tmp_path)
    t0 = _utc(2026, 7, 22, 15, 0)
    inserted = store.record(
        observed_at=t0,
        kind="etf",
        symbol="SPY",
        value=743.06,
        event_time=t0 - timedelta(seconds=5),
        session_state="REGULAR",
        freshness="FRESH",
        change_pct=-0.03,
        prev_close=743.26,
        source="finnhub_quote",
        received_at=t0 - timedelta(seconds=1),
        available_at=t0 - timedelta(seconds=1),
        reception_status="delivered",
        coverage="point",
        calculation_version="raw_v1",
    )
    assert inserted is True
    rows = store.latest_as_of(t0)
    assert len(rows) == 1
    row = rows[0]
    assert row.symbol == "SPY"
    assert row.value == 743.06
    assert row.change_pct == -0.03
    assert row.event_time == (t0 - timedelta(seconds=5)).timestamp()
    assert row.freshness == "FRESH"
    assert row.source == "finnhub_quote"
    assert row.received_at == (t0 - timedelta(seconds=1)).timestamp()
    assert row.available_at == (t0 - timedelta(seconds=1)).timestamp()
    assert row.reception_status == "delivered"
    assert row.coverage == "point"
    assert row.calculation_version == "raw_v1"


def test_record_rejects_future_availability(tmp_path) -> None:
    store = _store(tmp_path)
    t0 = _utc(2026, 7, 22, 15, 0)

    with pytest.raises(ValueError, match="available_at cannot follow observed_at"):
        store.record(
            observed_at=t0,
            kind="etf",
            symbol="SPY",
            value=1.0,
            event_time=t0,
            session_state="REGULAR",
            freshness="FRESH",
            available_at=t0 + timedelta(seconds=1),
        )


def test_idempotent_duplicate(tmp_path) -> None:
    store = _store(tmp_path)
    t0 = _utc(2026, 7, 22, 15, 0)
    kwargs = dict(
        observed_at=t0, kind="etf", symbol="SPY", value=1.0,
        event_time=t0, session_state="REGULAR", freshness="FRESH",
    )
    assert store.record(**kwargs) is True
    assert store.record(**kwargs) is False  # crash-replayed cycle = no-op


def test_dead_field_is_recorded_not_dropped(tmp_path) -> None:
    # A DEAD feed (no value/event_time) is STILL persisted — the outage must be auditable.
    store = _store(tmp_path)
    t0 = _utc(2026, 7, 22, 15, 0)
    store.record(
        observed_at=t0, kind="fred", symbol="DGS10", value=None,
        event_time=None, session_state="REGULAR", freshness="DEAD",
    )
    rows = store.latest_as_of(t0)
    assert len(rows) == 1
    assert rows[0].freshness == "DEAD"
    assert rows[0].value is None
    assert rows[0].event_time is None


def test_latest_as_of_is_newest_per_symbol(tmp_path) -> None:
    store = _store(tmp_path)
    for i, price in enumerate((1.0, 2.0, 3.0)):
        store.record(
            observed_at=_utc(2026, 7, 22, 15, i),
            kind="etf", symbol="SPY", value=price,
            event_time=_utc(2026, 7, 22, 15, i), session_state="REGULAR", freshness="FRESH",
        )
    rows = store.latest_as_of(_utc(2026, 7, 22, 15, 5))
    assert len(rows) == 1
    assert rows[0].value == 3.0  # newest


def test_lookahead_guard_never_returns_future_rows(tmp_path) -> None:
    # Completion criterion (S0): a replay at as_of must never see a row recorded after it.
    store = _store(tmp_path)
    store.record(
        observed_at=_utc(2026, 7, 22, 15, 0), kind="etf", symbol="SPY", value=1.0,
        event_time=_utc(2026, 7, 22, 15, 0), session_state="REGULAR", freshness="FRESH",
    )
    store.record(
        observed_at=_utc(2026, 7, 22, 16, 0), kind="etf", symbol="SPY", value=2.0,
        event_time=_utc(2026, 7, 22, 16, 0), session_state="REGULAR", freshness="FRESH",
    )
    # Decision instant BETWEEN the two rows: only the earlier one is visible.
    rows = store.latest_as_of(_utc(2026, 7, 22, 15, 30))
    assert len(rows) == 1
    assert rows[0].value == 1.0
    assert rows[0].observed_at <= _utc(2026, 7, 22, 15, 30).timestamp()


def test_multiple_symbols_and_kinds(tmp_path) -> None:
    store = _store(tmp_path)
    t0 = _utc(2026, 7, 22, 15, 0)
    for kind, symbol in (("etf", "SPY"), ("etf", "QQQ"), ("fred", "DGS10")):
        store.record(
            observed_at=t0, kind=kind, symbol=symbol, value=1.0,
            event_time=t0, session_state="REGULAR", freshness="FRESH",
        )
    rows = store.latest_as_of(t0)
    assert {(r.kind, r.symbol) for r in rows} == {("etf", "SPY"), ("etf", "QQQ"), ("fred", "DGS10")}


def test_history_window(tmp_path) -> None:
    store = _store(tmp_path)
    for i in range(5):
        store.record(
            observed_at=_utc(2026, 7, 22, 15, i), kind="etf", symbol="SPY", value=float(i),
            event_time=_utc(2026, 7, 22, 15, i), session_state="REGULAR", freshness="FRESH",
        )
    rows = store.history("etf", "SPY", _utc(2026, 7, 22, 15, 1), _utc(2026, 7, 22, 15, 3))
    assert [r.value for r in rows] == [1.0, 2.0, 3.0]


def test_history_all_is_pit_ceilinged_and_stably_ordered(tmp_path) -> None:
    store = _store(tmp_path)
    t0 = _utc(2026, 7, 22, 15, 0)
    for minute, (kind, symbol, value) in enumerate(
        (("etf", "SPY", 1.0), ("index", "^VIX", 2.0), ("etf", "SPY", 3.0))
    ):
        observed_at = t0 + timedelta(minutes=minute)
        store.record(
            observed_at=observed_at,
            kind=kind,
            symbol=symbol,
            value=value,
            event_time=observed_at,
            session_state="REGULAR",
            freshness="FRESH",
        )

    rows = store.history_all(t0, t0 + timedelta(minutes=1))

    assert [(row.observed_at, row.kind, row.symbol) for row in rows] == [
        (t0.timestamp(), "etf", "SPY"),
        ((t0 + timedelta(minutes=1)).timestamp(), "index", "^VIX"),
    ]


def test_prune(tmp_path) -> None:
    store = _store(tmp_path)
    store.record(
        observed_at=_utc(2026, 7, 22, 15, 0), kind="etf", symbol="SPY", value=1.0,
        event_time=_utc(2026, 7, 22, 15, 0), session_state="REGULAR", freshness="FRESH",
    )
    store.record(
        observed_at=_utc(2026, 7, 22, 16, 0), kind="etf", symbol="SPY", value=2.0,
        event_time=_utc(2026, 7, 22, 16, 0), session_state="REGULAR", freshness="FRESH",
    )
    deleted = store.prune(_utc(2026, 7, 22, 15, 30))
    assert deleted == 1
    rows = store.latest_as_of(_utc(2026, 7, 22, 17, 0))
    assert len(rows) == 1
    assert rows[0].value == 2.0
