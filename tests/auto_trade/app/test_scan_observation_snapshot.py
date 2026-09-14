"""ScanPipeline appends each coherent snapshot's observation SUMMARY to the always-visible plane.

Locks that a scan records one per-symbol observation-summary row at the coherent watermark mirroring
what the bot observed (mark, regime + overlays, VPVR levels, health), is idempotent across replayed
ticks (same watermark), and never lets an observation-store fault abort the scan (fail-soft).
"""

from __future__ import annotations

import asyncio
import json
import math
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest

from auto_trade.app.loops.scan_loop import ScanPipeline, _summarize_bar_flow, _summarize_levels
from auto_trade.app.types import TickContext
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
    near_level_summary,
)
from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.market_data.builder import build_symbol_snapshot
from auto_trade.market_data.health import FieldRequirement
from auto_trade.market_data.indicators import bar_flow_lookback
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource, PREMIUM_INDEX_PATH
from tests.auto_trade.position.test_payoff import _book
from tests.auto_trade.scan_fixtures import (
    BASE,
    BASE_PRICE,
    FakeScanTransport,
    clock,
    fake_materializing_assembly,
    fake_source,
)


#: 근거리 파티션 픽스처의 워터마크 — ``tests/auto_trade/position/test_payoff`` 의 ``_book`` 과 같은
#: 시각을 쓰면 두 픽스처가 한 파일에서 섞일 때 provenance 불변식이 함께 움직인다.
NEAR_WM = datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc)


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
    from auto_trade.market_data.quality import FreshnessPolicy
    from auto_trade.storage.scenario_store import SqliteScenarioStore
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
    from auto_trade.market_data.models import condition_witnesses_from_json
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector
    from auto_trade.market_data.quality import ReceptionStatus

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

    monkeypatch.setattr("auto_trade.app.loops.scan_loop.build_level_book", fail_levels)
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
    # U9-b2: 1m 은 더 이상 기권하지 않는다. 구 fetch 맵의 1m 창은 8봉(``minimum_candles`` 10 미만)
    # 이라 **이력이 없어서** 미판정이었을 뿐, 정책이 그렇게 정한 것이 아니었다 — 시간 지평 창이
    # 들어오면서 1m 도 구조 창(100봉)을 채운다. 키가 항상 존재한다는 계약은 그대로다.
    assert levels["structure_abstained_timeframes"] == []

    # abstain 이 있는 책은 그 지평을 그대로 싣는다(요약은 재판정하지 않는 거울).
    assert _summarize_levels(_book(abstained=("3m",)), 100.0)[
        "structure_abstained_timeframes"
    ] == ["3m"]


# ── U14: 근거리 파티션(U12 ``LevelBook.near_levels``)의 관측 거울 ──────────────────────
# U12 는 진입을 **거절하는** 계보를 만들었지만(``scenario/structure_location``) 관측면에 그
# 사본을 남기지 않았다 — 사후 복기가 사유 코드는 보고 그 사유가 가리키는 선은 못 보는 상태.


def _near_level(
    mid: float, *, role: LevelRole, timeframe: str = "3m",
    touches: int = 3, rejections: int = 2, half_width: float = 0.05,
) -> Level:
    """한 근거리 레벨 — 되돌림 증거를 실은 SWING 계보 레벨(생산자 ``levels/book`` 과 같은 모양)."""
    return Level(
        id=f"near-{timeframe}-{mid}",
        symbol="BTCUSDT",
        role=role,
        kind=LevelKind.SWING,
        lo=mid - half_width,
        mid=mid,
        hi=mid + half_width,
        base_strength=0.4,
        uncertainty=half_width,
        evidence=LevelEvidence(touch_count=touches, rejection_count=rejections),
        provenance=(
            LevelProvenance(
                source="swing_pivot_cluster",
                timeframe=timeframe,
                observed_at=NEAR_WM - timedelta(minutes=6),
                confirmed_at=NEAR_WM - timedelta(minutes=3),
                input_frame_id="frame-near",
            ),
        ),
    )


def _near_book(*near_levels: Level) -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-near",
        as_of=NEAR_WM,
        watermark=NEAR_WM,
        config_fingerprint="fp",
        supports=(),
        resistances=(),
        nodes=(),
        quality=LevelBookQuality.VALID,
        near_levels=tuple(near_levels),
    )


