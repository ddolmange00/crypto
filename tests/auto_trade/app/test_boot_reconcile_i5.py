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

import ast
import asyncio
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.ports import ReconcileReport
from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
from auto_trade.execution.models import OrderKind
from auto_trade.storage.effect_store import EffectState
from auto_trade.strategies.models import Side

from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_add_execution import (
    _ADD_NOW,
    _add_intent,
    _add_pipeline,
    _run_add,
    # The ADD helpers above are built against THIS parent: a small initial leg that leaves
    # room in the first root budget, so the sized add clears the meaningful-unit floor
    # (``add_below_min_unit``). A default-limit parent leaves only dust for the add.
    _open_bracketed_position as _open_add_sized_position,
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


def _set_approved_stop(assembled, client_order_id: str, stop_price) -> None:
    """Rewrite ONE order's durable APPROVED stop (``execution_order_facts.stop_price``).

    Test-only surgery on the approval fact row. The shared e2e fixture happens to give the scenario
    invalidation boundary and 06's approved stop the SAME value (both 62000), which makes the boot
    reconstruction SOURCE invisible to an assertion on the armed price. Rewriting the approval here
    separates the two coordinates so a test can prove WHICH one the lane reads — the policy-floor-bound
    cohort (라이브 실측 2026-07-27: 진입 120건 중 71%) that no e2e fixture reproduces.
    """
    connection = sqlite3.connect(assembled.effect_store._path)
    try:
        connection.execute(
            "UPDATE execution_order_facts SET stop_price = ? WHERE client_order_id = ?",
            (stop_price, client_order_id),
        )
        connection.commit()
    finally:
        connection.close()


def _set_every_stop_price(assembled, stop_price) -> None:
    """Rewrite the durable stop on EVERY order fact row (approvals AND armed protective rows).

    ``_approved_stop_for`` reads two families — the last ARMED protective stop and the funded parents'
    approvals — and takes the most protective. A test that wants to pin the resolved coordinate must
    therefore move both; moving only the ENTRY approval leaves the armed row winning.
    """
    connection = sqlite3.connect(assembled.effect_store._path)
    try:
        connection.execute(
            "UPDATE execution_order_facts SET stop_price = ?", (stop_price,)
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
    assembled, _intent, coid, _ep = _open_add_sized_position(tmp_path)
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
    from auto_trade.storage.effect_store import position_identity as _pid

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
    assembled, _intent, _coid, _ep = _open_add_sized_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    _orphan_add_stop(assembled, assembled.effect_store.read_open_protective_positions()[0])

    # 전제 명시(2026-08-05 gap guard): 이 하네스는 exit 레인을 돌리지 않아 평가 워터마크가
    # 없다 — 라이브에선 exit 레인이 매 no-trigger 틱마다 쓰는 행이다. 신선한 행을 직접 써서
    # "미소진 hole 없음"(가드 통과) 전제를 라이브와 동일하게 만든다.
    from auto_trade.storage.effect_store import position_identity as _pid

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
    assembled, _intent, _coid, _ep = _open_add_sized_position(tmp_path)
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


def test_fully_orphaned_position_rearms_from_the_approved_stop(tmp_path) -> None:
    # #11 fix: a fully-orphaned position (NO active protective leg) is reconstructed at boot and
    # re-armed, so the runtime reaches RUNNING instead of stalling DEGRADED forever. The coordinate is
    # 06's OWN approved stop (``execution_order_facts.stop_price``), never the thesis invalidation
    # (2026-08-10) — see ``_boot_orphan_stop_sources`` for why the boundary is wrong on three counts.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    _orphan_all_protective_legs(assembled)
    expected_stop = assembled.effect_store.read_approved_stop_price(coid)
    assert expected_stop is not None

    report = pipeline.reconcile_boot_protection(_BOOT_NOW)

    assert report.ready_for_new_entries is True  # reconstructed + re-armed -> RUNNING
    assert report.state_parity is True
    assert report.protection_debt_quantity == pytest.approx(0.0)
    # A valid STOP now exists at the APPROVED coordinate.
    rearmed = assembled.effect_store.read_open_protective_positions()
    assert len(rearmed) == 1
    stops = [
        leg.stop_price
        for leg in rearmed[0].protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET and leg.stop_price is not None
    ]
    assert stops and all(sp == pytest.approx(expected_stop) for sp in stops)


def test_boot_rearm_uses_the_approved_stop_not_the_thesis_invalidation(tmp_path) -> None:
    # THE regression this slice exists for. ``risk/engine`` sets
    # ``stop_fraction = max(policy_stop_fraction, invalidation_fraction)``, so whenever the POLICY
    # FLOOR binds (라이브 실측 2026-07-27: 진입 120건 중 71%) the approved stop is strictly WIDER than
    # the thesis invalidation. Boot used to re-arm the boundary, i.e. a tighter stop than the position
    # was sized for — a partial restore of the sizing direction retired on 2026-07-21, self-locking
    # because every 08 stop move is monotone tightening. The shared fixture gives both coordinates the
    # same value, so the approval is rewritten here to separate them.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    orphan = _orphan_all_protective_legs(assembled)
    stored = assembled.scenario_store.active_scenarios(
        _BOOT_NOW, include_scenario_ids=frozenset({orphan.scenario_id})
    )[0]
    boundary = stored.candidate.invalidation.boundary
    # LONG: a WIDER approved stop sits BELOW the boundary (the policy floor bound).
    approved = boundary - 500.0
    _set_every_stop_price(assembled, approved)
    refreshed = assembled.effect_store.read_open_positions_without_protection()[0]

    sources = pipeline._boot_orphan_stop_sources([refreshed])

    key = pipeline._position_id(refreshed)
    assert sources[key] == pytest.approx(approved)
    assert sources[key] != pytest.approx(boundary)


def test_fully_orphaned_position_rearms_even_after_the_scenario_is_reaped(
    tmp_path,
) -> None:
    # The approval fact row is append-only and never reaped, so the reconstruction lane no longer
    # depends on the scenario row surviving. Previously a reaped scenario stranded the position
    # unprotected (DEGRADED) even though 06's approved geometry was durable the whole time.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    position = _orphan_all_protective_legs(assembled)
    expected_stop = assembled.effect_store.read_approved_stop_price(coid)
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

    assert report.ready_for_new_entries is True
    assert report.protection_debt_quantity == pytest.approx(0.0)
    rearmed = assembled.effect_store.read_open_protective_positions()
    stops = [
        leg.stop_price
        for leg in rearmed[0].protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET and leg.stop_price is not None
    ]
    assert stops and all(sp == pytest.approx(expected_stop) for sp in stops)


def test_fully_orphaned_position_without_an_approved_stop_stays_degraded(
    tmp_path,
) -> None:
    # Fail-closed complement (the branch the old missing-scenario test guarded): a position whose
    # approval carries NO stop (a legacy NULL row) has no coordinate, so the boot leaves it unprotected
    # (debt > 0) and stays DEGRADED — never fabricating a stop, never falling back to the invalidation.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    _orphan_all_protective_legs(assembled)
    _set_every_stop_price(assembled, None)
    assert assembled.effect_store.read_approved_stop_price(coid) is None

    report = pipeline.reconcile_boot_protection(_BOOT_NOW)

    assert report.ready_for_new_entries is False  # no coordinate -> cannot re-arm -> DEGRADED
    assert report.state_parity is False
    assert report.protection_debt_quantity > 0


def test_boot_arms_a_profit_side_stop_instead_of_dropping_the_position(tmp_path) -> None:
    # THE S1 this lane must not have (2026-08-10 검수). A stop trailed to breakeven-or-better sits on
    # the PROFIT side of the blended average BY DESIGN (``risk/management`` calls that a valid winner
    # state, and an ADD is approved against exactly that stop). Rejecting such a coordinate would leave
    # the position with NO stop — PERMANENTLY, because a fully-orphaned position is invisible to the
    # manage and exit ticks (their readers INNER JOIN on live protective legs), so it can never reach
    # the ``no_stop_source`` escalation either, and every reboot re-derives the same rejection.
    # Arming a profit-side stop at worst realises a gain; refusing to arm risks the whole position.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    _orphan_all_protective_legs(assembled)
    orphan = assembled.effect_store.read_open_positions_without_protection()[0]
    assert orphan.position_side is Side.LONG  # fixture opens a LONG
    entry = orphan.average_entry_price
    profit_side = entry + 500.0  # trailed above the blended average = locked-in gain
    _set_approved_stop(assembled, coid, profit_side)
    trailed = assembled.effect_store.read_open_positions_without_protection()[0]

    sources = pipeline._boot_orphan_stop_sources([trailed])

    assert sources[pipeline._position_id(trailed)] == pytest.approx(profit_side)


def test_boot_stop_source_is_resolved_per_position_for_a_shared_scenario(
    tmp_path,
) -> None:
    # #5: a ladder's LEG1/LEG2 share ONE scenario_id but have DIFFERENT entry prices, so each position's
    # coordinate is resolved independently (a scenario→position collapse would resolve one and apply it
    # blindly to the other). Both legs here share ONE approval row, so both must resolve to it — the
    # point is that the map is keyed by POSITION id and each entry is evaluated on its own.
    from dataclasses import replace

    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    _orphan_all_protective_legs(assembled)
    approved = 58000.0
    _set_every_stop_price(assembled, approved)
    base = assembled.effect_store.read_open_positions_without_protection()[0]
    assert base.position_side is Side.LONG
    leg1 = replace(base, leg_id="leg-1", average_entry_price=60000.0)
    leg2 = replace(base, leg_id="leg-2", average_entry_price=57000.0)

    sources = pipeline._boot_orphan_stop_sources([leg1, leg2])

    assert sources[pipeline._position_id(leg1)] == pytest.approx(approved)
    assert sources[pipeline._position_id(leg2)] == pytest.approx(approved)
    assert pipeline._position_id(leg1) != pipeline._position_id(leg2)


def test_boot_stop_source_prefers_the_last_armed_stop_over_the_entry_approval(
    tmp_path,
) -> None:
    # no-retreat honesty: 08's tightening lives on protective legs, and a fully-orphaned position lost
    # them — but ``execution_order_facts`` is append-only, so the terminal PROTECT row still carries the
    # last armed price. The lane must restore THAT, not retreat to the (wider) entry approval.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    orphan_before = assembled.effect_store.read_open_protective_positions()[0]
    armed = pipeline._stop_price(orphan_before)
    assert armed is not None
    _orphan_all_protective_legs(assembled)
    # Make the ENTRY approval strictly WIDER than what was actually armed (LONG: further below).
    _set_approved_stop(assembled, coid, armed - 1000.0)
    orphan = assembled.effect_store.read_open_positions_without_protection()[0]

    sources = pipeline._boot_orphan_stop_sources([orphan])

    # The last ARMED stop wins over the wider approval (most-protective across both families).
    assert sources[pipeline._position_id(orphan)] == pytest.approx(armed)


def test_boot_stop_source_returns_nothing_when_no_durable_coordinate_exists(
    tmp_path,
) -> None:
    # Fail-closed floor: with the approval blanked AND no armed protective row inside this position's
    # lifetime, the lane yields no coordinate at all.
    assembled, _intent, coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _add_pipeline(assembled)
    _orphan_all_protective_legs(assembled)
    _set_approved_stop(assembled, coid, None)
    connection = sqlite3.connect(assembled.effect_store._path)
    try:
        connection.execute("UPDATE execution_order_facts SET stop_price = NULL")
        connection.commit()
    finally:
        connection.close()
    orphan = assembled.effect_store.read_open_positions_without_protection()[0]

    assert pipeline._boot_orphan_stop_sources([orphan]) == {}


def _cancel_only_stop_leg(assembled) -> "object":
    """Cancel ONLY the STOP leg(s), leaving the TP leg active -> a STOP-missing (TP-only) position.

    The position stays VISIBLE to ``read_open_protective_positions`` (it still carries a protective TP
    leg), so it is NOT a fully-orphaned position the orphan lane catches; but ``_stop_price`` is None,
    so a plain ``_boot_rearm`` could only early-return. It must be reconstructed from 06's approved
    stop through the SAME reconstruction lane.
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


def test_stop_missing_tp_only_position_rearms_from_the_approved_stop(tmp_path) -> None:
    # #13-adjacent (§3-K generalization of the orphan fix): a TP-only position (STOP canceled, TP leg
    # still live) is VISIBLE to the protective reader (NOT caught by the fully-orphaned lane), yet has
    # no recorded stop to restore. The boot must reconstruct its STOP from 06's approved coordinate via
    # the SAME lane, reaching RUNNING instead of stalling DEGRADED. The approval is rewritten here so
    # the assertion proves the SOURCE, not a fixture coincidence (both coordinates are 62000 by default).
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
    boundary = stored[0].candidate.invalidation.boundary
    expected_stop = boundary - 500.0  # LONG: the policy floor binding = a WIDER approved stop
    _set_every_stop_price(assembled, expected_stop)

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


# ── 재발 감사 (§3-O⑥) ──


_REPO_ROOT = Path(__file__).resolve().parents[3]
_MANAGE_EXECUTION = (
    _REPO_ROOT / "00_auto_trade" / "src" / "auto_trade" / "app" / "manage_execution.py"
)
# The boot re-arm lane, by name. Listing them explicitly is the point: if one is renamed or removed
# the membership assert below fails, so this audit can never silently stop covering the lane.
_BOOT_REARM_LANE = frozenset(
    {
        "reconcile_boot_protection",
        "_boot_rearm",
        "_boot_arm_stop",
        "_boot_orphan_stop_sources",
        "_approved_stop_for",
    }
)


def _lane_functions() -> dict[str, ast.FunctionDef]:
    tree = ast.parse(_MANAGE_EXECUTION.read_text(encoding="utf-8"))
    found = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name in _BOOT_REARM_LANE
    }
    assert set(found) == set(_BOOT_REARM_LANE), (
        "boot re-arm lane changed shape; update this recurrence audit deliberately rather than "
        f"letting it lapse (missing: {sorted(_BOOT_REARM_LANE - set(found))})"
    )
    return found


def test_boot_rearm_lane_never_sources_a_stop_from_the_thesis_invalidation() -> None:
    """재발 감사 #1 — 부팅 재무장이 다시 무효화선을 좌표로 읽는 것을 잡는다.

    2026-08-10 이전 이 레인은 ``candidate.invalidation.boundary`` 로 SL 을 재도출했다. 그 좌표는
    ``risk/engine`` 의 ``max(policy, invalidation)`` 때문에 06 이 승인한 스톱보다 절대 넓을 수 없고,
    부팅에는 마크가 없어 이미 지나친 좌표가 resting STOP 으로 설치되면 첫 종가 봉의 시가에 체결된다.
    게다가 08 의 스톱 이동은 단조 조임뿐이라 되돌릴 수도 없다(one-way door).

    이 감사가 없으면 다음 리팩터가 "시나리오에서 좌표를 가져오면 되지" 로 조용히 되돌린다.
    """
    violations: list[str] = []
    for name, node in _lane_functions().items():
        for child in ast.walk(node):
            if isinstance(child, ast.Attribute) and child.attr == "invalidation":
                violations.append(f"{name}: reads .invalidation")
    assert violations == []


def test_boot_rearm_lane_sources_the_stop_from_the_durable_approved_geometry() -> None:
    """재발 감사 #1의 양성 절반 — 좌표가 실제로 06/08 의 durable 기하에서 온다.

    부정 단언만 두면 "아무것도 읽지 않는" 리팩터도 통과한다. 두 리더를 실제로 호출하는지 못박는다.
    """
    resolver = _lane_functions()["_approved_stop_for"]
    called = {
        node.func.attr
        for node in ast.walk(resolver)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "read_last_armed_protective_stop" in called
    assert "read_approved_stop_price" in called
