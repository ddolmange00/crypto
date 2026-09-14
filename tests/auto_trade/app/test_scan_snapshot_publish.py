"""ScanPipeline (I-4a) publishes each captured snapshot to the shared registry when wired."""

from __future__ import annotations

import asyncio

from auto_trade.app.bootstrap import _mark_freshness_policy
from auto_trade.app.loops.scan_loop import ScanPipeline
from auto_trade.app.snapshot_registry import CoherentSnapshotRegistry
from auto_trade.app.types import TickContext
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from tests.auto_trade.scan_fixtures import (
    clock,
    fake_materializing_assembly,
    fake_source,
)


def _config():
    return RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",))


def _pipeline(registry):
    return ScanPipeline(
        source=fake_source(),
        assembly=fake_materializing_assembly(),
        config=_config(),
        clock=clock,
        monotonic=lambda: 0.0,
        snapshot_registry=registry,
    )


def test_scan_publishes_captured_snapshot_to_registry() -> None:
    registry = CoherentSnapshotRegistry(_mark_freshness_policy())
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(_pipeline(registry).run_scan(tick))

    # Return contract unchanged: still one scanned symbol.
    assert report.symbols_scanned == 1
    latest = registry.latest()
    assert "BTCUSDT" in latest
    assert latest["BTCUSDT"].symbol == "BTCUSDT"
    assert latest["BTCUSDT"].data_health.state.value == "healthy"


def test_scan_without_registry_still_runs() -> None:
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)
    report = asyncio.run(_pipeline(None).run_scan(tick))
    assert report.symbols_scanned == 1