def test_levels_summary_mirrors_the_near_partition_with_its_rejection_evidence() -> None:
    """근거리 레벨은 좌표만이 아니라 **밴드와 되돌림 증거**까지 실려야 사후 복기가 가능하다.

    게이트(``scenario/structure_location``)가 보는 것이 정확히 그 둘이다: 진입이 밴드 안에 서
    있었는가(``lo..hi``)와 그 선이 실제로 되돌린 적이 있는가(``rejection_count``). 가격 하나만
    남기면 원장은 "거기 선이 있었다"까지만 말하고 "그래서 막혔다"는 재구성되지 않는다.
    """
    level = _near_level(99.5, role=LevelRole.SUPPORT, touches=5, rejections=3)
    summary = _summarize_levels(_near_book(level), 100.0)

    assert summary["near_levels_truncated"] == 0
    assert summary["near_levels"] == [
        {
            "id": level.id,
            "lo": level.lo,
            "mid": 99.5,
            "hi": level.hi,
            "role": "support",
            "timeframe": "3m",
            "touch_count": 5,
            "rejection_count": 3,
            "newest_touch_at": level.provenance[0].observed_at.timestamp(),
            "confirmed_at": level.provenance[0].confirmed_at.timestamp(),
            "base_strength": level.base_strength,
        }
    ]
    # 직렬화 SSOT 는 한 곳뿐이다 — 데스크의 라이브 평면이 같은 함수를 부른다(모양 이원화 금지).
    assert dict(near_level_summary(level)) == summary["near_levels"][0]


def test_the_near_partition_is_capped_by_proximity_and_says_how_much_it_dropped() -> None:
    """상한은 **마크에 가까운 순**으로 자르고, 자른 개수를 행에 남긴다(조용한 절단 금지).

    ``near_levels`` 는 두 role 이 섞인 하나의 오름차순 사다리라 S/R 파티션처럼 "앞에서 N 개"가
    곧 "가장 가까운 N 개"가 아니다 — 마크 위아래로 고르게 잘려야 화면과 복기가 같은 지형을 본다.
    """
    mark = 100.0
    # 상한(8)보다 2 개 많은 10 개: 마크에서 가장 먼 양 끝(95.0·105.0)이 떨어져야 한다.
    prices = [95.0, 97.0, 98.0, 99.0, 99.5, 100.5, 101.0, 102.0, 103.0, 105.0]
    levels = tuple(
        _near_level(
            price,
            role=LevelRole.SUPPORT if price < mark else LevelRole.RESISTANCE,
            half_width=0.01,
        )
        for price in prices
    )
    summary = _summarize_levels(_near_book(*levels), mark)

    kept = [entry["mid"] for entry in summary["near_levels"]]
    assert kept == [97.0, 98.0, 99.0, 99.5, 100.5, 101.0, 102.0, 103.0]
    assert summary["near_levels_truncated"] == 2
    # 남은 것은 책과 같은 **오름차순**으로 나간다(거울은 생산자에 없는 순서를 만들지 않는다).
    assert kept == sorted(kept)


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
            open_time=BASE - timedelta(hours=60 - index),
            close_time=BASE - timedelta(hours=59 - index),
            open=100.0 + index,
            high=101.0 + index,
            low=99.0 + index,
            close=100.0 + index,
            volume=10.0,
            taker_buy_volume=(10.0 + (2.0, -2.0, 0.0)[index % 3]) / 2.0 if with_taker else None,
        )
        # 60봉 = 정책 CVD 지평(H1 M = 50봉) + 여유. 30봉이던 구 픽스처는 지평이 ATR 기간(14)에
        # 묶여 있을 때만 CVD 를 냈다 — 창을 지평에 맞추지, 지평을 창에 맞추지 않는다.
        for index in range(60)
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
    # (the newest fixture bar closes AT captured_at and is truncated by the watermark)
    assert facts.delta_z_baseline_bars == len(snapshot.candles[Timeframe.H1]) - 1 == 58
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
        "lookback": bar_flow_lookback(Timeframe.H1),
        "delta_ratio": None,
        "delta_z": None,
        # 0 baseline bars against a full window = "the source carried no taker aggregate", which is a
        # different diagnosis from "the window was too short" — both recoverable only because the pair
        # is recorded.
        "delta_z_baseline_bars": 0,
        "window_bars": 59,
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
        kinetics_facts={},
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
        assert reads["lookback"] == bar_flow_lookback(Timeframe(timeframe))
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


# ── U4: kinetics 블록의 부착·영속·frame_id 불변, 청산 프린트 내구화 ─────────────────────────────


