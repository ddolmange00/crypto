"""I-5 shadow end-to-end smoke: one full deterministic pass through the whole chain.

Drives the REAL wired ports (``build_runtime``) with a fake public-GET transport and a
deterministic firing weapon so a single scenario walks the ENTIRE loop once:

    scan (snapshot -> opinion -> materialize -> store)
      -> watch (leg WAITING -> APPROACHING -> ARMED -> INTENT_EMITTED, intent -> durable outbox)
        -> entry (prepare -> claim -> shadow fill -> record -> protection)
          -> ledger (a real shadow position with settled net accounting: fill + taker fee +
             protection debt cleared to 0)
            -> calibration refresh (cell observation fold stays UNGRADUATED — fail-closed
               arming until the monotonicity-proof executor is wired).

The ticks are driven MANUALLY (determinism-first) against ONE pinned clock so the capture,
the mark-freshness re-grade, the reducer watermark, and the fill all agree; the background
supervised loops are never started (no timing races). A second test closes the protected
position through the X4b public-book protective-trigger simulator so the ledger carries a
fully round-tripped (net-R) position and the calibration fold ingests that closed observation
while still refusing to graduate it.

Safety: no real venue, no signing. Every wire call is an allowlisted public GET; every fill
is a public-book shadow simulation. Nothing here can place a real order.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import replace
from datetime import timedelta

import pytest

import auto_trade.app.bootstrap as bootstrap
from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID, build_runtime
from auto_trade.app.entry_service import _client_order_id
from auto_trade.app.fees import (
    FeeInjectedStores,
    resolve_maker_fee,
    resolve_taker_fee,
)
from auto_trade.app.loops.scan_loop import ScanPipeline
from auto_trade.setup.structure_location import StructureLocationPolicy
from auto_trade.app.types import TickContext
from auto_trade.app.loops.watch_loop import run_scenario_watch_tick
from auto_trade.entry.invalidation import InvalidationEvaluatorRegistry
from auto_trade.entry.trigger import (
    TriggerEvaluatorRegistry,
    mark_inside_band_evaluator,
)
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.execution.models import (
    ManagementApproval,
    OrderAction,
    PositionRef,
    build_protective_order,
)
from auto_trade.execution.shadow import (
    ProtectivePositionSnapshot,
    PublicTrade,
    simulate_protective_triggers,
)
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.research.replay.clock import VirtualClock
from auto_trade.setup.blueprint import AnchorContract
from auto_trade.setup.registry import BlueprintRegistry
from auto_trade.strategies.models import EvidenceGroup, Side
from auto_trade.strategies.registry import StrategyRegistry

from tests.auto_trade.app.test_bootstrap_runtime import FakeRuntimeTransport
from tests.auto_trade.scan_fixtures import (
    BASE,
    RECEIVED_MONOTONIC,
    FakeFiringDetector,
    SatisfiableAnchorBlueprint,
    _fake_spec,
    clock,
)
from tests.auto_trade.weapon_fixtures import assembly


# The materialized scenario's trigger key (SatisfiableAnchorBlueprint leg trigger) and its
# invalidation rule. We register deterministic evaluators for BOTH so the store-backed leg
# walks all the way to INTENT_EMITTED on the scan-published snapshot (mark inside band ->
# approached AND confirmed each tick; the invalidation never fires).
_TRIGGER_KEY = ("reclaim", "close")
_INVALIDATION_RULE = "close_below"


def _never_invalidated(scenario, leg, snapshot) -> bool:
    return False


def firing_assembly():
    """A one-weapon assembly that fires LONG, materializes a satisfiable scenario, and whose
    trigger/invalidation evaluators deterministically walk that scenario's leg to an intent."""
    spec = _fake_spec("fake_strat", "fake_det", "FAKE_BP_V1", family="pilot_family")
    detector = FakeFiringDetector(
        detector_id="fake_det",
        strategy_id="fake_strat",
        evidence_group=EvidenceGroup.STRUCTURE,
        side=Side.LONG,
    )
    blueprint = SatisfiableAnchorBlueprint(
        blueprint_id="FAKE_BP_V1",
        version=1,
        owner_strategy_id="fake_strat",
        supported_sides=frozenset({Side.LONG}),
        anchor_contract=AnchorContract(one_of=frozenset({"vpvr_poc"})),
    )
    strategy_registry = StrategyRegistry(
        specs=(spec,),
        blueprint_ids=frozenset({spec.blueprint_id}),
        revision=1,
    )
    return replace(
        assembly(),
        strategy_registry=strategy_registry,
        blueprint_registry=BlueprintRegistry([blueprint]),
        detectors={detector.detector_id: detector},
        trigger_evaluator_registry=TriggerEvaluatorRegistry(
            {_TRIGGER_KEY: mark_inside_band_evaluator}
        ),
        invalidation_evaluator_registry=InvalidationEvaluatorRegistry(
            {_INVALIDATION_RULE: _never_invalidated}
        ),
    )


