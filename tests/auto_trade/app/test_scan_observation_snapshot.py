"""ScanPipeline appends each coherent snapshot's observation SUMMARY to the always-visible plane.

Locks that a scan records one per-symbol observation-summary row at the coherent watermark mirroring
what the bot observed (mark, regime + overlays, VPVR levels, health), is idempotent across replayed
ticks (same watermark), and never lets an observation-store fault abort the scan (fail-soft).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import replace
from datetime import timedelta
from urllib.parse import urlsplit

from auto_trade.app.scan import ScanPipeline, _summarize_bar_flow, _summarize_levels
from auto_trade.app.types import TickContext
from auto_trade.infra.config import RuntimeConfig, RuntimeMode
from auto_trade.infra.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.observe.builder import build_symbol_snapshot
from auto_trade.observe.health import FieldRequirement
from auto_trade.observe.indicators import BAR_FLOW_LOOKBACK
from auto_trade.observe.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    Timeframe,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed
from auto_trade.observe.sources.binance_rest import BinancePublicRestSource, PREMIUM_INDEX_PATH
from tests.auto_trade.manage.test_payoff import _book
from tests.auto_trade.scan_fixtures import (
    BASE,
    BASE_PRICE,
    FakeScanTransport,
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
    assert row.index_price is None  # missing index leg remains honest NULL
    # regime is one of the bot's own labels (mirror — not re-judged here)
    assert row.regime in {regime.value for regime in MarketRegime}
    assert row.data_health == "healthy"  # mark is VALID in the fixture
    # evidence survives verbatim (carries adx/hurst/atr percentile the classifier emitted)
    evidence = json.loads(row.condition_evidence)
    assert isinstance(evidence, list) and any("regime=" in line for line in evidence)
    # the VPVR level book was summarized; the satisfiable-anchor fixture always emits a POC node
    levels = json.loads(row.levels_json)
    assert any(node["kind"] == "vpvr_poc" for node in levels["nodes"])


def test_scan_publishes_same_market_evidence_to_registry_thesis_and_durable_history(tmp_path):
    from auto_trade.app.snapshot_registry import CoherentSnapshotRegistry
    from auto_trade.observe.quality import FreshnessPolicy
    from auto_trade.infra.scenario_store import SqliteScenarioStore
    obs = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3", knowledge_clock=lambda: BASE)
    scenarios = SqliteScenarioStore(tmp_path / "scenario.sqlite3", knowledge_clock=lambda: BASE)
    registry = CoherentSnapshotRegistry(FreshnessPolicy(90., 90.))
    pipeline = ScanPipeline(source=fake_source(), assembly=fake_materializing_assembly(),
        config=_config(), clock=clock, monotonic=lambda: 0., observation_snapshot_store=obs,
        scenario_store=scenarios, snapshot_registry=registry)
    try:
        report = asyncio.run(pipeline.run_scan(_tick()))
        assert report.total_materialized > 0
        state = obs.latest_market_evidence("BTCUSDT", as_of=BASE)
        assert state is not None
        assert registry.latest()["BTCUSDT"].market_evidence.digest == state.digest
        hypotheses = scenarios.read_hypotheses("BTCUSDT", as_of=BASE)
        assert hypotheses
        assert all(item.source_state_digest == state.digest for item in hypotheses)
        with sqlite3.connect(tmp_path / "scenario.sqlite3") as db:
            rows = db.execute("SELECT candidate_json FROM scenarios").fetchall()
            assert rows
            assert all("market_state:"+state.digest in json.loads(row[0])["thesis_plan"]["evidence_refs"] for row in rows)
        asyncio.run(pipeline.run_scan(_tick()))
        with sqlite3.connect(tmp_path / "obs.sqlite3") as db:
            assert db.execute("SELECT count(*) FROM market_evidence_states").fetchone()[0] == 1
        with sqlite3.connect(tmp_path / "scenario.sqlite3") as db:
            assert db.execute("SELECT count(*) FROM hypothesis_sets").fetchone()[0] == 1
    finally:
        scenarios.close()
        obs.close()


def test_scan_keeps_same_watermark_condition_revisions_and_their_witnesses(tmp_path):
    from auto_trade.observe.models import condition_witnesses_from_json
    from auto_trade.observe.sources.binance_ws import ForceOrderCollector
    from auto_trade.observe.quality import ReceptionStatus

    store = SqliteObservationSnapshotStore(tmp_path / "observations.sqlite3", knowledge_clock=lambda: BASE)
    collector = ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = (BASE - timedelta(minutes=2)).timestamp()
    pipeline = _pipeline(store)
    pipeline._force_order_collector = collector
    try:
        asyncio.run(pipeline.run_scan(_tick()))
        first = store.latest("BTCUSDT", as_of=BASE)
        first_fact = condition_witnesses_from_json(first.condition_witnesses_json)["liquidation_cascade"]
        assert first_fact.usable and first_fact.reception_status is ReceptionStatus.NO_EVENT
        # A disconnected read at exactly the same capture/watermark is a new frame.
        collector._covered_since_wall = None
        asyncio.run(pipeline.run_scan(_tick()))
        second = store.latest("BTCUSDT", as_of=BASE)
        second_fact = condition_witnesses_from_json(second.condition_witnesses_json)["liquidation_cascade"]
        assert not second_fact.usable
        assert second_fact.observation.connected is False
        assert first.observed_at == second.observed_at and first.frame_id != second.frame_id
        assert second.visible_at == BASE
        asyncio.run(pipeline.run_scan(_tick()))
        with sqlite3.connect(tmp_path / "observations.sqlite3") as db:
            assert db.execute("SELECT COUNT(*) FROM observation_snapshots").fetchone()[0] == 2
            assert db.execute("SELECT frame_id FROM observation_snapshots ORDER BY seq").fetchall() == [
                (first.frame_id,), (second.frame_id,)]
    finally:
        store.close()


def test_scan_persists_valid_index_price_without_deriving_a_signal(tmp_path) -> None:
    class IndexPriceTransport(FakeScanTransport):
        def fetch(self, request):
            response = super().fetch(request)
            if urlsplit(request.url).path != PREMIUM_INDEX_PATH:
                return response
            payload = json.loads(response.body)
            payload["indexPrice"] = "63950.25"
            return replace(response, body=json.dumps(payload))

    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    pipeline = ScanPipeline(
        source=BinancePublicRestSource(IndexPriceTransport()),
        assembly=fake_materializing_assembly(),
        config=_config(),
        clock=clock,
        monotonic=lambda: 0.0,
        observation_snapshot_store=store,
    )
    asyncio.run(pipeline.run_scan(_tick()))

    row = store.latest("BTCUSDT")
    assert row is not None and row.index_price == 63950.25


def test_scan_persists_typed_obi_census_payload(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    pipeline = ScanPipeline(
        source=fake_source(),
        assembly=fake_materializing_assembly(),
        config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",)),
        clock=clock,
        monotonic=lambda: 0.0,
        observation_snapshot_store=store,
    )

    asyncio.run(pipeline.run_scan(_tick()))

    row = store.latest("BTCUSDT")
    assert row is not None
    payload = json.loads(row.obi_json)
    assert payload["usable"] is True
    assert payload["formula_version"] == "symmetric_mid_notional_v1"
    assert payload["imbalance"] > 0.0
    assert payload["last_update_id"] == 42


def test_obi_census_survives_a_downstream_level_builder_failure(tmp_path, monkeypatch) -> None:
    def fail_levels(*_args, **_kwargs):
        raise RuntimeError("level fault")

    monkeypatch.setattr("auto_trade.app.scan.build_level_book", fail_levels)
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")

    report = asyncio.run(_pipeline(store).run_scan(_tick()))

    assert report.outcomes[0].error is not None
    row = store.latest("BTCUSDT")
    assert row is not None
    assert json.loads(row.obi_json)["reason"] == "observed"
    levels = json.loads(row.levels_json)
    assert row.level_book_quality == "unusable"
    assert levels["error"] == "level_build_failed:RuntimeError"


def test_levels_summary_records_which_horizons_abstained(tmp_path) -> None:
    """LV-1(codex S2): 빈 파티션의 **사유**가 영속돼야 사후 복기가 가능하다.

    abstain(윈도 range <= 왕복 수수료 -> 노드 미발행)과 "정상 판정했는데 그쪽에 레벨이 없음"은
    직렬화가 같으면 영원히 구분되지 않는다 — 봇이 어느 상태에서 행동했는지 복구할 수 없다.
    """
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    asyncio.run(_pipeline(store).run_scan(_tick()))

    levels = json.loads(store.latest("BTCUSDT").levels_json)
    assert levels["structure_abstained_timeframes"] == ["1m"]  # B1: 1m = 계기 창, 프로파일 최소 미만 = 미판정 지평(설계)  # 키는 항상 존재(정상 = 빈 목록)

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


# ------------------------- DC-2: the per-timeframe order-flow summary is persisted -------------------------


def _flow_snapshot(*, with_taker: bool):
    """One built snapshot whose H1 window optionally carries the DC-1 taker aggregates."""
    bars = tuple(
        CandleBar(
            open_time=BASE - timedelta(hours=30 - index),
            close_time=BASE - timedelta(hours=29 - index),
            open=100.0 + index,
            high=101.0 + index,
            low=99.0 + index,
            close=100.0 + index,
            volume=10.0,
            taker_buy_volume=(10.0 + (2.0, -2.0, 0.0)[index % 3]) / 2.0 if with_taker else None,
        )
        for index in range(30)
    )
    return build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={
            "mark": Observed(
                100.0,
                FieldMeta(
                    source="binance_futures_public",
                    event_time=BASE - timedelta(seconds=1),
                    received_time=BASE,
                    received_monotonic=1.0,
                    sequence=1,
                    quality=FieldQuality.VALID,
                ),
            )
        },
        candles={Timeframe.H1: bars},
        requirements=(FieldRequirement("mark", 5, 5),),
        market_conditions=MarketConditionSet(MarketRegime.TREND, frozenset(), ("trend",), BASE, 1),
        captured_at=BASE,
        monotonic_now=2.0,
    )


def test_bar_flow_summary_quotes_the_snapshot_facts_verbatim() -> None:
    snapshot = _flow_snapshot(with_taker=True)
    summary = _summarize_bar_flow(snapshot)
    facts = snapshot.bar_flow_facts[Timeframe.H1]

    # A mirror, not a re-derivation: every value is the organ's own reading, keyed by timeframe.
    assert set(summary) == {Timeframe.H1.value}
    assert summary[Timeframe.H1.value] == {
        "formula_version": facts.formula_version,
        "cutoff_policy": facts.cutoff_policy,
        "lookback": facts.lookback,
        "delta_ratio": facts.delta_ratio,
        "delta_z": facts.delta_z,
        "delta_z_baseline_bars": facts.delta_z_baseline_bars,
        "window_bars": len(snapshot.candles[Timeframe.H1]),
        "cvd_slope": facts.cvd_slope,
        "divergence": facts.divergence,
    }
    # Pooling precondition: the z's sample size and the window it was measured over are recorded, and
    # neither is reconstructible later. Here the window has no taker holes, so baseline = window - 1.
    # (the newest of the 30 fixture bars closes AT captured_at and is truncated by the watermark)
    assert facts.delta_z_baseline_bars == len(snapshot.candles[Timeframe.H1]) - 1 == 28
    # The window carries the aggregates, so the distribution-free reads are present ...
    assert facts.delta_ratio is not None and facts.cvd_slope is not None
    # ... and the summary survives JSON round-tripping unchanged (what the durable row stores).
    assert json.loads(json.dumps(summary)) == summary


def test_bar_flow_summary_keeps_abstained_members_as_explicit_nulls() -> None:
    # A window whose source carried no taker aggregate: the row still exists with every member null,
    # so "the bot observed nothing here" is recoverable — never confused with "not recorded".
    summary = _summarize_bar_flow(_flow_snapshot(with_taker=False))

    assert summary[Timeframe.H1.value] == {
        "formula_version": "bar_flow_prior_baseline_v1",
        "cutoff_policy": "include_latest_closed",
        "lookback": BAR_FLOW_LOOKBACK,
        "delta_ratio": None,
        "delta_z": None,
        # 0 baseline bars against a 29-bar window = "the source carried no taker aggregate", which is a
        # different diagnosis from "the window was too short" — both recoverable only because the pair
        # is recorded.
        "delta_z_baseline_bars": 0,
        "window_bars": 29,
        "cvd_slope": None,
        "divergence": None,
    }


def test_bar_flow_summary_is_absent_when_no_facts_were_derived() -> None:
    # A producer that derived no facts records SQL NULL (not an empty dict) — no fabricated plane.
    snapshot = replace(
        _flow_snapshot(with_taker=True),
        candles={},
        trend_facts={},
        bar_flow_facts={},
        range_vol_facts={},
    )
    assert _summarize_bar_flow(snapshot) is None


def test_scan_records_the_bar_flow_summary_per_timeframe(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    asyncio.run(_pipeline(store).run_scan(_tick()))

    row = store.latest("BTCUSDT")
    flow = json.loads(row.bar_flow_json)
    # One entry per timeframe the live scan derived facts for, each carrying the declared reads.
    assert flow, "the scan must persist the per-timeframe flow summary"
    for timeframe, reads in flow.items():
        assert timeframe in {member.value for member in Timeframe}
        assert set(reads) == {
            "formula_version",
            "cutoff_policy",
            "lookback",
            "delta_ratio",
            "delta_z",
            "delta_z_baseline_bars",
            "window_bars",
            "cvd_slope",
            "divergence",
        }
        assert reads["lookback"] == BAR_FLOW_LOOKBACK
        # Every persisted row carries the sample size + window of its own z (pooling validity).
        assert reads["window_bars"] >= 1
        assert reads["delta_z_baseline_bars"] <= reads["window_bars"] - 1


def test_scan_records_the_range_vol_summary_per_timeframe(tmp_path) -> None:
    # S1a mirror: the scan lane persists the per-timeframe GK/RS facts VERBATIM (organ ran in
    # observe/builder — the summary never re-derives the estimator math), with the measurement
    # horizons beside the values (pooling validity, same contract as the DC-2 flow summary).
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    asyncio.run(_pipeline(store).run_scan(_tick()))

    row = store.latest("BTCUSDT")
    range_vol = json.loads(row.range_vol_json)
    assert range_vol, "the scan must persist the per-timeframe range-vol summary"
    for timeframe, reads in range_vol.items():
        assert timeframe in {member.value for member in Timeframe}
        assert set(reads) == {
            "formula_version",
            "cutoff_policy",
            "gk_vol",
            "rs_vol",
            "gk_pct",
            "samples",
            "baseline_bars",
            "window_bars",
        }
        assert reads["window_bars"] >= 1
        assert 0 <= reads["samples"] <= reads["window_bars"]
        if reads["gk_vol"] is not None:
            assert reads["gk_vol"] >= 0.0
        if reads["gk_pct"] is not None:
            assert 0.0 <= reads["gk_pct"] <= 100.0
            assert reads["baseline_bars"] >= 1