def test_the_builder_attaches_kinetics_outside_the_frame_fingerprint() -> None:
    """A derived block must not re-key the frame: it is a pure function of already-hashed inputs."""
    from auto_trade.market_data.capture import build_symbol_frame
    from auto_trade.market_data.kinetics import KINETICS_HORIZON_SECONDS
    from tests.auto_trade.scan_fixtures import SCAN_FETCH_LIMITS

    plain = build_symbol_frame(fake_source(), "BTCUSDT", clock=clock,
                               fetch_limits=SCAN_FETCH_LIMITS)
    history = {
        # ``basis`` has no venue history endpoint, so it exercises the store-backed reader path.
        "basis": tuple(
            ((BASE - timedelta(seconds=45 * (40 - index))).timestamp(), 0.0001 * index)
            for index in range(40)
        )
    }
    with_history = build_symbol_frame(
        fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS,
        kinetics_history_reader=lambda symbol, decision_at: history,
    )
    assert plain.frame_id == with_history.frame_id
    assert plain.kinetics_facts and with_history.kinetics_facts
    # Only timeframes the horizon policy covers AND the frame carries candles for.
    for timeframe in with_history.kinetics_facts:
        assert timeframe in KINETICS_HORIZON_SECONDS
        assert timeframe in with_history.candles
    # Supplying history CHANGES the readings without changing the frame identity.
    covered = sorted(with_history.kinetics_facts, key=lambda item: item.value)[0]
    assert with_history.kinetics_facts[covered].readings["basis"].level == pytest.approx(0.0039)
    assert plain.kinetics_facts[covered].readings["basis"].level is None
    # The OI series is fed by the venue's own openInterestHist window (fetched in capture, not
    # supplied by the reader — a restart must not blind the OI rates) PLUS this frame's own
    # observation as its newest point, so the kinetics level and ``snapshot.fields`` can never
    # disagree on the same frame.
    oi = plain.kinetics_facts[covered].readings["open_interest"]
    assert oi.level == pytest.approx(plain.fields["open_interest"].value)
    assert oi.independent_samples == 2  # the venue bucket + this frame


def test_a_failing_history_reader_costs_the_frame_its_rates_not_its_mark(caplog) -> None:
    from auto_trade.market_data.capture import build_symbol_frame
    from tests.auto_trade.scan_fixtures import SCAN_FETCH_LIMITS

    def _explode(symbol, decision_at):
        raise RuntimeError("history store down")

    snapshot = build_symbol_frame(
        fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS,
        kinetics_history_reader=_explode,
    )
    assert snapshot.fields  # the mark survived
    assert snapshot.kinetics_facts  # bar-aligned series still measured
    covered = sorted(snapshot.kinetics_facts, key=lambda item: item.value)[0]
    readings = snapshot.kinetics_facts[covered].readings
    # The store-backed series abstains WITH a reason...
    assert readings["basis"].independent_samples == 0
    assert "no_samples" in readings["basis"].insufficient_history
    # ...while the in-capture venue window and this frame's own observation are unaffected by the
    # store fault (2 = the openInterestHist bucket + the live field point).
    assert readings["open_interest"].independent_samples == 2
    assert readings["open_interest"].level == pytest.approx(snapshot.fields["open_interest"].value)
    assert "kinetics history read failed" in caplog.text


def test_scan_persists_the_kinetics_summary_per_timeframe(tmp_path) -> None:
    from auto_trade.market_data.kinetics import KINETICS_HORIZON_SECONDS, KINETICS_Z_WINDOW_SECONDS
    from auto_trade.market_data.models import KINETICS_SERIES, KineticsFacts, Timeframe as TF

    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    asyncio.run(_pipeline(store).run_scan(_tick()))
    row = store.latest("BTCUSDT")
    blocks = json.loads(row.kinetics_json)
    assert blocks, "the scan must persist the per-timeframe kinetics summary"
    for label, block in blocks.items():
        timeframe = TF(label)
        assert block["horizon_seconds"] == list(KINETICS_HORIZON_SECONDS[timeframe])
        assert block["z_window_seconds"] == KINETICS_Z_WINDOW_SECONDS[timeframe]
        assert set(block["readings"]) == set(KINETICS_SERIES)
        # The persisted payload is the fact itself, not a lossy projection of it.
        assert KineticsFacts.from_payload(block).timeframe is timeframe


def test_the_persisted_kinetics_block_names_what_history_it_lacked(tmp_path) -> None:
    store = SqliteObservationSnapshotStore(tmp_path / "obs_snap.sqlite3")
    asyncio.run(_pipeline(store).run_scan(_tick()))
    blocks = json.loads(store.latest("BTCUSDT").kinetics_json)
    reading = next(iter(blocks.values()))["readings"]["basis"]
    # The fixture supplies no basis history, so the reading abstains WITH a reason rather than
    # silently reading as a flat market (조용한 폴백 금지).
    assert reading["level"] is None
    assert reading["independent_samples"] == 0
    assert "no_samples" in reading["insufficient_history"]