def _config():
    return RuntimeConfig(
        mode=RuntimeMode.SHADOW,
        symbols=("BTCUSDT",),
        # DIAL WIRING PROOF (2026-07-28 fill risk-drift guard · 07-29 백필 정정 후 역할 축소).
        # History: this fixture's hardcoded coordinates (``SatisfiableAnchorBlueprint``: band
        # 63000-64000 ref 63500, mark pinned at the band's top edge) produce a 1.34x fill drift,
        # which the FIRST guard default (1.15) refused — the override existed to let ~190
        # downstream lane tests open a position at all. The pre-deploy full-population backfill
        # (n=193) then refuted that default as survivorship-biased over-blocking and moved it to
        # 1.8, so 1.34x now passes at the production default and this override is no longer
        # load-bearing for the fixture. It is RETAINED (at a non-default value) solely as the
        # end-to-end proof that the dial routes through ``build_runtime`` into the entry lane;
        # the guard's behaviour itself is covered in ``test_entry_execution`` /
        # ``test_manage_add_execution``.
        #
        # RR FLOOR (2026-09-05): 06 now measures reward AND risk from the adverse fill (quant REFUTE
        # S1-1). This fixture's coordinates — adverse fill 64000 (band top), armed stop 62000, target
        # near edge 66000 — are 2000 of reward against 2000 of risk = RR 1.00, which the production
        # default 1.2 correctly refuses. The lane tests built on this fixture prove
        # OBSERVE→SCENARIO→TRIGGER→RISK→FILL→MANAGE plumbing, not the RR policy, so the floor is
        # lowered explicitly here (geometry untouched; same treatment as the replay driver's
        # ``_SCRIPTED_CONFIG``). The RR gate itself is locked in ``tests/auto_trade/risk/test_engine.py``.
        numeric_tuning={"risk.max_fill_risk_drift": 1.5, "risk.min_reward_to_risk": 0.5},
    )


@contextlib.contextmanager
def _patched_effect_store(effect_store_cls):
    """Swap the effect-store class used inside build_runtime's fee co-injection (crash tests).

    Preserves the fee co-injection contract (the shadow ledger rate == the taker fill rate)
    while letting a test inject a crash-injecting SqliteEffectStore subclass into the REAL
    runtime wiring (not a hand-built pipeline) — the integration-level restart harness.
    """

    original = bootstrap.build_fee_injected_stores

    def _patched(config, path, **kwargs):
        if "shadow_fee_rate" in kwargs:
            raise ValueError("shadow_fee_rate is co-injected")
        taker = resolve_taker_fee(config)
        store = effect_store_cls(path, shadow_fee_rate=taker, **kwargs)
        return FeeInjectedStores(
            effect_store=store,
            taker_fee_rate=taker,
            maker_fee_rate=resolve_maker_fee(config),
        )

    bootstrap.build_fee_injected_stores = _patched
    try:
        yield
    finally:
        bootstrap.build_fee_injected_stores = original


def _build(tmp_path, *, transport=None, effect_store_cls=None, config=None):
    """Compose the real runtime with the fake transport; return (assembled, weapons, transport).

    ``transport`` reuse lets a restarted runtime share the same fake wire; ``effect_store_cls``
    injects a crash-injecting store into the real fee co-injection (integration crash tests).
    """
    transport = transport if transport is not None else FakeRuntimeTransport()
    config = _config() if config is None else config
    replay_clock = VirtualClock(BASE)
    if effect_store_cls is None:
        assembled = build_runtime(
            config, base_path=tmp_path, transport=transport, clock=replay_clock
        )
    else:
        with _patched_effect_store(effect_store_cls):
            assembled = build_runtime(
                config, base_path=tmp_path, transport=transport, clock=replay_clock
            )
    return assembled, firing_assembly(), transport


