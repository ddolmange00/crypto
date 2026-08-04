"""I5 full boot reconcile — a restart with open positions no longer stalls in DEGRADED.

Root cause this slice fixes: ``AppBoot.reconcile`` returned not-ready for ANY open position, so
``workers.start(allow_new=False)`` pinned ``RuntimeTicks._boot_ready`` False forever ->
``health.reconcile_complete``/``market_baseline_ready`` stay False -> ``health.ready`` is never True
-> a ``recovery:`` kill tripped in the initial protection-debt window can never clear (the clear
requires ``health.ready``) = the protective-only stall. The reconcile now PROVES the durable
baseline (UNKNOWN-order terminalization + per-position protection re-arm through the manage tick's
OWN path + snapshot coherence) so a genuinely-protected restart reaches RUNNING.

The report -> phase mapping (ready -> RUNNING + allow_new True; not-ready -> DEGRADED + allow_new
False) is locked in ``tests/auto_trade/app/test_runtime.py`` (``BootSpy``/``WorkerSpy``); these tests
lock the REPORT the real boot produces for each durable state.

Safety: no real venue, no signing. Every position is a public-book shadow simulation; the boot
re-arm is a risk-REDUCING protective STOP placement, never an entry.
"""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import timedelta

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.ports import ReconcileReport
from auto_trade.execute.lifecycle import ExecutionEvent, ExecutionStatus
from auto_trade.execute.models import OrderKind
from auto_trade.infra.effect_store import EffectState
from auto_trade.strategy.models import Side

from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_add_execution import (
    _ADD_NOW,
    _add_intent,
    _add_pipeline,
    _run_add,
)
from tests.auto_trade.app.test_shadow_e2e_smoke import _build

_BOOT_NOW = _ADD_NOW + timedelta(minutes=1)


# ── helpers ──


def _reconcile(assembled) -> ReconcileReport:
    """Drive the real boot open_store + reconcile lifecycle (as the controller does at start)."""

    async def _run() -> ReconcileReport:
        await assembled.boot.open_store()
        return await assembled.boot.reconcile()

    return asyncio.run(_run())


def _set_outbox_state(effect_store, client_order_id: str, state: EffectState) -> None:
    """Force one order's effect-outbox row to ``state`` (inject a durable UNKNOWN_RECONCILE)."""
    connection = sqlite3.connect(effect_store._path)
    try:
        connection.execute(
            "UPDATE effect_outbox SET state = ? WHERE client_order_id = ?",
            (state.value, client_order_id),
        )
        connection.commit()
    finally:
        connection.close()


def _orphan_add_stop(assembled, position) -> None:
    """Cancel the ADD-parented protective STOP (retire its credit) — an orphaned-ADD protection debt.

    Leaves the ENTRY stop active (a valid stop source), so the position is UNDER-protected
    (protected < open) yet still re-armable — the S1-1 orphaned-ADD recovery the boot re-arm drives.
    """
    add_stop = next(
        leg
        for leg in position.protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET
        and leg.parent_projection.client_order_id != position.entry_client_order_id
    )
    projection = add_stop.projection
    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _ADD_NOW, timedelta(seconds=60)
    )
    assembled.effect_store.record_execution_batch(
        (
            ExecutionEvent(
                event_id=f"orphan-add-stop|{add_stop.client_order_id}",
                client_order_id=add_stop.client_order_id,
                exchange_order_id=projection.exchange_order_id,
                status=ExecutionStatus.CANCELED,
                cumulative_filled_quantity=projection.cumulative_filled_quantity,
                average_fill_price=None,
                source_sequence=projection.last_source_sequence + 1,
                observed_at=_ADD_NOW,
            ),
        ),
        lease,
    )


# ── ① fully-protected restart -> ready (RUNNING + allow_new) ──