def test_scan_records_liquidation_prints_to_the_durable_plane(tmp_path) -> None:
    from auto_trade.storage.flow_observations import SqliteFlowObservationStore
    from auto_trade.market_data.sources import binance_ws
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    class ReceiptClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return BASE.astimezone(tz or timezone.utc)

    flow = SqliteFlowObservationStore(tmp_path / "flow.sqlite3")
    obs = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    pipeline = ScanPipeline(
        source=fake_source(), assembly=fake_materializing_assembly(), config=_config(),
        clock=clock, monotonic=lambda: 0.0, observation_snapshot_store=obs,
        flow_observation_store=flow,
    )
    collector = ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = (BASE - timedelta(minutes=2)).timestamp()
    pipeline._force_order_collector = collector
    stamp = int((BASE - timedelta(seconds=20)).timestamp() * 1000)
    original = binance_ws.datetime
    binance_ws.datetime = ReceiptClock
    try:
        collector._ingest(json.dumps({
            "e": "forceOrder", "E": stamp,
            "o": {"s": "BTCUSDT", "S": "SELL", "l": "2", "ap": "64000", "T": stamp, "X": "FILLED"},
        }))
        asyncio.run(pipeline.run_scan(_tick()))
    finally:
        binance_ws.datetime = original
    prints = flow.liquidation_prints(
        "BTCUSDT", since=BASE - timedelta(minutes=5), until=BASE + timedelta(minutes=5),
        decision_at=BASE + timedelta(minutes=5),
    )
    assert len(prints) == 1
    assert prints[0].price == 64000.0 and prints[0].quantity == 2.0
    assert prints[0].liquidated_side == "long"
    # The witness blob the classifier already owned is untouched by the new plane.
    row = obs.latest("BTCUSDT")
    assert row.condition_witnesses_json is not None
    # The release is at-most-once: a second scan must not duplicate the durable row.
    asyncio.run(pipeline.run_scan(_tick()))
    assert len(flow.liquidation_prints(
        "BTCUSDT", since=BASE - timedelta(minutes=5), until=BASE + timedelta(minutes=5),
        decision_at=BASE + timedelta(minutes=5),
    )) == 1
    flow.close()
    obs.close()


def test_a_broken_print_writer_never_aborts_the_scan(tmp_path, caplog) -> None:
    from auto_trade.storage.flow_observations import SqliteFlowObservationStore

    class _Exploding(SqliteFlowObservationStore):
        def record_liquidation_prints(self, prints, *, available_at):  # noqa: D102
            raise sqlite3.OperationalError("database is locked")

    class _Collector:
        def read(self, symbol, as_of):  # pragma: no cover - not exercised here
            raise AssertionError("unused")

        def pending_prints(self, symbol):
            return ("not-a-print",)

        def release_prints(self, symbol, count):  # pragma: no cover - never reached
            raise AssertionError("a failed write must not release the batch")

    flow = _Exploding(tmp_path / "flow.sqlite3")
    obs = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    pipeline = ScanPipeline(
        source=fake_source(), assembly=fake_materializing_assembly(), config=_config(),
        clock=clock, monotonic=lambda: 0.0, observation_snapshot_store=obs,
        flow_observation_store=flow,
    )
    pipeline._force_order_collector = _Collector()
    report = asyncio.run(pipeline.run_scan(_tick()))
    assert report.total_materialized > 0
    assert obs.latest("BTCUSDT") is not None
    assert "liquidation print record failed" in caplog.text
    flow.close()
    obs.close()


def test_the_kinetics_level_agrees_with_the_frames_own_fields() -> None:
    """The durable history always stops one tick short; the frame's own read must close the gap.

    Without this the Desk would show a funding LEVEL from the previous tick beside the current
    tick's funding field — two numbers for one frame, which is the exact latent-coupling defect a
    derived organ must not introduce.
    """
    from auto_trade.market_data.capture import build_symbol_frame
    from tests.auto_trade.scan_fixtures import SCAN_FETCH_LIMITS

    snapshot = build_symbol_frame(fake_source(), "BTCUSDT", clock=clock,
                                  fetch_limits=SCAN_FETCH_LIMITS)
    covered = sorted(snapshot.kinetics_facts, key=lambda item: item.value)[0]
    readings = snapshot.kinetics_facts[covered].readings
    assert readings["funding_estimated"].level == pytest.approx(
        snapshot.fields["funding_rate"].value
    )
    assert readings["taker_ratio"].level == pytest.approx(
        math.log(snapshot.fields["taker_buy_sell_ratio"].value)
    )
    assert readings["open_interest"].level == pytest.approx(
        snapshot.fields["open_interest"].value
    )


