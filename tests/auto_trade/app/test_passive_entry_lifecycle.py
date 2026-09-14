"""maker E — passive(resting) 진입 수명주기 잠금 (설계 SSOT RED '수명주기/보호·reservation/
kill·invalidation·fallback' 목록의 소비자 절반).

실제 SqliteEffectStore/ScenarioStore/OwnershipStore 로 durable lane 을 구동하고, collector
의 tape 전진은 ``advance_passive_order`` 직접 호출로 재현한다(collector 자체 계약은
test_passive_tape.py 가 잠근다). PASSIVE_PREFERRED leg 하나로 claim→accept→partial→
generation 보호→terminal(fill/expire/cancel)→fallback 전 경로를 순회한다.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.entry.lifecycle import EntryEvent, EntryEventType, reduce_leg
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.execution.queue_model import PassiveTapeState
from auto_trade.execution_costs import PassiveFillStatistics
from auto_trade.storage.effect_store import ApprovalConflict, EffectState, SqliteEffectStore
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.storage.scenario_store import deserialize_candidate
from auto_trade.risk.models import ReservationState
from auto_trade.setup.models import EntryExecutionPreference
from tests.auto_trade.app.test_entry_execution import (
    _build,
    _deep_book,
    _reservation_state,
)
from tests.auto_trade.entry.test_models_idempotency import (
    _cell_key,
    _evidence,
    _scenario,
)
from tests.auto_trade.risk.test_engine import NOW


def _passive_intent():
    scenario = _scenario()
    leg = replace(
        scenario.legs[0],
        execution_preference=EntryExecutionPreference.PASSIVE_PREFERRED,
    )
    scenario = replace(scenario, legs=(leg,) + tuple(scenario.legs[1:]))
    return build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        decision_id="decision-1",
        cell_key=_cell_key(),
    )


def _tape(filled: float, *, cursor: int, seconds: float, queue: float = 0.0):
    return PassiveTapeState(
        effective_queue_remaining=queue,
        filled_quantity=filled,
        worst_markout_bps=-1.0,
        last_aggregate_id=cursor,
        last_event_time=NOW + timedelta(seconds=seconds),
    )


def _accept(tmp_path, **build_kwargs):
    harness = _build(
        tmp_path,
        intent=_passive_intent(),
        seed_via_scenario=True,
        **build_kwargs,
    )
    report = harness.pipeline.run_once(NOW)
    assert report.resting == 1 and report.consumed == 0, report
    return harness


def _active_protections(harness):
    projection = harness.effect_store.read_projection(harness.client_order_id)
    return dict(projection.active_protection_quantities)


def _reservation_id(harness) -> str:
    with sqlite3.connect(harness.path) as connection:
        row = connection.execute(
            "SELECT reservation_id FROM effect_approvals WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
    assert row is not None
    return row[0]


def _declaration_originals(harness):
    """Read immutable birth payloads, independently of the new denial helper."""
    with sqlite3.connect(harness.path) as connection:
        candidate = connection.execute(
            "SELECT candidate_json FROM scenarios WHERE scenario_id = ?",
            (harness.intent.scenario_id,),
        ).fetchone()[0]
        intent = connection.execute(
            "SELECT intent_json FROM intents WHERE intent_id = ?",
            (harness.intent.intent_id,),
        ).fetchone()[0]
    return candidate, intent


def _write_changed_declaration(harness, *, known_at, change):
    original = deserialize_candidate(_declaration_originals(harness)[0])
    changed = replace(
        original,
        scenario_id=f"{original.scenario_id}-declaration-{change}",
        created_at=known_at,
        frame_id="later-observation-same-price-geometry",
        **(
            {"blueprint_version": original.blueprint_version + 1}
            if change == "version"
            else {"thesis_plan": replace(
                original.thesis_plan,
                disqualifiers=original.thesis_plan.disqualifiers + ("reclaim_lost",),
            )}
        ),
    )
    store = SqliteScenarioStore(harness.path, knowledge_clock=lambda: known_at)
    try:
        store.write_candidate(changed)
    finally:
        store.close()
    return changed


def _declaration_economics(harness):
    with sqlite3.connect(harness.path) as connection:
        return (
            connection.execute("SELECT COUNT(*) FROM execution_events").fetchone()[0],
            connection.execute(
                "SELECT event_id, quantity, fee_quote, liquidity_role FROM shadow_account_fills "
                "WHERE client_order_id = ? ORDER BY event_id",
                (harness.client_order_id,),
            ).fetchall(),
            connection.execute(
                "SELECT fees_paid FROM shadow_account_state WHERE singleton_id = 1"
            ).fetchone()[0],
            connection.execute(
                "SELECT state, residual_risk_cash, residual_notional, residual_initial_margin "
                "FROM risk_reservations WHERE reservation_id = ?",
                (_reservation_id(harness),),
            ).fetchone(),
        )


@pytest.mark.parametrize("change", ["version", "labels"])
@pytest.mark.parametrize("initial_fill", [0.0, 0.4], ids=["new", "partial"])
@pytest.mark.parametrize("restart", [False, True], ids=["same-process", "restart-pending"])
def test_declaration_withdrawal_cancels_residual_and_preserves_late_maker_facts(
    tmp_path, change, initial_fill, restart
):
    """A real rescan retracts entry permission, never pre-cancel economic facts."""
    clock = [NOW]
    harness = _accept(tmp_path, effect_store_kwargs={"knowledge_clock": lambda: clock[0]})
    harness.pipeline._knowledge_clock = lambda: clock[0]
    original_payloads = _declaration_originals(harness)
    if initial_fill:
        assert harness.effect_store.advance_passive_order(
            harness.client_order_id, state=_tape(initial_fill, cursor=10, seconds=5),
            coverage_as_of=NOW + timedelta(seconds=6), expected_version=0,
        )
        clock[0] = NOW + timedelta(seconds=10)
        assert harness.pipeline.run_once(clock[0]).resting == 1
        assert harness.effect_store.read_projection(harness.client_order_id).protected_quantity == pytest.approx(initial_fill)
    known_at = NOW + timedelta(seconds=12)
    _write_changed_declaration(harness, known_at=known_at, change=change)
    assert _declaration_originals(harness) == original_payloads
    # The executor first observes the declaration later; cancellation must not be
    # backdated to the rescan or to the last market frame.
    cancel_at = NOW + timedelta(seconds=20)
    clock[0] = cancel_at
    report = harness.pipeline.run_once(clock[0])
    assert report.resting == 1 and report.intent_errors == ()
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert pending.working and pending.cancel_requested_at == cancel_at
    assert pending.cancel_requested_at > known_at
    reservation_id = _reservation_id(harness)
    assert _reservation_state(harness.path, reservation_id) == (
        "partially_consumed" if initial_fill else "reserved"
    )
    before_pending_retry = _declaration_economics(harness)
    if restart:
        harness.scenario_store.close()
        harness.effect_store.close()
        harness = _build(
            tmp_path, intent=_passive_intent(), seed_intent=False,
            effect_store_kwargs={"knowledge_clock": lambda: clock[0]},
        )
        harness.pipeline._knowledge_clock = lambda: clock[0]
    clock[0] = cancel_at + timedelta(seconds=1)
    assert harness.pipeline.run_once(clock[0]).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert pending.working and pending.cancel_requested_at == cancel_at
    assert _declaration_economics(harness) == before_pending_retry
    assert _declaration_originals(harness) == original_payloads
    # Tape arrives after the cancel request, describing a fill AFTER declaration
    # knowledge but BEFORE actual cancellation. Both NEW and PARTIAL must credit it.
    cumulative = initial_fill + 0.3
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id, state=_tape(cumulative, cursor=20, seconds=18),
        coverage_as_of=cancel_at + timedelta(seconds=1), expected_version=pending.version,
    )
    clock[0] = cancel_at + timedelta(seconds=2)
    report = harness.pipeline.run_once(clock[0])
    assert report.partially_filled == 1 and report.intent_errors == ()
    terminal = harness.effect_store.read_passive_order(harness.client_order_id)
    assert not terminal.working and terminal.terminal_reason.startswith("canceled:")
    assert terminal.cancel_requested_at == cancel_at
    parent = harness.effect_store.read_projection(harness.client_order_id)
    assert parent.status is ExecutionStatus.PARTIALLY_FILLED
    assert parent.cumulative_filled_quantity == pytest.approx(cumulative)
    assert parent.average_fill_price == pytest.approx(99.9)
    assert parent.protected_quantity == pytest.approx(cumulative)
    active = dict(parent.active_protection_quantities)
    assert len(active) == 1
    stop_id, credit = next(iter(active.items()))
    assert credit == pytest.approx(cumulative)
    stop = harness.effect_store.read_projection(stop_id)
    assert stop.status is ExecutionStatus.NEW
    assert stop.requested_quantity == pytest.approx(cumulative)
    assert stop.last_observed_at == clock[0]
    with sqlite3.connect(harness.path) as connection:
        facts = connection.execute(
            "SELECT o.action, f.parent_client_order_id, f.order_kind, f.order_quantity, f.stop_price "
            "FROM execution_order_facts f JOIN effect_outbox o USING(client_order_id) "
            "WHERE f.client_order_id = ?", (stop_id,),
        ).fetchone()
    assert facts[:3] == ("protect", harness.client_order_id, "stop_market")
    assert facts[3] == pytest.approx(cumulative)
    assert facts[4] == harness.effect_store.read_approved_stop_price(harness.client_order_id)
    _, fills, fees, reservation = _declaration_economics(harness)
    assert len(fills) == (2 if initial_fill else 1)
    assert all(row[3] == "maker" for row in fills)  # taker fallback exposure = 0
    assert sum(row[1] for row in fills) == pytest.approx(cumulative)
    assert sum(row[2] for row in fills) == pytest.approx(cumulative * 99.9 * 0.0002)
    assert fees == pytest.approx(cumulative * 99.9 * 0.0002)
    assert reservation == ("consumed", None, None, None)
    assert harness.effect_store.has_open_shadow_position(harness.client_order_id)
    assert not harness.scenario_store.read_ready_intents()
    assert _declaration_originals(harness) == original_payloads
    before_repeat = _declaration_economics(harness)
    harness.scenario_store.close()
    harness.effect_store.close()
    harness = _build(
        tmp_path, intent=_passive_intent(), seed_intent=False,
        effect_store_kwargs={"knowledge_clock": lambda: clock[0]},
    )
    harness.pipeline._knowledge_clock = lambda: clock[0]
    for seconds in (23, 130):
        clock[0] = NOW + timedelta(seconds=seconds)
        assert harness.pipeline.run_once(clock[0]).intent_errors == ()
        assert _declaration_economics(harness) == before_repeat
        assert harness.effect_store.read_projection(harness.client_order_id) == parent
    harness.scenario_store.close()
    harness.effect_store.close()


@pytest.mark.parametrize("change", ["version", "labels"])
def test_declaration_write_between_claim_and_passive_accept_denies_new_order(tmp_path, change):
    class _WithdrawBeforeAcceptStore(SqliteEffectStore):
        def accept_passive_order(self, **kwargs):
            assert self.outbox_state(kwargs["client_order_id"]) is EffectState.CLAIMED
            _write_changed_declaration(harness, known_at=NOW, change=change)
            assert _declaration_originals(harness) == original_payloads
            return super().accept_passive_order(**kwargs)

    harness = _build(
        tmp_path, intent=_passive_intent(), seed_via_scenario=True,
        effect_store_cls=_WithdrawBeforeAcceptStore,
        effect_store_kwargs={"knowledge_clock": lambda: NOW},
    )
    original_payloads = _declaration_originals(harness)
    report = harness.pipeline.run_once(NOW)
    assert report.claim_denied == 1 and report.intent_errors == ()
    assert harness.effect_store.read_passive_order(harness.client_order_id) is None
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection is None or projection.cumulative_filled_quantity == 0
    with sqlite3.connect(harness.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM shadow_account_fills").fetchone()[0] == 0
    assert _declaration_originals(harness) == original_payloads
    assert not harness.scenario_store.read_ready_intents()
    harness.scenario_store.close()
    harness.effect_store.close()


@pytest.mark.parametrize("initial_fill", [0.0, 0.4], ids=["new", "partial"])
def test_declaration_write_after_fallback_precheck_blocks_same_client_taker_fill(
    tmp_path, initial_fill
):
    clock = [NOW]

    class _WithdrawBeforeFallbackStore(SqliteEffectStore):
        raced = False

        def record_execution(self, event, lease, **kwargs):
            if event.liquidity_role == "taker" and not self.raced:
                assert event.client_order_id == harness.client_order_id
                assert self.read_passive_order(event.client_order_id) is not None
                self.raced = True
                _write_changed_declaration(harness, known_at=clock[0], change="version")
                assert _declaration_originals(harness) == original_payloads
            return super().record_execution(event, lease, **kwargs)

    harness = _accept(
        tmp_path, effect_store_cls=_WithdrawBeforeFallbackStore,
        effect_store_kwargs={"knowledge_clock": lambda: clock[0]},
        depth_books=[_deep_book(), _deep_book(), _deep_book(received_at=NOW + timedelta(seconds=128))],
    )
    harness.pipeline._knowledge_clock = lambda: clock[0]
    original_payloads = _declaration_originals(harness)
    if initial_fill:
        assert harness.effect_store.advance_passive_order(
            harness.client_order_id, state=_tape(initial_fill, cursor=10, seconds=5),
            coverage_as_of=NOW + timedelta(seconds=6), expected_version=0,
        )
        clock[0] = NOW + timedelta(seconds=10)
        assert harness.pipeline.run_once(clock[0]).resting == 1
    working = harness.effect_store.read_passive_order(harness.client_order_id)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id, state=_tape(initial_fill, cursor=20, seconds=30, queue=3),
        coverage_as_of=NOW + timedelta(seconds=125), expected_version=working.version,
        terminal_reason="expired",
    )
    clock[0] = NOW + timedelta(seconds=130)
    report = harness.pipeline.run_once(clock[0])
    assert harness.effect_store.raced, "test must reach the taker fill transaction"
    assert report.intent_errors == () and report.filled == 0
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(initial_fill)
    assert projection.protected_quantity == pytest.approx(initial_fill)
    _, fills, fees, reservation = _declaration_economics(harness)
    assert len(fills) == (1 if initial_fill else 0)
    assert all(row[3] == "maker" for row in fills)
    assert fees == pytest.approx(initial_fill * 99.9 * 0.0002)
    assert reservation == ("consumed" if initial_fill else "released", None, None, None)
    assert not harness.scenario_store.read_ready_intents()
    assert _declaration_originals(harness) == original_payloads
    before_repeat = _declaration_economics(harness)
    clock[0] += timedelta(seconds=1)
    assert harness.pipeline.run_once(clock[0]).intent_errors == ()
    assert _declaration_economics(harness) == before_repeat
    harness.scenario_store.close()
    harness.effect_store.close()


def _r2_assert_maker_protected(harness, *, quantity, fill_count):
    """Account, STOP and parent credit must agree; a tape projection alone is insufficient."""
    parent = harness.effect_store.read_projection(harness.client_order_id)
    assert parent.cumulative_filled_quantity == pytest.approx(quantity)
    assert parent.protected_quantity == pytest.approx(quantity)
    assert parent.status is ExecutionStatus.PARTIALLY_FILLED
    active = dict(parent.active_protection_quantities)
    assert len(active) == 1
    stop_id, credit = next(iter(active.items()))
    assert credit == pytest.approx(quantity)
    stop = harness.effect_store.read_projection(stop_id)
    assert stop.status is ExecutionStatus.NEW
    assert stop.requested_quantity == pytest.approx(quantity)
    with sqlite3.connect(harness.path) as connection:
        stop_fact = connection.execute(
            "SELECT parent_client_order_id, order_kind, order_quantity, stop_price "
            "FROM execution_order_facts WHERE client_order_id = ?", (stop_id,),
        ).fetchone()
    assert stop_fact[:2] == (harness.client_order_id, "stop_market")
    assert stop_fact[2] == pytest.approx(quantity)
    assert stop_fact[3] == harness.effect_store.read_approved_stop_price(harness.client_order_id)
    _, fills, fees, _ = _declaration_economics(harness)
    assert len(fills) == fill_count
    assert all(fill[3] == "maker" for fill in fills)
    assert sum(fill[1] for fill in fills) == pytest.approx(quantity)
    assert fees == pytest.approx(quantity * 99.9 * 0.0002)
    assert sum(fill[2] for fill in fills) == pytest.approx(fees)


def _r2_restart(harness, tmp_path, clock):
    harness.scenario_store.close()
    harness.effect_store.close()
    reborn = _build(
        tmp_path, intent=_passive_intent(), seed_intent=False,
        effect_store_kwargs={"knowledge_clock": lambda: clock[0]},
    )
    reborn.pipeline._knowledge_clock = lambda: clock[0]
    return reborn


def _r2_complete_cancel(harness, *, clock, quantity, fill_count, originals):
    cutoff = NOW + timedelta(seconds=20)
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert pending.working and pending.cancel_requested_at == cutoff
    assert harness.scenario_store.read_ready_intents()
    assert _reservation_state(harness.path, _reservation_id(harness)) == "partially_consumed"
    # Partial coverage is not authority to release the residual. Retry is a no-op.
    before = _declaration_economics(harness)
    clock[0] = cutoff + timedelta(seconds=1)
    assert harness.pipeline.run_once(clock[0]).resting == 1
    assert _declaration_economics(harness) == before
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id, state=pending.state, coverage_as_of=cutoff,
        expected_version=pending.version,
    )
    clock[0] = cutoff + timedelta(seconds=2)
    report = harness.pipeline.run_once(clock[0])
    assert report.partially_filled == 1 and report.intent_errors == ()
    terminal = harness.effect_store.read_passive_order(harness.client_order_id)
    assert not terminal.working and terminal.cancel_requested_at == cutoff
    assert terminal.terminal_reason == "canceled:" + pending.cancel_reason
    _r2_assert_maker_protected(harness, quantity=quantity, fill_count=fill_count)
    assert _declaration_economics(harness)[3] == ("consumed", None, None, None)
    assert not harness.scenario_store.read_ready_intents()
    assert _declaration_originals(harness) == originals
    before = _declaration_economics(harness)
    clock[0] = NOW + timedelta(seconds=130)
    assert harness.pipeline.run_once(clock[0]).intent_errors == ()
    assert _declaration_economics(harness) == before  # no fallback after the old deadline


@pytest.mark.parametrize("check_abandon_api", [False, True], ids=["app-dispatch", "direct-store-guard"])
def test_r2_accepted_before_new_crash_withdrawal_reconciles_before_cancel(
    tmp_path, check_abandon_api
):
    clock = [NOW]

    class _CrashBeforeNewStore(SqliteEffectStore):
        crashed = False

        def record_execution(self, event, lease, **kwargs):
            if event.status is ExecutionStatus.NEW and not self.crashed:
                self.crashed = True
                assert self.read_passive_order(event.client_order_id).working
                raise RuntimeError("simulated crash after accepted commit before NEW")
            return super().record_execution(event, lease, **kwargs)

    harness = _build(
        tmp_path, intent=_passive_intent(), seed_via_scenario=True,
        effect_store_cls=_CrashBeforeNewStore,
        effect_store_kwargs={"knowledge_clock": lambda: clock[0]},
    )
    harness.pipeline._knowledge_clock = lambda: clock[0]
    originals = _declaration_originals(harness)
    first = harness.pipeline.run_once(clock[0])
    assert len(first.intent_errors) == 1
    assert "after accepted commit before NEW" in first.intent_errors[0][1]
    assert harness.effect_store.read_projection(harness.client_order_id).status is ExecutionStatus.PREPARED
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.CLAIMED
    assert _reservation_state(harness.path, _reservation_id(harness)) == "reserved"
    _write_changed_declaration(harness, known_at=NOW + timedelta(seconds=12), change="version")
    # The process died before NEW; the accepted maker's tape arrives during downtime.
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id, state=_tape(0.3, cursor=10, seconds=18),
        coverage_as_of=NOW + timedelta(seconds=19), expected_version=0,
    )
    clock[0] = NOW + timedelta(seconds=20)
    if check_abandon_api:
        # Separate matrix arm: a valid lease cannot turn accepted PREPARED into
        # zero exposure. The app-only arm reaches the original dispatch regression.
        lease = harness.pipeline._lease_store.acquire(
            "effect-outbox", harness.pipeline._lease_owner_id, clock[0], harness.pipeline._lease_ttl
        )
        before_abandon = _declaration_economics(harness)
        with pytest.raises(ApprovalConflict, match="accepted passive entry requires reconciliation"):
            harness.effect_store.resume_entry_or_abandon(
                harness.client_order_id, clock[0], lease, forced_reason="intent_semantic_stale"
            )
        assert _declaration_economics(harness) == before_abandon
        assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.CLAIMED
    harness = _r2_restart(harness, tmp_path, clock)
    report = harness.pipeline.run_once(clock[0])
    assert report.intent_errors == ()
    assert report.resting == 1 and report.consumed == 0
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert pending.working and pending.cancel_requested_at == clock[0]
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.CLAIMED
    assert _declaration_originals(harness) == originals
    _r2_assert_maker_protected(harness, quantity=0.3, fill_count=1)
    _r2_complete_cancel(harness, clock=clock, quantity=0.3, fill_count=1, originals=originals)
    harness.scenario_store.close()
    harness.effect_store.close()


@pytest.mark.parametrize("initial_fill", [0.0, 0.4], ids=["new", "partial"])
def test_r2_corrupt_declaration_keeps_accepted_maker_fact_and_cancels_residual(
    tmp_path, initial_fill
):
    clock = [NOW]
    harness = _accept(tmp_path, effect_store_kwargs={"knowledge_clock": lambda: clock[0]})
    harness.pipeline._knowledge_clock = lambda: clock[0]
    assert harness.path.resolve().is_relative_to(tmp_path.resolve())
    originals = _declaration_originals(harness)
    if initial_fill:
        assert harness.effect_store.advance_passive_order(
            harness.client_order_id, state=_tape(initial_fill, cursor=10, seconds=5),
            coverage_as_of=NOW + timedelta(seconds=6), expected_version=0,
        )
        clock[0] = NOW + timedelta(seconds=10)
        assert harness.pipeline.run_once(clock[0]).resting == 1
    _write_changed_declaration(harness, known_at=NOW + timedelta(seconds=12), change="version")
    # Fault injection is restricted to this TEMP database. Restore its guards after
    # corrupting one metadata hash; all candidate/intent and economic records are intact.
    with sqlite3.connect(harness.path) as connection:
        triggers = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='trigger' "
            "AND tbl_name='entry_declaration_withdrawals'"
        ).fetchall()
        assert triggers
        for name, _ in triggers:
            connection.execute('DROP TRIGGER "' + name.replace('"', '""') + '"')
        assert connection.execute(
            "UPDATE entry_declaration_withdrawals SET original_candidate_sha256=? WHERE scenario_id=?",
            ("0" * 64, harness.intent.scenario_id),
        ).rowcount == 1
        for _, sql in triggers:
            connection.execute(sql)
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    cumulative = initial_fill + 0.3
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id, state=_tape(cumulative, cursor=20, seconds=18),
        coverage_as_of=NOW + timedelta(seconds=19), expected_version=pending.version,
    )
    clock[0] = NOW + timedelta(seconds=20)
    report = harness.pipeline.run_once(clock[0])
    # Assert economics first: a caught metadata error is still a regression if it
    # strands a real accepted fill without its STOP, as the original probe showed.
    _r2_assert_maker_protected(harness, quantity=cumulative, fill_count=2 if initial_fill else 1)
    assert report.intent_errors == () and report.resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert pending.working and pending.cancel_requested_at == clock[0]
    # Storage remains strict; only the accepted-obligation dispatcher may convert
    # this typed metadata failure into cancellation after recording/protecting facts.
    with pytest.raises(ValueError, match="original_candidate_sha256 mismatch"):
        harness.scenario_store.read_entry_declaration_denial(
            harness.intent.scenario_id, decision_as_of=clock[0]
        )
    assert pending.cancel_reason == "entry_declaration_invalid"
    harness = _r2_restart(harness, tmp_path, clock)
    _r2_complete_cancel(
        harness, clock=clock, quantity=cumulative,
        fill_count=2 if initial_fill else 1, originals=originals,
    )
    with sqlite3.connect(harness.path) as connection:
        assert connection.execute(
            "SELECT original_candidate_sha256 FROM entry_declaration_withdrawals WHERE scenario_id=?",
            (harness.intent.scenario_id,),
        ).fetchone()[0] == "0" * 64  # preserve corruption evidence, no quiet rewrite
    harness.scenario_store.close()
    harness.effect_store.close()


def test_passive_claim_accepts_resting_and_preserves_intent(tmp_path):
    harness = _accept(tmp_path)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.working is True
    assert row.limit_price == 99.9  # LONG join = max(bid, band.low)
    assert row.deadline == row.accepted_at + timedelta(seconds=120.0)
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.NEW
    assert _reservation_state(harness.path, _reservation_id(harness)) == "reserved"
    # intent 는 소비되지 않고 reaper 보존집합에도 남는다(복구 재료).
    assert harness.scenario_store.read_ready_intents(), "intent must stay READY"
    assert harness.effect_store.intent_ids_with_unsettled_passive() == frozenset(
        {harness.intent.intent_id}
    )
    # 다음 tick — tape 무변화면 계속 resting, 이벤트 중복 0.
    report = harness.pipeline.run_once(NOW + timedelta(seconds=5))
    assert report.resting == 1 and report.intent_errors == ()


def test_tape_partial_records_delta_with_maker_fee_and_partially_consumes(tmp_path):
    harness = _accept(tmp_path)
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    report = harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert report.resting == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.average_fill_price == pytest.approx(99.9)  # 전량 limit 가격
    # C2: reservation 은 CONSUMED 가 아니라 PARTIALLY_CONSUMED + 잔여 3축.
    reservation_id = _reservation_id(harness)
    assert _reservation_state(harness.path, reservation_id) == "partially_consumed"
    with sqlite3.connect(harness.path) as connection:
        row = connection.execute(
            "SELECT risk_cash, residual_risk_cash, notional, residual_notional "
            "FROM risk_reservations WHERE reservation_id = ?",
            (reservation_id,),
        ).fetchone()
    fraction = 1.0 - 0.4 / approved_quantity
    assert row[1] == pytest.approx(row[0] * fraction)
    assert row[3] == pytest.approx(row[2] * fraction)
    # 보호: generation STOP 이 같은 tick 에 무장되고 protected == cumulative.
    refreshed = harness.effect_store.read_projection(harness.client_order_id)
    actives = _active_protections(harness)
    generation_id = f"protect:{harness.client_order_id}:g2"
    assert actives == {generation_id: pytest.approx(0.4)}
    assert refreshed.protected_quantity == pytest.approx(0.4)
    # maker fee 가 delta 로 명시 과금됐다(taker 폴백 요율 아님).
    with sqlite3.connect(harness.path) as connection:
        fees = connection.execute(
            "SELECT fees_paid FROM shadow_account_state WHERE singleton_id = 1"
        ).fetchone()[0]
    assert fees == pytest.approx(0.4 * 99.9 * 0.0002)


def test_coverage_conflict_after_partial_still_arms_the_observed_fill(tmp_path):
    """UNKNOWN tape may freeze the residual, never protection for an observed fill."""
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="aggregate gap after a durable partial",
        expected_version=1,
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=10))

    assert report.resting == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)
    assert _active_protections(harness) == {
        f"protect:{harness.client_order_id}:g2": pytest.approx(0.4)
    }


def test_terminal_race_keeps_partial_residual_until_fallback_settles(tmp_path):
    """A collector terminal commit racing the delta must not retire residual capacity."""

    class _TerminalDuringPartialRecordStore(SqliteEffectStore):
        def __init__(self, path, **kwargs):
            super().__init__(path, **kwargs)
            self._raced = False

        def record_execution(self, event, lease, **kwargs):
            if (
                not self._raced
                and event.status is ExecutionStatus.PARTIALLY_FILLED
            ):
                self._raced = True
                row = self.read_passive_order(event.client_order_id)
                assert row is not None and row.working
                assert self.advance_passive_order(
                    event.client_order_id,
                    state=row.state,
                    coverage_as_of=NOW + timedelta(seconds=125),
                    expected_version=row.version,
                    terminal_reason="expired",
                )
            return super().record_execution(event, lease, **kwargs)

    from tests.auto_trade.app.test_entry_execution import _deep_book

    harness = _accept(
        tmp_path,
        effect_store_cls=_TerminalDuringPartialRecordStore,
        depth_books=[
            _deep_book(),
            _deep_book(),
            _deep_book(received_at=NOW + timedelta(seconds=128)),
        ],
    )
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )

    first = harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert first.resting == 1
    assert (
        _reservation_state(harness.path, _reservation_id(harness))
        == "partially_consumed"
    )

    second = harness.pipeline.run_once(NOW + timedelta(seconds=130))
    assert second.filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(approved_quantity)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"


def test_terminal_passive_preserves_intent_until_late_settlement(tmp_path):
    """Terminal tape state is not settlement; reaping must wait for the claimed effect."""
    from tests.auto_trade.app.test_entry_execution import _deep_book

    harness = _accept(
        tmp_path,
        passive_max_wait_seconds=830.0,
        depth_books=[
            _deep_book(),
            _deep_book(),
            _deep_book(received_at=NOW + timedelta(seconds=841)),
        ],
    )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=11, seconds=831.0),
        coverage_as_of=NOW + timedelta(seconds=831),
        expected_version=1,
        terminal_reason="expired",
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=841))

    assert report.reaped == 0
    assert report.partially_filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    assert (
        harness.effect_store.outbox_state(harness.client_order_id)
        is EffectState.TERMINAL
    )
    assert not harness.scenario_store.read_ready_intents()


def test_second_partial_supersedes_the_generation_stop(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(1.0, cursor=20, seconds=15.0),
        coverage_as_of=NOW + timedelta(seconds=16),
        expected_version=1,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=20))
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(1.0)
    actives = _active_protections(harness)
    # 구세대(g2)는 은퇴(LOST), 신세대(g3)만 활성 — 무방비 창 없이 교체.
    assert set(actives) == {f"protect:{harness.client_order_id}:g3"}
    assert projection.protected_quantity == pytest.approx(1.0)
    # 같은 tape 재적용(replay) — 이벤트 중복 0, 상태 불변.
    report = harness.pipeline.run_once(NOW + timedelta(seconds=25))
    assert report.resting == 1
    assert harness.effect_store.read_projection(
        harness.client_order_id
    ).cumulative_filled_quantity == pytest.approx(1.0)


def test_short_passive_partial_arms_a_stop_above_the_fill(tmp_path):
    """App-level mirror lock: SHORT shares the same passive lifecycle and protection lane."""
    from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
    from auto_trade.strategies.models import Side
    from tests.auto_trade.app.test_entry_execution import _edge, _short_intent

    base = _short_intent()
    intent = replace(
        base,
        execution_preference=EntryExecutionPreference.PASSIVE_PREFERRED,
    )
    intent = replace(
        intent,
        payload_digest=expected_entry_intent_payload_digest(intent),
    )
    harness = _build(tmp_path, intent=intent, edge=_edge(side=Side.SHORT))
    report = harness.pipeline.run_once(NOW)
    assert report.resting == 1
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=10))

    assert report.resting == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.average_fill_price == pytest.approx(100.1)
    assert projection.protected_quantity == pytest.approx(0.4)
    stop_price = harness.effect_store.read_approved_stop_price(
        f"protect:{harness.client_order_id}:g2"
    )
    assert stop_price is not None and stop_price > projection.average_fill_price


def test_terminal_filled_places_full_protection_and_consumes(tmp_path):
    harness = _accept(tmp_path)
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(approved_quantity, cursor=30, seconds=20.0),
        coverage_as_of=NOW + timedelta(seconds=21),
        expected_version=0,
        terminal_reason="filled",
    )
    report = harness.pipeline.run_once(NOW + timedelta(seconds=25))
    assert report.filled == 1 and report.consumed == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(approved_quantity)
    assert projection.protected_quantity == pytest.approx(approved_quantity)
    assert projection.average_fill_price == pytest.approx(99.9)
    actives = _active_protections(harness)
    assert f"protect:{harness.client_order_id}" in actives  # 최종 full STOP(X6 기계)
    assert not any(":g" in key for key in actives)  # 세대 STOP 전부 은퇴
    assert (
        _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    )
    assert not harness.effect_store.intent_ids_with_unsettled_passive()
    assert not harness.scenario_store.read_ready_intents()


def test_expired_zero_fill_falls_back_to_taker_and_fills(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=30.0, queue=3.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0,
        terminal_reason="expired",
    )
    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))
    assert report.filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    # taker 폴백 체결 — 가격은 X6 시뮬(ask+latency)이고 limit 이 아니다.
    assert projection.average_fill_price > 100.0
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.working is False and row.terminal_reason == "expired"


def test_thin_book_partial_fallback_settles_the_terminal_residual(tmp_path):
    """A terminal maker cannot retain cap after its one-shot taker fallback ends partial."""
    from tests.auto_trade.app.test_entry_execution import _deep_book, _thin_book

    harness = _accept(
        tmp_path,
        depth_books=[
            _deep_book(),
            _deep_book(),
            _thin_book(received_at=NOW + timedelta(seconds=128)),
        ],
    )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=30.0, queue=3.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0,
        terminal_reason="expired",
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))

    assert report.partially_filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.5)
    assert projection.protected_quantity == pytest.approx(0.5)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.TERMINAL
    assert not harness.effect_store.intent_ids_with_unsettled_passive()
    assert not harness.scenario_store.read_ready_intents()


def test_expired_partial_fallback_records_weighted_average_and_both_fees(tmp_path):
    from tests.auto_trade.app.test_entry_execution import _deep_book

    # 폴백 집행 book 은 partial 의 tape 관측(NOW+5s)보다 뒤에 수신돼야 한다(projection
    # observed_at 모노토닉 가드 — 프로덕션에선 자연 충족·시계 skew 시 다음 tick 수렴).
    # fresh passive 경로는 depth 를 2회(feasibility·accept) 읽으므로 세 번째가 폴백 book.
    harness = _accept(
        tmp_path,
        depth_books=[
            _deep_book(),
            _deep_book(),
            _deep_book(received_at=NOW + timedelta(seconds=128)),
        ],
    )
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=11, seconds=30.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=1,
        terminal_reason="expired",
    )
    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))
    assert report.filled == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(approved_quantity)
    # blended 평균과 maker/taker delta fee를 실제 fill ledger 두 행으로 정확히 검산한다.
    with sqlite3.connect(harness.path) as connection:
        fills = [
            tuple(row)
            for row in connection.execute(
                "SELECT quantity, price, fee_quote, liquidity_role "
                "FROM shadow_account_fills WHERE client_order_id = ? "
                "ORDER BY observed_at",
                (harness.client_order_id,),
            ).fetchall()
        ]
        account_fees = connection.execute(
            "SELECT fees_paid FROM shadow_account_state WHERE singleton_id = 1"
        ).fetchone()[0]
    assert len(fills) == 2
    maker_qty, maker_price, maker_fee, maker_role = fills[0]
    taker_qty, taker_price, taker_fee, taker_role = fills[1]
    assert maker_qty == pytest.approx(0.4)
    assert maker_price == pytest.approx(99.9)
    assert maker_role == "maker"
    assert taker_qty == pytest.approx(approved_quantity - maker_qty)
    assert taker_role == "taker"
    expected_average = (maker_qty * maker_price + taker_qty * taker_price) / approved_quantity
    assert projection.average_fill_price == pytest.approx(expected_average)
    assert maker_fee == pytest.approx(maker_qty * maker_price * 0.0002)
    assert taker_fee == pytest.approx(taker_qty * taker_price * 0.0004)
    assert account_fees == pytest.approx(maker_fee + taker_fee)
    # 최종 보호 + 세대 은퇴 + 소비.
    actives = _active_protections(harness)
    assert f"protect:{harness.client_order_id}" in actives
    assert not any(":g" in key for key in actives)
    assert not harness.scenario_store.read_ready_intents()


def test_kill_after_accept_cancels_zero_fill_and_releases_everything(tmp_path):
    harness = _accept(tmp_path)
    harness.effect_store.authority_store().trip("test kill")
    cancel_at = NOW + timedelta(seconds=10)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert pending.cancel_requested_at == cancel_at and pending.working
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=pending.state,
        coverage_as_of=cancel_at,
        expected_version=pending.version,
    )
    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))
    assert report.claim_denied == 1
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.working is False and row.terminal_reason == "canceled:kill_entries"
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.CANCELED
    assert (
        harness.effect_store.outbox_state(harness.client_order_id)
        is EffectState.DENIED
    )
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"
    assert not harness.scenario_store.read_ready_intents()


def test_kill_after_partial_cancels_residual_but_keeps_the_protected_position(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    harness.effect_store.authority_store().trip("test kill")
    cancel_at = NOW + timedelta(seconds=20)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=pending.state,
        coverage_as_of=cancel_at,
        expected_version=pending.version,
    )
    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))
    assert report.partially_filled == 1
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.working is False and row.terminal_reason.startswith("canceled:")
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)
    assert harness.effect_store.has_open_shadow_position(harness.client_order_id)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    assert not harness.scenario_store.read_ready_intents()


def test_pre_cancel_tape_fill_is_settled_even_after_kill_epoch_advanced(tmp_path):
    """A resting order fill before the detected cancel cutoff is historical fact, not new entry."""
    harness = _accept(tmp_path)
    harness.effect_store.authority_store().trip("test kill")
    cancel_at = NOW + timedelta(seconds=5)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    tape = _tape(0.4, cursor=10, seconds=2.0)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=tape,
        coverage_as_of=cancel_at + timedelta(seconds=1),
        expected_version=pending.version,
    )

    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=2))

    assert report.partially_filled == 1 and report.intent_errors == ()
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.working is False and row.terminal_reason.startswith("canceled:")
    projection = harness.effect_store.read_projection(harness.client_order_id)
    # 체결분(0.4)은 포지션으로 남고 보호 유지 — 잔여 reservation 만 정산(CONSUMED).
    assert projection.status is ExecutionStatus.PARTIALLY_FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)
    assert harness.effect_store.has_open_shadow_position(harness.client_order_id)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    assert not harness.scenario_store.read_ready_intents()


def test_invalidation_while_resting_cancels_the_order(tmp_path):
    from auto_trade.market_data.sources.binance_rest import BookTickerQuote

    harness = _accept(tmp_path)
    # 보수적 주문 거부: mark 가 boundary(95.0) 아래로 — 다음 tick 이 resting 주문을 취소한다.
    # 단, closed-bar watcher 사실이 아니므로 scenario structural INVALIDATED로 기록하지 않는다.
    harness.pipeline._book_source.quote = BookTickerQuote(
        symbol="BTCUSDT",
        bid_price=94.8,
        bid_quantity=10.0,
        ask_price=94.9,
        ask_quantity=10.0,
        event_time=NOW + timedelta(seconds=9),
    )
    cancel_at = NOW + timedelta(seconds=10)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=pending.state,
        coverage_as_of=cancel_at,
        expected_version=pending.version,
    )
    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))
    assert report.risk_denied == 1
    assert report.claim_denied == 0
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.terminal_reason == "canceled:entry_boundary_breached_unconfirmed"
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"
    assert (
        harness.scenario_store.read_leg(
            harness.intent.scenario_id, harness.intent.leg_id
        ).runtime.state.value
        == "risk_denied"
    )


def test_durable_watcher_invalidation_cancels_resting_order_after_mark_reclaims(tmp_path):
    """The watcher FSM fact is durable authority; a later valid mark cannot revive the order."""
    harness = _accept(tmp_path)
    current = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    invalidated = reduce_leg(
        current.runtime,
        EntryEvent(
            event_id="watcher-invalidates-resting-passive",
            scenario_id=harness.intent.scenario_id,
            leg_id=harness.intent.leg_id,
            kind=EntryEventType.INVALIDATED,
            revision=current.revision + 1,
            occurred_at=NOW + timedelta(seconds=5),
        ),
    )
    assert harness.scenario_store.apply_leg_event(
        harness.intent.scenario_id,
        harness.intent.leg_id,
        invalidated,
        expected_revision=current.revision,
    )
    cancel_at = NOW + timedelta(seconds=10)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    pending = harness.effect_store.read_passive_order(harness.client_order_id)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=pending.state,
        coverage_as_of=cancel_at,
        expected_version=pending.version,
    )

    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))

    assert report.claim_denied == 1
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.terminal_reason == "canceled:intent_invalidated"
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"


def test_fill_observed_before_watcher_invalidation_is_recorded_and_protected(tmp_path):
    """A terminal setup fact cannot erase an already-observed passive economic fill."""
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=2.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    current = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    invalidated = reduce_leg(
        current.runtime,
        EntryEvent(
            event_id="watcher-invalidates-after-passive-fill",
            scenario_id=harness.intent.scenario_id,
            leg_id=harness.intent.leg_id,
            kind=EntryEventType.INVALIDATED,
            revision=current.revision + 1,
            occurred_at=NOW + timedelta(seconds=5),
        ),
    )
    assert harness.scenario_store.apply_leg_event(
        harness.intent.scenario_id,
        harness.intent.leg_id,
        invalidated,
        expected_revision=current.revision,
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=10))

    assert report.resting == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)


def test_restart_parity_after_partial_converges_without_duplicates(tmp_path):
    harness = _accept(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=10, seconds=5.0),
        coverage_as_of=NOW + timedelta(seconds=6),
        expected_version=0,
    )
    harness.pipeline.run_once(NOW + timedelta(seconds=10))
    with sqlite3.connect(harness.path) as connection:
        events_before = connection.execute(
            "SELECT COUNT(*) FROM execution_events"
        ).fetchone()[0]
    # 재시작: 같은 sqlite 위에 완전히 새 프로세스 상태(파이프라인·store 인스턴스)를 조립.
    reborn = _build(tmp_path, intent=_passive_intent(), seed_intent=False)
    report = reborn.pipeline.run_once(NOW + timedelta(seconds=20))
    assert report.resting == 1 and report.intent_errors == ()
    with sqlite3.connect(harness.path) as connection:
        events_after = connection.execute(
            "SELECT COUNT(*) FROM execution_events"
        ).fetchone()[0]
    assert events_after == events_before  # byte-parity: 재기록·중복 0
    projection = reborn.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)


def test_accept_crash_before_new_record_converges_on_resume(tmp_path):
    class _FlakyPassiveNewStore(SqliteEffectStore):
        def __init__(self, path, **kwargs):
            super().__init__(path, **kwargs)
            self._refused = False

        def record_execution(self, event, lease, **kwargs):
            if (
                not self._refused
                and event.event_id.startswith("entry-passive-v1|")
                and event.status is ExecutionStatus.NEW
            ):
                self._refused = True
                raise RuntimeError("simulated crash between accept and NEW")
            return super().record_execution(event, lease, **kwargs)

    harness = _build(
        tmp_path, intent=_passive_intent(), effect_store_cls=_FlakyPassiveNewStore
    )
    report = harness.pipeline.run_once(NOW)
    assert len(report.intent_errors) == 1  # crash 는 격리되고 intent 는 보존
    # 재시도 tick: PREPARED + durable row → NEW 재기록 → resting 수렴.
    report = harness.pipeline.run_once(NOW + timedelta(seconds=5))
    assert report.resting == 1 and report.intent_errors == ()
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.NEW


def test_claim_crash_before_accept_is_released_fail_closed(tmp_path):
    class _FlakyAcceptStore(SqliteEffectStore):
        def __init__(self, path, **kwargs):
            super().__init__(path, **kwargs)
            self._refused = False

        def accept_passive_order(self, **kwargs):
            if not self._refused:
                self._refused = True
                raise RuntimeError("simulated crash between claim and accept")
            return super().accept_passive_order(**kwargs)

    harness = _build(
        tmp_path, intent=_passive_intent(), effect_store_cls=_FlakyAcceptStore
    )
    report = harness.pipeline.run_once(NOW)
    assert len(report.intent_errors) == 1
    # acceptance book 은 소실됐다 — 재구성하지 않고 fail-closed 방면(설계 §③).
    report = harness.pipeline.run_once(NOW + timedelta(seconds=5))
    assert report.claim_denied == 1
    assert (
        harness.effect_store.outbox_state(harness.client_order_id)
        is EffectState.DENIED
    )
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"
    assert harness.effect_store.read_passive_order(harness.client_order_id) is None


def test_terminal_cas_between_claim_and_passive_accept_creates_no_resting_order(tmp_path):
    class _InvalidateBeforePassiveAcceptStore(SqliteEffectStore):
        def __init__(self, path, **kwargs):
            super().__init__(path, **kwargs)
            self._raced = False

        def accept_passive_order(self, **kwargs):
            if not self._raced:
                self._raced = True
                with self._connect() as connection:
                    facts = connection.execute(
                        "SELECT scenario_id, leg_id FROM execution_order_facts "
                        "WHERE client_order_id = ?",
                        (kwargs["client_order_id"],),
                    ).fetchone()
                assert facts is not None
                store = SqliteScenarioStore(self._path, knowledge_clock=lambda: NOW)
                current = store.read_leg(facts["scenario_id"], facts["leg_id"])
                assert current is not None
                invalidated = reduce_leg(
                    current.runtime,
                    EntryEvent(
                        event_id="race-invalidated-before-passive-accept",
                        scenario_id=facts["scenario_id"],
                        leg_id=facts["leg_id"],
                        kind=EntryEventType.INVALIDATED,
                        revision=current.revision + 1,
                        occurred_at=NOW,
                    ),
                )
                assert store.apply_leg_event(
                    facts["scenario_id"],
                    facts["leg_id"],
                    invalidated,
                    expected_revision=current.revision,
                )
            return super().accept_passive_order(**kwargs)

    harness = _build(
        tmp_path,
        intent=_passive_intent(),
        seed_via_scenario=True,
        effect_store_cls=_InvalidateBeforePassiveAcceptStore,
    )

    report = harness.pipeline.run_once(NOW)

    assert report.claim_denied == 1
    assert report.intent_errors == ()
    assert harness.effect_store.read_passive_order(harness.client_order_id) is None
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"


def test_passive_accept_idempotent_replay_survives_later_setup_terminal(tmp_path):
    harness = _accept(tmp_path)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None
    current = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    invalidated = reduce_leg(
        current.runtime,
        EntryEvent(
            event_id="terminal-after-durable-passive-accept",
            scenario_id=harness.intent.scenario_id,
            leg_id=harness.intent.leg_id,
            kind=EntryEventType.INVALIDATED,
            revision=current.revision + 1,
            occurred_at=NOW + timedelta(seconds=1),
        ),
    )
    assert harness.scenario_store.apply_leg_event(
        harness.intent.scenario_id,
        harness.intent.leg_id,
        invalidated,
        expected_revision=current.revision,
    )

    accepted = harness.effect_store.accept_passive_order(
        client_order_id=row.client_order_id,
        symbol=row.symbol,
        side=row.side,
        requested_quantity=row.requested_quantity,
        limit_price=row.limit_price,
        accepted_at=row.accepted_at,
        deadline=row.deadline,
        book_frame_id=row.book_frame_id,
        wait_loss_budget_quote=row.wait_loss_budget_quote,
        state=PassiveTapeState(
            effective_queue_remaining=row.queue_ahead_quantity,
            filled_quantity=0.0,
            worst_markout_bps=None,
            last_aggregate_id=None,
            last_event_time=None,
        ),
    )

    assert accepted is False


def test_terminal_cas_before_taker_fallback_cannot_add_residual_exposure(tmp_path):
    class _InvalidateBeforeFallbackFillStore(SqliteEffectStore):
        def __init__(self, path, **kwargs):
            super().__init__(path, **kwargs)
            self._raced = False

        def record_execution(self, event, lease, **kwargs):
            if not self._raced and event.liquidity_role == "taker":
                passive = self.read_passive_order(event.client_order_id)
                if passive is not None:
                    self._raced = True
                    with self._connect() as connection:
                        facts = connection.execute(
                            "SELECT scenario_id, leg_id FROM execution_order_facts "
                            "WHERE client_order_id = ?",
                            (event.client_order_id,),
                        ).fetchone()
                    store = SqliteScenarioStore(
                        self._path, knowledge_clock=lambda: event.observed_at
                    )
                    current = store.read_leg(facts["scenario_id"], facts["leg_id"])
                    invalidated = reduce_leg(
                        current.runtime,
                        EntryEvent(
                            event_id="race-invalidated-before-fallback-fill",
                            scenario_id=facts["scenario_id"],
                            leg_id=facts["leg_id"],
                            kind=EntryEventType.INVALIDATED,
                            revision=current.revision + 1,
                            occurred_at=event.observed_at,
                        ),
                    )
                    assert store.apply_leg_event(
                        facts["scenario_id"],
                        facts["leg_id"],
                        invalidated,
                        expected_revision=current.revision,
                    )
            return super().record_execution(event, lease, **kwargs)

    harness = _accept(
        tmp_path,
        effect_store_cls=_InvalidateBeforeFallbackFillStore,
    )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=30.0, queue=3.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0,
        terminal_reason="expired",
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))

    assert report.claim_denied == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == 0.0
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"


# ── S12: 대기 후 재승인 — 폴백 전 총비용 재비교 ─────────────────────────────────────────


def _wait_loss_sensitive_statistics():
    """대기의 무차별 한계가 실현 이탈보다 **좁은** 측정 상태.

    accept 시점 한계 = ``p(절감 − 역선택)/(1 − p)`` = 0.5(24.0085 − 20)/0.5 ≈ 4.0bps 이고
    측정된 대기손실 1.0bps 가 그보다 작아 passive 가 선택된다. 폴백 시점의 실현 이탈은
    limit 99.9 -> taker ≈ 100.11 로 ≈ 21bps 라 그 한계를 넘는다.
    """
    return PassiveFillStatistics(
        fill_probability=0.5,
        adverse_selection_bps=20.0,
        wait_loss_bps=1.0,
        sample_count=12,
    )


def test_realized_wait_loss_beyond_the_comparison_budget_refuses_the_fallback(tmp_path):
    harness = _accept(tmp_path, passive_statistics=_wait_loss_sensitive_statistics())
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=30.0, queue=3.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0,
        terminal_reason="expired",
    )

    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))

    # 폴백은 거절되고 잔여는 방면된다(같은 만료 조건에서 폴백이 성립하는 경우 =
    # ``test_expired_zero_fill_falls_back_to_taker_and_fills``). 노출 0, 보호 무장 0.
    assert report.claim_denied == 1 and report.filled == 0
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == 0.0
    assert dict(projection.active_protection_quantities) == {}
    assert _reservation_state(harness.path, _reservation_id(harness)) == "released"


def test_the_route_decision_basis_is_durable_on_the_order_facts(tmp_path):
    # census: 어느 경로로 갔는지 **그리고 왜**가 주문 사실에 남는다(항별 수치 + 미측정 표기).
    harness = _accept(tmp_path)
    with sqlite3.connect(harness.path) as connection:
        row = connection.execute(
            "SELECT execution_cost_basis FROM execution_order_facts "
            "WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
    assert row is not None and row[0]
    parts = row[0].split(",")
    # 사유 라벨이 먼저, 그 뒤에 비교의 항별 수치가 온다.
    assert parts[0] == "passive_preferred_resolved"
    basis = dict(item.split("=", 1) for item in parts if "=" in item)
    assert float(basis["taker_cost_bps"]) > float(basis["maker_filled_cost_bps"])
    assert float(basis["expected_maker_cost_bps"]) < float(basis["taker_cost_bps"])
    assert float(basis["saving_bps"]) > 0.0


@pytest.mark.parametrize("side_name", ["long", "short"])
@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("maker_filled", [0.0, 0.4])
def test_acceptance_budget_survives_market_drift_new_statistics_and_restart(
    tmp_path, monkeypatch, side_name, restart, maker_filled
):
    from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
    from auto_trade.strategies.models import Side
    from tests.auto_trade.app.test_entry_execution import (
        _deep_book, _drift_book, _edge, _short_fill_book, _short_intent,
    )

    side = Side(side_name)
    intent = _passive_intent() if side is Side.LONG else replace(
        _short_intent(), execution_preference=EntryExecutionPreference.PASSIVE_PREFERRED,
    )
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    moved_at = NOW + timedelta(seconds=128)
    moved_book = (
        _drift_book(100.85, moved_at) if side is Side.LONG
        else _short_fill_book(99.15, moved_at)
    )
    harness = _build(
        tmp_path, intent=intent, edge=_edge(side=side),
        depth_books=[_deep_book(), _deep_book(), moved_book],
    )
    assert harness.pipeline.run_once(NOW).resting == 1
    accepted = harness.effect_store.read_passive_order(harness.client_order_id)
    original_budget = accepted.wait_loss_budget_quote
    assert original_budget is not None and 0 < original_budget < 0.95
    # Observational, rounded strings are not an authorization source.
    with sqlite3.connect(harness.path) as connection:
        connection.execute(
            "UPDATE execution_order_facts SET execution_cost_basis = ? WHERE client_order_id = ?",
            ("wait_loss_budget_bps=999999,wait_loss_budget_quote=999999", harness.client_order_id),
        )
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(maker_filled, cursor=5, seconds=30.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=0, terminal_reason="expired",
    )
    if restart:
        harness = _build(
            tmp_path, intent=intent, edge=_edge(side=side), seed_intent=False,
            depth_books=[moved_book],
        )
    reads = []

    def new_statistics(*args):
        reads.append(args)
        return PassiveFillStatistics(0.999, 0.0, 0.0, 100)

    monkeypatch.setattr(harness.pipeline, "_passive_statistics_source", new_statistics)
    check_budget = harness.pipeline._passive_wait_loss_reason
    checked = []

    def check_after_protection(*args, **kwargs):
        projection = harness.effect_store.read_projection(harness.client_order_id)
        if maker_filled:
            assert projection.protected_quantity == pytest.approx(maker_filled)
        checked.append(True)
        return check_budget(*args, **kwargs)

    monkeypatch.setattr(harness.pipeline, "_passive_wait_loss_reason", check_after_protection)
    report = harness.pipeline.run_once(NOW + timedelta(seconds=130))
    assert report.intent_errors == () and report.filled == 0
    assert checked == [True] and reads == []
    assert (report.partially_filled if maker_filled else report.claim_denied) == 1
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(maker_filled)
    assert projection.protected_quantity == pytest.approx(maker_filled)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.wait_loss_budget_quote == original_budget
    assert _reservation_state(harness.path, _reservation_id(harness)) == (
        "consumed" if maker_filled else "released"
    )
    reason = "passive_wait_loss_exceeded_budget"
    with sqlite3.connect(harness.path) as connection:
        assert connection.execute(
            "SELECT reason FROM effect_outbox WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()[0] == reason
        assert connection.execute(
            "SELECT COUNT(*) FROM shadow_account_fills WHERE client_order_id = ? "
            "AND liquidity_role = 'taker'", (harness.client_order_id,),
        ).fetchone()[0] == 0
    if not maker_filled:
        assert harness.effect_store.read_binding_telemetry()[-1].reasons == (reason,)
    assert not harness.scenario_store.read_ready_intents()
    again = harness.pipeline.run_once(NOW + timedelta(seconds=135))
    assert again.intent_errors == () and again.filled == 0


@pytest.mark.parametrize("missing", ["legacy", "p1"])
def test_nullable_acceptance_budget_does_not_invent_a_restart_limit(tmp_path, missing):
    from tests.auto_trade.app.test_entry_execution import _MEASURED_PASSIVE_STATISTICS

    statistics = _MEASURED_PASSIVE_STATISTICS
    if missing == "p1":
        statistics = replace(statistics, fill_probability=1.0)
    harness = _accept(tmp_path, passive_statistics=statistics)
    if missing == "legacy":
        with sqlite3.connect(harness.path) as connection:
            connection.execute(
                "UPDATE passive_order_projections SET wait_loss_budget_quote = NULL "
                "WHERE client_order_id = ?", (harness.client_order_id,),
            )
    assert harness.effect_store.read_passive_order(harness.client_order_id).wait_loss_budget_quote is None
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id, state=_tape(0.0, cursor=5, seconds=30.0),
        coverage_as_of=NOW + timedelta(seconds=125), expected_version=0,
        terminal_reason="expired",
    )
    reborn = _build(
        tmp_path, intent=_passive_intent(), seed_intent=False,
        passive_statistics=_wait_loss_sensitive_statistics(),
    )
    report = reborn.pipeline.run_once(NOW + timedelta(seconds=130))
    assert report.intent_errors == () and report.filled == 1
    assert reborn.effect_store.read_passive_order(harness.client_order_id).wait_loss_budget_quote is None


def test_review_exact_drift_case_uses_original_quote_budget_without_fresh_statistics(tmp_path):
    from auto_trade.execution_costs import compare_entry_execution_cost
    from tests.auto_trade.app.test_entry_execution import _MEASURED_PASSIVE_STATISTICS

    harness = _accept(tmp_path)
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    taker_price = 101.11011
    widened = compare_entry_execution_cost(
        side=harness.intent.side, bid_price=100.9, ask_price=101.1,
        limit_price=row.limit_price, rates=harness.pipeline._limits.cost_rates,
        maker_fee_leg_fraction=harness.pipeline._maker_fee_rate,
        taker_impact_quote=taker_price - 101.1,
        statistics=_MEASURED_PASSIVE_STATISTICS,
    )
    realized_bps = (taker_price - row.limit_price) / row.limit_price * 10000.0
    assert row.wait_loss_budget_quote == pytest.approx(88.034002 * 100.0 / 10000.0)
    # Fees/latency apply to depth VWAP, including the impact cross-terms.
    assert widened.wait_loss_budget_bps == pytest.approx(487.3667807942526, rel=1e-8)
    assert realized_bps == pytest.approx(121.132132, rel=1e-8)
    assert realized_bps < widened.wait_loss_budget_bps  # The former moving-budget test admitted it.
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id, state=_tape(0.0, cursor=5, seconds=30.0),
        coverage_as_of=NOW + timedelta(seconds=125), expected_version=0,
        terminal_reason="expired",
    )
    calls = []

    def newly_expired_cohort_is_unmeasured(*args):
        calls.append(args)
        return None  # Current expired order has no fallback observation yet.

    harness.pipeline._passive_statistics_source = newly_expired_cohort_is_unmeasured
    terminal = harness.effect_store.read_passive_order(harness.client_order_id)
    assert harness.pipeline._passive_wait_loss_reason(
        harness.intent, terminal, taker_price,
    ) == "passive_wait_loss_exceeded_budget"
    assert calls == []


@pytest.mark.parametrize("side_name", ["long", "short"])
@pytest.mark.parametrize(
    "budget,drift,denied",
    [(0.0, 0.0, False), (0.0, 0.01, True), (0.25, 0.25, False),
     (0.25, 0.26, True), (0.25, -0.5, False), (None, 2.0, False)],
)
def test_fixed_quote_budget_direction_zero_equality_and_missing_semantics(
    tmp_path, side_name, budget, drift, denied
):
    from auto_trade.strategies.models import Side
    from tests.auto_trade.app.test_entry_execution import _short_intent

    harness = _accept(tmp_path)
    side = Side(side_name)
    intent = harness.intent if side is Side.LONG else _short_intent()
    row = replace(
        harness.effect_store.read_passive_order(harness.client_order_id),
        side=side, limit_price=100.0, wait_loss_budget_quote=budget,
    )
    taker_price = row.limit_price + (drift if side is Side.LONG else -drift)
    assert harness.pipeline._passive_wait_loss_reason(intent, row, taker_price) == (
        "passive_wait_loss_exceeded_budget" if denied else None
    )


# ── U3 / astra A7b — premise cancellations on the maker path ────────────────────────────
#
# Every test below is the reviewer's own construction run through the REAL store and the real
# tick, never through an injected classification.


def _premise_for(intent, *, regime=None, **changes):
    """The premise bundle the watcher would have stamped on ``intent``."""
    from auto_trade.entry.premise import build_premise_set
    from auto_trade.market_data.models import MarketConditionSet, MarketRegime

    scenario = _scenario()
    leg = next(item for item in scenario.legs if item.leg_id == intent.leg_id)
    premise = build_premise_set(
        scenario,
        leg,
        MarketConditionSet(
            regime or MarketRegime.TREND, frozenset(), ("fixture",), NOW, 1
        ),
        confirmed_beyond_band=intent.trigger_evidence.confirmed_beyond_band,
        validation_contract_digest=changes.pop("validation_contract", None),
        validated_through=intent.created_at,
    )
    return replace(premise, **changes) if changes else premise


def _premised_passive_intent(**changes):
    base = _passive_intent()
    return replace(base, premise=_premise_for(base, **changes))


class _FrameRegistry:
    """Stand-in for ``CoherentSnapshotRegistry`` — one frame with explicit clocks."""

    def __init__(self):
        self.frame = None

    def publish(self, *, regime, captured_at, entered_at):
        from auto_trade.market_data.models import MarketConditionSet

        self.frame = SimpleNamespace(
            captured_at=captured_at,
            market_conditions=MarketConditionSet(
                regime, frozenset(), ("fixture",), entered_at, 1
            ),
        )

    def current(self, watermark):
        del watermark  # the registry bounds the BAR watermark; the lane bounds knowledge
        return {} if self.frame is None else {"BTCUSDT": self.frame}


def _premised_maker(tmp_path, *, clock, registry, intent=None, **build_kwargs):
    """A working maker order whose intent carries a live premise."""
    harness = _build(
        tmp_path,
        intent=intent if intent is not None else _premised_passive_intent(),
        seed_via_scenario=True,
        knowledge_clock=lambda: clock[0],
        snapshot_source=registry,
        **build_kwargs,
    )
    from auto_trade.market_data.models import MarketRegime

    registry.publish(regime=MarketRegime.TREND, captured_at=NOW, entered_at=NOW)
    report = harness.pipeline.run_once(NOW)
    assert report.resting == 1 and report.intent_errors == (), report
    return harness


def _cancel_stamp(harness):
    with sqlite3.connect(harness.path) as connection:
        row = connection.execute(
            "SELECT cancel_requested_at, cancel_reason FROM passive_order_projections "
            "WHERE client_order_id = ?",
            (harness.client_order_id,),
        ).fetchone()
    return row


def test_a_premise_cancel_is_stamped_at_the_knowledge_clock_not_the_tick(tmp_path):
    """A7b S0 (검수자 구성 그대로): tick ``t`` · RANGE 프레임 ``captured_at=entered_at=t`` ·
    실행 지식시계 ``t+10s`` → ``cancel_requested_at`` 은 **t+10s** 여야 한다.

    U3b 는 ``t`` 로 찍었다. 그 값은 장식이 아니라 ``cancel_passive_order`` 가 래치하는 **테이프
    cutoff** 다 — 취소를 결정하기도 전인 10초 구간의 체결이 cutoff 밖으로 밀려 검열된다.
    선언(declaration) 사유만 지식시계를 다시 읽던 분기를 전제 사유로 확장한 것이 수정이다.
    """
    from auto_trade.market_data.models import MarketRegime

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(tmp_path, clock=clock, registry=registry)

    tick = NOW + timedelta(seconds=60)
    knowledge = tick + timedelta(seconds=10)
    registry.publish(regime=MarketRegime.RANGE, captured_at=tick, entered_at=tick)
    clock[0] = knowledge

    report = harness.pipeline.run_once(tick)

    assert report.intent_errors == (), report
    requested_at, cancel_reason = _cancel_stamp(harness)
    assert cancel_reason == "premise_invalidated:persistent:regime:trend->range"
    assert datetime.fromisoformat(requested_at) == knowledge, (
        "a cancellation may never be latched before the knowledge it was decided on"
    )

    # 그 래치가 곧 테이프 cutoff 다: coverage 가 거기 닿아야 행이 닫힌다(2단계 취소 계약).
    # 검수자 표 1행(정상 pending 취소)이 그 다음 틱에서 **실제 abandon** 을 통과해 기록된다 —
    # 분류를 주입하지 않는다.
    from auto_trade.entry.lifecycle import LegState

    _cover_the_cancel(harness, coverage_as_of=knowledge)
    report = harness.pipeline.run_once(knowledge)

    assert report.intent_errors == (), report
    state, reasons = _leg_disposition(harness)
    assert state is LegState.RISK_DENIED
    assert reasons == ["premise_invalidated:persistent:regime:trend->range"]


def test_a_validation_contract_from_the_future_cannot_cancel_an_entry(tmp_path):
    """A7b S0: ``apply_leg_validation`` 이 ``available_at=t+10s`` 로 새 계약을 CAS 해도
    ``t`` 시점의 판정은 그것을 **모른다**.

    U3b 는 cursor 의 digest 만 넘기고 가용시각을 버려서 ``trigger:validation_contract_changed``
    로 살아 있는 intent 를 취소했다 — 아직 일어나지도 않은 "선언 변경"이다.
    """
    from auto_trade.entry.models import ValidationCursor

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(
        tmp_path, clock=clock, registry=registry,
        intent=_premised_passive_intent(validation_contract="contract-1"),
    )
    tick = NOW + timedelta(seconds=60)
    available = tick + timedelta(seconds=10)
    leg = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    assert harness.scenario_store.apply_leg_validation(
        harness.intent.scenario_id,
        harness.intent.leg_id,
        ValidationCursor(
            contract_digest="contract-2",
            timeframe="15m",
            evaluated_through=tick,
            available_at=available,
        ),
        expected_revision=leg.revision,
        expected_validation=leg.validation,
    )

    # 아직 볼 수 없는 증거 — 취소 없음.
    assert harness.pipeline._intent_refusal(harness.intent, tick) is None
    # 가용시각에 도달하면 같은 사실이 정상적으로 판정을 만든다.
    refusal = harness.pipeline._intent_refusal(harness.intent, available)
    assert refusal is not None
    assert refusal[0] == "premise_invalidated:trigger:validation_contract_changed"


def _cover_the_cancel(harness, *, coverage_as_of):
    """테이프 coverage 를 래치된 취소 instant 까지 전진시킨다(collector 가 하는 일)."""
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.working and row.cancel_requested_at is not None
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=6, seconds=70.0, queue=3.0),
        coverage_as_of=coverage_as_of,
        expected_version=row.version,
    )


def _expire_the_maker(harness, *, version=0):
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=30.0, queue=3.0),
        coverage_as_of=NOW + timedelta(seconds=125),
        expected_version=version,
        terminal_reason="expired",
    )


def _leg_disposition(harness):
    leg = harness.scenario_store.read_leg(
        harness.intent.scenario_id, harness.intent.leg_id
    )
    reasons = [
        row[1] for row in harness.scenario_store.read_leg_disposition_reasons(
            harness.intent.scenario_id, harness.intent.leg_id
        )
    ]
    return leg.runtime.state, reasons


def test_a_declined_taker_fallback_records_the_premise_not_passive_expired(tmp_path):
    """A7b S1 (검수자 표 2행): 만료 maker 의 taker fallback 이 전제로 거절될 때.

    U3b 는 사유를 **로그에만** 남기고 ``None`` 을 돌려줬다 — 호출자는 일반 ``passive_expired``
    / EXPIRED 로 정산했고, 다리의 durable 영수증은 전제가 이 진입을 취소했다는 사실을 끝내
    배우지 못했다. 이제 fill-time 게이트 거절이 쓰던 바로 그 seam 으로 정산한다.
    """
    from auto_trade.entry.lifecycle import LegState
    from auto_trade.market_data.models import MarketRegime

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(tmp_path, clock=clock, registry=registry)
    _expire_the_maker(harness)

    tick = NOW + timedelta(seconds=130)
    registry.publish(regime=MarketRegime.RANGE, captured_at=tick, entered_at=tick)
    clock[0] = tick

    report = harness.pipeline.run_once(tick)

    assert report.intent_errors == (), report
    assert report.filled == 0
    state, reasons = _leg_disposition(harness)
    assert state is LegState.RISK_DENIED
    assert reasons == ["premise_invalidated:persistent:regime:trend->range"]


def test_a_crash_between_the_cancel_commit_and_the_resolve_keeps_the_premise(tmp_path):
    """A7b S1 (검수자 표 3행): 취소 commit 후 abandon 전 중단 → 복구.

    복구 경로가 ``passive_canceled:`` 를 앞에 붙이면서 접두사 검사를 빗나갔고, 남아 있던
    ``"invalidat" in reason`` 분기가 그것을 **구조적 INVALIDATED** 로 낚아챘다. 같은 원인이
    중단 여부에 따라 다른 라벨로 기록되면 학습이 두 사건을 다른 사건으로 배운다.
    """
    from auto_trade.entry.lifecycle import LegState
    from auto_trade.market_data.models import MarketRegime

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(tmp_path, clock=clock, registry=registry)

    tick = NOW + timedelta(seconds=60)
    registry.publish(regime=MarketRegime.RANGE, captured_at=tick, entered_at=tick)
    clock[0] = tick

    # Phase one latches the cancel; the row closes on the tick after coverage reaches it.
    assert harness.pipeline.run_once(tick).intent_errors == ()
    _cover_the_cancel(harness, coverage_as_of=tick)

    # CRASH: the cancel commits, the abandon/resolve never runs.
    crashed = []

    def _die(*args, **kwargs):
        crashed.append(True)
        raise RuntimeError("process died after the cancel commit")

    original_abandon = harness.pipeline._abandon_zero_fill_passive
    harness.pipeline._abandon_zero_fill_passive = _die
    report = harness.pipeline.run_once(tick)
    assert crashed and report.intent_errors != ()
    harness.pipeline._abandon_zero_fill_passive = original_abandon
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.terminal_reason == (
        "canceled:premise_invalidated:persistent:regime:trend->range"
    )

    # RECOVERY: the next tick settles the terminal row.
    report = harness.pipeline.run_once(tick + timedelta(seconds=1))

    assert report.intent_errors == (), report
    state, reasons = _leg_disposition(harness)
    assert state is LegState.RISK_DENIED, "a premise denial is never a structural invalidation"
    assert reasons == ["premise_invalidated:persistent:regime:trend->range"]


def test_a_crash_between_the_abandon_and_the_resolve_keeps_the_premise(tmp_path):
    """A7b S1 (검수자 표 4행): effect abandon 후 scenario resolve 전 중단 → 복구.

    U3b 는 이 자리에서 **사유 없는 EXPIRED** 를 적었다 — 전제가 취소한 진입을 "시간이 다 됐다"
    로 기록하는 것은 중단되지 않은 경로가 적는 기록보다 나쁜 기록이다. passive 행의 terminal
    사유는 abandon 이 건드리지 않으므로 그 durable 진실을 읽어 같은 처분을 남긴다.
    """
    from auto_trade.entry.lifecycle import LegState
    from auto_trade.market_data.models import MarketRegime

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(tmp_path, clock=clock, registry=registry)

    tick = NOW + timedelta(seconds=60)
    registry.publish(regime=MarketRegime.RANGE, captured_at=tick, entered_at=tick)
    clock[0] = tick

    # Phase one latches the cancel; the row closes on the tick after coverage reaches it.
    assert harness.pipeline.run_once(tick).intent_errors == ()
    _cover_the_cancel(harness, coverage_as_of=tick)

    # CRASH: the effect abandon commits, the scenario resolve never runs.
    crashed = []
    original_resolve = harness.pipeline._resolve_zero_exposure_intent

    def _die(*args, **kwargs):
        crashed.append(True)
        raise RuntimeError("process died after the effect abandon")

    harness.pipeline._resolve_zero_exposure_intent = _die
    report = harness.pipeline.run_once(tick)
    assert crashed and report.intent_errors != ()
    harness.pipeline._resolve_zero_exposure_intent = original_resolve
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert harness.scenario_store.read_ready_intents()

    # RECOVERY: the next tick retires the still-READY intent.
    report = harness.pipeline.run_once(tick + timedelta(seconds=1))

    assert report.intent_errors == (), report
    state, reasons = _leg_disposition(harness)
    assert state is LegState.RISK_DENIED
    assert reasons == ["premise_invalidated:persistent:regime:trend->range"]
    assert not harness.scenario_store.read_ready_intents()


def test_a_successful_revalidation_is_persisted_not_merely_remembered(tmp_path):
    """A7b S2: 재검증 시각은 프로세스 메모리가 아니라 **durable 열**로 전진해야 한다.

    함께 잠그는 반대편: **읽을 source 가 없으면 그것은 성공한 재검증이 아니다.** U3b 는
    빈 registry·source 부재에서도 ``_premise_revalidated[intent_id] = now`` 를 적었다.
    """
    from auto_trade.market_data.models import MarketRegime

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(tmp_path, clock=clock, registry=registry)
    intent_id = harness.intent.intent_id
    published = harness.intent.premise.validated_through
    # 첫 성공 틱부터 durable 하다 — U3b 는 여기서 프로세스 메모리에만 적었다.
    assert harness.scenario_store.read_premise_revalidation(intent_id) == NOW

    later = NOW + timedelta(seconds=60)
    registry.publish(regime=MarketRegime.TREND, captured_at=later, entered_at=NOW)
    clock[0] = later
    assert harness.pipeline.run_once(later).resting == 1
    assert harness.scenario_store.read_premise_revalidation(intent_id) == later
    assert later > published

    # 관측원이 아무것도 돌려주지 않는 틱은 재검증이 아니다 — 시각이 전진하지 않는다.
    registry.frame = None
    silent = later + timedelta(seconds=60)
    clock[0] = silent
    assert harness.pipeline.run_once(silent).resting == 1
    assert harness.scenario_store.read_premise_revalidation(intent_id) == later


# ── U3d / astra A7c ─────────────────────────────────────────────────────────────────────


def _restart(tmp_path, *, harness, clock, registry):
    """Re-assemble the lane over the SAME sqlite file — a new process, no in-memory state."""
    return _build(
        tmp_path,
        intent=harness.intent,
        seed_intent=False,
        knowledge_clock=lambda: clock[0],
        snapshot_source=registry,
    )


def test_a_restart_cannot_lower_the_cancel_cutoff_below_the_durable_proof(tmp_path):
    """A7c S0 (검수자 반례 그대로): 시계 역행 + 재시작에서 취소 cutoff 가 후퇴하면 안 된다.

    U3c 의 로컬 캐시는 durable 열의 **캐시**가 아니라 독립 진실처럼 동작했다 — 재시작으로 캐시가
    비면 그 다음 성공 검증(T+55s)이 캐시를 55 로 덮어썼고, 캐시가 비어 있지 않다는 이유로 durable
    60 을 다시 읽지 않아 cutoff 가 56 으로 내려갔다. 그 cutoff 밖으로 밀린 T+58s 체결은 검열된다.
    같은 프로세스 안의 역행은 ``RuntimeTicks._monotonic_now`` 가 막지만 그 하한은 재시작에서 사라진다.
    """
    from auto_trade.market_data.models import MarketRegime

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(tmp_path, clock=clock, registry=registry)
    intent_id = harness.intent.intent_id

    # T+60s: 정상 검증 → durable = T+60s.
    high = NOW + timedelta(seconds=60)
    registry.publish(regime=MarketRegime.TREND, captured_at=high, entered_at=NOW)
    clock[0] = high
    assert harness.pipeline.run_once(high).resting == 1
    assert harness.scenario_store.read_premise_revalidation(intent_id) == high

    # 시계 역행 + 재시작(프로세스 캐시 소멸).
    low = NOW + timedelta(seconds=55)
    registry.publish(regime=MarketRegime.TREND, captured_at=low, entered_at=NOW)
    clock[0] = low
    restarted = _restart(tmp_path, harness=harness, clock=clock, registry=registry)
    assert restarted.pipeline._premise_revalidated == {}

    # T+55s 정상 검증: SQL 은 후퇴를 거부하고, 캐시도 60 아래로 내려가면 안 된다.
    assert restarted.pipeline.run_once(low).resting == 1
    assert restarted.scenario_store.read_premise_revalidation(intent_id) == high
    assert restarted.pipeline._premise_revalidated[intent_id] == high

    # T+56s RANGE 반전 → cutoff 는 durable 최대(=T+60s)여야 한다.
    flip = NOW + timedelta(seconds=56)
    registry.publish(regime=MarketRegime.RANGE, captured_at=flip, entered_at=flip)
    clock[0] = flip
    assert restarted.pipeline.run_once(flip).intent_errors == ()
    requested_at, cancel_reason = _cancel_stamp(restarted)
    assert cancel_reason == "premise_invalidated:persistent:regime:trend->range"
    assert datetime.fromisoformat(requested_at) == high, (
        "a restart may not move a cancellation cutoff back over evidence we already hold"
    )

    # 그 cutoff 안에서 일어난 T+58s 체결은 살아남는다(검열되지 않는다).
    late = NOW + timedelta(seconds=58)
    row = restarted.effect_store.read_passive_order(restarted.client_order_id)
    assert restarted.effect_store.advance_passive_order(
        restarted.client_order_id,
        state=_tape(0.4, cursor=7, seconds=58.0, queue=0.0),
        coverage_as_of=high,
        expected_version=row.version,
    )
    clock[0] = high
    assert restarted.pipeline.run_once(high).intent_errors == ()
    projection = restarted.effect_store.read_projection(restarted.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(0.4), (
        f"a fill at {late.isoformat()} predates the cutoff and must not be censored"
    )


def test_a_crashed_fallback_refusal_recovers_as_a_premise_denial(tmp_path):
    """A7c S1: maker 만료 → premise 로 fallback 거절 → abandon commit → resolve 전 중단 → 복구.

    이 조합에서 passive 행의 terminal 사유는 **``expired``**(거래소 사실)이고, 레인이 거절한
    사유는 ``effect_outbox.reason`` 에만 있다. U3c 는 passive 행만 읽어 ``EXPIRED`` /
    ``passive_expired`` 로 복구했다 — 전제가 취소한 진입을 단순 만료로 기록한 것이다.
    """
    from auto_trade.entry.lifecycle import LegState
    from auto_trade.market_data.models import MarketRegime

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(tmp_path, clock=clock, registry=registry)
    _expire_the_maker(harness)

    tick = NOW + timedelta(seconds=130)
    registry.publish(regime=MarketRegime.RANGE, captured_at=tick, entered_at=tick)
    clock[0] = tick

    crashed = []
    original_resolve = harness.pipeline._resolve_zero_exposure_intent

    def _die(*args, **kwargs):
        crashed.append(True)
        raise RuntimeError("process died after the effect abandon")

    harness.pipeline._resolve_zero_exposure_intent = _die
    report = harness.pipeline.run_once(tick)
    assert crashed and report.intent_errors != ()
    harness.pipeline._resolve_zero_exposure_intent = original_resolve

    # 거래소 사실은 만료이고, 레인의 거절 사유는 outbox 에만 durable 하다.
    assert harness.effect_store.read_passive_order(
        harness.client_order_id
    ).terminal_reason == "expired"
    assert harness.effect_store.outbox_state(
        harness.client_order_id
    ) is EffectState.DENIED
    assert harness.effect_store.read_outbox_reason(harness.client_order_id) == (
        "premise_invalidated:persistent:regime:trend->range"
    )

    report = harness.pipeline.run_once(tick + timedelta(seconds=1))

    assert report.intent_errors == (), report
    state, reasons = _leg_disposition(harness)
    assert state is LegState.RISK_DENIED
    assert reasons == ["premise_invalidated:persistent:regime:trend->range"]
    # 운영 카운터도 durable 분류를 따라간다(A7c S2) — 설명 없는 zero_fill 이 아니다.
    assert (report.risk_denied, report.zero_fill) == (1, 0)


def test_the_operator_counters_follow_the_durable_classification(tmp_path):
    """A7c S2: leg 이 RISK_DENIED 인데 report 가 claim_denied/zero_fill 로 세면 안 된다."""
    from auto_trade.entry.lifecycle import LegState
    from auto_trade.market_data.models import MarketRegime

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(tmp_path, clock=clock, registry=registry)
    _expire_the_maker(harness)

    tick = NOW + timedelta(seconds=130)
    registry.publish(regime=MarketRegime.RANGE, captured_at=tick, entered_at=tick)
    clock[0] = tick

    report = harness.pipeline.run_once(tick)

    assert report.intent_errors == (), report
    state, _ = _leg_disposition(harness)
    assert state is LegState.RISK_DENIED
    assert (report.risk_denied, report.claim_denied, report.zero_fill) == (1, 0, 0)


# ── U3e / astra A7d ─────────────────────────────────────────────────────────────────────


def _premised_taker_intent():
    """A premised intent on the ordinary (single-shot taker) route."""
    from auto_trade.entry.idempotency import build_entry_intent

    scenario = _scenario()
    base = build_entry_intent(
        scenario, scenario.legs[0], _evidence(),
        decision_id="decision-1", cell_key=_cell_key(),
    )
    return replace(base, premise=_premise_for(base))


def _crash_the_resolve(harness):
    """Let the durable denial commit, then die before the scenario resolve. Returns a restorer.

    Patched on the STORE, not on the pipeline helper: the refusal branch for a READY/CLAIMED
    outbox calls ``scenario_store.resolve_intent`` directly, so a pipeline-level patch would
    never fire and the "crash" would be silent.
    """
    store = harness.pipeline._scenario_store
    crashed = []

    def _die(*args, **kwargs):
        crashed.append(True)
        raise RuntimeError("process died before the scenario resolve")

    store.resolve_intent = _die

    def _restore():
        del store.resolve_intent
        return crashed

    return _restore


def _prepared_premise_denial(tmp_path, *, clock, registry):
    """CLAIMED outbox + PREPARED projection, then a premise refusal that crashes before resolve."""
    from auto_trade.market_data.models import MarketRegime
    from tests.auto_trade.app.test_entry_execution import _FlakyFillStore

    harness = _build(
        tmp_path,
        intent=_premised_taker_intent(),
        seed_via_scenario=True,
        knowledge_clock=lambda: clock[0],
        snapshot_source=registry,
        effect_store_cls=_FlakyFillStore,
    )
    registry.publish(regime=MarketRegime.TREND, captured_at=NOW, entered_at=NOW)
    report = harness.pipeline.run_once(NOW)
    assert report.intent_errors != (), "the fill crash leaves a CLAIMED/PREPARED effect"
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.CLAIMED

    # 짧은 간격: 예약이 아직 RESERVED 여야 거절의 **작동 원인**이 premise 다. 예약이 먼저
    # 만료/해제되면 durable 사유는 ``reservation_released`` 가 되고(저장소의 실제 우선순위)
    # 그것은 이 반례가 말하는 상황이 아니다.
    tick = NOW + timedelta(seconds=5)
    registry.publish(regime=MarketRegime.RANGE, captured_at=tick, entered_at=tick)
    clock[0] = tick
    restore = _crash_the_resolve(harness)
    report = harness.pipeline.run_once(tick)
    crashed = restore()
    assert crashed and report.intent_errors != ()
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert harness.effect_store.read_outbox_reason(harness.client_order_id) == (
        "premise_invalidated:persistent:regime:trend->range"
    )
    assert harness.scenario_store.read_ready_intents()
    return harness, tick


def test_a_prepared_effect_recovers_with_its_durable_premise_reason(tmp_path):
    """A7d S1: CLAIMED/PREPARED 경로의 복구가 durable premise 사유를 버렸다.

    U3d 는 terminal-non-fill 분기만 복구에 태웠다. PREPARED projection(주문이 수락되기 전에
    거절된 경우)은 여전히 ``reasons=[]``·``claim_denied`` 로 복구됐다 — outbox 에 정확한 사유가
    durable 하게 남아 있는데도. 두 분기가 같은 복구 함수를 통과해야 한다.
    """
    from auto_trade.entry.lifecycle import LegState

    clock = [NOW]
    registry = _FrameRegistry()
    harness, tick = _prepared_premise_denial(tmp_path, clock=clock, registry=registry)

    report = harness.pipeline.run_once(tick + timedelta(seconds=1))

    assert report.intent_errors == (), report
    state, reasons = _leg_disposition(harness)
    assert state is LegState.RISK_DENIED
    assert reasons == ["premise_invalidated:persistent:regime:trend->range"]
    assert (report.risk_denied, report.claim_denied) == (1, 0)


def test_the_ttl_reaper_cannot_turn_an_unfinished_denial_into_an_expiry(tmp_path):
    """A7d S1: 같은 중단을 ``intent.expires_at + 1s`` 에 복구하면 reaper 가 먼저 가져갔다.

    거절이 예약을 RELEASED 로 만들기 때문에 기존 보존집합 두 개가 이 intent 를 놓쳤고,
    ``reaped=1, ready=0`` 으로 leg 은 EXPIRED·사유 없음이 됐다 — 전제 취소가 만료로 둔갑한다.
    미완료 처분은 reap 대상이 아니라 **이번 틱에 마무리할 일**이다.
    """
    from auto_trade.entry.lifecycle import LegState

    clock = [NOW]
    registry = _FrameRegistry()
    harness, _ = _prepared_premise_denial(tmp_path, clock=clock, registry=registry)

    late = harness.intent.expires_at + timedelta(seconds=1)
    clock[0] = late
    report = harness.pipeline.run_once(late)

    assert report.intent_errors == (), report
    assert (report.reaped, report.ready) == (0, 1), (
        "an unfinished disposition is work for this tick, not a stale intent"
    )
    state, reasons = _leg_disposition(harness)
    assert state is LegState.RISK_DENIED
    assert reasons == ["premise_invalidated:persistent:regime:trend->range"]


def test_a_clock_retreat_is_logged_even_when_nothing_else_refuses(tmp_path, caplog):
    """A7d ⑥: 네 시계 줄은 **다른 refusal 이 있을 때만** 찍혔다.

    결정 시계가 우리 자신의 durable 증명보다 뒤로 간 상태 — floor 가 조용히 막아 주는 바로 그
    조건 — 는 그 자체로 관측 대상이다. 거절이 아니라 관측이므로 진입은 계속 살아 있어야 한다.
    """
    import logging

    from auto_trade.market_data.models import MarketRegime

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(tmp_path, clock=clock, registry=registry)

    high = NOW + timedelta(seconds=60)
    registry.publish(regime=MarketRegime.TREND, captured_at=high, entered_at=NOW)
    clock[0] = high
    assert harness.pipeline.run_once(high).resting == 1

    back = NOW + timedelta(seconds=30)
    registry.publish(regime=MarketRegime.TREND, captured_at=back, entered_at=NOW)
    clock[0] = back
    with caplog.at_level(logging.WARNING, logger="auto_trade.app.entry_execution"):
        assert harness.pipeline.run_once(back).resting == 1
        retreat = [r for r in caplog.records if "BEHIND its durable proof" in r.getMessage()]
        assert len(retreat) == 1, caplog.text
        assert high.isoformat() in retreat[0].getMessage()
        # 같은 후퇴를 매 틱 반복해 찍지 않는다.
        caplog.clear()
        assert harness.pipeline.run_once(back).resting == 1
        assert not [r for r in caplog.records if "BEHIND its durable proof" in r.getMessage()]


def test_a_structure_that_formed_after_the_order_cancels_the_resting_entry(tmp_path):
    """A8 S1 배선: 구조 축이 **진입 레인**에서 실제로 취소를 만드는가.

    책 자체를 만드는 계약은 ``levels`` 테스트가 잠그므로 여기서는 builder 만 대역으로 두고,
    판정(``assess_structure_location``)·취소 경로·지식시계 스탬프는 전부 실제 코드다.
    """
    from auto_trade.entry.lifecycle import LegState
    from auto_trade.structure.models import LevelRole
    from auto_trade.market_data.models import MarketRegime
    from tests.auto_trade.entry.test_premise import _book, _structural_level

    clock = [NOW]
    registry = _FrameRegistry()
    harness = _premised_maker(
        tmp_path, clock=clock, registry=registry,
        level_config=object(),  # only identity matters: the builder below is the seam
    )
    # 진입가에 걸친 **반대** 구조가 나중에 생겼다. 이 하니스의 다리는 LONG 이므로 그 구조는
    # 저항이다 — astra 가 적은 SHORT/지지 모양은 같은 관계의 거울상이고
    # ``tests/auto_trade/entry/test_premise.py`` 가 그 방향으로 잠근다.
    band = harness.intent.entry_band
    support = _structural_level(
        role=LevelRole.RESISTANCE, lo=band.reference - 1.0, hi=band.reference + 1.0
    )

    tick = NOW + timedelta(seconds=60)
    knowledge = tick + timedelta(seconds=10)
    registry.publish(regime=MarketRegime.TREND, captured_at=tick, entered_at=NOW)
    clock[0] = knowledge

    import auto_trade.app.entry_execution as lane

    original_builder = lane.build_level_book
    lane.build_level_book = lambda snapshot, config: _book(
        resistances=(support,), watermark=tick
    )
    try:
        report = harness.pipeline.run_once(tick)
    finally:
        lane.build_level_book = original_builder

    assert report.intent_errors == (), report
    requested_at, cancel_reason = _cancel_stamp(harness)
    assert cancel_reason == "premise_invalidated:structure:held_counter_structure"
    assert datetime.fromisoformat(requested_at) == knowledge
    _cover_the_cancel(harness, coverage_as_of=knowledge)
    assert harness.pipeline.run_once(knowledge).intent_errors == ()
    state, reasons = _leg_disposition(harness)
    assert state is LegState.RISK_DENIED
    assert reasons == ["premise_invalidated:structure:held_counter_structure"]