def test_restart_with_fully_protected_position_reaches_ready(tmp_path) -> None:
    a, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    assert a.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)
    assert len(a.effect_store.read_shadow_account().open_positions) == 1

    # Restart: a fresh runtime on the SAME durable DB (the manage-lane reconciler is wired).
    b, _weapons, _transport = _build(tmp_path)
    report = _reconcile(b)

    # ready_for_new_entries -> RUNNING + workers.start(allow_new=True) (test_runtime locks the map).
    assert report.ready_for_new_entries is True
    assert report.protection_debt_quantity == pytest.approx(0.0)
    assert report.unknown_order_count == 0
    # No churn: a complete position is skipped, so it stays open + fully protected + keeps its TP.
    assert len(b.effect_store.read_shadow_account().open_positions) == 1
    assert b.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)
    assert b.effect_store.read_projection(f"take-profit:{coid}").status is ExecutionStatus.NEW


# ── ② under-protected (orphaned ADD) -> boot re-arm -> ready ──


def test_boot_rearm_restores_orphaned_add_protection_to_ready(tmp_path) -> None:
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    blended = assembled.effect_store.read_open_protective_positions()[0]
    add_qty = blended.open_quantity - before.open_quantity
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)

    _orphan_add_stop(assembled, blended)
    orphaned = assembled.effect_store.read_open_protective_positions()[0]
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(add_qty)
    assert not pipeline._protection_complete(orphaned)  # debt present -> re-arm needed
    assert pipeline._stop_price(orphaned) is not None  # ... but a valid entry STOP remains -> re-armable

    # 전제 명시(2026-08-05 gap guard): exit 레인 없는 하네스라 신선 워터마크를 직접 쓴다.
    from auto_trade.infra.effect_store import position_identity as _pid

    assembled.effect_store.advance_protective_eval_watermark(
        _pid(before.scenario_id, before.leg_id, before.symbol, before.position_side.value),
        "3m",
        _BOOT_NOW,
    )

    report = pipeline.reconcile_boot_protection(_BOOT_NOW)

    assert report.ready_for_new_entries is True
    assert report.protection_debt_quantity == pytest.approx(0.0)
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)
    # STOP_LEG_ONLY supersede: the TP leg survives the boot re-arm.
    assert assembled.effect_store.read_projection(
        f"take-profit:{coid}"
    ).status is ExecutionStatus.NEW


def test_boot_rearm_is_crash_idempotent(tmp_path) -> None:
    # A re-boot BEFORE promotion (same position_version + stop) re-derives the SAME boot key ->
    # the stop_coid already exists -> no double-arm, still ready.
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    _orphan_add_stop(assembled, assembled.effect_store.read_open_protective_positions()[0])

    # 전제 명시(2026-08-05 gap guard): 이 하네스는 exit 레인을 돌리지 않아 평가 워터마크가
    # 없다 — 라이브에선 exit 레인이 매 no-trigger 틱마다 쓰는 행이다. 신선한 행을 직접 써서
    # "미소진 hole 없음"(가드 통과) 전제를 라이브와 동일하게 만든다.
    from auto_trade.infra.effect_store import position_identity as _pid

    assembled.effect_store.advance_protective_eval_watermark(
        _pid(before.scenario_id, before.leg_id, before.symbol, before.position_side.value),
        "3m",
        _BOOT_NOW,
    )

    first = pipeline.reconcile_boot_protection(_BOOT_NOW)
    stops_after_first = [
        leg
        for leg in assembled.effect_store.read_open_protective_positions()[0].protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET
        and leg.projection.status is ExecutionStatus.NEW
    ]
    second = pipeline.reconcile_boot_protection(_BOOT_NOW + timedelta(seconds=1))
    stops_after_second = [
        leg
        for leg in assembled.effect_store.read_open_protective_positions()[0].protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET
        and leg.projection.status is ExecutionStatus.NEW
    ]

    assert first.ready_for_new_entries is True
    assert second.ready_for_new_entries is True
    # Idempotent: the second reconcile arms nothing new (complete position skipped) -> same stops.
    assert {leg.client_order_id for leg in stops_after_first} == {
        leg.client_order_id for leg in stops_after_second
    }
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)