def test_a_history_point_the_frame_repeats_is_not_counted_twice() -> None:
    """A durable row and the live field can describe the SAME source bucket — that is one sample."""
    from auto_trade.market_data.capture import build_symbol_frame
    from tests.auto_trade.scan_fixtures import SCAN_FETCH_LIMITS

    probe = build_symbol_frame(fake_source(), "BTCUSDT", clock=clock,
                               fetch_limits=SCAN_FETCH_LIMITS)
    observed = probe.fields["funding_rate"]
    same_bucket = {
        "funding_estimated": ((observed.meta.event_time.timestamp(), float(observed.value)),)
    }
    repeated = build_symbol_frame(
        fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS,
        kinetics_history_reader=lambda symbol, decision_at: same_bucket,
    )
    covered = sorted(repeated.kinetics_facts, key=lambda item: item.value)[0]
    assert repeated.kinetics_facts[covered].readings["funding_estimated"].independent_samples == 1


def test_the_kinetics_history_read_is_point_in_time_and_budget_bounded(tmp_path) -> None:
    """PIT: a row the decision instant could not know must be invisible, however old its event is.

    Also locks the read BUDGET: the flow plane stores one row per scan tick, so the declared
    30-day normalization span would be ~86k rows per symbol per tick (measured 1.0s+ on this host).
    The reader asks for the capped window instead and the organ reports the shortfall — a smaller
    number is fine, a hidden one is not.
    """
    from auto_trade.app.loops.scan_loop import _KINETICS_HISTORY_MAX_WINDOW_SECONDS
    from auto_trade.storage.flow_observations import SqliteFlowObservationStore
    from auto_trade.market_data.kinetics import KINETICS_Z_WINDOW_SECONDS

    flow_path = tmp_path / "flow.sqlite3"
    flow = SqliteFlowObservationStore(flow_path)
    early = BASE - timedelta(minutes=10)
    flow.record("BTCUSDT", early, open_interest=1000.0, open_interest_event_time=early,
                taker_ratio=1.1, taker_event_time=early, funding_rate=0.0001,
                funding_event_time=early, available_at=early)
    # Committed only AFTER the decision instant: a real row, unknowable at BASE.
    late = BASE + timedelta(minutes=5)
    flow.record("BTCUSDT", BASE - timedelta(minutes=1), open_interest=2000.0,
                open_interest_event_time=BASE - timedelta(minutes=1), available_at=late)
    flow.close()

    reopened = SqliteFlowObservationStore(flow_path)
    obs = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3", knowledge_clock=lambda: BASE)
    pipeline = ScanPipeline(
        source=fake_source(), assembly=fake_materializing_assembly(), config=_config(),
        clock=clock, monotonic=lambda: 0.0, observation_snapshot_store=obs,
        flow_observation_store=reopened,
    )
    try:
        visible = pipeline._kinetics_history("BTCUSDT", BASE)
        assert [value for _stamp, value in visible["open_interest"]] == [1000.0]
        later = pipeline._kinetics_history("BTCUSDT", late)
        assert [value for _stamp, value in later["open_interest"]] == [1000.0, 2000.0]
        assert set(visible) >= {
            "open_interest", "taker_ratio", "funding_estimated", "basis", "orderbook_imbalance",
        }
    finally:
        reopened.close()
        obs.close()

    # The budget really is the binding constraint on the declared policy window.
    assert _KINETICS_HISTORY_MAX_WINDOW_SECONDS < max(KINETICS_Z_WINDOW_SECONDS.values())


def test_a_missing_store_leaves_the_history_empty_rather_than_raising() -> None:
    pipeline = ScanPipeline(
        source=fake_source(), assembly=fake_materializing_assembly(), config=_config(),
        clock=clock, monotonic=lambda: 0.0,
    )
    assert pipeline._kinetics_history("BTCUSDT", BASE) == {}


