"""ScanPipeline appends each coherent snapshot's observation SUMMARY to the always-visible plane.

Locks that a scan records one per-symbol observation-summary row at the coherent watermark mirroring
what the bot observed (mark, regime + overlays, VPVR levels, health), is idempotent across replayed
ticks (same watermark), and never lets an observation-store fault abort the scan (fail-soft).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3

from auto_trade.app.scan import ScanPipeline
from auto_trade.app.types import TickContext
from auto_trade.infra.config import RuntimeConfig, RuntimeMode
from auto_trade.infra.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.observe.models import MarketRegime
from tests.auto_trade.scan_fixtures import (
    BASE,
    BASE_PRICE,
    clock,
    fake_materializing_assembly,
    fake_source,
)


def _config():
    return RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",))


def _pipeline(store):
    return ScanPipeline(
        source=fake_source(),
        assembly=fake_materializing_assembly(),
        config=_config(),
        clock=clock,
        monotonic=lambda: 0.0,
        observation_snapshot_store=store,
    )


def _tick():
    return TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)


def test_scan_records_observation_summary(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    asyncio.run(_pipeline(store).run_scan(_tick()))

    row = store.latest("BTCUSDT")
    assert row is not None
    assert row.observed_at == BASE  # the coherent watermark (point-in-time)
    assert row.mark_price is not None and abs(row.mark_price - BASE_PRICE) < 1.0
    # regime is one of the bot's own labels (mirror — not re-judged here)
    assert row.regime in {regime.value for regime in MarketRegime}
    assert row.data_health == "healthy"  # mark is VALID in the fixture
    # evidence survives verbatim (carries adx/hurst/atr percentile the classifier emitted)
    evidence = json.loads(row.condition_evidence)
    assert isinstance(evidence, list) and any("regime=" in line for line in evidence)
    # the VPVR level book was summarized; the satisfiable-anchor fixture always emits a POC node
    levels = json.loads(row.levels_json)
    assert any(node["kind"] == "vpvr_poc" for node in levels["nodes"])


def test_observation_summary_idempotent_across_replayed_ticks(tmp_path) -> None:
    path = tmp_path / "obs_snap.sqlite3"
    store = SqliteObservationSnapshotStore(path)
    pipeline = _pipeline(store)
    asyncio.run(pipeline.run_scan(_tick()))
    asyncio.run(pipeline.run_scan(_tick()))  # same clock -> same watermark -> INSERT OR IGNORE no-op
    with sqlite3.connect(path) as connection:
        count = connection.execute("SELECT COUNT(*) FROM observation_snapshots").fetchone()[0]
    assert count == 1


class _RaisingStore:
    def record(self, *args, **kwargs):
        raise RuntimeError("observation store unavailable")

    def maybe_prune(self, *args, **kwargs):
        raise RuntimeError("observation store unavailable")


def test_scan_survives_observation_store_failure(tmp_path) -> None:
    report = asyncio.run(_pipeline(_RaisingStore()).run_scan(_tick()))
    # the scan completes and publishes its symbol despite the summary store raising (fail-soft).
    assert report.symbols_scanned == 1