# ── ③ re-arm impossible (store fault injected) -> DEGRADED (fail-closed, per-position isolation) ──


def test_boot_rearm_store_fault_stays_degraded_fail_closed(tmp_path, monkeypatch) -> None:
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    blended = assembled.effect_store.read_open_protective_positions()[0]
    add_qty = blended.open_quantity - before.open_quantity
    _orphan_add_stop(assembled, blended)
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(add_qty)

    def _boom(order):
        raise RuntimeError("injected durable-store fault during boot re-arm")

    monkeypatch.setattr(assembled.effect_store, "prepare_management", _boom)
    report = pipeline.reconcile_boot_protection(_BOOT_NOW)

    # Per-position isolation caught the fault (no crash to FAILED); the residual debt keeps the boot
    # not-ready -> the runtime starts DEGRADED (protective-only), preserving the entry-leg protection.
    assert report.ready_for_new_entries is False
    assert report.state_parity is False
    assert report.protection_debt_quantity == pytest.approx(add_qty)  # unchanged (nothing re-armed)


def _orphan_all_protective_legs(assembled) -> "object":
    """Cancel EVERY active protective leg of the open position -> a fully-orphaned position.

    Returns the pre-orphan position (its identity/scenario is unchanged by the cancels). The position
    then has NO active protective leg, so it is invisible to ``read_open_protective_positions`` and is
    surfaced only by ``read_open_positions_without_protection`` (the boot orphan lane).
    """
    position = assembled.effect_store.read_open_protective_positions()[0]
    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _ADD_NOW, timedelta(seconds=60)
    )
    for leg in position.protective_legs:
        projection = leg.projection
        assembled.effect_store.record_execution_batch(
            (
                ExecutionEvent(
                    event_id=f"orphan-all|{leg.client_order_id}",
                    client_order_id=leg.client_order_id,
                    exchange_order_id=projection.exchange_order_id,
                    status=ExecutionStatus.CANCELED,
                    cumulative_filled_quantity=projection.cumulative_filled_quantity,
                    average_fill_price=None,
                    source_sequence=projection.last_source_sequence + 1,
                    observed_at=_ADD_NOW,
                ),
            ),
            lease,
        )
    assert assembled.effect_store.total_protection_debt_quantity() > 0
    # The fully-orphaned position is invisible to the protective reader and surfaced by the orphan one.
    assert assembled.effect_store.read_open_protective_positions() == ()
    assert len(assembled.effect_store.read_open_positions_without_protection()) == 1
    return position


def test_fully_orphaned_position_rearms_from_scenario_invalidation(tmp_path) -> None:
    # #11 fix: a fully-orphaned position (NO active protective leg) is reconstructed at boot from the
    # scenario's DESIGNED invalidation coordinate and re-armed, so the runtime reaches RUNNING instead
    # of stalling DEGRADED forever. The stop is the scenario invalidation boundary (fixture: 62000).
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    position = _orphan_all_protective_legs(assembled)
    stored = assembled.scenario_store.active_scenarios(
        _BOOT_NOW, include_scenario_ids=frozenset({position.scenario_id})
    )
    expected_stop = stored[0].candidate.invalidation.boundary

    report = pipeline.reconcile_boot_protection(_BOOT_NOW)

    assert report.ready_for_new_entries is True  # reconstructed + re-armed -> RUNNING
    assert report.state_parity is True
    assert report.protection_debt_quantity == pytest.approx(0.0)
    # A valid STOP now exists at the reconstructed scenario invalidation coordinate.
    rearmed = assembled.effect_store.read_open_protective_positions()
    assert len(rearmed) == 1
    stops = [
        leg.stop_price
        for leg in rearmed[0].protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET and leg.stop_price is not None
    ]
    assert stops and all(sp == pytest.approx(expected_stop) for sp in stops)