def test_the_calibration_tick_reaps_the_hypothesis_journal() -> None:
    """Consumer wiring (§3-O①): the reaper needs a live caller or the table grows unbounded.

    ``record_hypotheses`` appends a row per symbol on every set change and nothing ever deleted
    one — the same shape as the ``scenarios`` accumulation the Layer-0 sweep exists for. A store
    method with no caller is not a reaper.
    """
    from types import SimpleNamespace

    from auto_trade.app.ticks import RuntimeTicks

    calls: list = []

    class _EffectStore:
        def terminalize_settled_orders(self):
            return 0

        def terminalize_orphaned_management_exits(self):
            return 0

        def open_position_scenario_ids(self):
            return frozenset()

        def reap_signal_arrivals(self, now):
            return 0

    class _ScenarioStore:
        def reap_dead_scenarios(self, now, *, protected_scenario_ids, max_delete):
            return 0

        def reap_hypothesis_sets(self, now):
            calls.append(now)
            return 7

    class _CalibrationStore:
        def refresh_from_shadow_fills(self, reader, *, as_of):
            return None

    lane = SimpleNamespace(
        _calibration_store=_CalibrationStore(),
        _shadow_fill_reader=object(),
        _effect_store=_EffectStore(),
        _scenario_store=_ScenarioStore(),
    )
    RuntimeTicks._run_calibration_sync(lane, BASE)
    assert calls == [BASE]


def test_a_reducer_fault_defers_the_write_instead_of_persisting_a_half_closed_set(
        tmp_path, monkeypatch) -> None:
    """Why the reducer sits INSIDE the try, before ``record_hypotheses`` (my own latent fault).

    Putting it there means a reducer exception now skips a write that previously always happened.
    That is the correct trade, and this pins both halves of it. The write it skips is precisely the
    half-done set — ``state=expired`` with ``status`` still live — that astra review item 17 was
    about; persisting that is worse than persisting nothing, because the Desk would show a dead
    episode as the live top and the next tick would treat it as already-transitioned. So on a
    reducer fault the tick writes NOTHING, logs, and the next tick redoes the whole transition from
    the same durable inputs. Nothing is lost; it is deferred by one tick.
    """
    from dataclasses import replace as _replace
    from datetime import timedelta as _timedelta

    from auto_trade.storage.scenario_store import SqliteScenarioStore
    from auto_trade.setup.materializer import build_hypothesis_set
    from auto_trade.setup.weights import update_hypothesis_weights
    from tests.auto_trade.setup.test_hypothesis_set import NOW, market, opinions

    obs_path, scenario_path = tmp_path / "obs.db", tmp_path / "runtime.db"
    clock_at = [NOW]
    obs = SqliteObservationSnapshotStore(obs_path, knowledge_clock=lambda: clock_at[0])
    scenarios = SqliteScenarioStore(scenario_path, knowledge_clock=lambda: clock_at[0])
    state = market()
    settled = update_hypothesis_weights(
        build_hypothesis_set(state, opinions(), previous=(), decision_at=NOW), state, now=NOW)
    obs.record_market_evidence(state)
    scenarios.record_hypotheses("BTCUSDT", settled, as_of=NOW)

    expired_at = NOW + _timedelta(minutes=6)
    clock_at[0] = expired_at

    def broken(*args, **kwargs):
        raise RuntimeError("reducer fault")

    monkeypatch.setattr("auto_trade.app.loops.scan_loop.reduce_terminal_hypotheses", broken)
    pipeline = ScanPipeline(
        source=fake_source(), assembly=fake_materializing_assembly(), config=_config(),
        clock=lambda: (clock_at[0], 1.0), monotonic=lambda: 1.0,
        observation_snapshot_store=obs, scenario_store=scenarios)
    pipeline._advance_evidence_expiry(expired_at)

    # Nothing was written: the durable set is still the pre-TTL one, NOT a half-closed row.
    deferred = scenarios.read_hypotheses("BTCUSDT", as_of=expired_at)
    assert [item.state for item in deferred] == [item.state for item in settled]
    assert all(item.status not in {"expired", "invalidated"} for item in deferred)
    assert all(item.closed_at is None for item in deferred)

    # The next tick, with the reducer working, lands the whole contract from the same inputs.
    monkeypatch.undo()
    pipeline._advance_evidence_expiry(expired_at)
    recovered = scenarios.read_hypotheses("BTCUSDT", as_of=expired_at)
    assert recovered and all(
        item.state == "expired" and item.status == "expired" and item.closed_at == expired_at
        for item in recovered)
    obs.close()
    scenarios.close()