def _pinned_scan(assembled, weapons, config):
    # Our own scan pipeline over the SAME durable stores + snapshot registry the runtime
    # wired, but with the pinned fixture clock so capture stamps captured_at == BASE (aligned
    # to the fake transport's BASE-based klines -> HEALTHY snapshot, no overlays).
    return ScanPipeline(
        source=assembled.source,
        assembly=weapons,
        config=config,
        clock=clock,
        monotonic=lambda: 0.0,
        scenario_store=assembled.scenario_store,
        snapshot_registry=assembled.snapshot_registry,
        # U12b: 이 픽스처의 주제는 **진입→체결→보호→청산/관리 배선**이지 진입 위치 게이트가
        # 아니다. 핀 고정 좌표(진입 밴드 [63000, 64000] · 스톱 62000 · 머리 위 구조 +96)는
        # 상대 runway 하한(m × 스톱 거리)에 구조적으로 걸린다 — 스톱이 3% 인데 구조가
        # 0.15% 위에 있는 기하다. 게이트 거동은 ``tests/auto_trade/setup/
        # test_structure_location_gate.py`` 와 ``test_a_pullback_near_setup.py`` 가 실좌표로
        # 검증하므로, 여기서는 **상대 항만** 선언적으로 끄고(비용 하한·버틴 구조·최소스톱은
        # 그대로) 배선을 본다. 상수가 아닌 명시 인자라 다이얼(ROOM_FLOOR_MULTIPLE)이 어떻게
        # 바뀌어도 이 픽스처는 자기 주제만 본다.
        structure_policy=StructureLocationPolicy(room_floor_multiple=0.0),
    )


async def _boot_authority(assembled) -> None:
    # Publish the config bracket version + clear the fresh-boot kill WITHOUT starting the
    # supervised loops (manual driving stays race-free). This is the boot lifecycle's
    # authority obligation the entry claim re-reads.
    await assembled.boot.open_store()
    await assembled.boot.reconcile()


def _walk_leg_to_intent(assembled, weapons, snapshots):
    """Run the watch tick until it emits exactly one intent (WAITING->...->INTENT_EMITTED)."""
    emitted = []
    for _ in range(4):
        report = run_scenario_watch_tick(
            assembled.scenario_store,
            snapshots,
            weapons.trigger_evaluator_registry,
            weapons.invalidation_evaluator_registry,
            now=BASE,
            monotonic_now=RECEIVED_MONOTONIC,
            mark_freshness_policy=assembled.ticks._mark_freshness_policy,
            # 04-6 Phase 2: the PRODUCTION arbitration gate (bootstrap-composed) — the e2e
            # smoke exercises the real select path, not an admit-all bypass.
            opportunity_gate=assembled.ticks._opportunity_gate,
            # BASE sits EXACTLY on a quarter boundary (deliberately bar-aligned fixture), which is
            # the S2a cooloff's congestion window — 0.0 is the documented explicit-disable seam for
            # bar-aligned harnesses (entry/watcher.py); the gate's own coverage lives in
            # tests/auto_trade/entry/test_watcher.py.
            quarter_cooloff_seconds=0.0,
        )
        assert report.leg_errors == ()
        emitted.extend(report.intents)
        if emitted:
            break
    return emitted


# ── coarse-grained convenience wrappers (reused by the X10 crash/fault suite) ──


def _boot(assembled) -> None:
    """Publish the bracket version + clear the fresh-boot kill (no supervised loops)."""
    asyncio.run(_boot_authority(assembled))


def _run_pinned_scan(assembled, weapons, config, *, tick_id="scan"):
    """Run one deterministic scan tick (publishes the coherent snapshot + stores scenario)."""
    scan = _pinned_scan(assembled, weapons, config)
    return asyncio.run(
        scan.run_scan(
            TickContext(tick_id=tick_id, started_monotonic=1.0, deadline_monotonic=1e9)
        )
    )