def test_fully_orphaned_position_without_scenario_stays_degraded(tmp_path) -> None:
    # Fail-closed complement: a fully-orphaned position whose scenario coordinate is GONE (reaped /
    # deleted) has no reconstruction source, so the boot leaves it unprotected (debt > 0) and stays
    # DEGRADED — never fabricating a stop.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    position = _orphan_all_protective_legs(assembled)
    # Remove the scenario (its invalidation coordinate) so no reconstruction source remains.
    connection = sqlite3.connect(assembled.effect_store._path)
    try:
        connection.execute(
            "DELETE FROM scenario_legs WHERE scenario_id = ?", (position.scenario_id,)
        )
        connection.execute(
            "DELETE FROM scenarios WHERE scenario_id = ?", (position.scenario_id,)
        )
        connection.commit()
    finally:
        connection.close()

    report = pipeline.reconcile_boot_protection(_BOOT_NOW)

    assert report.ready_for_new_entries is False  # no coordinate -> cannot re-arm -> DEGRADED
    assert report.state_parity is False
    assert report.protection_debt_quantity > 0


def test_boot_orphan_stop_source_rejects_gain_side_boundary(tmp_path, monkeypatch) -> None:
    # Safety gate (§3-J): the reconstructed stop is the scenario's DESIGNED invalidation, which is
    # loss-side of entry by construction (LONG below / SHORT above). A corrupt/mismatched scenario
    # yielding a GAIN-side boundary (here ABOVE a LONG's entry) is REJECTED — arming a gain-side
    # "stop" would fire immediately or lock a fake profit — so the orphan lane returns no coordinate
    # and the position stays unprotected (fail-closed, DEGRADED) rather than armed on a bad price.
    from dataclasses import replace

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    _orphan_all_protective_legs(assembled)
    orphan = assembled.effect_store.read_open_positions_without_protection()[0]
    assert orphan.position_side is Side.LONG  # fixture opens a LONG
    entry = orphan.average_entry_price
    stored = assembled.scenario_store.active_scenarios(
        _BOOT_NOW, include_scenario_ids=frozenset({orphan.scenario_id})
    )[0]

    # Control: the REAL (loss-side, below the LONG entry) boundary IS returned as a coordinate.
    # #5: the map is keyed by POSITION id (per-position loss-side validation), not scenario_id.
    orphan_key = pipeline._position_id(orphan)
    accepted = pipeline._boot_orphan_stop_sources([orphan], _BOOT_NOW)
    assert accepted.get(orphan_key) is not None
    assert accepted[orphan_key] < entry

    # Corrupt the boundary to the GAIN side (above the LONG entry) -> rejected (no coordinate).
    gain_boundary = entry + 5000.0
    bad = replace(
        stored,
        candidate=replace(
            stored.candidate,
            invalidation=replace(
                stored.candidate.invalidation, boundary=gain_boundary
            ),
        ),
    )
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids: (bad,),
    )
    rejected = pipeline._boot_orphan_stop_sources([orphan], _BOOT_NOW)
    assert rejected == {}


