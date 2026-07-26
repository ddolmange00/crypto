"""ScanPipeline appends each coherent snapshot's observation SUMMARY to the always-visible plane.

Locks that a scan records one per-symbol observation-summary row at the coherent watermark mirroring
what the bot observed (mark, regime + overlays, VPVR levels, health), is idempotent across replayed
ticks (same watermark), and never lets an observation-store fault abort the scan (fail-soft).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3

from auto_trade.app.scan import ScanPipeline, _summarize_levels
from auto_trade.app.types import TickContext
from auto_trade.infra.config import RuntimeConfig, RuntimeMode
from auto_trade.infra.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.observe.models import MarketRegime
from tests.auto_trade.manage.test_payoff import _book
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


def test_levels_summary_records_which_horizons_abstained(tmp_path) -> None:
    """LV-1(codex S2): 빈 파티션의 **사유**가 영속돼야 사후 복기가 가능하다.

    abstain(윈도 range <= 왕복 수수료 -> 노드 미발행)과 "정상 판정했는데 그쪽에 레벨이 없음"은
    직렬화가 같으면 영원히 구분되지 않는다 — 봇이 어느 상태에서 행동했는지 복구할 수 없다.
    """
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    asyncio.run(_pipeline(store).run_scan(_tick()))

    levels = json.loads(store.latest("BTCUSDT").levels_json)
    assert levels["structure_abstained_timeframes"] == []  # 키는 항상 존재(정상 = 빈 목록)

    # abstain 이 있는 책은 그 지평을 그대로 싣는다(요약은 재판정하지 않는 거울).
    assert _summarize_levels(_book(abstained=("3m",)), 100.0)[
        "structure_abstained_timeframes"
    ] == ["3m"]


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
