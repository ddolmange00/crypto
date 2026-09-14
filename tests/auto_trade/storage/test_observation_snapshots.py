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

from auto_trade.storage.observation_snapshots import (
    ObservationSnapshotConfig,
    ObservationSnapshotRow,
    SqliteObservationSnapshotStore,
    latest_observation_rows,
    observation_read_snapshot,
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
    frame_id="frame-1",
    captured_at=None,
    condition_witnesses_json=None,
    tick_as_of=None,
    kinetics_json=None,
):
    return store.record(
        symbol,
        observed_at,
        captured_at=captured_at or observed_at + timedelta(seconds=1),
        frame_id=frame_id,
        condition_witnesses_json=condition_witnesses_json,
        tick_as_of=tick_as_of,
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
        kinetics_json=kinetics_json,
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
    assert _record(store) is False  # same (symbol, observed_at, frame_id) -> identity no-op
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


# S11: append revisions; preserve knowledge time independently of market time.
class _Clock:
    def __init__(self, value=BASE + timedelta(seconds=2)):
        self.value = value

    def __call__(self):
        return self.value


def test_legacy_force_order_identity_survives_witness_roundtrip_and_restart(tmp_path):
    """Pinned v3 producer output must not acquire v4 defaults during recovery."""
    from auto_trade.market_data.models import (
        ForceOrderRead, LiquidationCascadeFact, condition_witnesses_from_json,
    )
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    # Captured from the sealed pre-v4 producer; this hash is not recomputed as an oracle.
    payload = {
        "as_of": "2026-09-11T12:05:01+00:00",
        "available_at": "2026-09-11T12:05:01+00:00",
        "bucket_received_at": "2026-09-11T12:04:50+00:00",
        "calculation_version": "force_order_closed_minute_v3",
        "closed_long_liq_notional": 2600000.0,
        "closed_minute_start": "2026-09-11T12:04:00+00:00",
        "closed_short_liq_notional": 0.0,
        "connected": True,
        "connection_started_at": "2026-09-11T12:03:00+00:00",
        "coverage_end": "2026-09-11T12:05:00+00:00",
        "coverage_start": "2026-09-11T12:04:00+00:00",
        "discarded_through_minute": None,
        "exhaustive": False,
        "last_received_at": "2026-09-11T12:04:50+00:00",
        "notional_semantics": "capped_observed_sum",
        "reception_status": "delivered",
        "recovered_as_of": None,
        "recovered_evidence_id": None,
        "source": "binance_usdm_public_ws",
        "source_kind": "representative_snapshot",
        "symbol": "BTCUSDT",
    }
    expected_identity = "79629b7acfa11cfb14e5f79d4a23c2d22e945c73b494c04177cffde3e4b35cd4"
    read = ForceOrderRead.from_payload(payload)
    assert read.evidence_id == expected_identity
    assert read.payload() == payload
    fact = LiquidationCascadeFact(
        usable=True, active=False, reason="below_notional_floor", bucket_liq_usdt=2600000.0,
        **{key: getattr(read, key) for key in (
            "reception_status", "coverage_start", "coverage_end", "last_received_at",
            "source", "available_at",
        )},
        observation=read,
    )
    witness = json.dumps({"version": 1, "liquidation_cascade": fact.payload()})
    assert json.loads(witness)["liquidation_cascade"]["observation"] == payload
    clock = _Clock(read.as_of + timedelta(seconds=1))
    store = SqliteObservationSnapshotStore(tmp_path / "legacy_identity.db", knowledge_clock=clock)
    try:
        assert _record(store, observed_at=read.closed_minute_start, captured_at=read.as_of,
                       frame_id=expected_identity, condition_witnesses_json=witness)
        row = store.latest("BTCUSDT", as_of=clock.value)
        restored = condition_witnesses_from_json(row.condition_witnesses_json)["liquidation_cascade"]
        assert restored == fact
        assert restored.observation.evidence_id == expected_identity
        # Inert collector construction restores cutoffs only; no thread is started.
        restarted = ForceOrderCollector(("BTCUSDT",), prior_observations={"BTCUSDT": restored.observation})
        after = restarted.read("BTCUSDT", clock.value)
        assert not after.connected and after.closed_minute_start is None
        assert after.recovered_evidence_id == expected_identity
        assert after.closed_long_liq_notional == after.closed_short_liq_notional == 0
    finally:
        store.close()


def test_force_order_raw_duplicate_revision_survives_physical_cutoff_and_reopen(tmp_path, monkeypatch):
    from decimal import Decimal
    from auto_trade.market_data.cascade import classify_liquidation_cascade
    from auto_trade.market_data.models import condition_witnesses_from_json
    from auto_trade.market_data.sources import binance_ws

    receipt = [BASE + timedelta(seconds=1)]

    class ReceiptClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return receipt[0].astimezone(tz or timezone.utc)

    monkeypatch.setattr(binance_ws, "datetime", ReceiptClock)
    collector = binance_ws.ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = (BASE - timedelta(minutes=2)).timestamp()
    event_ms = int((BASE - timedelta(seconds=10)).timestamp() * 1000)
    body = json.dumps({"e": "forceOrder", "E": event_ms, "st": 1,
        "o": {"s": "BTCUSDT", "S": "SELL", "o": "LIMIT", "f": "IOC",
              "q": "26", "p": "100000", "ap": "100000", "X": "FILLED",
              "l": "26", "z": "26", "T": event_ms}})

    def witness(read):
        fact = classify_liquidation_cascade(read, candles_1m=(), atr_15m=None, captured_at=read.as_of)
        return json.dumps({"version": 1, "liquidation_cascade": fact.payload()})

    clock = _Clock(BASE + timedelta(seconds=3))
    path = tmp_path / "raw_revisions.db"
    store = SqliteObservationSnapshotStore(path, knowledge_clock=clock)
    try:
        collector._ingest(body)
        first = collector.read("BTCUSDT", BASE + timedelta(seconds=2))
        assert first.closed_long_liq_notional == 2600000.0
        assert _record(store, observed_at=first.closed_minute_start, captured_at=first.as_of,
                       frame_id=first.evidence_id, condition_witnesses_json=witness(first))
        original = store.latest("BTCUSDT", as_of=clock.value)
        receipt[0] = BASE + timedelta(seconds=4)
        collector._ingest(json.dumps(json.loads(body), indent=2, sort_keys=True))
        second = collector.read("BTCUSDT", BASE + timedelta(seconds=5))
        assert second.closed_long_liq_notional == first.closed_long_liq_notional
        assert first.evidence_id != second.evidence_id
        clock.value = BASE + timedelta(seconds=6)
        assert _record(store, observed_at=second.closed_minute_start, captured_at=second.as_of,
                       frame_id=second.evidence_id, condition_witnesses_json=witness(second))
        # A new capture can exist before its physical visibility seal. Ranking must follow filtering.
        assert store.latest("BTCUSDT", as_of=second.as_of) == original
        assert first.snapshots[0].duplicate_count == 0
        assert collector.read("BTCUSDT", first.as_of).snapshots == ()
    finally:
        store.close()

    reopened = SqliteObservationSnapshotStore(path, knowledge_clock=clock)
    try:
        latest = reopened.latest("BTCUSDT", as_of=clock.value)
        restored = condition_witnesses_from_json(latest.condition_witnesses_json)["liquidation_cascade"].observation
        assert restored == second and restored.evidence_id == second.evidence_id
        assert len(restored.snapshots) == 1
        raw = restored.snapshots[0]
        assert raw.raw_json == body
        assert raw.first_received_at == BASE + timedelta(seconds=1)
        assert raw.last_received_at == BASE + timedelta(seconds=4)
        assert raw.duplicate_count == 1
        assert Decimal(restored.uncapped_long_proxy_usdt) == 2600000
        assert Decimal(restored.uncapped_short_proxy_usdt) == 0
        historic = reopened.latest("BTCUSDT", as_of=first.as_of + timedelta(seconds=1))
        historic_read = condition_witnesses_from_json(historic.condition_witnesses_json)["liquidation_cascade"].observation
        assert historic_read == first and historic_read.snapshots[0].duplicate_count == 0
        restarted = binance_ws.ForceOrderCollector(("BTCUSDT",), prior_observations={"BTCUSDT": restored})
        recovered = restarted.read("BTCUSDT", clock.value)
        assert recovered.recovered_evidence_id == restored.evidence_id
        assert not recovered.connected and recovered.closed_minute_start is None
        assert recovered.snapshots == ()  # preserved evidence is not a restored live bucket
    finally:
        reopened.close()


def test_same_watermark_revisions_filter_before_ranking(tmp_path):
    clock = _Clock()
    store = SqliteObservationSnapshotStore(tmp_path / "revisions.db", knowledge_clock=clock)
    try:
        assert _record(store, condition_witnesses_json='{"reason":"partial"}', tick_as_of=BASE)
        original = store.latest("BTCUSDT")
        assert original.written_at == original.visible_at == clock.value
        assert original.condition_witnesses_json == '{"reason":"partial"}'
        clock.value = BASE + timedelta(seconds=10)
        assert _record(store, frame_id="revision", captured_at=BASE + timedelta(seconds=3),
                       mark_price=65000, condition_witnesses_json='{"reason":"delivered"}', tick_as_of=BASE)
        assert not _record(store, frame_id="revision", mark_price=99999)
        early = BASE + timedelta(seconds=5)
        assert store.latest("BTCUSDT", as_of=early) == original
        assert store.latest_all(as_of=early) == [original]
        assert store.marks_after("BTCUSDT", BASE-timedelta(seconds=1), until=early) == [(BASE, 64000)]
        assert store.marks_by_tick(["BTCUSDT"], BASE-timedelta(seconds=1), until=early) == [(BASE,"BTCUSDT",64000)]
        assert store.latest("BTCUSDT").frame_id == "revision"
        assert store.latest("BTCUSDT").mark_price == 65000
        assert store.marks_after("BTCUSDT", BASE-timedelta(seconds=1), until=clock.value) == [(BASE,65000)]
        assert store.marks_by_tick(["BTCUSDT"], BASE-timedelta(seconds=1), until=clock.value) == [(BASE,"BTCUSDT",65000)]
        clock.value += timedelta(seconds=1)
        assert _record(store, frame_id="abstain", captured_at=clock.value, mark_price=None, tick_as_of=BASE)
        assert store.marks_after("BTCUSDT", BASE-timedelta(seconds=1)) == []
        assert store.marks_by_tick(["BTCUSDT"], BASE-timedelta(seconds=1), until=clock.value) == []
        assert store.prune(BASE+timedelta(seconds=1)) == 3
    finally:
        store.close()


def test_latest_order_is_watermark_capture_then_sequence_not_insertion(tmp_path):
    store = SqliteObservationSnapshotStore(tmp_path / "order.db", knowledge_clock=_Clock(BASE+timedelta(hours=1)))
    try:
        _record(store, observed_at=BASE+timedelta(minutes=1), frame_id="new", captured_at=BASE+timedelta(minutes=2))
        _record(store, observed_at=BASE, frame_id="late-old", captured_at=BASE+timedelta(minutes=3))
        _record(store, observed_at=BASE+timedelta(minutes=1), frame_id="older-capture")
        assert store.latest("BTCUSDT").frame_id == "new"
        assert store.latest_all()[0].frame_id == "new"
        _record(store, observed_at=BASE+timedelta(minutes=1), frame_id="tie", captured_at=BASE+timedelta(minutes=2))
        assert store.latest_all()[0].frame_id == "tie"
    finally:
        store.close()


def test_unsealed_source_is_committed_but_hidden_until_restart_clock(tmp_path, monkeypatch, caplog):
    path = tmp_path / "recover.db"
    clock = _Clock()
    store = SqliteObservationSnapshotStore(path, knowledge_clock=clock)
    def fail_seal(connection):
        assert not connection.in_transaction
        with sqlite3.connect(path) as independent:
            assert independent.execute("SELECT COUNT(*) FROM observation_snapshots").fetchone()[0] == 1
        raise RuntimeError("injected crash after source commit")
    monkeypatch.setattr(store, "_seal_visibility", fail_seal)
    assert _record(store, tick_as_of=BASE)
    assert "visibility remains unsealed" in caplog.text
    assert store.latest("BTCUSDT") is None
    assert store.latest_all() == []
    assert store.marks_after("BTCUSDT", BASE-timedelta(seconds=1)) == []
    assert store.marks_by_tick(["BTCUSDT"], BASE-timedelta(seconds=1), until=clock.value) == []
    with sqlite3.connect(path) as connection:
        raw = connection.execute("SELECT written_at,visible_at FROM observation_snapshots").fetchone()
        assert raw == (clock.value.timestamp(), None)
    store.close()
    clock.value = BASE+timedelta(seconds=20)
    reopened = SqliteObservationSnapshotStore(path, knowledge_clock=clock)
    try:
        row = reopened.latest("BTCUSDT")
        assert row.visible_at == clock.value
        assert row.written_at == BASE+timedelta(seconds=2)
        assert reopened.latest("BTCUSDT", as_of=clock.value-timedelta(microseconds=1)) is None
        assert reopened.latest("BTCUSDT", as_of=clock.value) == row
    finally:
        reopened.close()


def test_seal_takes_write_fence_before_clock_and_never_backdates(tmp_path):
    path = tmp_path / "clock.db"
    checks = []
    store = None
    def clock():
        # Another connection cannot obtain the writer lock when the clock is sampled.
        with sqlite3.connect(path, timeout=0) as other:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("BEGIN IMMEDIATE")
        checks.append(True)
        return BASE-timedelta(days=1)
    store = SqliteObservationSnapshotStore(path, knowledge_clock=clock)
    try:
        assert checks == []  # Empty startup has no source or seal to attest.
        _record(store, captured_at=BASE+timedelta(seconds=3))
        assert len(checks) == 2  # source write, nonempty post-COMMIT seal
        row = store.latest("BTCUSDT")
        assert row.visible_at == BASE+timedelta(seconds=3)
        assert store.latest("BTCUSDT", as_of=BASE+timedelta(seconds=2)) is None
    finally:
        store.close()


def test_concurrent_exact_duplicates_and_distinct_revisions(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    path = tmp_path / "concurrent.db"
    store = SqliteObservationSnapshotStore(path, knowledge_clock=_Clock(), connect_timeout=5)
    try:
        with ThreadPoolExecutor(max_workers=4) as executor:
            outcomes = list(executor.map(lambda n: _record(store, frame_id=f"frame-{n % 4}"), range(24)))
        assert sum(outcomes) == 4
        with sqlite3.connect(path) as connection:
            assert connection.execute("SELECT COUNT(*),COUNT(DISTINCT frame_id),COUNT(visible_at) FROM observation_snapshots").fetchone() == (4,4,4)
    finally:
        store.close()


def _legacy_database(path):
    # Future column/check/default, custom index/trigger, deleted AUTOINCREMENT high-water.
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE observation_snapshots (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
                observed_at REAL NOT NULL, captured_at REAL NOT NULL, frame_id TEXT NOT NULL,
                mark_price REAL, data_health TEXT NOT NULL, regime TEXT NOT NULL,
                overlays TEXT NOT NULL, condition_evidence TEXT NOT NULL,
                condition_revision INTEGER NOT NULL, level_book_quality TEXT NOT NULL,
                levels_json TEXT NOT NULL, future_blob BLOB DEFAULT X'CAFE',
                CHECK(length(frame_id)>0), UNIQUE (symbol, observed_at)
            );
            CREATE INDEX legacy_capture ON observation_snapshots(captured_at);
            CREATE TABLE audit (frame TEXT);
            CREATE TRIGGER legacy_insert AFTER INSERT ON observation_snapshots
                BEGIN INSERT INTO audit VALUES (NEW.frame_id); END;
            INSERT INTO observation_snapshots VALUES
                (7,'BTCUSDT',1,2,'legacy',123.5,'healthy','range','','[]',0,'valid','{}',X'000102FF');
            INSERT INTO observation_snapshots SELECT 100,'ETHUSDT',2,3,'deleted',NULL,
                'healthy','range','','[]',0,'valid','{}',X'CAFE';
            DELETE FROM observation_snapshots WHERE seq=100;
        """)


def test_migration_preserves_legacy_hash_columns_auxiliary_and_sequence(tmp_path):
    import hashlib
    path = tmp_path / "legacy.db"
    _legacy_database(path)
    with sqlite3.connect(path) as connection:
        before = connection.execute("SELECT * FROM observation_snapshots").fetchall()
        columns = [row[1] for row in connection.execute("PRAGMA table_info(observation_snapshots)")]
        auxiliary = connection.execute("SELECT sql FROM sqlite_master WHERE tbl_name='observation_snapshots' AND type IN ('index','trigger') AND sql IS NOT NULL ORDER BY name").fetchall()
        audit = connection.execute("SELECT * FROM audit").fetchall()
    digest = hashlib.sha256(repr(before).encode()).hexdigest()
    store = SqliteObservationSnapshotStore(path, knowledge_clock=_Clock())
    try:
        with sqlite3.connect(path) as connection:
            after = connection.execute("SELECT " + ','.join(columns) + " FROM observation_snapshots").fetchall()
            assert hashlib.sha256(repr(after).encode()).hexdigest() == digest
            assert connection.execute("SELECT sql FROM sqlite_master WHERE tbl_name='observation_snapshots' AND type IN ('index','trigger') AND sql IS NOT NULL AND name NOT IN ('idx_observation_snapshots_unsealed', 'idx_observation_snapshots_symbol_observed', 'idx_observation_snapshots_symbol_tick_marks') ORDER BY name").fetchall() == auxiliary
            assert connection.execute("SELECT * FROM audit").fetchall() == audit
        legacy = store.latest("BTCUSDT", as_of=BASE)
        assert legacy.written_at is legacy.visible_at is legacy.condition_witnesses_json is None
        assert _record(store, observed_at=datetime.fromtimestamp(1, timezone.utc), frame_id="revision")
        with sqlite3.connect(path) as connection:
            assert connection.execute("SELECT seq,future_blob FROM observation_snapshots WHERE frame_id='revision'").fetchone() == (101,b'\xca\xfe')
            assert connection.execute("SELECT * FROM audit ORDER BY rowid DESC LIMIT 1").fetchone() == ('revision',)
        assert store.latest("BTCUSDT", as_of=datetime.fromtimestamp(3, timezone.utc)).frame_id == "legacy"
    finally:
        store.close()
    reopened = SqliteObservationSnapshotStore(path, knowledge_clock=_Clock())
    reopened.close()


@pytest.mark.parametrize("extra_sql", [
    "CREATE VIEW unsupported_view AS SELECT * FROM observation_snapshots",
    "CREATE TABLE child (parent INTEGER REFERENCES observation_snapshots(seq))",
    "ALTER TABLE observation_snapshots ADD COLUMN generated TEXT AS (frame_id) VIRTUAL",
])
def test_unsupported_schema_fails_before_altering_rows_or_schema(tmp_path, extra_sql):
    path = tmp_path / "unsupported.db"
    _legacy_database(path)
    with sqlite3.connect(path) as connection:
        connection.execute(extra_sql)
        before = connection.execute("SELECT type,name,sql FROM sqlite_master ORDER BY name").fetchall()
        rows = connection.execute("SELECT * FROM observation_snapshots").fetchall()
    with pytest.raises(ValueError, match="unsupported"):
        SqliteObservationSnapshotStore(path, knowledge_clock=_Clock())
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT type,name,sql FROM sqlite_master ORDER BY name").fetchall() == before
        assert connection.execute("SELECT * FROM observation_snapshots").fetchall() == rows


def test_marks_by_tick_ranks_latest_watermark_and_excludes_future_observation(tmp_path):
    clock = _Clock(BASE+timedelta(seconds=10))
    store = SqliteObservationSnapshotStore(tmp_path / "tick.db", knowledge_clock=clock)
    try:
        _record(store, frame_id="first", tick_as_of=BASE)
        _record(store, observed_at=BASE+timedelta(seconds=2), frame_id="later-watermark", tick_as_of=BASE, mark_price=65000)
        _record(store, frame_id="late-first", tick_as_of=BASE, captured_at=BASE+timedelta(seconds=4), mark_price=63000)
        _record(store, observed_at=BASE+timedelta(seconds=20), frame_id="future", tick_as_of=BASE, captured_at=BASE, mark_price=90000)
        assert store.marks_by_tick(["BTCUSDT"], BASE-timedelta(seconds=1), until=clock.value) == [(BASE,"BTCUSDT",65000)]
    finally:
        store.close()


def test_migration_rollback_after_rebuild_preserves_original_database(tmp_path, monkeypatch):
    path = tmp_path / "rollback.db"
    _legacy_database(path)
    with sqlite3.connect(path) as connection:
        before = list(connection.iterdump())
    migrate = SqliteObservationSnapshotStore._migrate
    def interrupted(connection):
        migrate(connection)
        assert "written_at" in {r["name"] for r in connection.execute("PRAGMA table_info(observation_snapshots)")}
        raise RuntimeError("injected interruption after rebuild")
    monkeypatch.setattr(SqliteObservationSnapshotStore, "_migrate", staticmethod(interrupted))
    with pytest.raises(RuntimeError, match="injected interruption"):
        SqliteObservationSnapshotStore(path, knowledge_clock=_Clock())
    with sqlite3.connect(path) as connection:
        assert list(connection.iterdump()) == before


def test_source_clock_failure_rolls_back_before_row_commit(tmp_path):
    path = tmp_path / "write-failure.db"
    clock = _Clock()
    store = SqliteObservationSnapshotStore(path, knowledge_clock=clock)
    clock.value = BASE.replace(tzinfo=None)
    try:
        with pytest.raises(ValueError, match="timezone-aware"):
            _record(store)
        with sqlite3.connect(path) as connection:
            assert connection.execute("SELECT COUNT(*) FROM observation_snapshots").fetchone()[0] == 0
        clock.value = BASE+timedelta(seconds=5)
        assert _record(store)
        assert store.latest("BTCUSDT").visible_at == clock.value
    finally:
        store.close()


def test_concurrent_constructors_migrate_once_without_legacy_loss(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    path = tmp_path / "concurrent-migration.db"
    _legacy_database(path)
    def open_and_write(n):
        store = SqliteObservationSnapshotStore(path, knowledge_clock=_Clock(), connect_timeout=5)
        try:
            assert _record(store, frame_id=f"worker-{n}")
        finally:
            store.close()
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(open_and_write, range(4)))
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*),COUNT(visible_at) FROM observation_snapshots").fetchone() == (5,4)
        assert connection.execute("SELECT seq,future_blob,written_at,visible_at FROM observation_snapshots WHERE frame_id='legacy'").fetchone() == (7,b'\x00\x01\x02\xff',None,None)


def test_migration_does_not_rewrite_constraint_text_inside_future_default(tmp_path):
    path = tmp_path / "literal.db"
    _legacy_database(path)
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE observation_snapshots ADD COLUMN future_text TEXT DEFAULT 'UNIQUE (symbol, observed_at)'")
    store = SqliteObservationSnapshotStore(path, knowledge_clock=_Clock())
    try:
        _record(store)
        with sqlite3.connect(path) as connection:
            assert connection.execute("SELECT DISTINCT future_text FROM observation_snapshots").fetchall() == [('UNIQUE (symbol, observed_at)',)]
    finally:
        store.close()


@pytest.mark.parametrize("legacy", [True, False])
def test_pure_latest_helper_uses_readonly_connection_without_mutation(tmp_path, legacy):
    import hashlib
    path = tmp_path / "readonly.db"
    if legacy:
        _legacy_database(path)
    else:
        clock = _Clock()
        store = SqliteObservationSnapshotStore(path, knowledge_clock=clock)
        _record(store, condition_witnesses_json='{"reason":"partial"}')
        clock.value = BASE+timedelta(seconds=10)
        _record(store, frame_id="new", mark_price=65000, captured_at=BASE+timedelta(seconds=3))
        store.close()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    statements = []
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True) as connection:
        connection.set_trace_callback(statements.append)
        factory = connection.row_factory
        rows = latest_observation_rows(connection, symbol=" btcusdt ", as_of=BASE+timedelta(seconds=5))
        assert len(rows) == 1 and isinstance(rows[0], sqlite3.Row)
        assert rows[0]["frame_id"] == ("legacy" if legacy else "frame-1")
        assert connection.row_factory is factory
        assert not connection.in_transaction
        assert latest_observation_rows(connection, symbol="ETHUSDT") == []
        if not legacy:
            assert latest_observation_rows(connection)[0]["frame_id"] == "new"
            assert "condition_witnesses_json" in rows[0].keys()
            assert "visible_at" in rows[0].keys()
        assert "revision_rank" not in rows[0].keys()
    assert all(sql.lstrip().upper().startswith(("PRAGMA TABLE_INFO", "WITH RANKED", "SAVEPOINT OBSERVATION_READ_",
        "SELECT NAME FROM SQLITE_MASTER", "RELEASE SAVEPOINT OBSERVATION_READ_")) for sql in statements)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_pure_latest_helper_rejects_partial_clock_schema(tmp_path):
    path = tmp_path / "partial-clock.db"
    _legacy_database(path)
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE observation_snapshots ADD COLUMN written_at REAL")
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True) as connection:
        with pytest.raises(sqlite3.DatabaseError, match="partial observation knowledge-clock"):
            latest_observation_rows(connection)


def test_store_latest_methods_delegate_to_shared_read_helper(tmp_path, monkeypatch):
    import auto_trade.storage.observation_snapshots as module
    store = SqliteObservationSnapshotStore(tmp_path / "delegate.db", knowledge_clock=_Clock())
    calls = []
    original = module.latest_observation_rows
    def recording_helper(connection, **kwargs):
        calls.append(kwargs)
        return original(connection, **kwargs)
    monkeypatch.setattr(module, "latest_observation_rows", recording_helper)
    try:
        _record(store)
        store.latest("BTCUSDT", as_of=BASE+timedelta(seconds=5))
        store.latest_all(as_of=BASE+timedelta(seconds=5))
        assert calls == [dict(symbol="BTCUSDT",as_of=BASE+timedelta(seconds=5)),dict(as_of=BASE+timedelta(seconds=5))]
    finally:
        store.close()


def test_latest_helper_schema_migration_interleave_cannot_leak_future_clocks(tmp_path):
    from contextlib import closing
    path = tmp_path / "schema-race.db"
    _legacy_database(path)
    # WAL permits the writer to finish its real migration while our RO snapshot is open.
    with closing(sqlite3.connect(path)) as setup:
        setup.execute("PRAGMA journal_mode=WAL")
    writer = None
    interleaved = []
    class InterleavedCursor:
        def __init__(self, raw):
            self.raw = raw
        @property
        def row_factory(self):
            return self.raw.row_factory
        @row_factory.setter
        def row_factory(self, value):
            self.raw.row_factory = value
        def execute(self, statement, parameters=()):
            nonlocal writer
            if statement.lstrip().startswith("WITH ranked"):
                assert writer is None
                writer = SqliteObservationSnapshotStore(path, knowledge_clock=_Clock(BASE+timedelta(seconds=20)))
                assert _record(writer, frame_id="future-physical-write", captured_at=BASE)
                interleaved.append(True)
            return self.raw.execute(statement, parameters)
        def close(self):
            self.raw.close()
    class InterleavedConnection:
        def __init__(self, raw):
            self.raw = raw
        def cursor(self):
            return InterleavedCursor(self.raw.cursor())
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as reader:
            cutoff = BASE+timedelta(seconds=5)
            result = latest_observation_rows(InterleavedConnection(reader), symbol="BTCUSDT", as_of=cutoff)
            assert interleaved == [True]
            assert result[0]["frame_id"] == "legacy"
            assert not reader.in_transaction
            assert latest_observation_rows(reader, symbol="BTCUSDT", as_of=cutoff)[0]["frame_id"] == "legacy"
            assert latest_observation_rows(reader, symbol="BTCUSDT", as_of=BASE+timedelta(seconds=20))[0]["frame_id"] == "future-physical-write"
    finally:
        if writer is not None:
            writer.close()


@pytest.mark.parametrize("fail", [False, True])
def test_read_snapshot_preserves_caller_transaction_and_uncommitted_work(tmp_path, fail):
    from contextlib import closing
    path = tmp_path / "outer-transaction.db"
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        connection.execute("CREATE TABLE owner_work (value INTEGER)")
        connection.execute("BEGIN")
        connection.execute("INSERT INTO owner_work VALUES (7)")
        original_factory = connection.row_factory
        def read():
            with observation_read_snapshot(connection) as cursor:
                row = cursor.execute("SELECT value FROM owner_work").fetchone()
                assert isinstance(row, sqlite3.Row) and row["value"] == 7
                with observation_read_snapshot(connection) as nested:
                    assert nested.execute("SELECT COUNT(*) FROM owner_work").fetchone()[0] == 1
                if fail:
                    raise RuntimeError("caller read failed")
        if fail:
            with pytest.raises(RuntimeError, match="caller read failed"):
                read()
        else:
            read()
        assert connection.in_transaction
        assert connection.row_factory is original_factory
        assert connection.execute("SELECT value FROM owner_work").fetchone()[0] == 7
        with closing(sqlite3.connect(path)) as other:
            assert other.execute("SELECT COUNT(*) FROM owner_work").fetchone()[0] == 0
        connection.rollback()
        assert connection.execute("SELECT COUNT(*) FROM owner_work").fetchone()[0] == 0


def test_read_snapshot_exception_releases_own_ro_transaction_and_cursor(tmp_path):
    from contextlib import closing
    path = tmp_path / "snapshot-error.db"
    _legacy_database(path)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as connection:
        with pytest.raises(sqlite3.OperationalError):
            with observation_read_snapshot(connection) as cursor:
                cursor.execute("SELECT missing_column FROM observation_snapshots")
        assert not connection.in_transaction
        with pytest.raises(sqlite3.ProgrammingError, match="closed cursor"):
            cursor.execute("SELECT 1")
        assert latest_observation_rows(connection)[0]["frame_id"] == "legacy"


def test_iter_recent_streams_beyond_256_with_one_snapshot_and_releases_on_break(tmp_path, monkeypatch):
    from contextlib import closing
    path = tmp_path / "stream.db"
    store = SqliteObservationSnapshotStore(path, knowledge_clock=_Clock(BASE))
    assert _record(store, observed_at=BASE-timedelta(minutes=1), captured_at=BASE,
                   frame_id="old-valid", condition_witnesses_json='{"old":"valid"}')
    # 300 newer failure observations must not silently cap recovery before the valid old read.
    with closing(sqlite3.connect(path)) as db, db:
        for i in range(1,301):
            captured = (BASE+timedelta(seconds=i)).timestamp()
            db.execute("""INSERT INTO observation_snapshots (
                symbol,observed_at,captured_at,frame_id,mark_price,data_health,regime,overlays,
                condition_evidence,condition_revision,level_book_quality,levels_json,
                condition_witnesses_json,written_at,visible_at)
                SELECT symbol,observed_at,?, ?,mark_price,data_health,regime,overlays,
                condition_evidence,condition_revision,level_book_quality,levels_json,NULL,?,?
                FROM observation_snapshots WHERE frame_id='old-valid'
            """, (captured,f"rawless-{i}",captured,captured))
    fetches = []
    cursors = []
    handles = []
    original_connect = store._connect
    class CursorSpy:
        def __init__(self, raw):
            self.raw = raw
            cursors.append(raw)
        @property
        def row_factory(self):
            return self.raw.row_factory
        @row_factory.setter
        def row_factory(self, value):
            self.raw.row_factory = value
        def execute(self, *args):
            return self.raw.execute(*args)
        def fetchmany(self, size):
            rows = self.raw.fetchmany(size)
            fetches.append((size,len(rows)))
            return rows
        def close(self):
            self.raw.close()
    class ConnectionSpy:
        def __init__(self, raw):
            self.raw = raw
            handles.append(raw)
        def cursor(self):
            return CursorSpy(self.raw.cursor())
        def close(self):
            self.raw.close()
    monkeypatch.setattr(store, "_connect", lambda: ConnectionSpy(original_connect()))
    cutoff = BASE+timedelta(minutes=10)
    try:
        with closing(store.iter_recent(" btcusdt ", as_of=cutoff, since=BASE)) as rows:
            first = next(rows)
            assert first.frame_id == "rawless-300"
            assert fetches == [(128,128)]
            # Another writer commits after iteration started; it cannot enter this snapshot.
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("""INSERT INTO observation_snapshots (
                    symbol,observed_at,captured_at,frame_id,mark_price,data_health,regime,overlays,
                    condition_evidence,condition_revision,level_book_quality,levels_json,written_at,visible_at)
                    SELECT symbol,observed_at,captured_at,'concurrent',mark_price,data_health,regime,overlays,
                    condition_evidence,condition_revision,level_book_quality,levels_json,written_at,visible_at
                    FROM observation_snapshots WHERE frame_id='rawless-1'""")
            remainder = list(rows)
        assert len(remainder) == 300 and remainder[-1].frame_id == "old-valid"
        assert "concurrent" not in {row.frame_id for row in remainder}
        assert fetches == [(128,128),(128,128),(128,45),(128,0)]
        assert not handles[-1].in_transaction
        with pytest.raises(sqlite3.ProgrammingError, match="closed cursor"):
            cursors[-1].execute("SELECT 1")
        with closing(store.iter_recent("BTCUSDT", as_of=cutoff, since=BASE)) as rows:
            assert len(list(rows)) == 302
        before_nested = store._pool.nested_checkouts
        with closing(store.iter_recent("BTCUSDT", as_of=cutoff, since=BASE)) as rows:
            next(rows)
        assert not handles[-1].in_transaction
        with pytest.raises(sqlite3.ProgrammingError, match="closed cursor"):
            cursors[-1].execute("SELECT 1")
        # A later checkout reuses the released handle rather than opening a reentrant connection.
        connection = original_connect()
        connection.close()
        assert store._pool.nested_checkouts == before_nested
    finally:
        store.close()


def test_iter_recent_filters_capture_range_and_all_pit_clocks_then_orders(tmp_path):
    from contextlib import closing
    path = tmp_path / "recent-pit.db"
    store = SqliteObservationSnapshotStore(path, knowledge_clock=_Clock(BASE))
    assert _record(store, observed_at=BASE-timedelta(days=5), captured_at=BASE,
                   frame_id="captured-boundary", condition_witnesses_json='{"boundary":true}')
    # Duplicate this valid fixture row with independent clocks to test each predicate.
    cutoff = BASE+timedelta(seconds=10)
    variants = [
        ("late-capture", BASE+timedelta(seconds=11), BASE, BASE, BASE),
        ("late-observed", BASE, BASE+timedelta(seconds=11), BASE, BASE),
        ("late-written", BASE, BASE, BASE+timedelta(seconds=11), BASE),
        ("late-visible", BASE, BASE, BASE, BASE+timedelta(seconds=11)),
        ("unsealed", BASE, BASE, BASE, None),
        ("older-than-since", BASE-timedelta(microseconds=1), BASE, BASE, BASE),
        ("unknown-legacy", BASE, BASE, None, None),
        ("new-capture", BASE+timedelta(seconds=5), BASE-timedelta(days=6), BASE, BASE+timedelta(seconds=5)),
        ("same-capture-later-seq", BASE+timedelta(seconds=5), BASE-timedelta(days=7), BASE, BASE+timedelta(seconds=5)),
    ]
    with closing(sqlite3.connect(path)) as db, db:
        for frame,captured,observed,written,visible in variants:
            db.execute("""INSERT INTO observation_snapshots (
                symbol,observed_at,captured_at,frame_id,mark_price,data_health,regime,overlays,
                condition_evidence,condition_revision,level_book_quality,levels_json,written_at,visible_at)
                SELECT symbol,?,?,?,mark_price,data_health,regime,overlays,
                condition_evidence,condition_revision,level_book_quality,levels_json,?,?
                FROM observation_snapshots WHERE frame_id='captured-boundary'""",
                (observed.timestamp(),captured.timestamp(),frame,
                 None if written is None else written.timestamp(),None if visible is None else visible.timestamp()))
    try:
        rows = list(store.iter_recent("BTCUSDT", as_of=cutoff, since=BASE))
        assert [r.frame_id for r in rows] == ["same-capture-later-seq","new-capture","unknown-legacy","captured-boundary"]
        assert rows[-1].condition_witnesses_json == '{"boundary":true}'
        assert rows[-1].observed_at < BASE  # lower bound is capture time, not watermark
        assert rows[2].written_at is rows[2].visible_at is None
        assert list(store.iter_recent("ETHUSDT", as_of=cutoff, since=BASE)) == []
        assert list(store.iter_recent("BTCUSDT", as_of=BASE-timedelta(seconds=1), since=BASE)) == []
    finally:
        store.close()


def test_iter_recent_mapping_error_and_invalid_clock_release_handles(tmp_path):
    from contextlib import closing
    path = tmp_path / "recent-error.db"
    store = SqliteObservationSnapshotStore(path, knowledge_clock=_Clock(BASE))
    assert _record(store, captured_at=BASE)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE observation_snapshots SET condition_revision='malformed'")
    try:
        before_nested = store._pool.nested_checkouts
        with pytest.raises(ValueError):
            list(store.iter_recent("BTCUSDT", as_of=BASE, since=BASE))
        with pytest.raises(ValueError, match="timezone-aware"):
            list(store.iter_recent("BTCUSDT", as_of=BASE.replace(tzinfo=None), since=BASE))
        with pytest.raises(ValueError, match="timezone-aware"):
            list(store.iter_recent("BTCUSDT", as_of=BASE, since=BASE.replace(tzinfo=None)))
        connection = store._connect()
        try:
            assert not connection.in_transaction
        finally:
            connection.close()
        assert store._pool.nested_checkouts == before_nested
    finally:
        store.close()


# ── U4: kinetics 열 · (symbol, observed_at) 인덱스 · 이벤트-시간 상한 · 좁은 리더 ────────────────


def _kinetics_payload() -> dict:
    return {
        "15m": {
            "timeframe": "15m",
            "horizon_seconds": [900, 1800],
            "z_window_seconds": 86400,
            "formula_version": "kinetics_time_horizon_v1",
            "readings": {
                "open_interest": {
                    "series": "open_interest", "basis": "event_time", "unit": "per_second",
                    "level": 1234.5, "level_z": None,
                    "velocity": {"900": 0.5, "1800": None},
                    "velocity_z": {"900": None, "1800": None},
                    "acceleration": {"900": 0.0, "1800": None},
                    "independent_samples": 40, "max_gap_seconds": 90.0,
                    "span_seconds": 3600.0, "required_seconds": 86400,
                    "bars_available": None, "bars_required": None,
                    "insufficient_history": ["z_window", "horizon:1800"],
                }
            },
        }
    }


def test_kinetics_json_round_trips_and_is_absent_by_default(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    payload = json.dumps(_kinetics_payload(), sort_keys=True)
    assert _record(store, kinetics_json=payload)
    row = store.latest("BTCUSDT")
    assert row.kinetics_json == payload
    assert json.loads(row.kinetics_json) == _kinetics_payload()
    # A producer that derived nothing records SQL NULL, never an empty-but-present block.
    assert _record(store, observed_at=BASE + timedelta(seconds=30), frame_id="frame-2")
    assert store.latest("BTCUSDT").kinetics_json is None


def test_kinetics_column_is_added_to_a_legacy_database(tmp_path) -> None:
    path = tmp_path / "obs.sqlite3"
    store = SqliteObservationSnapshotStore(path)
    _record(store)
    store.close()
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE observation_snapshots RENAME COLUMN kinetics_json TO legacy_spare")
        connection.execute("UPDATE observation_snapshots SET legacy_spare = NULL")
    reopened = SqliteObservationSnapshotStore(path)
    columns = {row[1] for row in sqlite3.connect(path).execute(
        "PRAGMA table_info(observation_snapshots)"
    )}
    assert "kinetics_json" in columns
    # The pre-column row stays valid and honestly reports "not recorded".
    assert reopened.latest("BTCUSDT").kinetics_json is None
    reopened.close()


def test_the_symbol_observed_at_index_exists_after_install(tmp_path) -> None:
    """The per-symbol range scan every read here performs must not be a full table scan.

    Live 2026-09-13: a manage tick logged ``position_marks=1.15s`` of a 2.14s total against a
    table whose only usable index was the identity UNIQUE.
    """
    path = tmp_path / "obs.sqlite3"
    store = SqliteObservationSnapshotStore(path)
    _record(store)
    store.close()
    with sqlite3.connect(path) as connection:
        indexes = {row[1] for row in connection.execute(
            "PRAGMA index_list(observation_snapshots)"
        )}
        assert "idx_observation_snapshots_symbol_observed" in indexes
        keys = tuple(row[2] for row in connection.execute(
            'PRAGMA index_info("idx_observation_snapshots_symbol_observed")'
        ))
        assert keys == ("symbol", "observed_at")
        plan = connection.execute(
            "EXPLAIN QUERY PLAN SELECT observed_at FROM observation_snapshots "
            "WHERE symbol=? AND observed_at>?",
            ("BTCUSDT", 0.0),
        ).fetchall()
        assert any("idx_observation_snapshots_symbol_observed" in str(row) for row in plan)


def test_an_existing_database_gains_the_index_on_open(tmp_path) -> None:
    path = tmp_path / "obs.sqlite3"
    store = SqliteObservationSnapshotStore(path)
    _record(store)
    store.close()
    with sqlite3.connect(path) as connection:
        connection.execute("DROP INDEX idx_observation_snapshots_symbol_observed")
    reopened = SqliteObservationSnapshotStore(path)
    with sqlite3.connect(path) as connection:
        indexes = {row[1] for row in connection.execute(
            "PRAGMA index_list(observation_snapshots)"
        )}
    assert "idx_observation_snapshots_symbol_observed" in indexes
    reopened.close()


def test_marks_by_tick_reads_the_panel_from_a_covering_index(tmp_path) -> None:
    """The covariance panel read must never open a row.

    Live 2026-09-13 19:06 KST (py-spy, 75 s): 2,037 of 2,223 manage-tick samples were inside this
    one query — ``SELECT *`` through the ranking co-routine plus a non-covering index — at 3–4 s
    CPU per 5 s tick against the 4 s lane budget; the manage worker was killed twice. The contract
    is the PLAN the store's own statement resolves to, not a timing: reverting to ``SELECT *`` or
    dropping the index turns this red here instead of in the live lane.
    """
    path = tmp_path / "obs.sqlite3"
    clock = _Clock(BASE + timedelta(seconds=10))
    store = SqliteObservationSnapshotStore(path, knowledge_clock=clock)
    try:
        _record(store, tick_as_of=BASE)
        _record(store, symbol="ETHUSDT", tick_as_of=BASE, mark_price=3000.0)
        # The pool hands this thread ONE handle; ``with`` releases it so the read below checks
        # out the same (traced) handle instead of a nested, untraced one. The trace callback
        # receives the statement with its bindings expanded, so it can be planned as issued.
        statements: list[str] = []
        with store._connect() as connection:
            connection.set_trace_callback(statements.append)
        try:
            assert store.marks_by_tick(
                ["BTCUSDT", "ETHUSDT"], BASE - timedelta(seconds=1), until=clock.value
            ) == [(BASE, "BTCUSDT", 64000.0), (BASE, "ETHUSDT", 3000.0)]
        finally:
            with store._connect() as connection:
                connection.set_trace_callback(None)
        issued = [sql for sql in statements if "ROW_NUMBER() OVER" in sql]
        assert len(issued) == 1, statements
        with store._connect() as connection:
            plan = " | ".join(
                str(row[3]) for row in connection.execute("EXPLAIN QUERY PLAN " + issued[0])
            )
        assert "COVERING INDEX idx_observation_snapshots_symbol_tick_marks" in plan, plan
    finally:
        store.close()


def test_an_existing_database_gains_the_tick_panel_covering_index_on_open(tmp_path) -> None:
    path = tmp_path / "obs.sqlite3"
    store = SqliteObservationSnapshotStore(path)
    _record(store)
    store.close()
    with sqlite3.connect(path) as connection:
        connection.execute("DROP INDEX idx_observation_snapshots_symbol_tick_marks")
    reopened = SqliteObservationSnapshotStore(path)
    with sqlite3.connect(path) as connection:
        keys = tuple(row[2] for row in connection.execute(
            'PRAGMA index_info("idx_observation_snapshots_symbol_tick_marks")'
        ))
    reopened.close()
    assert keys == (
        "symbol", "tick_as_of", "observed_at", "captured_at", "seq",
        "written_at", "visible_at", "mark_price",
    )


def test_marks_after_accepts_a_market_time_ceiling_without_changing_the_knowledge_cut(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    for index in range(4):
        _record(
            store,
            observed_at=BASE + timedelta(minutes=index),
            frame_id=f"frame-{index}",
            mark_price=64000.0 + index,
        )
    everything = store.marks_after("BTCUSDT", BASE - timedelta(minutes=1))
    assert [value for _stamp, value in everything] == [64000.0, 64001.0, 64002.0, 64003.0]
    # Default None keeps the previous behaviour exactly.
    assert store.marks_after("BTCUSDT", BASE - timedelta(minutes=1), observed_until=None) == everything
    bounded = store.marks_after(
        "BTCUSDT", BASE - timedelta(minutes=1), observed_until=BASE + timedelta(minutes=1),
    )
    assert [value for _stamp, value in bounded] == [64000.0, 64001.0]


def test_marks_by_tick_accepts_the_same_market_time_ceiling(tmp_path) -> None:
    # Fixed knowledge clock so the rows' write/seal instants sit inside the knowledge cut below —
    # this test is about the MARKET-time bound, not about visibility sealing.
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3", knowledge_clock=lambda: BASE)
    for index in range(3):
        _record(
            store,
            observed_at=BASE + timedelta(minutes=index),
            frame_id=f"frame-{index}",
            mark_price=64000.0 + index,
            tick_as_of=BASE + timedelta(minutes=index),
        )
    until = BASE + timedelta(hours=1)
    full = store.marks_by_tick(["BTCUSDT"], BASE - timedelta(minutes=1), until=until)
    assert len(full) == 3
    bounded = store.marks_by_tick(
        ["BTCUSDT"], BASE - timedelta(minutes=1), until=until,
        observed_until=BASE + timedelta(minutes=1),
    )
    assert [value for _stamp, _symbol, value in bounded] == [64000.0, 64001.0]


def test_kinetics_samples_expose_the_basis_legs_and_a_usable_obi_only(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3", knowledge_clock=lambda: BASE)
    _record(
        store,
        observed_at=BASE,
        frame_id="frame-0",
        mark_price=64000.0,
        index_price=63900.0,
        obi_json=json.dumps({"usable": True, "imbalance": 0.25}),
    )
    _record(
        store,
        observed_at=BASE + timedelta(seconds=30),
        frame_id="frame-1",
        mark_price=64010.0,
        index_price=63920.0,
        # An unusable census is a recorded REASON, not a zero imbalance.
        obi_json=json.dumps({"usable": False, "reason": "depth_band_truncated", "imbalance": 0.9}),
    )
    _record(
        store,
        observed_at=BASE + timedelta(seconds=60),
        frame_id="frame-2",
        mark_price=64020.0,
        index_price=63930.0,
        obi_json="{not json",
    )
    samples = store.kinetics_samples(
        "BTCUSDT", since=BASE - timedelta(minutes=5), as_of=BASE + timedelta(minutes=5),
    )
    assert [sample[3] for sample in samples] == [0.25, None, None]
    assert [sample[1] for sample in samples] == [64000.0, 64010.0, 64020.0]
    assert [sample[2] for sample in samples] == [63900.0, 63920.0, 63930.0]


def test_kinetics_samples_respect_the_knowledge_cut(tmp_path) -> None:
    path = tmp_path / "obs.sqlite3"
    store = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: BASE + timedelta(hours=1))
    _record(store, observed_at=BASE, frame_id="frame-0")
    store.close()
    reopened = SqliteObservationSnapshotStore(path)
    window = dict(since=BASE - timedelta(hours=2))
    assert reopened.kinetics_samples("BTCUSDT", as_of=BASE + timedelta(minutes=1), **window) == []
    assert reopened.kinetics_samples("BTCUSDT", as_of=BASE + timedelta(hours=2), **window)
    reopened.close()