def test_boot_orphan_stop_source_validates_each_leg_of_a_shared_scenario(
    tmp_path, monkeypatch
) -> None:
    # #5: a ladder's LEG1/LEG2 share ONE scenario_id but have DIFFERENT entry prices, so the designed
    # invalidation boundary must be loss-side-validated PER POSITION. A scenario→position collapse
    # would validate only the last leg and could arm the other on a GAIN-side coordinate (immediate
    # fire / fake-profit lock). Here the shared boundary (58000) is loss-side of LEG1 (entry 60000,
    # below) but GAIN-side of LEG2 (entry 57000, above) — only LEG1 must get a stop coordinate.
    from dataclasses import replace

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    _orphan_all_protective_legs(assembled)
    base = assembled.effect_store.read_open_positions_without_protection()[0]
    assert base.position_side is Side.LONG
    stored = assembled.scenario_store.active_scenarios(
        _BOOT_NOW, include_scenario_ids=frozenset({base.scenario_id})
    )[0]
    boundary = 58000.0
    scenario = replace(
        stored,
        candidate=replace(
            stored.candidate,
            invalidation=replace(stored.candidate.invalidation, boundary=boundary),
        ),
    )
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids: (scenario,),
    )
    # Two orphans of the SAME scenario, distinct legs + entries straddling the boundary.
    leg1 = replace(base, leg_id="leg-1", average_entry_price=60000.0)
    leg2 = replace(base, leg_id="leg-2", average_entry_price=57000.0)

    sources = pipeline._boot_orphan_stop_sources([leg1, leg2], _BOOT_NOW)

    # LEG1 (boundary below its entry = loss-side) armed; LEG2 (boundary above its entry) rejected.
    assert pipeline._position_id(leg1) in sources
    assert pipeline._position_id(leg2) not in sources
    assert sources[pipeline._position_id(leg1)] == pytest.approx(boundary)


def _cancel_only_stop_leg(assembled) -> "object":
    """Cancel ONLY the STOP leg(s), leaving the TP leg active -> a STOP-missing (TP-only) position.

    The position stays VISIBLE to ``read_open_protective_positions`` (it still carries a protective TP
    leg), so it is NOT a fully-orphaned position the orphan lane catches; but ``_stop_price`` is None,
    so a plain ``_boot_rearm`` could only early-return. It must be reconstructed from the scenario
    invalidation coordinate through the SAME reconstruction lane.
    """
    position = assembled.effect_store.read_open_protective_positions()[0]
    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _ADD_NOW, timedelta(seconds=60)
    )
    for leg in position.protective_legs:
        if leg.order_kind is not OrderKind.STOP_MARKET:
            continue  # preserve the TP leg
        projection = leg.projection
        assembled.effect_store.record_execution_batch(
            (
                ExecutionEvent(
                    event_id=f"cancel-stop-only|{leg.client_order_id}",
                    client_order_id=leg.client_order_id,
                    exchange_order_id=projection.exchange_order_id,
                    status=ExecutionStatus.CANCELED,
                    cumulative_filled_quantity=projection.cumulative_filled_quantity,
                    average_fill_price=None,
                    source_sequence=projection.last_source_sequence + 1,
                    observed_at=_ADD_NOW,
                ),
            ),
            lease,
        )
    return position


def test_stop_missing_tp_only_position_rearms_from_scenario_invalidation(tmp_path) -> None:
    # #13-adjacent (§3-K generalization of the orphan fix): a TP-only position (STOP canceled, TP leg
    # still live) is VISIBLE to the protective reader (NOT caught by the fully-orphaned lane), yet has
    # no recorded stop to restore. The boot must reconstruct its STOP from the scenario invalidation
    # coordinate (fixture: 62000) via the SAME lane, reaching RUNNING instead of stalling DEGRADED.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    position = _cancel_only_stop_leg(assembled)
    # Precondition: STOP-missing but NOT an orphan (the TP leg keeps it in the protective reader).
    protective = assembled.effect_store.read_open_protective_positions()
    assert len(protective) == 1
    assert pipeline._stop_price(protective[0]) is None
    assert assembled.effect_store.read_open_positions_without_protection() == ()
    stored = assembled.scenario_store.active_scenarios(
        _BOOT_NOW, include_scenario_ids=frozenset({position.scenario_id})
    )
    expected_stop = stored[0].candidate.invalidation.boundary

    report = pipeline.reconcile_boot_protection(_BOOT_NOW)

    assert report.ready_for_new_entries is True  # reconstructed + re-armed -> RUNNING
    assert report.state_parity is True
    assert report.protection_debt_quantity == pytest.approx(0.0)
    rearmed = assembled.effect_store.read_open_protective_positions()
    assert len(rearmed) == 1
    stops = [
        leg.stop_price
        for leg in rearmed[0].protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET and leg.stop_price is not None
    ]
    assert stops and all(sp == pytest.approx(expected_stop) for sp in stops)


