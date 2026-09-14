"""ScanPipeline (42i-h) appends each coherent snapshot to the flow-observation history when wired.

Locks that a scan records one point-in-time row at the coherent watermark carrying the fixture's
OI/taker/funding/mark, is idempotent across replayed ticks (same watermark), keeps the field-name keys
in sync with the producer SSOT, and never lets a history-store fault abort the scan (fail-soft).
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from auto_trade.app.loops.scan_loop import ScanPipeline, _OI_FIELD, _TAKER_FIELD
from auto_trade.app.types import TickContext
from auto_trade.storage.config import APP_SCAN_INTERVAL_KEY, RuntimeConfig, RuntimeMode
from auto_trade.storage.flow_observations import SqliteFlowObservationStore
from auto_trade.market_data.sources.binance_rest import CORE_FIELD_NAMES
from tests.auto_trade.scan_fixtures import (
    BASE,
    clock,
    fake_materializing_assembly,
    fake_source,
)


def _config(*, scan_interval=None):
    tuning = {} if scan_interval is None else {APP_SCAN_INTERVAL_KEY: scan_interval}
    return RuntimeConfig(
        mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",), numeric_tuning=tuning
    )


def _pipeline(store):
    return ScanPipeline(
        source=fake_source(),
        assembly=fake_materializing_assembly(),
        config=_config(),
        clock=clock,
        monotonic=lambda: 0.0,
        flow_observation_store=store,
    )


def _tick():
    return TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)


def test_scan_records_point_in_time_flow_observation(tmp_path) -> None:
    store = SqliteFlowObservationStore(tmp_path / "obs.sqlite3")
    asyncio.run(_pipeline(store).run_scan(_tick()))

    rows = store.oi_price_samples("BTCUSDT", BASE - timedelta(hours=1), BASE + timedelta(hours=1))
    assert len(rows) == 1
    epoch, oi, mark = rows[0]
    assert epoch == BASE.timestamp()  # observed_at == the coherent watermark (point-in-time)
    assert oi == pytest.approx(12345.6)
    assert mark == pytest.approx(64000.0)
    window = store.read_window_snapshot(
        "BTCUSDT",
        oi_since=BASE - timedelta(hours=1),
        taker_since=BASE - timedelta(hours=1),
        funding_since=BASE - timedelta(days=1),
        as_of=BASE,
    )
    assert len(window.oi) == 1
    assert window.oi[0][0] == BASE.timestamp()
    assert window.oi[0][1] == pytest.approx(12345.6)

    taker = store.taker_buckets("BTCUSDT", BASE - timedelta(days=1), BASE + timedelta(days=1))
    assert len(taker) == 1 and taker[0][1] == pytest.approx(1.05)
    funding = store.funding_settlements("BTCUSDT", BASE - timedelta(days=30), BASE + timedelta(days=1))
    assert len(funding) == 1 and funding[0][1] == pytest.approx(0.0001)


def test_scan_flow_observation_is_idempotent_across_replayed_ticks(tmp_path) -> None:
    store = SqliteFlowObservationStore(tmp_path / "obs.sqlite3")
    pipeline = _pipeline(store)
    asyncio.run(pipeline.run_scan(_tick()))
    asyncio.run(pipeline.run_scan(_tick()))  # same clock -> same watermark -> INSERT OR IGNORE no-op
    rows = store.oi_price_samples("BTCUSDT", BASE - timedelta(hours=1), BASE + timedelta(hours=1))
    assert len(rows) == 1


def test_flow_observation_field_names_track_producer_ssot() -> None:
    # drift-lock: the literal OI/taker keys must stay members of the producer core field set.
    assert _OI_FIELD in CORE_FIELD_NAMES
    assert _TAKER_FIELD in CORE_FIELD_NAMES


def test_scan_derives_mark_age_from_cadence_under_policy_cap() -> None:
    pipeline = ScanPipeline(
        source=fake_source(),
        assembly=fake_materializing_assembly(),
        config=_config(scan_interval=10.0),
        clock=clock,
        monotonic=lambda: 0.0,
    )
    assert pipeline._mark_max_age_seconds == 30.0


class _RaisingStore:
    def record(self, *args, **kwargs):
        raise RuntimeError("flow store unavailable")

    def maybe_prune(self, *args, **kwargs):
        raise RuntimeError("flow store unavailable")


def test_scan_survives_flow_store_failure(tmp_path) -> None:
    report = asyncio.run(_pipeline(_RaisingStore()).run_scan(_tick()))
    # the scan completes and publishes its symbol despite the history store raising (fail-soft).
    assert report.symbols_scanned == 1
