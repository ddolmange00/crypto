"""I-4b full-runtime assembly + entrypoint tests (fake transport, no real network).

These lock the loop TOTAL wiring: fee co-injection real path, single mark source (dual-view
resolution), bracket_version publish -> usable, boot fail-closed, the six supervised loops
starting, the kill tick's ordered kill-producer contract, and an end-to-end run_forever that
ticks every loop and never leaves a public-GET wire. Nothing here touches a real venue.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlsplit

import pytest

from auto_trade.app import bootstrap as bootstrap_module
from auto_trade.app.bootstrap import AssembledRuntime, build_runtime, config_bracket_version
from auto_trade.app.fees import resolve_round_trip_cost_fraction, resolve_taker_fee
from auto_trade.execution_costs import min_cost_recovery_reward_fraction
from auto_trade.strategies.models import Side
from auto_trade.app.types import DEFAULT_MANAGE_INTERVAL_SECONDS, RuntimePhase
from auto_trade.risk.economic_geometry import DEFAULT_RECLAIM_REGION_SPAN_MULT
from auto_trade.storage.config import (
    APP_CALIBRATION_INTERVAL_KEY,
    APP_ENTRY_INTERVAL_KEY,
    APP_EXIT_INTERVAL_KEY,
    APP_MACRO_INTERVAL_KEY,
    APP_MANAGE_INTERVAL_KEY,
    APP_KILL_INTERVAL_KEY,
    APP_SCAN_INTERVAL_KEY,
    APP_WATCH_INTERVAL_KEY,
    ENTRY_RECLAIM_REGION_SPAN_MULT_KEY,
    EXECUTION_PASSIVE_POLL_INTERVAL_KEY,
    EXECUTION_TAKER_FEE_KEY,
    RuntimeConfig,
    RuntimeMode,
)
from auto_trade.storage.kill import (
    REDUCER_KILL_REASON_PREFIX,
    REDUCER_UNAVAILABLE_REASON,
)
from auto_trade.storage.process_lock import ProcessLease, SingletonAlreadyHeld
from auto_trade.market_data.sources.binance_rest import BOOK_TICKER_PATH, DEPTH_PATH
from auto_trade.research.replay.clock import VirtualClock
from tests.auto_trade.scan_fixtures import (
    BASE,
    BASE_MS,
    BASE_PRICE,
    FakeScanTransport,
    _response,
)


class FakeRuntimeTransport(FakeScanTransport):
    """Scan fake + canned depth/bookTicker so the entry lane's book reads never hit a wire.

    The book straddles BASE_PRICE (bid −1 / ask +1, mid == BASE_PRICE). The anchor
    fixture's entry band tops out AT BASE_PRICE, so this book doubles as the live proof
    of the band re-check's mid semantics (05-4/07-4, 2026-08-04): mid touches the band's
    top edge → the lane fills (paying the half-spread outside is the taker's cost), and
    it is exactly the shape a far-touch predicate would wrongly starve.
    """

    def fetch(self, request):
        split = urlsplit(request.url)
        path = split.path
        query = dict(parse_qsl(split.query))
        if path == BOOK_TICKER_PATH:
            self.requests.append(request)
            return _response(
                json.dumps(
                    {
                        "symbol": query.get("symbol", "BTCUSDT"),
                        "bidPrice": f"{BASE_PRICE - 1.0}",
                        "bidQty": "50",
                        "askPrice": f"{BASE_PRICE + 1.0}",
                        "askQty": "50",
                        "time": BASE_MS,
                    }
                )
            )
        if path == DEPTH_PATH:
            self.requests.append(request)
            return _response(
                json.dumps(
                    {
                        "lastUpdateId": 1,
                        "bids": [
                            [f"{BASE_PRICE - 1.0}", "1000"],
                            [f"{BASE_PRICE - 2.0}", "1000"],
                        ],
                        "asks": [
                            [f"{BASE_PRICE + 1.0}", "1000"],
                            [f"{BASE_PRICE + 2.0}", "1000"],
                        ],
                    }
                )
            )
        return super().fetch(request)


def _config(**tuning) -> RuntimeConfig:
    return RuntimeConfig(
        mode=RuntimeMode.SHADOW,
        symbols=("BTCUSDT", "ETHUSDT"),
        numeric_tuning=tuning,
    )


def _build(tmp_path, config=None, transport=None, **build_kwargs) -> AssembledRuntime:
    build_kwargs.setdefault("clock", VirtualClock(BASE))
    return build_runtime(
        config or _config(),
        base_path=tmp_path,
        transport=transport or FakeRuntimeTransport(),
        **build_kwargs,
    )


def test_covariance_cache_observes_same_tick_revision_and_stress_expiry(tmp_path):
    from datetime import timedelta
    from auto_trade.app.bootstrap import _ObservationCovarianceSource
    from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore

    known = [BASE]
    store = SqliteObservationSnapshotStore(tmp_path / "covariance.sqlite3", knowledge_clock=lambda: known[0])
    step = timedelta(minutes=1)
    try:
        for i in range(40):
            coordinate = BASE - (39 - i) * step
            known[0] = coordinate
            for symbol, factor in (("BTCUSDT", 1.), ("ETHUSDT", 2.)):
                store.record(symbol, coordinate, captured_at=coordinate, frame_id=f"{symbol}:{i}",
                    data_health="healthy", regime="trend", overlays="", condition_evidence="[]",
                    condition_revision=0, level_book_quality="valid", levels_json="{}",
                    mark_price=100 + factor * (i * .1 + i % 3), tick_as_of=coordinate)
        source = _ObservationCovarianceSource(store, ("BTCUSDT", "ETHUSDT"), step=step)
        source.STRESS_WINDOW = timedelta(minutes=10)
        initial = source(BASE)
        assert initial.normal.sample_count == 39 and initial.stress.sample_count == 9
        assert source(BASE) is initial
        # Same row count / last coordinate, different visible historical mark.
        known[0] = BASE + timedelta(seconds=1)
        corrected_at = BASE - 20 * step
        store.record("BTCUSDT", corrected_at, captured_at=known[0], frame_id="corrected",
            data_health="healthy", regime="trend", overlays="", condition_evidence="[]",
            condition_revision=0, level_book_quality="valid", levels_json="{}",
            mark_price=120., tick_as_of=corrected_at)
        assert source(BASE) is initial  # the revision was not yet known
        revised = source(known[0])
        assert revised.normal.sample_count == initial.normal.sample_count
        assert revised.normal.matrix != initial.normal.matrix
        fresh = _ObservationCovarianceSource(store, ("BTCUSDT", "ETHUSDT"), step=step)
        fresh.STRESS_WINDOW = source.STRESS_WINDOW
        assert revised == fresh(known[0])
        aged = source(BASE + 2 * step)
        assert aged.stress.sample_count == 7
        assert aged.normal == revised.normal
        assert aged == fresh(BASE + 2 * step)
    finally:
        store.close()


def test_build_runtime_assembles_every_port(tmp_path) -> None:
    assembled = _build(tmp_path)
    assert assembled.controller is not None
    assert assembled.weapons.weapon_ids  # discovered arsenal wired in
    # Manual and scheduled scans share RuntimeTicks' tracked single-flight port.
    assert assembled.controller._scan_runner == assembled.ticks.scan_tick
    # Live decision frame (2026-09-05): the watch tick re-anchors snapshots on the SAME stream-backed
    # source the entry/manage lanes read — one quote seam, no second source.
    assert assembled.ticks._live_quote_source is assembled.source
    # Entry/Exit recover through one existing public range source, also in replay.
    assert assembled.ticks._closed_candle_source is assembled.ticks._exit_pipeline._backfill_source
    assert assembled.ticks._closed_candle_source.source is assembled.source
    # 05 watch-lane DEFER census (2026-09-06): the durable plane the daily report reads is the
    # SAME object the watch tick writes — a None here would silence the census in production.
    assert assembled.watch_disposition_store is not None
    assert assembled.ticks._watch_disposition_store is assembled.watch_disposition_store
    assert callable(getattr(assembled.source, "live_quote_mid", None))
    cost_store = assembled.passive_measurement_store
    assert cost_store is not None
    assert assembled.ticks._entry_pipeline._passive_measurement_store is cost_store
    assert assembled.ticks._entry_pipeline._passive_statistics_source is None
    assert assembled.ticks._passive_tape_collector._measurement_store is cost_store


@pytest.mark.parametrize("reader_failure_after_valid", [False, True])
@pytest.mark.parametrize("delivered_snapshot", [False, True])
def test_bootstrap_recovers_persisted_liquidation_cutoff_without_connection(
    tmp_path, monkeypatch, reader_failure_after_valid, delivered_snapshot,
):
    from auto_trade.app.types import TickContext
    from auto_trade.market_data.models import condition_witnesses_from_json
    from auto_trade.market_data.quality import ReceptionStatus
    from datetime import timedelta
    from time import monotonic

    first = _build(tmp_path)
    try:
        collector = first.workers._force_order_collector
        collector._covered_since_wall = (BASE - timedelta(minutes=2)).timestamp()
        if delivered_snapshot:
            from auto_trade.market_data.sources import binance_ws

            class ReceiptClock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return BASE.astimezone(tz or timezone.utc)

            monkeypatch.setattr(binance_ws, "datetime", ReceiptClock)
            event_ms = int((BASE - timedelta(seconds=10)).timestamp() * 1000)
            raw = json.dumps({"e": "forceOrder", "E": event_ms, "st": 1,
                "o": {"s": "BTCUSDT", "S": "SELL", "o": "LIMIT", "f": "IOC",
                      "q": "26", "p": "100000", "ap": "100000", "X": "FILLED",
                      "l": "26", "z": "26", "T": event_ms}})
            collector._ingest(raw)
            collector._ingest(raw)
        started = monotonic()
        report = asyncio.run(first.ticks._scan_pipeline.run_scan(
            TickContext(tick_id="recovery", started_monotonic=started, deadline_monotonic=started + 30.)
        ))
        assert len(report.outcomes) == 2
        assert all(outcome.error is None for outcome in report.outcomes)
        row = first.observation_snapshot_store.latest("BTCUSDT", as_of=BASE)
        assert row is not None and row.visible_at == BASE
        fact = condition_witnesses_from_json(row.condition_witnesses_json)["liquidation_cascade"]
        if delivered_snapshot:
            assert fact.reception_status is ReceptionStatus.DELIVERED
            assert fact.observation.closed_long_liq_notional == 2600000.0
            assert fact.observation.closed_short_liq_notional == 0
        else:
            assert fact.reception_status is ReceptionStatus.NO_EVENT
        if reader_failure_after_valid:
            def failed_read(*args):
                raise RuntimeError("reader unavailable")
            monkeypatch.setattr(collector, "read", failed_read)
            started = monotonic()
            asyncio.run(first.ticks._scan_pipeline.run_scan(TickContext(
                tick_id="failed-read", started_monotonic=started, deadline_monotonic=started + 30.)))
            failure = first.observation_snapshot_store.latest("BTCUSDT", as_of=BASE)
            assert failure.frame_id != row.frame_id
            failed_fact = condition_witnesses_from_json(failure.condition_witnesses_json)["liquidation_cascade"]
            assert failed_fact.observation is None and not failed_fact.usable
            first.observation_snapshot_store.record("BTCUSDT", BASE, captured_at=BASE,
                frame_id="malformed-newer-witness", data_health="degraded", regime="unknown",
                overlays="", condition_evidence="[]", condition_revision=0,
                level_book_quality="unusable", levels_json="{}", condition_witnesses_json="{broken")
    finally:
        first.close()
    restarted = _build(tmp_path)
    try:
        read = restarted.workers._force_order_collector.read("BTCUSDT", BASE)
        assert read.connected is False and read.closed_minute_start is None
        assert read.reception_status is not ReceptionStatus.NO_EVENT
        assert read.recovered_as_of == BASE
        assert read.recovered_evidence_id == fact.observation.evidence_id
        assert read.discarded_through_minute == int(BASE.timestamp() // 60) - 1
        assert read.closed_long_liq_notional == read.closed_short_liq_notional == 0
    finally:
        restarted.close()


@pytest.mark.parametrize("interval", [None, 7.0])
def test_cash_capture_shares_manage_cadence_clock_and_ledger(tmp_path, interval) -> None:
    clock = VirtualClock(BASE)
    tuning = {} if interval is None else {APP_MANAGE_INTERVAL_KEY: interval}
    assembled = _build(tmp_path, config=_config(**tuning), clock=clock)
    try:
        manage = assembled.ticks._manage_pipeline
        expected = DEFAULT_MANAGE_INTERVAL_SECONDS if interval is None else interval
        assert manage._cash_sample_interval_seconds == expected
        assert manage._cash_sample_interval_seconds == (
            assembled.workers._loops["manage"]._policy.interval_seconds
        )
        assert manage._cash_observation_clock == clock.now
        assert manage._cash_observation_clock() == BASE
        assert assembled.exit_review_store._cash_capture_ledger is assembled.event_ledger
    finally:
        assembled.close()


def test_entry_declaration_uses_bootstrap_clock_and_survives_reassembly(tmp_path):
    import sqlite3
    from dataclasses import replace
    from auto_trade.entry.lifecycle import EntryEvent, EntryEventType, reduce_leg
    from tests.auto_trade.entry.test_models_idempotency import _scenario

    clock = VirtualClock(BASE)
    assembled = _build(tmp_path, clock=clock)
    candidate = replace(_scenario(), created_at=BASE - timedelta(minutes=1),
                        expires_at=BASE + timedelta(minutes=5))
    store = assembled.scenario_store
    store.write_candidate(candidate)
    leg = candidate.legs[0]
    initial = store.read_leg(candidate.scenario_id, leg.leg_id)
    approached = reduce_leg(initial.runtime, EntryEvent(
        event_id="clock-bound-approach", scenario_id=candidate.scenario_id, leg_id=leg.leg_id,
        kind=EntryEventType.APPROACHED, revision=1, occurred_at=BASE,
    ))
    assert store.apply_leg_event(candidate.scenario_id, leg.leg_id, approached, expected_revision=0)
    proposed = replace(candidate, scenario_id="clock-bound-revised",
                       blueprint_version=candidate.blueprint_version + 1, created_at=BASE)
    assert store.write_candidate(proposed) == "skipped_progress"
    with sqlite3.connect(store._path) as connection:
        recorded, visible = connection.execute(
            "SELECT recorded_at_us, visible_at_us FROM entry_declaration_withdrawals"
        ).fetchone()
    assert recorded == visible == int(BASE.timestamp() * 1_000_000)
    assert store.read_entry_declaration_denial(candidate.scenario_id, decision_as_of=BASE) == "intent_semantic_stale"
    assembled.close()

    reborn = _build(tmp_path, clock=VirtualClock(BASE + timedelta(seconds=3)))
    try:
        assert reborn.scenario_store.read_entry_declaration_denial(
            candidate.scenario_id, decision_as_of=BASE + timedelta(seconds=3)
        ) == "intent_semantic_stale"
        with sqlite3.connect(reborn.scenario_store._path) as connection:
            assert connection.execute(
                "SELECT recorded_at_us, visible_at_us FROM entry_declaration_withdrawals"
            ).fetchone() == (recorded, visible)
    finally:
        reborn.close()


def test_fee_co_injection_is_the_real_path(tmp_path) -> None:
    config = _config()
    assembled = _build(tmp_path, config=config)
    # The shadow ledger fee is the resolved taker rate (build_fee_injected_stores), the SAME
    # value the entry pipeline charges — one resolve, both sinks, no dualization.
    assert assembled.effect_store.shadow_fee_rate == resolve_taker_fee(config)
    assert assembled.ticks._entry_pipeline._taker_fee_rate == resolve_taker_fee(config)


def test_runtime_fee_override_reaches_scenario_risk_ladder_and_manage_policy(tmp_path) -> None:
    config = _config(**{EXECUTION_TAKER_FEE_KEY: 0.0006})
    assembled = _build(tmp_path, config=config)
    expected_round_trip = 0.0012

    target_policy = assembled.ticks._scan_pipeline._target_policy
    assert target_policy.round_trip_fee_fraction == pytest.approx(expected_round_trip)
    assert target_policy.max_cost_to_reward == pytest.approx(
        assembled.ticks._limits.max_entry_cost_r
    )
    # S03(2026-09-08) 재표현: 04 의 RR 사전필터 주입은 **거뒀다**. 06 의 RR 게이트가 기준값으로
    # 강등됐으므로(§15.2) 04 가 계속 1.2 로 목표를 밀면 04 가 06 보다 빡빡해져 살릴 수 있는
    # 목표를 버린다. 스타일별 무장 스톱 주입도 함께 사라진다 — 06 의 스톱은 이제 위험 비율
    # 역산이 아니라 구조 무효화 ∨ 왕복 비용 하한이라 가리킬 대상 자체가 없다.
    limits = assembled.ticks._limits
    assert target_policy.min_reward_to_risk == 0.0
    assert dict(target_policy.stop_fraction_by_style) == {}
    # 04 에 남는 하한 = 손익분기 하나이며, 스타일을 줘도 같은 값이다(교정 2차 1: 임의 배수 삭제).
    assert target_policy.min_target_reward_fraction_for(Side.LONG, "day") == pytest.approx(
        target_policy.min_cost_recovery_reward_fraction_for(Side.LONG)
    )
    assert assembled.ticks._limits.round_trip_fee_fraction == pytest.approx(
        expected_round_trip
    )
    assert assembled.ticks._entry_pipeline._limits is assembled.ticks._limits
    assert assembled.ticks._manage_pipeline._limits is assembled.ticks._limits
    assert assembled.ticks._entry_pipeline._taker_fee_rate == pytest.approx(0.0006)
    assert assembled.ticks._manage_pipeline._taker_fee_rate == pytest.approx(0.0006)
    payoff = assembled.ticks._manage_pipeline._payoff_config
    assert payoff.round_trip_fee_fraction == pytest.approx(expected_round_trip)
    assert payoff.min_stop_fee_mult == pytest.approx(
        1.0 / target_policy.max_cost_to_reward
    )


def test_06_break_even_prices_the_full_round_trip_cost(tmp_path) -> None:
    """S03 검수 반영(quant S1-1) — 06/ADD 의 손익분기도 **수수료 + 양 다리 지연**을 문다.

    구 06 은 수수료만(0.0010) 계상해 진짜 왕복 0.0012 를 못 갚는 목표를 통과시켰다. 여기서
    잠그는 것은 (a) ``RiskLimits`` 가 그 합을 노출하는가 (b) 그 값이 ``app.fees`` SSOT 의 합과
    **정확히 같은가**(리터럴 이중화 없음) (c) 04 의 거부 하한이 같은 합에서 유도되는가이다.
    """
    config = _config(**{EXECUTION_TAKER_FEE_KEY: 0.0006})
    assembled = _build(tmp_path, config=config)
    limits = assembled.ticks._limits
    expected_cost = resolve_round_trip_cost_fraction(
        config, round_trip_fee_fraction=limits.round_trip_fee_fraction
    )
    assert limits.round_trip_cost_fraction == pytest.approx(expected_cost)
    assert limits.round_trip_cost_fraction > limits.round_trip_fee_fraction
    target_policy = assembled.ticks._scan_pipeline._target_policy
    assert target_policy.round_trip_cost_fraction == pytest.approx(expected_cost)
    # 04 의 하한 = 그 비용을 정확히 갚는 수익률이고 06 과 **같은 함수**에서 나온다(교정 2차 1·3).
    for side in (Side.LONG, Side.SHORT):
        assert target_policy.min_cost_recovery_reward_fraction_for(
            side
        ) == pytest.approx(
            min_cost_recovery_reward_fraction(side=side, rates=limits.cost_rates)
        )
    # 방향별로 다른 값이다 — 한 식을 양쪽에 쓰면 한쪽이 06 보다 빡빡해진다.
    assert target_policy.min_cost_recovery_reward_fraction_for(
        Side.SHORT
    ) < target_policy.min_cost_recovery_reward_fraction_for(Side.LONG)
    # 그리고 그 하한은 강등된 배수(fee / 0.33)보다 낮아야 한다 — 04 가 06 보다 빡빡하면
    # 06 이 살릴 수 있는 후보를 04 가 DEFER 로 죽인다(Codex REFUTE 4).
    assert target_policy.min_cost_recovery_reward_fraction_for(Side.LONG) < (
        target_policy.round_trip_fee_fraction / target_policy.max_cost_to_reward
    )


def test_the_reclaim_region_span_is_one_injected_policy(tmp_path) -> None:
    """S03 검수 반영(항목 10) — 진입 허용영역 스팬은 등록 다이얼 하나가 소유하고, 그 객체를
    진입 tick 과 04 기회 게이트가 **함께** 읽는다.

    구 코드는 이 스팬을 ``RiskLimits.max_fill_risk_drift`` 에서 빌려 썼기 때문에 그 다이얼을
    기준값으로 강등하면 진입 영역이 조용히 바뀌었고, 첫 S03 판은 모듈 상수를 네 곳에서 각자
    읽어 주입 지점이 아예 없었다.
    """
    config = _config(**{ENTRY_RECLAIM_REGION_SPAN_MULT_KEY: 2.5})
    assembled = _build(tmp_path, config=config)
    entry_policy = assembled.ticks._entry_pipeline._geometry_policy
    assert entry_policy.reclaim_region_span_mult == pytest.approx(2.5)
    assert assembled.ticks._opportunity_gate._geometry_policy is entry_policy
    # 다이얼 미설정이면 consumer 기본값(UNMEASURED CARRY-OVER 1.8) — 강등된 다이얼이 아니다.
    default_assembled = _build(tmp_path / "default", config=_config())
    assert (
        default_assembled.ticks._entry_pipeline._geometry_policy.reclaim_region_span_mult
        == pytest.approx(DEFAULT_RECLAIM_REGION_SPAN_MULT)
    )


def test_manage_payoff_prices_cost_not_fee_alone(tmp_path) -> None:
    """FEE-1: 관리 레인의 net-BE·스톱 바닥은 **왕복 비용**(수수료 + 양 레그 지연)을 받아야 한다.

    지연 다이얼은 이미 진입·관리 파이프라인으로 흐르고 있었으나 두 판정선에는 접혀 있지 않았다 —
    생산자만 배선되고 소비자가 빠진 전형. 여기서 잠그는 것은 (a) 비용이 실제로 주입되는가,
    (b) 그 값이 수수료 SSOT + 지연 다이얼의 합과 정확히 같은가(리터럴 이중화 없음)이다.
    """
    config = _config(**{EXECUTION_TAKER_FEE_KEY: 0.0006})
    assembled = _build(tmp_path, config=config)
    payoff = assembled.ticks._manage_pipeline._payoff_config

    expected_cost = resolve_round_trip_cost_fraction(
        config, round_trip_fee_fraction=0.0012
    )
    assert payoff.round_trip_cost_fraction == pytest.approx(expected_cost)
    assert payoff.round_trip_cost() == pytest.approx(expected_cost)
    # 수수료만 계상하던 예전 값보다 반드시 크다(지연은 음수일 수 없다).
    assert payoff.round_trip_cost() > payoff.round_trip_fee_fraction
    # 목표 하한·구조 분리 거리는 **수수료** 그대로 — 집행 tail 이중 계상 금지.
    assert assembled.ticks._scan_pipeline._target_policy.round_trip_fee_fraction == (
        pytest.approx(0.0012)
    )
    assert assembled.ticks._scan_pipeline._level_config.min_structure_separation_fraction == (
        pytest.approx(0.0012)
    )


def test_structure_separation_is_fed_by_the_same_fee_ssot(tmp_path) -> None:
    """C5': "서로 다른 두 구조"의 최소 거리 = 왕복 수수료. 값이 아니라 SSOT 가 흘러야 한다.

    거리를 코드 상수로 두면 수수료 다이얼을 바꿔도 "수수료보다 촘촘한 피크는 하나"라는 술어가 조용히
    낡는다. 여기서는 (a) 두 레인이 같은 config 객체를 보는지(=같은 기준으로 태어난 레벨을 관리
    레인이 다시 만드는지), (b) 수수료 오버라이드가 술어까지 도달하는지를 잠근다.
    """
    assembled = _build(tmp_path, config=_config())
    scan_config = assembled.ticks._scan_pipeline._level_config
    manage_config = assembled.ticks._manage_pipeline._level_config
    assert scan_config is manage_config, (
        "scan 과 manage 가 서로 다른 기준으로 레벨 책을 만들면 같은 프레임에서 다른 레벨이 나온다"
    )
    assert scan_config.min_structure_separation_fraction == pytest.approx(
        assembled.ticks._limits.round_trip_fee_fraction
    )

    overridden = _build(
        tmp_path / "fee_override", config=_config(**{EXECUTION_TAKER_FEE_KEY: 0.0006})
    )
    override_config = overridden.ticks._scan_pipeline._level_config
    assert override_config.min_structure_separation_fraction == pytest.approx(0.0012), (
        "수수료 다이얼을 바꿨는데 구조 분리 거리가 따라오지 않는다 — 값 이중화"
    )
    # 격자(좌표 정밀도)는 수수료와 무관하게 고정이다 — 이 둘을 한 다이얼로 묶지 않는 것이 C5' 의 요지.
    assert override_config.profile_bins == 240


def test_snapshot_registry_is_the_single_mark_source(tmp_path) -> None:
    assembled = _build(tmp_path)
    # dual-view resolution: the scan publisher, the watch input, and the reducer's mark reader
    # are ONE registry object (no forked snapshot store).
    registry = assembled.snapshot_registry
    assert assembled.ticks._snapshot_registry is registry
    assert assembled.ticks._scan_pipeline._snapshot_registry is registry
    assert assembled.portfolio_store._mark_reader is registry


def test_bracket_version_publish_makes_bracket_usable(tmp_path) -> None:
    config = _config()
    assembled = _build(tmp_path, config=config)

    async def boot_only() -> None:
        await assembled.controller.start()
        await assembled.controller.stop("test")

    asyncio.run(boot_only())

    published = assembled.authority_store.read()
    assert published.bracket_version == config_bracket_version(config)
    # The static bracket stamps the SAME version, so usable() passes against the published
    # authority version — the real entry-path lock (else every entry fails closed).
    now = datetime.now(timezone.utc)
    for symbol in config.symbols:
        bracket = assembled.bracket_port.current(symbol, now)
        assert bracket.usable(now, version=published.bracket_version, symbol=symbol)


def test_fresh_clean_boot_arms_entries_and_reports_running(tmp_path) -> None:
    assembled = _build(tmp_path)

    async def boot_only():
        await assembled.controller.start()
        phase = assembled.controller.health().phase
        killed = assembled.authority_store.read().kill_entries
        await assembled.controller.stop("test")
        return phase, killed

    phase, killed = asyncio.run(boot_only())
    assert phase is RuntimePhase.RUNNING
    # A fresh clean boot clears the UNINITIALIZED kill so entries can arm.
    assert killed is False


def test_boot_fails_closed_when_singleton_is_already_held(tmp_path) -> None:
    assembled = _build(tmp_path)
    lock_path = tmp_path / "runtime.lock"
    holder = ProcessLease.acquire(lock_path)
    try:

        async def start():
            with pytest.raises(SingletonAlreadyHeld):
                await assembled.controller.start()

        asyncio.run(start())
    finally:
        holder.release()
    assert assembled.controller.health().phase is RuntimePhase.FAILED


def test_kill_tick_uses_the_ordered_kill_producer_not_the_bridge_alone() -> None:
    # Contract (infra/kill.py:568-586): the recovery bridge must never be called alone; the
    # tick must go through run_kill_producers (bridge THEN metric, one call). Lock it
    # statically — the ticks module imports the combined entry, not the bridge.
    import auto_trade.app.ticks as ticks_module

    assert hasattr(ticks_module, "run_kill_producers")
    assert not hasattr(ticks_module, "apply_recovery_kill")


def test_kill_tick_trips_fail_closed_when_reduction_unavailable(tmp_path) -> None:
    config = _config()
    assembled = _build(tmp_path, config=config)
    authority = assembled.authority_store
    authority.publish_versions(
        portfolio_version=0,
        bracket_version=config_bracket_version(config),
        health_version="boot-health-test",
    )
    authority.clear()
    assert authority.read().kill_entries is False

    class _RaisingReducer:
        def current_reduction(self, watermark, *, mark_hold_max_age_seconds=None):
            raise RuntimeError("shadow account unreadable")

    assembled.ticks._portfolio_store = _RaisingReducer()
    with pytest.raises(RuntimeError, match="shadow account unreadable"):
        assembled.ticks._run_kill_sync(datetime.now(timezone.utc))

    state = authority.read()
    assert state.kill_entries is True
    assert state.kill_reason == REDUCER_UNAVAILABLE_REASON
    assert state.kill_reason.startswith(REDUCER_KILL_REASON_PREFIX)


def test_kill_tick_auto_releases_the_reducer_axis_once_the_reducer_reads_again(tmp_path) -> None:
    """The reducer latch must self-heal: a healthy reducer tick releases its own axis.

    This is the regression lock for the 19h live latch — before the fix ``reducer_unavailable``
    matched NO release path (``release_prefix`` handles only daily_loss:/entry_rate:,
    ``apply_recovery_kill`` only recovery:, the CLI only manual:), so one transient failure of the
    durable account read killed entries permanently.
    """
    config = _config()
    assembled = _build(tmp_path, config=config)
    authority = assembled.authority_store
    authority.publish_versions(
        portfolio_version=0,
        bracket_version=config_bracket_version(config),
        health_version="boot-health-test",
    )
    authority.clear()
    healthy_reducer = assembled.ticks._portfolio_store

    class _RaisingReducer:
        def current_reduction(self, watermark, *, mark_hold_max_age_seconds=None):
            raise RuntimeError("shadow account unreadable")

    # 1) transient failure -> reducer axis latched
    assembled.ticks._portfolio_store = _RaisingReducer()
    with pytest.raises(RuntimeError):
        assembled.ticks._run_kill_sync(datetime.now(timezone.utc))
    assert authority.read().kill_reason == REDUCER_UNAVAILABLE_REASON

    # 2) the failure persists -> the kill must be HELD (no optimistic release)
    with pytest.raises(RuntimeError):
        assembled.ticks._run_kill_sync(datetime.now(timezone.utc))
    held = authority.read()
    assert held.kill_entries is True
    assert held.kill_reason == REDUCER_UNAVAILABLE_REASON

    # 3) the reducer reads again -> the axis it owns is released in that same tick
    assembled.ticks._portfolio_store = healthy_reducer
    assembled.ticks._run_kill_sync(datetime.now(timezone.utc))
    released = authority.read()
    assert released.kill_reason == ""
    assert released.kill_entries is False


def test_healthy_reducer_tick_never_releases_a_financial_or_manual_kill(tmp_path) -> None:
    """The auto-release is namespace-scoped: it must not touch any other kill axis.

    A healthy reducer read says nothing about a daily-loss breach or an operator halt, so the
    release must be inert for them (정책3 — the kill switch is never widened as a side effect).
    """
    config = _config()
    assembled = _build(tmp_path, config=config)
    authority = assembled.authority_store
    authority.publish_versions(
        portfolio_version=0,
        bracket_version=config_bracket_version(config),
        health_version="boot-health-test",
    )

    # A financial metric kill the reducer knows nothing about. (2026-08-04: the fixture reason
    # moved off ``drawdown:`` — that axis is RETIRED and its release arm now drains ghost latches
    # by design, so the still-live daily_loss axis carries this hold contract. TODAY's label holds
    # because daily_loss releases only on the NEXT KST day.)
    authority.clear()
    kst_today = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=9))).date().isoformat()
    authority.trip_if_clear(f"daily_loss:{kst_today}")
    assembled.ticks._run_kill_sync(datetime.now(timezone.utc))
    after_metric = authority.read()
    assert after_metric.kill_reason == f"daily_loss:{kst_today}"
    assert after_metric.kill_entries is True

    # An operator manual halt on the independent manual axis.
    authority.clear()
    authority.set_manual_kill("manual:대표님 halt")
    assembled.ticks._run_kill_sync(datetime.now(timezone.utc))
    after_manual = authority.read()
    assert after_manual.manual_reason == "manual:대표님 halt"
    assert after_manual.kill_entries is True



def _mute_force_order_collector(assembled) -> None:
    """Replace the live WS collector with an inert stub (start/stop no-ops) for runtime tests."""

    class _Inert:
        def start(self) -> None:
            return None

        def request_stop(self) -> None:
            return None

        def stop(self, **_kwargs) -> None:
            return None

    assembled.workers._force_order_collector = _Inert()

def test_run_forever_ticks_every_core_loop_and_keeps_a_public_get_only_wire(
    tmp_path, monkeypatch
) -> None:
    # The macro lane is only wired when a data-vendor key is configured; clear them so the
    # worker set is deterministically the eight core loops regardless of the ambient shell env
    # (a developer with FINNHUB_API_KEY/FRED_API_KEY exported would otherwise get a 9th loop
    # that makes live vendor calls under test).
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    transport = FakeRuntimeTransport()
    # Moderate cadences: the scan loop idles between ticks (it is the only continuous SQLite/
    # executor user), leaving room for the reducer-serialized entry/exit/kill ticks. A tighter
    # hammer merely stresses SQLite/executor contention, not the wiring under test.
    config = _config(
        **{
            APP_SCAN_INTERVAL_KEY: 0.2,
            APP_WATCH_INTERVAL_KEY: 0.1,
            APP_ENTRY_INTERVAL_KEY: 0.1,
            APP_EXIT_INTERVAL_KEY: 0.1,
            APP_MANAGE_INTERVAL_KEY: 0.1,
            APP_KILL_INTERVAL_KEY: 0.1,
            APP_CALIBRATION_INTERVAL_KEY: 0.1,
            EXECUTION_PASSIVE_POLL_INTERVAL_KEY: 0.1,
        }
    )
    assembled = _build(tmp_path, config=config, transport=transport)

    async def exercise() -> None:
        shutdown = asyncio.Event()

        async def stopper() -> None:
            # Run until every loop has completed a tick (load-robust), with a generous cap so
            # a genuine starvation/deadlock would still fail the test rather than hang.
            deadline = asyncio.get_running_loop().time() + 10.0
            while asyncio.get_running_loop().time() < deadline:
                health = assembled.workers.loop_health()
                if all(loop.completed_ticks >= 1 for loop in health.values()):
                    break
                await asyncio.sleep(0.05)
            shutdown.set()

        # B1 (안전 S2-5): the force-order collector would open a REAL public WS from inside this
        # otherwise transport-faked test — mute it so the only egress stays the faked transport.
        _mute_force_order_collector(assembled)
        await asyncio.gather(
            assembled.controller.run_forever(shutdown=shutdown),
            stopper(),
        )

    asyncio.run(exercise())

    health = assembled.workers.loop_health()
    # "clock" = the exchange clock-offset refresh loop (non-critical). Its network probe
    # is not served by the fake transport, so it degrades to "keep offset 0.0" = the raw
    # local clock, which is exactly the behaviour this test asserted before the loop existed.
    assert set(health) == {
        "scan",
        "watch",
        "entry",
        "exit",
        "manage",
        "kill",
        "calibration",
        # "exit_review" = the post-hoc trade self-critique loop (non-critical, record-only). It
        # reviews closed markout-mature positions into durable exit-regret verdicts; with no closed
        # position in this fake-transport run it simply completes an empty batch each tick.
        "exit_review",
        # "graduation_proof" = the record-only graduation proof loop (non-critical). It computes each
        # cell's walk-forward monotonicity proof + gates and records predicted transitions as durable
        # proposals; with no graduated cell in this fake-transport run it records an empty batch and
        # applies nothing (the live edge stays ungraduated).
        "graduation_proof",
        "clock",
        # "passive_tape" = the maker E aggTrades tape collector (critical). Active-maker-only:
        # with no working passive order in this run every tick is a single sqlite read no-op —
        # no network egress is added to the public-GET-only wire this test locks.
        "passive_tape",
        # "candle_backfill" = the U9-b1 budgeted candle-history backfill lane (non-critical). Its
        # runner is built ONLY on the live path (``transport is None``), so in this injected-transport
        # run the tick is a no-op — the loop is registered and ticks, and adds no wire request. That
        # is also the structural proof the backfill never runs inside the scan/watch/manage budgets.
        "candle_backfill",
    }
    for name, loop in health.items():
        assert loop.completed_ticks >= 1, f"{name} never completed a tick"

    assert assembled.controller.health().phase is RuntimePhase.STOPPED
    # Safety: every wire call was an allowlisted public GET — no order / signed / POST path
    # ever left, regardless of what the shadow lane simulated.
    assert transport.requests
    assert all(request.method == "GET" for request in transport.requests)
    assert assembled.effect_store.read_shadow_account() is not None


class _CallCountingMacroCollector:
    """Minimal stand-in for MacroContextCollector — counts collect_and_record calls.

    AppWorkerGroup only ever calls ``collect_and_record`` on the macro lane, so this fake is
    enough to prove the loop is registered and actually drives the collector (the collector's
    own assemble/journal/DEAD grading is covered by test_macro_collector.py)."""

    def __init__(self) -> None:
        self.calls = 0

    def collect_and_record(self, now=None):  # noqa: ANN001 - matches the collector signature
        self.calls += 1
        return None


def test_keyless_production_composition_still_wires_public_macro_lanes(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    market_transport = FakeRuntimeTransport()
    macro = _CallCountingMacroCollector()
    built = []

    monkeypatch.setattr(
        bootstrap_module,
        "UrllibPublicRestTransport",
        lambda **_kwargs: market_transport,
    )

    def _build_macro(*args, **kwargs):
        built.append((args, kwargs))
        return macro

    monkeypatch.setattr(bootstrap_module, "build_macro_collector", _build_macro)
    assembled = build_runtime(_config(), base_path=tmp_path)

    assert len(built) == 1
    assert "macro" in assembled.workers.loop_health()


def test_macro_lane_is_wired_non_critical_and_drives_the_collector(
    tmp_path, monkeypatch
) -> None:
    # Injecting a collector wires the O6 macro lane; a keyless runtime (the other tests) wires
    # none. The lane must (1) appear in loop_health, (2) be NON-critical (a macro fault never
    # trips the kill), and (3) actually invoke the collector on its cadence.
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    transport = FakeRuntimeTransport()
    macro = _CallCountingMacroCollector()
    config = _config(
        **{
            APP_SCAN_INTERVAL_KEY: 0.2,
            APP_WATCH_INTERVAL_KEY: 0.1,
            APP_ENTRY_INTERVAL_KEY: 0.1,
            APP_EXIT_INTERVAL_KEY: 0.1,
            APP_MANAGE_INTERVAL_KEY: 0.1,
            APP_KILL_INTERVAL_KEY: 0.1,
            APP_CALIBRATION_INTERVAL_KEY: 0.1,
            APP_MACRO_INTERVAL_KEY: 0.1,
        }
    )
    assembled = build_runtime(
        config, base_path=tmp_path, transport=transport, macro_collector=macro
    )

    async def exercise() -> None:
        shutdown = asyncio.Event()

        async def stopper() -> None:
            deadline = asyncio.get_running_loop().time() + 10.0
            while asyncio.get_running_loop().time() < deadline:
                health = assembled.workers.loop_health()
                macro_health = health.get("macro")
                if macro_health is not None and macro_health.completed_ticks >= 1:
                    break
                await asyncio.sleep(0.05)
            shutdown.set()

        # B1 (안전 S2-5): the force-order collector would open a REAL public WS from inside this
        # otherwise transport-faked test — mute it so the only egress stays the faked transport.
        _mute_force_order_collector(assembled)
        await asyncio.gather(
            assembled.controller.run_forever(shutdown=shutdown),
            stopper(),
        )

    asyncio.run(exercise())

    health = assembled.workers.loop_health()
    assert "macro" in health, "macro lane missing when a collector is injected"
    assert health["macro"].completed_ticks >= 1
    assert macro.calls >= 1, "the macro loop never drove the collector"
    # A macro fault must never escalate: the kill authority stays clear across the run.
    assert assembled.authority_store.read().kill_entries is False


def test_scan_once_command_boots_and_scans(tmp_path, monkeypatch) -> None:
    # The __main__ scan-once path assembles, boots, runs one scan tick, and stops — with the
    # fake transport injected so no real network is touched.
    import auto_trade.app.__main__ as entry

    transport = FakeRuntimeTransport()

    def _fake_build(config, *, base_path):
        return build_runtime(config, base_path=base_path, transport=transport)

    monkeypatch.setattr(entry, "build_runtime", _fake_build)
    entry.main(["scan-once", "--data-dir", str(tmp_path)])
    assert transport.requests
    assert all(request.method == "GET" for request in transport.requests)


# ── operator CLI escape hatch: kill-clear --metric (대표님 2026-07-21) ─────────────────────────


def test_kill_clear_metric_releases_an_operational_latch_from_the_cli(tmp_path) -> None:
    """대표님 must be able to release the reducer latch without editing SQL or restarting."""
    import auto_trade.app.__main__ as entry
    from auto_trade.app.bootstrap import open_authority_store

    store = open_authority_store(str(tmp_path))
    store.publish_versions(
        portfolio_version=0, bracket_version="brackets-v1", health_version="health-v1"
    )
    store.clear()
    store.trip_if_clear(REDUCER_UNAVAILABLE_REASON)
    assert store.read().kill_entries is True

    entry.main(["kill-clear", "--data-dir", str(tmp_path), "--metric", "reducer:"])
    assert open_authority_store(str(tmp_path)).read().kill_entries is False


def test_kill_clear_metric_refuses_a_financial_breach_from_the_cli(tmp_path) -> None:
    """정책3: the CLI must not be able to zero a drawdown/daily-loss kill."""
    import auto_trade.app.__main__ as entry
    from auto_trade.app.bootstrap import open_authority_store

    store = open_authority_store(str(tmp_path))
    store.publish_versions(
        portfolio_version=0, bracket_version="brackets-v1", health_version="health-v1"
    )
    store.clear()
    store.trip_if_clear("drawdown:limit")

    with pytest.raises(ValueError, match="not an operator-clearable"):
        entry.main(["kill-clear", "--data-dir", str(tmp_path), "--metric", "drawdown:"])
    assert open_authority_store(str(tmp_path)).read().kill_entries is True


def test_kill_clear_without_metric_still_targets_only_the_manual_axis(tmp_path) -> None:
    import auto_trade.app.__main__ as entry
    from auto_trade.app.bootstrap import open_authority_store

    store = open_authority_store(str(tmp_path))
    store.publish_versions(
        portfolio_version=0, bracket_version="brackets-v1", health_version="health-v1"
    )
    store.clear()
    store.trip_if_clear(REDUCER_UNAVAILABLE_REASON)

    entry.main(["kill-clear", "--data-dir", str(tmp_path)])
    # No manual kill was active -> the metric latch is untouched (no accidental widening).
    assert open_authority_store(str(tmp_path)).read().kill_entries is True


def test_an_unopenable_scan_disposition_store_degrades_capture_not_the_runtime(tmp_path) -> None:
    """An OBSERVATION sink must never hold the bot's availability hostage (codex S1).

    The scan denominator is promotion-grade EVIDENCE, not a trading dependency: if its file cannot be
    opened the runtime still assembles (with capture disabled and an ERROR logged), because refusing
    to boot would mean an unwritable disk stops the bot from managing live positions.
    """
    # A directory where the sqlite file belongs -> sqlite3 cannot open it.
    (tmp_path / "scan_dispositions.sqlite3").mkdir()

    assembled = _build(tmp_path)

    assert assembled.scan_disposition_store is None
    assert assembled.controller is not None  # composition still produced a usable runtime
    assert assembled.ticks._scan_pipeline._scan_disposition_store is None