# ── ④ UNKNOWN-order terminalization ──


def test_terminalize_unknown_resolves_terminal_projection_leaves_inflight(tmp_path) -> None:
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    store = assembled.effect_store
    stop_coid = f"protect:{coid}"
    # The FILLED entry order stuck UNKNOWN (a submit-boundary crash) — its projection is terminal.
    _set_outbox_state(store, coid, EffectState.UNKNOWN_RECONCILE)
    # The NEW stop order stuck UNKNOWN — its projection is NON-terminal (still in flight).
    _set_outbox_state(store, stop_coid, EffectState.UNKNOWN_RECONCILE)

    unresolved = store.terminalize_unknown_orders()

    assert unresolved == 1  # only the in-flight stop cannot be terminalized
    assert store.outbox_state(coid) is EffectState.TERMINAL  # FILLED -> resolved
    assert store.outbox_state(stop_coid) is EffectState.UNKNOWN_RECONCILE  # NEW -> left (fail-closed)


def test_reconcile_stays_not_ready_while_an_unknown_order_lingers(tmp_path) -> None:
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    store = assembled.effect_store
    pipeline = _add_pipeline(assembled)
    # A lingering non-terminalizable UNKNOWN (the NEW stop) keeps the boot not-ready even though the
    # position itself is fully protected — unknown_order_count gates readiness (fail-closed).
    _set_outbox_state(store, f"protect:{coid}", EffectState.UNKNOWN_RECONCILE)

    report = pipeline.reconcile_boot_protection(_BOOT_NOW)

    assert report.unknown_order_count == 1
    assert report.ready_for_new_entries is False


def test_terminalize_unknown_is_a_noop_when_none_exist(tmp_path) -> None:
    # The dormant shadow-venue case: no producer marks UNKNOWN_RECONCILE, so the sweep is a 0-count
    # no-op that never disturbs a clean protected position.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    store = assembled.effect_store
    entry_state_before = store.outbox_state(coid)

    assert store.terminalize_unknown_orders() == 0

    assert store.outbox_state(coid) == entry_state_before  # unchanged (no UNKNOWN rows swept)
    assert store.total_protection_debt_quantity() == pytest.approx(0.0)  # protection intact


# ── ⑤ clean DB -> unchanged path, reconciler NOT invoked ──


def test_clean_db_takes_unchanged_path_without_invoking_reconciler(tmp_path) -> None:
    assembled, _weapons, _transport = _build(tmp_path)

    class _RaisingReconciler:
        def reconcile_boot_protection(self, now):  # noqa: D401 - test double
            raise AssertionError("the reconciler must not be invoked on a clean DB")

    assembled.boot._protection_reconciler = _RaisingReconciler()
    report = _reconcile(assembled)

    # Byte-identical to the pre-I5 clean path: ReconcileReport.ready() + the fresh UNINITIALIZED kill
    # cleared, WITHOUT calling the protection reconciler (the clean branch returns first).
    assert report == ReconcileReport.ready()
    assert assembled.authority_store.read().kill_entries is False


# ── ⑥ durable kill preserved across a protected restart ──


def test_restart_preserves_a_real_durable_kill_even_when_ready(tmp_path) -> None:
    a, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    # A real durable kill from the prior run (a drawdown breach — never auto-released).
    a.authority_store.trip("drawdown:limit")

    b, _weapons, _transport = _build(tmp_path)
    report = _reconcile(b)

    # The reconcile reports ready (the position is fully protected) -> phase RUNNING, but the durable
    # kill is NEVER cleared on a non-fresh restart (정책3): entries stay gated by the authority until
    # the kill/recovery tick owns its release.
    assert report.ready_for_new_entries is True
    state = b.authority_store.read()
    assert state.kill_entries is True
    assert state.kill_reason == "drawdown:limit"
