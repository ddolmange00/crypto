"""05 watch-lane DEFER census store (``learn/watch_disposition``).

2026-09-06 실사고 잠금: the book's only armed leg was held by the opportunity gate
(``market_view:not_selected``) on every 5s tick for 3.5h and no durable surface recorded it —
the daily report printed "미기록(인메모리)". These tests lock the census contract the report
now reads: per (hour bucket, scenario, leg, stage, code) rows whose ``count`` accumulates.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.learn.watch_disposition import (
    BUCKET_SECONDS,
    STAGE_GATE,
    STAGE_WATCH,
    LegDisposition,
    SqliteWatchDispositionStore,
    bucket_start,
)

NOW = datetime(2026, 9, 5, 14, 20, 5, tzinfo=timezone.utc)


def _held(code="market_view:not_selected", *, stage=STAGE_GATE, leg_id="leg1", scenario="scn-xrp"):
    return LegDisposition(
        scenario_id=scenario,
        leg_id=leg_id,
        symbol="XRPUSDT",
        strategy_id="A6_breakdown_short_swing",
        side="long",
        stage=stage,
        code=code,
    )


def _rows(path):
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM watch_dispositions ORDER BY bucket_start, scenario_id, leg_id, stage, code"
            )
        ]
    finally:
        connection.close()


def test_one_tick_writes_one_row_per_key_and_keeps_identity(tmp_path) -> None:
    store = SqliteWatchDispositionStore(tmp_path / "watch.sqlite3")
    touched = store.record_tick(NOW, [_held(), _held(code="quarter_boundary_cooloff", stage=STAGE_WATCH)])
    assert touched == 2
    rows = _rows(tmp_path / "watch.sqlite3")
    assert [(r["stage"], r["code"], r["count"]) for r in rows] == [
        (STAGE_GATE, "market_view:not_selected", 1),
        (STAGE_WATCH, "quarter_boundary_cooloff", 1),
    ]
    row = rows[0]
    assert (row["symbol"], row["strategy_id"], row["side"]) == ("XRPUSDT", "A6_breakdown_short_swing", "long")
    assert row["bucket_start"] == bucket_start(NOW) == datetime(2026, 9, 5, 14, tzinfo=timezone.utc).timestamp()
    assert row["first_at"] == row["last_at"] == NOW.timestamp()


def test_ticks_accumulate_count_and_advance_last_at_within_the_hour(tmp_path) -> None:
    """3.5h of 5s ticks must land as ONE row per hour with count = ticks, not 2,500 rows."""
    store = SqliteWatchDispositionStore(tmp_path / "watch.sqlite3")
    for i in range(12):
        store.record_tick(NOW + timedelta(seconds=5 * i), [_held()])
    rows = _rows(tmp_path / "watch.sqlite3")
    assert len(rows) == 1
    assert rows[0]["count"] == 12
    assert rows[0]["first_at"] == NOW.timestamp()
    assert rows[0]["last_at"] == (NOW + timedelta(seconds=55)).timestamp()


def test_a_new_hour_opens_a_new_bucket_row(tmp_path) -> None:
    store = SqliteWatchDispositionStore(tmp_path / "watch.sqlite3")
    store.record_tick(NOW, [_held()])
    store.record_tick(NOW + timedelta(seconds=BUCKET_SECONDS), [_held()])
    rows = _rows(tmp_path / "watch.sqlite3")
    assert [r["bucket_start"] for r in rows] == [bucket_start(NOW), bucket_start(NOW) + BUCKET_SECONDS]
    assert [r["count"] for r in rows] == [1, 1]


def test_duplicates_inside_one_tick_fold_before_the_upsert(tmp_path) -> None:
    store = SqliteWatchDispositionStore(tmp_path / "watch.sqlite3")
    assert store.record_tick(NOW, [_held(), _held(), _held(leg_id="leg2")]) == 2
    rows = _rows(tmp_path / "watch.sqlite3")
    assert {(r["leg_id"], r["count"]) for r in rows} == {("leg1", 2), ("leg2", 1)}


def test_empty_tick_writes_nothing(tmp_path) -> None:
    store = SqliteWatchDispositionStore(tmp_path / "watch.sqlite3")
    assert store.record_tick(NOW, []) == 0
    assert _rows(tmp_path / "watch.sqlite3") == []


def test_rows_survive_reopen(tmp_path) -> None:
    SqliteWatchDispositionStore(tmp_path / "watch.sqlite3").record_tick(NOW, [_held()])
    SqliteWatchDispositionStore(tmp_path / "watch.sqlite3").record_tick(NOW, [_held()])
    assert [r["count"] for r in _rows(tmp_path / "watch.sqlite3")] == [2]


def test_disposition_rejects_unknown_stage_and_blank_identity() -> None:
    with pytest.raises(ValueError, match="stage"):
        _held(stage="phase-3")
    with pytest.raises(ValueError, match="code"):
        _held(code="   ")


def test_naive_clock_is_refused_not_guessed(tmp_path) -> None:
    store = SqliteWatchDispositionStore(tmp_path / "watch.sqlite3")
    with pytest.raises(ValueError, match="timezone"):
        store.record_tick(NOW.replace(tzinfo=None), [_held()])


def test_event_and_noop_stages_are_census_units_too(tmp_path) -> None:
    """The funnel needs lifecycle EVENTs (armed / intent_emitted / expired) and alive-but-waiting
    NOOPs beside the DEFERs — scenario rows are reaped, so this census is their only trace."""
    from auto_trade.research.learn.watch_disposition import STAGE_EVENT, STAGE_NOOP

    store = SqliteWatchDispositionStore(tmp_path / "watch.sqlite3")
    store.record_tick(NOW, [
        _held("leg_armed", stage=STAGE_EVENT),
        _held("waiting_for_approach", stage=STAGE_NOOP),
        _held("waiting_for_approach", stage=STAGE_NOOP),
    ])
    rows = _rows(tmp_path / "watch.sqlite3")
    assert [(r["stage"], r["code"], r["count"]) for r in rows] == [
        (STAGE_EVENT, "leg_armed", 1),
        (STAGE_NOOP, "waiting_for_approach", 2),
    ]
    with pytest.raises(ValueError, match="stage"):
        _held("x", stage="intent")