def test_outage_ttl_closes_a_hypothesis_with_the_full_u6_contract(tmp_path, monkeypatch) -> None:
    """``_advance_evidence_expiry`` runs when every GET is failing, so it is the ONE path that can
    expire a hypothesis with no evidence in hand. It used to move ``state`` alone — leaving
    ``status='active'``, ``closed_at=None`` and a stale display share, so the Desk kept showing a
    dead episode as the live top (astra review item 17). It must land the same terminal contract a
    healthy tick lands.
    """
    from dataclasses import replace as _replace
    from datetime import timedelta as _timedelta

    from auto_trade.storage.scenario_store import SqliteScenarioStore
    from auto_trade.setup.materializer import build_hypothesis_set
    from auto_trade.setup.weights import update_hypothesis_weights
    from tests.auto_trade.setup.test_hypothesis_set import NOW, market, opinions

    obs_path, scenario_path = tmp_path / "obs.db", tmp_path / "runtime.db"
    clock_at = [NOW]
    obs = SqliteObservationSnapshotStore(obs_path, knowledge_clock=lambda: clock_at[0])
    scenarios = SqliteScenarioStore(scenario_path, knowledge_clock=lambda: clock_at[0])
    state = market()
    # Settle the churn machine over two cycles so there IS an `active` top and a share to go stale.
    settled = update_hypothesis_weights(
        build_hypothesis_set(state, opinions(), previous=(), decision_at=NOW), state, now=NOW)
    settled = update_hypothesis_weights(settled, state, now=NOW + _timedelta(seconds=45))
    assert any(item.status == "active" for item in settled)
    assert any(item.evidence_share for item in settled)
    obs.record_market_evidence(state)
    scenarios.record_hypotheses("BTCUSDT", settled, as_of=NOW + _timedelta(seconds=45))
    obs.close()
    scenarios.close()

    expired_at = NOW + _timedelta(minutes=6)  # every detection TTL is NOW + 5m
    clock_at[0] = expired_at
    obs = SqliteObservationSnapshotStore(obs_path, knowledge_clock=lambda: clock_at[0])
    scenarios = SqliteScenarioStore(scenario_path, knowledge_clock=lambda: clock_at[0])

    def offline(*args, **kwargs):
        raise RuntimeError("fixture source offline")

    monkeypatch.setattr("auto_trade.app.loops.scan_loop.build_symbol_frame", offline)
    pipeline = ScanPipeline(
        source=fake_source(), assembly=fake_materializing_assembly(), config=_config(),
        clock=lambda: (clock_at[0], 1.0), monotonic=lambda: 1.0,
        observation_snapshot_store=obs, scenario_store=scenarios)
    report = asyncio.run(pipeline.run_scan(
        TickContext(tick_id="outage", started_monotonic=1.0, deadline_monotonic=21.0)))
    assert "fixture source offline" in report.outcomes[0].error

    after = scenarios.read_hypotheses("BTCUSDT", as_of=expired_at)
    assert after
    for item in after:
        assert item.state == "expired" and item.status == "expired"
        assert item.closed_at == expired_at
        assert item.evidence_share is None and item.top_hypothesis_id is None
        assert item.last_change_reason == "ttl_expired"
    obs.close()
    scenarios.close()


# ══════════════════════════════════════════════════════════════════════════════════════════════
# A3 독립검수(astra xhigh) findings — 청산 프린트 인계·운영 소비자
# ══════════════════════════════════════════════════════════════════════════════════════════════


class _FlakyFlowStore:
    """A flow store whose print write fails the first N times, then succeeds."""

    def __init__(self, inner, failures: int) -> None:
        self._inner = inner
        self._failures = failures
        self.attempts = 0

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def record_liquidation_prints(self, prints, *, available_at):
        self.attempts += 1
        if self.attempts <= self._failures:
            raise sqlite3.OperationalError("database is locked")
        return self._inner.record_liquidation_prints(prints, available_at=available_at)


def _print_pipeline(tmp_path, *, failures: int):
    from auto_trade.storage.flow_observations import SqliteFlowObservationStore
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    flow = _FlakyFlowStore(SqliteFlowObservationStore(tmp_path / "flow.sqlite3"), failures)
    obs = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3")
    pipeline = ScanPipeline(
        source=fake_source(), assembly=fake_materializing_assembly(), config=_config(),
        clock=clock, monotonic=lambda: 0.0, observation_snapshot_store=obs,
        flow_observation_store=flow,
    )
    collector = ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = (BASE - timedelta(minutes=2)).timestamp()
    pipeline._force_order_collector = collector
    return pipeline, collector, flow, obs


def _ingest_force_order(collector, *, offset_seconds: int, quantity: str = "2") -> None:
    from auto_trade.market_data.sources import binance_ws

    class ReceiptClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return BASE.astimezone(tz or timezone.utc)

    stamp = int((BASE - timedelta(seconds=offset_seconds)).timestamp() * 1000)
    original = binance_ws.datetime
    binance_ws.datetime = ReceiptClock
    try:
        collector._ingest(json.dumps({
            "e": "forceOrder", "E": stamp,
            "o": {"s": "BTCUSDT", "S": "SELL", "l": quantity, "ap": "64000", "T": stamp,
                  "X": "FILLED"},
        }))
    finally:
        binance_ws.datetime = original


