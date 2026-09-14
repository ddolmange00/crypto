"""Source outage and runtime restart must still advance known TTL boundaries."""
import asyncio
from datetime import timedelta
import sqlite3

from auto_trade.app.loops.scan_loop import ScanPipeline
from auto_trade.app.types import TickContext
from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore, market_evidence_history
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.setup.materializer import build_hypothesis_set
from tests.auto_trade.app.test_scan import _config
from tests.auto_trade.scan_fixtures import fake_source, fake_materializing_assembly
from tests.auto_trade.setup.test_hypothesis_set import market, opinions, NOW


def test_failed_capture_after_restart_expires_saved_evidence_once(tmp_path, monkeypatch):
    obs_path, scenario_path = tmp_path / "obs.db", tmp_path / "runtime.db"
    clock = [NOW]
    obs = SqliteObservationSnapshotStore(obs_path, knowledge_clock=lambda: clock[0])
    scenarios = SqliteScenarioStore(scenario_path, knowledge_clock=lambda: clock[0])
    state = market()
    hypotheses = build_hypothesis_set(state, opinions(), previous=(), decision_at=NOW)
    obs.record_market_evidence(state)
    scenarios.record_hypotheses("BTCUSDT", hypotheses, as_of=NOW)
    obs.close()
    scenarios.close()
    clock[0] = NOW + timedelta(minutes=5)
    obs = SqliteObservationSnapshotStore(obs_path, knowledge_clock=lambda: clock[0])
    scenarios = SqliteScenarioStore(scenario_path, knowledge_clock=lambda: clock[0])
    def failed_capture(*args, **kwargs):
        raise RuntimeError("fixture source offline")
    monkeypatch.setattr("auto_trade.app.loops.scan_loop.build_symbol_frame", failed_capture)
    pipeline = ScanPipeline(source=fake_source(), assembly=fake_materializing_assembly(), config=_config(),
        clock=lambda: (clock[0], 1.0), monotonic=lambda: 1.0,
        observation_snapshot_store=obs, scenario_store=scenarios)
    for index in range(2):
        report = asyncio.run(pipeline.run_scan(TickContext(tick_id=str(index), started_monotonic=1., deadline_monotonic=20.)))
        assert "fixture source offline" in report.outcomes[0].error
    current = obs.latest_market_evidence("BTCUSDT", as_of=clock[0])
    assert current.as_of == clock[0] and current.transition_reason == "freshness_expired"
    assert "trend:5m:stale" in current.unavailable_refs
    assert all(item.state == "expired" for item in scenarios.read_hypotheses("BTCUSDT", as_of=clock[0]))
    with sqlite3.connect(obs_path) as conn:
        assert len(market_evidence_history(conn, symbol="BTCUSDT", as_of=clock[0])) == 2
    assert obs.latest_market_evidence("BTCUSDT", as_of=NOW) == state
    obs.close()
    scenarios.close()
