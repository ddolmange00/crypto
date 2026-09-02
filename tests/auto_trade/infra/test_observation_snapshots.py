"""SqliteObservationSnapshotStore — round-trip, latest-per-symbol, idempotency, retention.

Locks that the always-visible observation-summary plane persists a row faithfully (write -> read value
equality), returns the latest per symbol for the dashboard grid, treats a replayed watermark as an
idempotent no-op, keeps a degraded (null-mark) row, and prunes by age.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.infra.observation_snapshots import (
    ObservationSnapshotConfig,
    ObservationSnapshotRow,
    SqliteObservationSnapshotStore,
)

BASE = datetime(2026, 7, 20, 12, 0, 0, tzinfo=timezone.utc)


def _levels_json() -> str:
    return json.dumps(
        {
            "mark_price": 64000.0,
            "supports": [
                {"price": 63000.0, "kind": "vpvr_hvn", "role": "support",
                 "strength": 0.4, "timeframe": "1h"}
            ],
            "resistances": [],
            "nodes": [
                {"price": 63500.0, "kind": "vpvr_poc", "role": "node",
                 "strength": 1.0, "timeframe": "1h"}
            ],
        }
    )


def _record(
    store,
    symbol="BTCUSDT",
    observed_at=BASE,
    *,
    mark_price=64000.0,
    index_price=None,
    bar_flow_json=None,
    obi_json=None,
):
    return store.record(
        symbol,
        observed_at,
        captured_at=observed_at + timedelta(seconds=1),
        frame_id="frame-1",
        mark_price=mark_price,
        index_price=index_price,
        data_health="healthy",
        regime="trend",
        overlays="vol_shock",
        condition_evidence=json.dumps(["regime=trend adx=30.00 hurst=0.610 bars=264"]),
        condition_revision=2,
        level_book_quality="valid",
        levels_json=_levels_json(),
        bar_flow_json=bar_flow_json,
        obi_json=obi_json,
    )


def test_record_round_trips_every_field(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    assert _record(store, index_price=63950.0, obi_json='{"imbalance":0.25}') is True

    row = store.latest("BTCUSDT")
    assert isinstance(row, ObservationSnapshotRow)
    assert row.symbol == "BTCUSDT"
    assert row.observed_at == BASE
    assert row.captured_at == BASE + timedelta(seconds=1)
    assert row.frame_id == "frame-1"
    assert row.mark_price == pytest.approx(64000.0)
    assert row.index_price == pytest.approx(63950.0)
    assert json.loads(row.obi_json)["imbalance"] == pytest.approx(0.25)
    assert row.data_health == "healthy"
    assert row.regime == "trend"
    assert row.overlays == "vol_shock"
    assert row.condition_revision == 2
    assert row.level_book_quality == "valid"
    # evidence + levels survive verbatim (mirror discipline — the dashboard re-parses, never re-derives)
    assert json.loads(row.condition_evidence) == ["regime=trend adx=30.00 hurst=0.610 bars=264"]
    levels = json.loads(row.levels_json)
    assert levels["nodes"][0]["kind"] == "vpvr_poc"
    assert levels["supports"][0]["price"] == pytest.approx(63000.0)


def test_latest_returns_most_recent_observed_at(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    _record(store, observed_at=BASE)
    _record(store, observed_at=BASE + timedelta(minutes=1), mark_price=64100.0)
    row = store.latest("BTCUSDT")
    assert row is not None
    assert row.observed_at == BASE + timedelta(minutes=1)
    assert row.mark_price == pytest.approx(64100.0)


def test_latest_all_one_row_per_symbol(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    _record(store, symbol="ETHUSDT", observed_at=BASE)
    _record(store, symbol="BTCUSDT", observed_at=BASE)
    _record(store, symbol="BTCUSDT", observed_at=BASE + timedelta(minutes=1), mark_price=64100.0)
    rows = store.latest_all()
    assert [row.symbol for row in rows] == ["BTCUSDT", "ETHUSDT"]  # ascending by symbol
    btc = next(row for row in rows if row.symbol == "BTCUSDT")
    assert btc.observed_at == BASE + timedelta(minutes=1)  # the newest BTC row


def test_replayed_watermark_is_idempotent_noop(tmp_path) -> None:
    path = tmp_path / "obs_snap.sqlite3"
    store = SqliteObservationSnapshotStore(path)
    assert _record(store) is True
    assert _record(store) is False  # same (symbol, observed_at) -> INSERT OR IGNORE no-op
    with sqlite3.connect(path) as connection:
        count = connection.execute("SELECT COUNT(*) FROM observation_snapshots").fetchone()[0]
    assert count == 1


def test_null_mark_row_still_persisted(tmp_path) -> None:
    """A degraded symbol (non-VALID mark) still gets a row — the plane is never blank."""
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    assert _record(store, mark_price=None) is True
    row = store.latest("BTCUSDT")
    assert row is not None
    assert row.mark_price is None
    assert row.data_health == "healthy"


def test_prune_deletes_by_age(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    _record(store, observed_at=BASE - timedelta(days=5))
    _record(store, observed_at=BASE)
    deleted = store.prune(BASE - timedelta(days=1))
    assert deleted == 1
    row = store.latest("BTCUSDT")
    assert row is not None and row.observed_at == BASE


def test_maybe_prune_rate_limited(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    _record(store, observed_at=BASE - timedelta(days=5))
    assert store.maybe_prune(BASE, now_monotonic=100.0, min_interval_seconds=3600.0) is True
    # within the interval -> short-circuits (no second prune)
    assert store.maybe_prune(BASE, now_monotonic=200.0, min_interval_seconds=3600.0) is False


def test_config_rejects_non_positive_durations() -> None:
    with pytest.raises(ValueError):
        ObservationSnapshotConfig(retention_window_sec=0.0)
    with pytest.raises(ValueError):
        ObservationSnapshotConfig(prune_min_interval_sec=-1.0)


def test_record_rejects_naive_datetime(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    with pytest.raises(ValueError):
        store.record(
            "BTCUSDT",
            datetime(2026, 7, 20, 12, 0, 0),  # naive
            captured_at=BASE,
            frame_id="frame-1",
            data_health="healthy",
            regime="trend",
            overlays="",
            condition_evidence="[]",
            condition_revision=0,
            level_book_quality="valid",
            levels_json="{}",
        )


# ---------------------------- DC-2 bar-flow summary column (additive, nullable) ----------------------------


def _bar_flow_json() -> str:
    return json.dumps(
        {
            "15m": {
                "lookback": 14,
                "delta_ratio": -0.4,
                "delta_z": None,  # abstained on THIS frame (min-n / no dispersion)
                "cvd_slope": -0.35,
                "divergence": 0.5833333333333333,
            }
        }
    )


def test_bar_flow_summary_round_trips_and_defaults_to_absent(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    assert _record(store) is True  # no summary supplied
    assert store.latest("BTCUSDT").bar_flow_json is None  # "not recorded", not a fabricated summary

    assert _record(store, observed_at=BASE + timedelta(minutes=1), bar_flow_json=_bar_flow_json())
    row = store.latest("BTCUSDT")
    flow = json.loads(row.bar_flow_json)["15m"]
    assert flow["lookback"] == 14
    assert flow["delta_ratio"] == pytest.approx(-0.4)
    assert flow["cvd_slope"] == pytest.approx(-0.35)
    assert flow["divergence"] == pytest.approx(0.5833333333333333)
    # An ABSTAINED member survives as an explicit null — distinguishable from "column not recorded".
    assert flow["delta_z"] is None


def test_store_migrates_a_pre_column_database_in_place(tmp_path) -> None:
    """A live 3-day history created before the column must keep appending (idempotent ALTER)."""
    path = tmp_path / "obs_snap.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE observation_snapshots (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                observed_at REAL NOT NULL,
                captured_at REAL NOT NULL,
                frame_id TEXT NOT NULL,
                mark_price REAL,
                data_health TEXT NOT NULL,
                regime TEXT NOT NULL,
                overlays TEXT NOT NULL,
                condition_evidence TEXT NOT NULL,
                condition_revision INTEGER NOT NULL,
                level_book_quality TEXT NOT NULL,
                levels_json TEXT NOT NULL,
                UNIQUE (symbol, observed_at)
            );
            INSERT INTO observation_snapshots (
                symbol, observed_at, captured_at, frame_id, data_health, regime, overlays,
                condition_evidence, condition_revision, level_book_quality, levels_json
            ) VALUES ('BTCUSDT', 0.0, 1.0, 'frame-legacy', 'healthy', 'range', '', '[]', 1,
                      'valid', '{}');
            """
        )

    store = SqliteObservationSnapshotStore(path)
    SqliteObservationSnapshotStore(path)  # re-construction re-adds nothing (idempotent)

    # The pre-column row survives unrewritten and honestly reports "not recorded".
    legacy = store.latest("BTCUSDT")
    assert legacy.frame_id == "frame-legacy" and legacy.bar_flow_json is None
    assert legacy.index_price is None
    assert legacy.obi_json is None
    # ... and a new append now carries the summary.
    assert _record(
        store,
        observed_at=BASE,
        index_price=63950.0,
        bar_flow_json=_bar_flow_json(),
        obi_json='{"reason":"observed","imbalance":0.25}',
    ) is True
    newest = store.latest("BTCUSDT")
    assert newest.index_price == pytest.approx(63950.0)
    assert json.loads(newest.bar_flow_json)["15m"]["lookback"] == 14
    assert json.loads(newest.obi_json)["imbalance"] == pytest.approx(0.25)