def _bracket_close(assembled, intent, entry_projection):
    """Rebuild the entry lane's protective STOP+TP bracket + projections + position snapshot.

    Mirrors ``EntryExecutionPipeline._place_protection`` (now a STOP + take-profit bracket) so
    the X4b public-book trigger simulator can close the position at its invalidation boundary
    or its payoff target deterministically. Returns the WHOLE bracket so a triggered close
    records a complete batch (one FILLED close + the OCO sibling CANCELED).
    """
    client_order_id = _client_order_id(intent)
    order_base = entry_projection.last_observed_at

    def _approval(management_approval_id, stop_price, take_profit_price):
        return ManagementApproval(
            management_approval_id=management_approval_id,
            position_ref=PositionRef(
                scenario_id=intent.scenario_id,
                leg_id=intent.leg_id,
                symbol=intent.symbol,
                side=intent.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=stop_price,
            take_profit_price=take_profit_price,
            issued_at=order_base,
            expires_at=order_base + timedelta(minutes=5),
        )

    stop_order = build_protective_order(
        _approval(f"mgmt-protect:{client_order_id}", intent.invalidation.boundary, None),
        entry_projection,
        client_order_id=f"protect:{client_order_id}",
    )
    take_profit_order = build_protective_order(
        _approval(
            f"mgmt-take-profit:{client_order_id}",
            None,
            intent.payoff.targets[0].band.reference,
        ),
        entry_projection,
        client_order_id=f"take-profit:{client_order_id}",
    )
    orders = (stop_order, take_profit_order)
    projections = tuple(
        assembled.effect_store.read_projection(order.client_order_id) for order in orders
    )
    filled_qty = entry_projection.cumulative_filled_quantity
    position = ProtectivePositionSnapshot(
        intent.scenario_id, intent.leg_id, intent.symbol, intent.side, filled_qty
    )
    return orders, projections, position


def test_shadow_end_to_end_opens_and_protects_one_real_position(tmp_path) -> None:
    config = _config()
    assembled, weapons, transport = _build(tmp_path)
    scan = _pinned_scan(assembled, weapons, config)

    async def exercise():
        await _boot_authority(assembled)

        # 1) SCAN: snapshot -> opinion -> materialize -> store (+ publish snapshot).
        scan_report = await scan.run_scan(
            TickContext(tick_id="smoke-scan", started_monotonic=1.0, deadline_monotonic=1e9)
        )
        return scan_report

    scan_report = asyncio.run(exercise())

    # Scan produced and durably stored exactly one materialized scenario.
    assert scan_report.total_materialized == 1
    assert scan_report.total_stored == 1
    stored = assembled.scenario_store.active_scenarios(BASE)
    assert len(stored) == 1
    scenario = stored[0].candidate
    assert scenario.symbol == "BTCUSDT"

    # The scan published the coherent snapshot both watch and the reducer read.
    snapshots = assembled.snapshot_registry.latest()
    assert set(snapshots) == {"BTCUSDT"}
    assert snapshots["BTCUSDT"].coherent_watermark == BASE

    # 2) WATCH: the stored leg walks to INTENT_EMITTED and the intent lands in the outbox.
    intents = _walk_leg_to_intent(assembled, weapons, snapshots)
    assert len(intents) == 1
    intent = intents[0]
    assert intent.scenario_id == scenario.scenario_id
    # Durable seam: the intent is READY in the crash-safe outbox for the order lane.
    ready = assembled.scenario_store.read_ready_intents()
    assert [item.intent_id for item in ready] == [intent.intent_id]

    # 3) ENTRY: drain the outbox -> prepare -> claim -> shadow fill -> record -> protection.
    entry_report = assembled.ticks._entry_pipeline.run_once(BASE)
    assert entry_report.intent_errors == ()
    assert entry_report.ready == 1
    # A bootstrap-edge (ungraduated) cell still arms with conservative sizing, so the
    # single-shot X6 market entry opens a real (full) position — not risk-denied.
    assert entry_report.filled == 1
    assert entry_report.consumed == 1

    # 4) LEDGER: a real shadow position with settled net accounting.

    client_order_id = _client_order_id(intent)
    projection = assembled.effect_store.read_projection(client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity > 0
    # Protection debt cleared to 0 (the stop was atomically placed on the fill).
    assert projection.protected_quantity == pytest.approx(
        projection.cumulative_filled_quantity
    )
    account = assembled.effect_store.read_shadow_account()
    assert len(account.open_positions) == 1
    position = account.open_positions[0]
    assert position.symbol == "BTCUSDT"
    assert position.side is Side.LONG
    assert position.quantity == pytest.approx(projection.cumulative_filled_quantity)
    # Books balanced: the taker fee was debited from cash.
    assert account.fees_paid > 0
    assert account.cash_balance == pytest.approx(
        account.seed_equity + account.realized_pnl - account.fees_paid
    )
    # The intent is retired from the outbox (exactly-once terminal disposition).
    assert assembled.scenario_store.read_ready_intents() == ()

    # 5) CALIBRATION: the refresh runs; with no CLOSED position yet nothing folds and no cell
    # graduates (fail-closed arming stays intact).
    inserted = assembled.ticks._calibration_store.refresh_from_shadow_fills(
        assembled.effect_store, as_of=BASE
    )
    assert inserted == 0
    edge = assembled.ticks._calibration_store.lookup(
        intent.cell_key,
        BASE,
        scenario_id=intent.scenario_id,
        liquidity_state="normal",
        expires_at=BASE + timedelta(minutes=5),
        capacity_notional=1_000.0,
    )
    assert edge.graduated is False

    # Safety: every wire call was an allowlisted public GET (no order / signed / POST path).
    assert transport.requests
    assert all(request.method == "GET" for request in transport.requests)


def test_shadow_round_trip_closes_position_and_feeds_ungraduated_calibration(tmp_path) -> None:
    config = _config()
    assembled, weapons, transport = _build(tmp_path)
    scan = _pinned_scan(assembled, weapons, config)

    async def exercise():
        await _boot_authority(assembled)
        await scan.run_scan(
            TickContext(tick_id="smoke-rt-scan", started_monotonic=1.0, deadline_monotonic=1e9)
        )

    asyncio.run(exercise())

    snapshots = assembled.snapshot_registry.latest()
    intents = _walk_leg_to_intent(assembled, weapons, snapshots)
    assert len(intents) == 1
    intent = intents[0]

    entry_report = assembled.ticks._entry_pipeline.run_once(BASE)
    assert entry_report.filled == 1


    client_order_id = _client_order_id(intent)
    entry_projection = assembled.effect_store.read_projection(client_order_id)
    filled_qty = entry_projection.cumulative_filled_quantity
    assert filled_qty > 0

    # The entry lane already fully protected the position with a STOP+TP bracket; rebuild the
    # whole bracket and drive the X4b public-book trigger simulator to close it at the
    # invalidation boundary (the stop leg fires, the take-profit sibling is canceled).
    orders, projections, position = _bracket_close(assembled, intent, entry_projection)
    close_events = simulate_protective_triggers(
        orders,
        PublicTrade(
            intent.symbol,
            "smoke-stop-trade",
            intent.invalidation.boundary,
            filled_qty,
            BASE + timedelta(seconds=2),
            2,
        ),
        projections=projections,
        position=position,
        taker_fee_rate=assembled.effect_store.shadow_fee_rate,
        latency_adverse_move_bps=0.0,
    )
    # One FILLED stop close + one CANCELED take-profit sibling (the complete bracket batch).
    assert len(close_events) == 2
    filled_event = next(
        event for event in close_events if event.status is ExecutionStatus.FILLED
    )
    assert filled_event.client_order_id == f"protect:{client_order_id}"

    # Re-acquire the SAME effect-outbox lease the entry lane used (same owner -> a fresh
    # fencing token) so this out-of-band protective close carries the current fence.
    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, BASE + timedelta(seconds=2), timedelta(minutes=10)
    )
    close_projections = assembled.effect_store.record_execution_batch(
        close_events,
        lease,
        funding_schedule=snapshots[intent.symbol].funding_schedule,
        funding_schedule_checked=True,
    )
    assert any(
        projection.status is ExecutionStatus.FILLED for projection in close_projections
    )

    # LEDGER: the position is now fully closed with net accounting.
    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions == ()
    close_fill = next(
        item
        for item in assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
        if item.event_id == filled_event.event_id
    )
    assert close_fill.action is OrderAction.PROTECT
    assert close_fill.net_r is not None
    # A stop-out is a full-R loss (deterministic, negative).
    assert close_fill.net_r < 0

    # CALIBRATION: the closed observation folds into the cell, yet the cell stays UNGRADUATED
    # (the monotonicity-proof executor that would arm it is not wired — fail-closed).
    inserted = assembled.ticks._calibration_store.refresh_from_shadow_fills(
        assembled.effect_store, as_of=BASE + timedelta(days=1)
    )
    assert inserted == 1
    edge = assembled.ticks._calibration_store.lookup(
        intent.cell_key,
        BASE + timedelta(days=1),
        scenario_id=intent.scenario_id,
        liquidity_state="normal",
        expires_at=BASE + timedelta(days=1, minutes=5),
        capacity_notional=1_000.0,
    )
    assert edge.graduated is False

    assert all(request.method == "GET" for request in transport.requests)