def test_a_failed_print_write_holds_the_batch_for_the_next_tick(tmp_path, caplog) -> None:
    """A3 #5 repro: the queue was emptied BEFORE the store confirmed.

    An ``OperationalError`` therefore destroyed the batch, and because the collector's fold already
    collapsed the redelivered body the evidence never came back (measured: pending=0, dropped=0).
    The batch must stay staged until the store says it is durable.
    """
    pipeline, collector, flow, obs = _print_pipeline(tmp_path, failures=1)
    try:
        _ingest_force_order(collector, offset_seconds=20)
        asyncio.run(pipeline.run_scan(_tick()))  # write raises -> batch retained
        assert "liquidation print record failed" in caplog.text
        assert len(collector.pending_prints("BTCUSDT")) == 1
        window = dict(since=BASE - timedelta(minutes=5), until=BASE + timedelta(minutes=5))
        assert flow.liquidation_prints("BTCUSDT", decision_at=BASE + timedelta(minutes=5),
                                       **window) == []
        asyncio.run(pipeline.run_scan(_tick()))  # the retry lands it
        assert collector.pending_prints("BTCUSDT") == ()
        assert len(flow.liquidation_prints(
            "BTCUSDT", decision_at=BASE + timedelta(minutes=5), **window
        )) == 1
    finally:
        flow.close()
        obs.close()


def test_a_successful_write_releases_exactly_what_it_stored(tmp_path) -> None:
    """A print that arrives DURING the write must not be released by that write's confirmation."""
    pipeline, collector, flow, obs = _print_pipeline(tmp_path, failures=0)
    try:
        _ingest_force_order(collector, offset_seconds=20, quantity="2")
        staged = collector.pending_prints("BTCUSDT")
        assert len(staged) == 1
        _ingest_force_order(collector, offset_seconds=21, quantity="3")
        # Confirming the first batch releases one entry; the newer arrival stays staged.
        assert collector.release_prints("BTCUSDT", len(staged)) == 1
        remaining = collector.pending_prints("BTCUSDT")
        assert len(remaining) == 1 and remaining[0].quantity == 3.0
    finally:
        flow.close()
        obs.close()


def test_dropped_prints_reach_an_operational_log_line(tmp_path, caplog) -> None:
    """A3 #5b: the overflow counter had no consumer outside tests — a silent evidence loss."""
    from auto_trade.market_data.sources import binance_ws

    pipeline, collector, flow, obs = _print_pipeline(tmp_path, failures=0)
    limit = binance_ws._PENDING_PRINT_LIMIT
    binance_ws._PENDING_PRINT_LIMIT = 1
    try:
        for index in range(3):
            _ingest_force_order(collector, offset_seconds=20 + index, quantity=str(index + 1))
        assert collector.dropped_print_count("BTCUSDT") == 2
        asyncio.run(pipeline.run_scan(_tick()))
        assert "liquidation prints dropped" in caplog.text
    finally:
        binance_ws._PENDING_PRINT_LIMIT = limit
        flow.close()
        obs.close()


# ── A3 #11: kinetics 는 프레임이 아니라 PIT 이력의 함수 — 저장 우선순위를 명시한다 ─────────────


def test_a_replayed_frame_keeps_its_original_point_in_time_kinetics(tmp_path) -> None:
    """Two writes of one ``(symbol, observed_at, frame_id)`` can carry DIFFERENT kinetics.

    ``kinetics_json`` is a function of the PIT history, which is not an input to ``frame_id`` — so a
    crash-replayed tick re-derives the same frame against MORE history. The stored row keeps the
    FIRST write, i.e. the kinetics the frame was actually judged on at its own decision instant.
    That precedence is the point-in-time one, and it is asserted here rather than left implicit.
    """
    store = SqliteObservationSnapshotStore(tmp_path / "obs.sqlite3", knowledge_clock=lambda: BASE)
    common = dict(
        captured_at=BASE, frame_id="frame-1", data_health="healthy", regime="trend", overlays="",
        condition_evidence="[]", condition_revision=1, level_book_quality="valid",
        levels_json="{}", mark_price=64000.0,
    )
    assert store.record("BTCUSDT", BASE, kinetics_json='{"first":true}', **common) is True
    assert store.record("BTCUSDT", BASE, kinetics_json='{"replayed":true}', **common) is False
    assert store.latest("BTCUSDT", as_of=BASE).kinetics_json == '{"first":true}'
    store.close()
