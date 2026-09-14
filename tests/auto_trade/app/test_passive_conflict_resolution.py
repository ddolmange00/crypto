"""Passive tape coverage-conflict operator resolution contract (RED).

The conflict is durable UNKNOWN_DATA, not a fill/cancel guess.  Recovery therefore
needs an immutable operator request plus contiguous public-tape proof through the
successor which originally exposed the gap.  Abandonment is driven by the entry lane
under the existing effect-outbox fence so confirmed fills and their protection cannot
be erased while the residual reservation/outbox/intent are retired.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import sqlite3
from types import SimpleNamespace

import pytest

from auto_trade.app.passive_tape import PassiveTapeCollector
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.execution.queue_model import advance_passive_fill
from auto_trade.entry.lifecycle import LegState
from auto_trade.storage.effect_store import (
    ApprovalConflict,
    EffectState,
    PassiveConflictResolutionAction,
    PassiveConflictResolutionRequest,
    PassiveRecoveryProof,
    SqliteEffectStore,
    passive_recovery_proof_digest,
)
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.market_data.models import PublicAggregateTrade
from auto_trade.risk.models import ReservationState
from tests.auto_trade.app.test_entry_execution import _reservation_state
from tests.auto_trade.app.test_passive_entry_lifecycle import (
    _accept as _accept_entry,
    _active_protections,
    _reservation_id,
    _tape,
)
from tests.auto_trade.app.test_passive_tape import (
    COID,
    NOW as TAPE_NOW,
    _FakeSource,
    _accept,
    _agg,
    _store,
)
from tests.auto_trade.risk.test_engine import NOW as ENTRY_NOW


def _proof_for_harness(harness, request, *, filled: float) -> PassiveRecoveryProof:
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.conflict_target_aggregate_id is not None
    start_id = (
        row.conflict_target_aggregate_id
        if row.state.last_aggregate_id is None
        else row.state.last_aggregate_id + 1
    )
    aggregates = []
    for offset, aggregate_id in enumerate(
        range(start_id, row.conflict_target_aggregate_id + 1), start=1
    ):
        is_last = aggregate_id == row.conflict_target_aggregate_id
        quantity = (
            row.state.effective_queue_remaining + filled
            if is_last and filled > 0
            else 1.0
        )
        aggregates.append(
            PublicAggregateTrade(
                symbol=row.symbol,
                aggregate_id=aggregate_id,
                first_trade_id=aggregate_id * 10,
                last_trade_id=aggregate_id * 10,
                price=row.limit_price,
                quantity=quantity,
                event_time=row.accepted_at + timedelta(seconds=5 + offset),
                buyer_is_maker=is_last and filled > 0,
            )
        )
    aggregates = tuple(aggregates)
    coverage_as_of = aggregates[-1].event_time + timedelta(seconds=1)
    replay = advance_passive_fill(
        symbol=row.symbol,
        side=row.side,
        requested_quantity=row.requested_quantity,
        limit_price=row.limit_price,
        state=row.state,
        aggregates=aggregates,
        accepted_at=row.accepted_at,
        deadline=row.deadline,
        as_of=coverage_as_of,
    )
    digest = passive_recovery_proof_digest(
        client_order_id=row.client_order_id,
        base_version=row.version,
        base_coverage_state=row.coverage_state,
        target_aggregate_id=row.conflict_target_aggregate_id,
        aggregates=aggregates,
    )
    return PassiveRecoveryProof(
        command_id=request.command_id,
        state=replay.state,
        coverage_as_of=coverage_as_of,
        proof_digest=digest,
        proven_through_aggregate_id=aggregates[-1].aggregate_id,
        terminal_reason=None if replay.outcome is None else replay.outcome.value,
        aggregates=aggregates,
    )


def _freeze_gap(store: SqliteEffectStore) -> None:
    """Persist cursor=5 followed by observed successor=7 (missing aggregate 6)."""

    source = _FakeSource([[_agg(5, seconds=1)], [_agg(7, seconds=2)]])
    collector = PassiveTapeCollector(
        effect_store=store, source=source, max_pages_per_order=1
    )
    collector.collect_once(TAPE_NOW + timedelta(seconds=5))
    report = collector.collect_once(TAPE_NOW + timedelta(seconds=15))
    assert report.conflicts == 1
    row = store.read_passive_order(COID)
    assert row is not None and row.state.last_aggregate_id == 5
    assert row.coverage_state != "ok" and row.version == 2


def _request(
    store: SqliteEffectStore,
    action: PassiveConflictResolutionAction,
    *,
    command_id: str,
    client_order_id: str = COID,
) -> PassiveConflictResolutionRequest:
    row = store.read_passive_order(client_order_id)
    assert row is not None
    return PassiveConflictResolutionRequest(
        command_id=command_id,
        client_order_id=client_order_id,
        action=action,
        expected_version=row.version,
        expected_coverage_state=row.coverage_state,
        requested_at=row.accepted_at + timedelta(seconds=20),
        operator_id="ops-test",
        reason="verified operator disposition",
        ack_unknown_fills=action is PassiveConflictResolutionAction.ABANDON,
    )


def _stage_gap_recovery(store: SqliteEffectStore) -> PassiveConflictResolutionRequest:
    request = _request(
        store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-gap-1",
    )
    assert store.stage_passive_conflict_resolution(request) is True
    return request


def test_resolution_request_is_immutable_idempotent_and_rejects_divergent_replay(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _request(
        store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-gap-1",
    )

    assert store.stage_passive_conflict_resolution(request) is True
    assert store.stage_passive_conflict_resolution(request) is False
    assert store.pending_passive_conflict_resolution(COID) == request

    with pytest.raises(ValueError, match="diverg"):
        store.stage_passive_conflict_resolution(
            replace(request, reason="same id, different operator decision")
        )


def test_resolution_request_rejects_stale_version_or_coverage_snapshot(tmp_path) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _request(
        store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-stale-1",
    )

    with pytest.raises(ValueError, match="stale"):
        store.stage_passive_conflict_resolution(
            replace(request, expected_version=request.expected_version - 1)
        )
    with pytest.raises(ValueError, match="stale"):
        store.stage_passive_conflict_resolution(
            replace(request, expected_coverage_state="conflict:not-the-observed-conflict")
        )
    assert store.pending_passive_conflict_resolution(COID) is None


def test_unprovable_recovery_can_be_canceled_then_superseded_by_abandon(tmp_path) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    recover = _stage_gap_recovery(store)

    assert store.cancel_pending_passive_conflict_resolution(
        recover.command_id,
        operator_id="ops-test",
        reason="venue gap persists",
        canceled_at=TAPE_NOW + timedelta(seconds=30),
    )
    canceled = store.passive_conflict_resolution_outcome(recover.command_id)
    assert canceled is not None and canceled.result == "canceled"
    abandon = _request(
        store,
        PassiveConflictResolutionAction.ABANDON,
        command_id="abandon-after-recover-1",
    )
    assert abandon.ack_unknown_fills is True
    assert store.stage_passive_conflict_resolution(abandon)
    assert store.pending_passive_conflict_resolution(COID) == abandon


def test_recovery_with_verified_fill_proof_cannot_be_canceled(tmp_path) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    recover = _stage_gap_recovery(store)
    source = _FakeSource(
        [[_agg(6, seconds=1.5, qty=10.0), _agg(7, seconds=2.0, qty=10.0)]]
    )

    PassiveTapeCollector(effect_store=store, source=source).collect_once(
        TAPE_NOW + timedelta(seconds=25)
    )
    proof = store.passive_recovery_proof(recover.command_id)
    assert proof is not None and proof.state.filled_quantity > 0.0

    with pytest.raises(ValueError, match="proof must be economically applied"):
        store.cancel_pending_passive_conflict_resolution(
            recover.command_id,
            operator_id="ops-test",
            reason="attempt to discard a known fill",
            canceled_at=TAPE_NOW + timedelta(seconds=30),
        )

    assert store.pending_passive_conflict_resolution(COID) == recover
    assert store.passive_conflict_resolution_outcome(recover.command_id) is None


def test_frozen_conflict_without_operator_request_remains_untouched(tmp_path) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    before = store.read_passive_order(COID)
    source = _FakeSource([[_agg(6, seconds=1.5), _agg(7, seconds=2)]])

    report = PassiveTapeCollector(effect_store=store, source=source).collect_once(
        TAPE_NOW + timedelta(seconds=25)
    )

    assert report.skipped_conflict_frozen == 1
    assert source.calls == []
    assert store.read_passive_order(COID) == before


def test_recover_keeps_conflict_frozen_until_proof_reaches_stored_gap_target(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _stage_gap_recovery(store)
    source = _FakeSource([[_agg(6, seconds=1.5)]])  # contiguous, but target 7 unseen

    PassiveTapeCollector(effect_store=store, source=source).collect_once(
        TAPE_NOW + timedelta(seconds=25)
    )

    row = store.read_passive_order(COID)
    assert row is not None and row.working is True
    assert row.state.last_aggregate_id == 5
    assert row.coverage_state == request.expected_coverage_state
    assert row.version == request.expected_version
    assert store.pending_passive_conflict_resolution(COID) == request
    assert store.passive_conflict_resolution_outcome(request.command_id) is None


def test_recover_rejects_a_second_gap_and_does_not_commit_partial_evidence(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _stage_gap_recovery(store)
    source = _FakeSource([[_agg(6, seconds=1.5), _agg(8, seconds=2.5)]])

    PassiveTapeCollector(effect_store=store, source=source).collect_once(
        TAPE_NOW + timedelta(seconds=25)
    )

    row = store.read_passive_order(COID)
    assert row is not None and row.state.last_aggregate_id == 5
    assert row.coverage_state == request.expected_coverage_state
    assert row.version == request.expected_version
    assert store.pending_passive_conflict_resolution(COID) == request
    assert store.passive_conflict_resolution_outcome(request.command_id) is None


def test_recover_proof_stays_blocked_until_economic_finalize(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _stage_gap_recovery(store)
    source = _FakeSource([[_agg(6, seconds=1.5), _agg(7, seconds=2)]])

    PassiveTapeCollector(effect_store=store, source=source).collect_once(
        TAPE_NOW + timedelta(seconds=25)
    )

    # Collector attaches proof only. The economic row remains frozen until the normal
    # effect-outbox owner applies it under a fencing token.
    frozen = store.read_passive_order(COID)
    assert frozen is not None and frozen.coverage_state == request.expected_coverage_state
    proof = store.passive_recovery_proof(request.command_id)
    assert proof is not None
    lease = SqliteOwnershipStore(tmp_path / "effects.db").acquire(
        "effect-outbox", "executor-entry", TAPE_NOW + timedelta(seconds=25), timedelta(seconds=60)
    )
    assert store.apply_passive_conflict_recovery(
        request.command_id,
        state=proof.state,
        coverage_as_of=proof.coverage_as_of,
        lease=lease,
        proof_digest=proof.proof_digest,
        proven_through_aggregate_id=proof.proven_through_aggregate_id,
        applied_at=TAPE_NOW + timedelta(seconds=25),
        terminal_reason=proof.terminal_reason,
    )

    row = store.read_passive_order(COID)
    assert row is not None and row.coverage_state == f"recovering:{request.command_id}"
    assert row.state.last_aggregate_id == 7
    assert row.version == request.expected_version + 1
    assert store.pending_passive_conflict_resolution(COID) == request
    outcome = store.passive_conflict_resolution_outcome(request.command_id)
    assert outcome is None
    assert store.passive_tape_conflict_symbols() == frozenset({"BTCUSDT"})


def test_recovery_proof_roundtrip_binds_non_rpi_volume(tmp_path) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _stage_gap_recovery(store)
    tape = tuple(replace(_agg(index, seconds=seconds), normal_quantity=0.0)
                 for index, seconds in ((6, 1.5), (7, 2)))
    PassiveTapeCollector(effect_store=store, source=_FakeSource([list(tape)])).collect_once(
        TAPE_NOW + timedelta(seconds=25)
    )
    proof = store.passive_recovery_proof(request.command_id)
    assert proof is not None
    assert [item.normal_quantity for item in proof.aggregates] == [0.0, 0.0]
    digest_args = dict(client_order_id=COID, base_version=request.expected_version,
                       base_coverage_state=request.expected_coverage_state, target_aggregate_id=7)
    assert passive_recovery_proof_digest(**digest_args, aggregates=proof.aggregates) == proof.proof_digest
    legacy = tuple(replace(item, normal_quantity=None) for item in proof.aggregates)
    assert passive_recovery_proof_digest(**digest_args, aggregates=legacy) != proof.proof_digest
    assert not store.record_passive_recovery_proof(proof)


def test_abandon_zero_fill_terminalizes_effect_and_consumes_intent(tmp_path) -> None:
    harness = _accept_entry(tmp_path)
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="aggregate gap 5 -> 7",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.ABANDON,
        command_id="abandon-zero-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)

    report = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=25))

    assert report.consumed == 1 and report.intent_errors == ()
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.working is False
    assert row.terminal_reason == "abandoned:verified operator disposition"
    assert row.conflict_kind is None
    assert row.conflict_expected_aggregate_id is None
    assert row.conflict_observed_aggregate_id is None
    assert row.conflict_target_aggregate_id is None
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.CANCELED
    assert projection.cumulative_filled_quantity == 0.0
    reservation_state = _reservation_state(
        harness.path, _reservation_id(harness)
    )
    assert reservation_state == ReservationState.RELEASED.value
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.DENIED
    assert harness.scenario_store.read_ready_intents() == ()
    outcome = harness.effect_store.passive_conflict_resolution_outcome(request.command_id)
    assert outcome is not None and outcome.action is PassiveConflictResolutionAction.ABANDON


def test_entry_lane_applies_recovery_proof_under_its_effect_fence(tmp_path) -> None:
    harness = _accept_entry(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.0, cursor=5, seconds=5.0, queue=3.0),
        coverage_as_of=ENTRY_NOW + timedelta(seconds=6),
        expected_version=0,
    )
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="aggregate gap 5 -> 7",
        expected_version=1,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-entry-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    proof = _proof_for_harness(harness, request, filled=0.4)
    assert harness.effect_store.record_passive_recovery_proof(proof)

    report = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=10))

    assert report.resting == 1 and report.intent_errors == ()
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.coverage_state == "ok" and row.version == 4
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == pytest.approx(0.4)
    assert projection.protected_quantity == pytest.approx(0.4)
    outcome = harness.effect_store.passive_conflict_resolution_outcome(request.command_id)
    assert outcome is not None and outcome.result == "applied"


def test_recovery_crash_between_proof_apply_and_finalize_stays_blocked_then_converges(
    tmp_path,
) -> None:
    harness = _accept_entry(tmp_path)
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-crash-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    proof = _proof_for_harness(harness, request, filled=0.0)
    assert harness.effect_store.record_passive_recovery_proof(proof)
    lease = SqliteOwnershipStore(harness.path).acquire(
        "effect-outbox", "executor-entry", ENTRY_NOW + timedelta(seconds=9), timedelta(seconds=60)
    )
    assert harness.effect_store.apply_passive_conflict_recovery(
        request.command_id,
        state=proof.state,
        coverage_as_of=proof.coverage_as_of,
        lease=lease,
        proof_digest=proof.proof_digest,
        proven_through_aggregate_id=proof.proven_through_aggregate_id,
        applied_at=ENTRY_NOW + timedelta(seconds=9),
    )
    interrupted = harness.effect_store.read_passive_order(harness.client_order_id)
    assert interrupted is not None and interrupted.coverage_state.startswith("recovering:")
    assert harness.effect_store.passive_tape_conflict_symbols() == frozenset({"BTCUSDT"})
    assert harness.effect_store.passive_conflict_resolution_outcome(request.command_id) is None

    report = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=10))

    assert report.resting == 1 and report.intent_errors == ()
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.coverage_state == "ok"
    assert harness.effect_store.passive_conflict_resolution_outcome(request.command_id)


def test_recovery_apply_rejects_arguments_diverging_from_stored_proof(tmp_path) -> None:
    harness = _accept_entry(tmp_path)
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-diverge-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    proof = _proof_for_harness(harness, request, filled=0.0)
    assert harness.effect_store.record_passive_recovery_proof(proof)
    lease = SqliteOwnershipStore(harness.path).acquire(
        "effect-outbox", "executor-entry", ENTRY_NOW + timedelta(seconds=9), timedelta(seconds=60)
    )
    with pytest.raises(ValueError, match="stored proof"):
        harness.effect_store.apply_passive_conflict_recovery(
            request.command_id,
            state=replace(proof.state, effective_queue_remaining=999.0),
            coverage_as_of=proof.coverage_as_of,
            lease=lease,
            proof_digest=proof.proof_digest,
            proven_through_aggregate_id=proof.proven_through_aggregate_id,
            applied_at=ENTRY_NOW + timedelta(seconds=9),
        )
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.coverage_state == request.expected_coverage_state


def test_proof_store_rejects_a_self_consistent_cursor_jump_without_missing_ids(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _stage_gap_recovery(store)
    row = store.read_passive_order(COID)
    assert row is not None
    jump = _agg(7, seconds=2.0)
    forged_state = replace(row.state, last_aggregate_id=7, last_event_time=jump.event_time)
    digest = passive_recovery_proof_digest(
        client_order_id=COID,
        base_version=row.version,
        base_coverage_state=row.coverage_state,
        target_aggregate_id=7,
        aggregates=(jump,),
    )
    with pytest.raises(ValueError, match="gap|contiguous"):
        store.record_passive_recovery_proof(
            PassiveRecoveryProof(
                command_id=request.command_id,
                state=forged_state,
                coverage_as_of=TAPE_NOW + timedelta(seconds=3),
                proof_digest=digest,
                proven_through_aggregate_id=7,
                aggregates=(jump,),
            )
        )
    assert store.passive_recovery_proof(request.command_id) is None


def test_terminal_full_recovery_crash_before_settlement_remains_blocked_and_converges(
    tmp_path,
) -> None:
    harness = _accept_entry(tmp_path)
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap before full fill",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-terminal-crash-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    proof = _proof_for_harness(harness, request, filled=approved_quantity)
    assert proof.terminal_reason == "filled"
    assert harness.effect_store.record_passive_recovery_proof(proof)
    lease = SqliteOwnershipStore(harness.path).acquire(
        "effect-outbox", "executor-entry", ENTRY_NOW + timedelta(seconds=9), timedelta(seconds=60)
    )
    assert harness.effect_store.apply_passive_conflict_recovery(
        request.command_id,
        state=proof.state,
        coverage_as_of=proof.coverage_as_of,
        lease=lease,
        proof_digest=proof.proof_digest,
        proven_through_aggregate_id=proof.proven_through_aggregate_id,
        applied_at=ENTRY_NOW + timedelta(seconds=9),
        terminal_reason="filled",
    )
    assert harness.effect_store.mark_passive_recovery_terminal(
        request.command_id, lease=lease, now=ENTRY_NOW + timedelta(seconds=9)
    )
    interrupted = harness.effect_store.read_passive_order(harness.client_order_id)
    assert interrupted is not None and interrupted.working is False
    assert interrupted.coverage_state.startswith("recovering:")
    assert harness.effect_store.passive_tape_conflict_symbols() == frozenset({"BTCUSDT"})
    assert harness.effect_store.intent_ids_with_unsettled_passive() == frozenset(
        {harness.intent.intent_id}
    )
    assert harness.effect_store.passive_conflict_resolution_outcome(request.command_id) is None

    report = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=10))

    assert report.filled == 1 and report.intent_errors == ()
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.coverage_state == "ok" and row.working is False
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(approved_quantity)
    assert projection.protected_quantity == pytest.approx(approved_quantity)
    assert harness.scenario_store.read_ready_intents() == ()
    assert harness.effect_store.passive_conflict_resolution_outcome(request.command_id)


def test_recovered_expiry_runs_declared_taker_fallback_before_applied_outcome(
    tmp_path,
) -> None:
    from tests.auto_trade.app.test_entry_execution import _deep_book

    harness = _accept_entry(
        tmp_path,
        passive_max_wait_seconds=5.0,
        depth_books=[
            _deep_book(),
            _deep_book(),
            _deep_book(received_at=ENTRY_NOW + timedelta(seconds=9)),
        ],
    )
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap until expiry",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-expired-fallback-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    proof = _proof_for_harness(harness, request, filled=0.0)
    assert proof.terminal_reason == "expired"
    assert harness.effect_store.record_passive_recovery_proof(proof)

    report = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=10))

    # PASSIVE_THEN_TAKER is the approved logical route. Recovery restores the missing tape;
    # it does not silently change that route to zero-fill abandonment.
    assert report.filled == 1 and report.intent_errors == ()
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(approved_quantity)
    assert projection.protected_quantity == pytest.approx(approved_quantity)
    assert harness.scenario_store.read_ready_intents() == ()
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.coverage_state == "ok" and row.working is False
    outcome = harness.effect_store.passive_conflict_resolution_outcome(request.command_id)
    assert outcome is not None and "economically_converged" in outcome.detail


def test_terminal_settlement_then_finalize_crash_is_swept_without_ready_intent(
    tmp_path,
) -> None:
    class _FailFinalizeOnceStore(SqliteEffectStore):
        def __init__(self, path, **kwargs):
            super().__init__(path, **kwargs)
            self._fail_finalize_once = True

        def finalize_passive_conflict_recovery(self, command_id, *, lease, now):
            if self._fail_finalize_once:
                self._fail_finalize_once = False
                raise RuntimeError("simulated crash after terminal settlement")
            return super().finalize_passive_conflict_recovery(
                command_id, lease=lease, now=now
            )

    harness = _accept_entry(tmp_path, effect_store_cls=_FailFinalizeOnceStore)
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap before full fill",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-finalize-crash-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    proof = _proof_for_harness(harness, request, filled=approved_quantity)
    assert harness.effect_store.record_passive_recovery_proof(proof)

    first = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=10))

    assert first.intent_errors and "simulated crash" in first.intent_errors[0][1]
    assert harness.scenario_store.read_ready_intents() == ()
    interrupted = harness.effect_store.read_passive_order(harness.client_order_id)
    assert interrupted is not None and interrupted.coverage_state.startswith("recovering:")
    assert harness.effect_store.passive_conflict_resolution_outcome(request.command_id) is None

    # Reproduce the deployed failure shape too: an older tick may have reaped the terminal
    # CONSUMED intent before discovering the pending recovery finalization.
    assert harness.scenario_store.reap_intents(
        ENTRY_NOW + timedelta(seconds=11)
    ) == 1

    swept = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=11))

    assert swept.ready == 0 and swept.intent_errors == ()
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.coverage_state == "ok"
    assert harness.effect_store.passive_conflict_resolution_outcome(request.command_id)


def test_pre_cancel_recovery_fill_is_accepted_and_finalize_crash_is_swept(tmp_path) -> None:
    class _FailFinalizeOnceStore(SqliteEffectStore):
        def __init__(self, path, **kwargs):
            super().__init__(path, **kwargs)
            self._fail_finalize_once = True

        def finalize_passive_conflict_recovery(self, command_id, *, lease, now):
            if self._fail_finalize_once:
                self._fail_finalize_once = False
                raise RuntimeError("simulated crash after rejected recovery settlement")
            return super().finalize_passive_conflict_recovery(
                command_id, lease=lease, now=now
            )

    harness = _accept_entry(tmp_path, effect_store_cls=_FailFinalizeOnceStore)
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap before kill",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-kill-rejected-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    assert harness.effect_store.record_passive_recovery_proof(
        _proof_for_harness(harness, request, filled=approved_quantity)
    )
    harness.effect_store.authority_store().trip("test kill after passive claim")

    cancel_at = ENTRY_NOW + timedelta(seconds=10)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    coverage = PassiveTapeCollector(
        effect_store=harness.effect_store, source=_FakeSource([[]])
    ).collect_once(cancel_at)
    assert coverage.advanced == 1 and coverage.skipped_conflict_frozen == 0
    interrupted = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))

    assert interrupted.intent_errors and "simulated crash" in interrupted.intent_errors[0][1]
    passive = harness.effect_store.read_passive_order(harness.client_order_id)
    assert passive is not None and passive.coverage_state.startswith("recovering:")
    assert passive.state.filled_quantity == pytest.approx(approved_quantity)
    assert passive.terminal_reason == "filled"
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(approved_quantity)
    assert projection.protected_quantity == pytest.approx(approved_quantity)
    assert harness.effect_store.passive_conflict_resolution_outcome(request.command_id) is None

    swept = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=11))

    assert swept.ready == 0 and swept.intent_errors == ()
    passive = harness.effect_store.read_passive_order(harness.client_order_id)
    assert passive is not None and passive.coverage_state == "ok"
    outcome = harness.effect_store.passive_conflict_resolution_outcome(request.command_id)
    assert outcome is not None and "economically_converged" in outcome.detail


def test_pre_cancel_recovery_completes_existing_partial_and_protection(
    tmp_path,
) -> None:
    harness = _accept_entry(tmp_path)
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=5, seconds=5.0),
        coverage_as_of=ENTRY_NOW + timedelta(seconds=6),
        expected_version=0,
    )
    assert harness.pipeline.run_once(
        ENTRY_NOW + timedelta(seconds=7)
    ).resting == 1
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap after confirmed partial",
        expected_version=1,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-partial-kill-rejected-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    assert harness.effect_store.record_passive_recovery_proof(
        _proof_for_harness(harness, request, filled=approved_quantity - 0.4)
    )
    harness.effect_store.authority_store().trip("kill after confirmed partial")

    cancel_at = ENTRY_NOW + timedelta(seconds=10)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    coverage = PassiveTapeCollector(
        effect_store=harness.effect_store, source=_FakeSource([[]])
    ).collect_once(cancel_at)
    assert coverage.advanced == 1 and coverage.skipped_conflict_frozen == 0
    report = harness.pipeline.run_once(cancel_at + timedelta(seconds=1))

    assert report.filled == 1 and report.intent_errors == ()
    passive = harness.effect_store.read_passive_order(harness.client_order_id)
    assert passive is not None and passive.coverage_state == "ok"
    assert passive.state.filled_quantity == pytest.approx(approved_quantity)
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(approved_quantity)
    assert projection.protected_quantity == pytest.approx(approved_quantity)
    assert sum(_active_protections(harness).values()) == pytest.approx(approved_quantity)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    outcome = harness.effect_store.passive_conflict_resolution_outcome(request.command_id)
    assert outcome is not None and "economically_converged" in outcome.detail


@pytest.mark.parametrize(
    "followup_action",
    [
        PassiveConflictResolutionAction.RECOVER,
        PassiveConflictResolutionAction.ABANDON,
    ],
)
def test_followup_gap_supersedes_old_recovery_and_allows_a_fresh_disposition(
    tmp_path, followup_action
) -> None:
    harness = _accept_entry(tmp_path)
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="first gap",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-followup-gap-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    assert harness.effect_store.record_passive_recovery_proof(
        _proof_for_harness(harness, request, filled=approved_quantity)
    )
    harness.effect_store.authority_store().trip("kill before recovery convergence")
    cancel_at = ENTRY_NOW + timedelta(seconds=10)
    assert harness.pipeline.run_once(cancel_at).resting == 1
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row.state.last_aggregate_id == 7
    gap = PublicAggregateTrade(
        symbol=row.symbol,
        aggregate_id=9,  # expected 8: a second independent coverage defect
        first_trade_id=90,
        last_trade_id=90,
        price=row.limit_price,
        quantity=1.0,
        event_time=cancel_at,
        buyer_is_maker=True,
    )

    report = PassiveTapeCollector(
        effect_store=harness.effect_store, source=_FakeSource([[gap]])
    ).collect_once(cancel_at)

    assert report.conflicts == 1
    conflicted = harness.effect_store.read_passive_order(harness.client_order_id)
    assert conflicted.coverage_state.startswith("conflict:")
    old_outcome = harness.effect_store.passive_conflict_resolution_outcome(
        request.command_id
    )
    assert old_outcome is not None and old_outcome.result == "superseded"
    assert harness.effect_store.passive_recovery_proof(request.command_id) is None
    preserved = harness.effect_store.passive_recovery_proof_audit(request.command_id)
    assert preserved is not None
    assert preserved.proof_digest == old_outcome.proof_digest
    assert preserved.aggregates
    followup = _request(
        harness.effect_store,
        followup_action,
        command_id=f"{followup_action.value}-followup-gap-2",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(followup)


def test_zero_fill_abandon_survives_reservation_expiry_without_losing_intent(
    tmp_path,
) -> None:
    harness = _accept_entry(tmp_path)
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id, detail="gap", expected_version=0
    )
    # Expiry is not proof of zero fill while public-tape coverage is unresolved. Preserve
    # both the intent and its approved reservation until an explicit disposition settles it.
    late = ENTRY_NOW + timedelta(minutes=20)
    frozen = harness.pipeline.run_once(late)
    assert frozen.resting == 1
    assert _reservation_state(harness.path, _reservation_id(harness)) == "reserved"
    assert harness.scenario_store.read_ready_intents(), "conflict intent must survive the reaper"
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.ABANDON,
        command_id="abandon-expired-zero-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)

    report = harness.pipeline.run_once(late + timedelta(seconds=5))

    assert report.consumed == 1 and report.intent_errors == ()
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.working is False
    assert harness.scenario_store.read_ready_intents() == ()
    assert (
        harness.scenario_store.read_leg(
            harness.intent.scenario_id, harness.intent.leg_id
        ).runtime.state
        is LegState.RISK_DENIED
    )


def test_expired_conflict_reservation_is_preserved_for_verified_recovery_fill(
    tmp_path,
) -> None:
    harness = _accept_entry(tmp_path)
    approved_quantity = harness.effect_store.read_projection(
        harness.client_order_id
    ).requested_quantity
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap before historical full fill",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    late = ENTRY_NOW + timedelta(minutes=20)

    frozen = harness.pipeline.run_once(late)

    assert frozen.resting == 1 and frozen.intent_errors == ()
    assert _reservation_state(harness.path, _reservation_id(harness)) == "reserved"
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.RECOVER,
        command_id="recover-after-expiry-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    proof = _proof_for_harness(harness, request, filled=approved_quantity)
    assert harness.effect_store.record_passive_recovery_proof(proof)

    recovered = harness.pipeline.run_once(late + timedelta(seconds=5))

    assert recovered.filled == 1 and recovered.intent_errors == ()
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.coverage_state == "ok" and row.working is False
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == pytest.approx(approved_quantity)
    assert projection.protected_quantity == pytest.approx(approved_quantity)
    assert _reservation_state(harness.path, _reservation_id(harness)) == "consumed"
    assert harness.effect_store.passive_conflict_resolution_outcome(request.command_id)


def test_abandon_partial_preserves_confirmed_fill_and_protection_while_settling_residual(
    tmp_path,
) -> None:
    harness = _accept_entry(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=5, seconds=5.0),
        coverage_as_of=ENTRY_NOW + timedelta(seconds=6),
        expected_version=0,
    )
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="aggregate gap 5 -> 7",
        expected_version=1,
    )
    # First entry pass reconciles the already-confirmed delta and arms its generation STOP.
    frozen = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=10))
    assert frozen.resting == 1 and frozen.intent_errors == ()
    before = harness.effect_store.read_projection(harness.client_order_id)
    before_protections = _active_protections(harness)
    assert before.cumulative_filled_quantity == pytest.approx(0.4)
    assert before.protected_quantity == pytest.approx(0.4)

    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.ABANDON,
        command_id="abandon-partial-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    report = harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=25))

    assert report.consumed == 1 and report.intent_errors == ()
    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.working is False
    assert row.state.filled_quantity == pytest.approx(0.4)
    assert row.terminal_reason == "abandoned:verified operator disposition"
    after = harness.effect_store.read_projection(harness.client_order_id)
    assert after.status is ExecutionStatus.PARTIALLY_FILLED
    assert after.cumulative_filled_quantity == before.cumulative_filled_quantity
    assert after.protected_quantity == before.protected_quantity
    assert _active_protections(harness) == before_protections
    assert (
        _reservation_state(harness.path, _reservation_id(harness))
        == ReservationState.CONSUMED.value
    )
    assert harness.effect_store.outbox_state(harness.client_order_id) is EffectState.TERMINAL
    assert harness.scenario_store.read_ready_intents() == ()
    outcome = harness.effect_store.passive_conflict_resolution_outcome(request.command_id)
    assert outcome is not None and outcome.action is PassiveConflictResolutionAction.ABANDON


def test_abandon_partial_refuses_when_projection_is_not_fully_protected(tmp_path) -> None:
    harness = _accept_entry(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=5, seconds=5.0),
        coverage_as_of=ENTRY_NOW + timedelta(seconds=6),
        expected_version=0,
    )
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="aggregate gap 5 -> 7",
        expected_version=1,
    )
    harness.pipeline.run_once(ENTRY_NOW + timedelta(seconds=10))
    # Simulate durable protection drift/crash residue: the operator command must not erase it.
    with sqlite3.connect(harness.path) as connection:
        connection.execute(
            "UPDATE execution_projections SET protected_quantity = 0 "
            "WHERE client_order_id = ?",
            (harness.client_order_id,),
        )
        connection.commit()
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.ABANDON,
        command_id="abandon-unprotected-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)

    lease = SqliteOwnershipStore(harness.path).acquire(
        "effect-outbox",
        "executor-entry",
        ENTRY_NOW + timedelta(seconds=25),
        timedelta(seconds=60),
    )
    with pytest.raises(ApprovalConflict, match="protect"):
        harness.effect_store.apply_passive_conflict_abandon(
            request.command_id,
            lease=lease,
            now=ENTRY_NOW + timedelta(seconds=25),
        )

    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.working is True
    assert row.coverage_state == request.expected_coverage_state
    assert harness.effect_store.pending_passive_conflict_resolution(
        harness.client_order_id
    ) == request
    assert harness.effect_store.passive_conflict_resolution_outcome(
        request.command_id
    ) is None
    assert harness.scenario_store.read_ready_intents(), "refused abandon keeps intent recoverable"


def test_abandon_partial_refuses_when_tape_and_execution_projection_diverge(
    tmp_path,
) -> None:
    harness = _accept_entry(tmp_path)
    assert harness.effect_store.advance_passive_order(
        harness.client_order_id,
        state=_tape(0.4, cursor=5, seconds=5.0),
        coverage_as_of=ENTRY_NOW + timedelta(seconds=6),
        expected_version=0,
    )
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="aggregate gap 5 -> 7",
        expected_version=1,
    )
    request = _request(
        harness.effect_store,
        PassiveConflictResolutionAction.ABANDON,
        command_id="abandon-unreconciled-1",
        client_order_id=harness.client_order_id,
    )
    assert harness.effect_store.stage_passive_conflict_resolution(request)
    lease = SqliteOwnershipStore(harness.path).acquire(
        "effect-outbox",
        "executor-entry",
        ENTRY_NOW + timedelta(seconds=10),
        timedelta(seconds=60),
    )

    with pytest.raises(ApprovalConflict, match="tape|projection|reconcil"):
        harness.effect_store.apply_passive_conflict_abandon(
            request.command_id,
            lease=lease,
            now=ENTRY_NOW + timedelta(seconds=10),
        )

    row = harness.effect_store.read_passive_order(harness.client_order_id)
    assert row is not None and row.working is True
    assert row.state.filled_quantity == pytest.approx(0.4)
    projection = harness.effect_store.read_projection(harness.client_order_id)
    assert projection.cumulative_filled_quantity == 0.0
    assert harness.effect_store.pending_passive_conflict_resolution(
        harness.client_order_id
    ) == request


def test_operator_cli_is_dry_run_by_default_and_stages_only_with_apply(
    tmp_path, monkeypatch, capsys
) -> None:
    from auto_trade.app import __main__ as cli

    harness = _accept_entry(tmp_path)
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    monkeypatch.setattr(
        cli, "_effect_store", lambda _data_dir, **_kwargs: harness.effect_store
    )
    base = dict(
        command="passive-conflict-recover",
        data_dir="unused",
        client_order_id=harness.client_order_id,
        expected_version=1,
        command_id="cli-recover-1",
        operator="ops-test",
        reason="refetch the stored gap",
        ack_unknown_fills=False,
    )

    cli._stage_passive_resolution(
        SimpleNamespace(**base, apply=False),
        PassiveConflictResolutionAction.RECOVER,
    )
    assert harness.effect_store.pending_passive_conflict_resolution(
        harness.client_order_id
    ) is None
    assert '"mode": "dry-run"' in capsys.readouterr().out

    cli._stage_passive_resolution(
        SimpleNamespace(**base, apply=True),
        PassiveConflictResolutionAction.RECOVER,
    )
    pending = harness.effect_store.pending_passive_conflict_resolution(
        harness.client_order_id
    )
    assert pending is not None and pending.command_id == "cli-recover-1"
    assert '"mode": "staged"' in capsys.readouterr().out

    cli._stage_passive_resolution(
        SimpleNamespace(**base, apply=False),
        PassiveConflictResolutionAction.RECOVER,
    )
    assert "identical request already pending" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="another passive resolution is already pending"):
        cli._stage_passive_resolution(
            SimpleNamespace(
                **{**base, "command_id": "cli-recover-competing"}, apply=False
            ),
            PassiveConflictResolutionAction.RECOVER,
        )


def test_operator_cli_abandon_requires_explicit_unknown_fill_ack(tmp_path, monkeypatch) -> None:
    from auto_trade.app import __main__ as cli

    harness = _accept_entry(tmp_path)
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id, detail="gap", expected_version=0
    )
    monkeypatch.setattr(
        cli, "_effect_store", lambda _data_dir, **_kwargs: harness.effect_store
    )
    args = SimpleNamespace(
        command="passive-conflict-abandon",
        data_dir="unused",
        client_order_id=harness.client_order_id,
        expected_version=1,
        command_id="cli-abandon-1",
        operator="ops-test",
        reason="accept unknown residual",
        apply=True,
        ack_unknown_fills=False,
    )
    with pytest.raises(SystemExit, match="ack-unknown-fills"):
        cli._stage_passive_resolution(args, PassiveConflictResolutionAction.ABANDON)
    assert harness.effect_store.pending_passive_conflict_resolution(
        harness.client_order_id
    ) is None


def test_operator_cli_cancel_dry_run_refuses_terminal_command(tmp_path, monkeypatch) -> None:
    from auto_trade.app import __main__ as cli

    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _stage_gap_recovery(store)
    assert store.cancel_pending_passive_conflict_resolution(
        request.command_id,
        operator_id="ops-test",
        reason="gap remains unprovable",
        canceled_at=TAPE_NOW + timedelta(seconds=30),
    )
    monkeypatch.setattr(cli, "_effect_store", lambda _data_dir, **_kwargs: store)

    with pytest.raises(SystemExit, match=r"not pending.*canceled"):
        cli._cancel_passive_resolution(
            SimpleNamespace(
                data_dir="unused",
                command_id=request.command_id,
                operator="ops-test",
                reason="retry cancel",
                apply=False,
            )
        )


def test_operator_cli_cancel_dry_run_refuses_proof_attached_recovery(
    tmp_path, monkeypatch
) -> None:
    from auto_trade.app import __main__ as cli

    store = _store(tmp_path)
    _accept(store)
    _freeze_gap(store)
    request = _stage_gap_recovery(store)
    PassiveTapeCollector(
        effect_store=store,
        source=_FakeSource([[_agg(6, seconds=1.5), _agg(7, seconds=2.0)]]),
    ).collect_once(TAPE_NOW + timedelta(seconds=25))
    assert store.passive_recovery_proof(request.command_id) is not None
    monkeypatch.setattr(cli, "_effect_store", lambda _data_dir, **_kwargs: store)

    with pytest.raises(SystemExit, match="proof must be economically applied"):
        cli._cancel_passive_resolution(
            SimpleNamespace(
                data_dir="unused",
                command_id=request.command_id,
                operator="ops-test",
                reason="try to discard proof",
                apply=False,
            )
        )


def test_operator_status_missing_db_is_read_only_and_does_not_create_it(tmp_path) -> None:
    from auto_trade.app import __main__ as cli

    data_dir = tmp_path / "runtime"
    with pytest.raises(SystemExit, match="database not found"):
        cli._passive_conflict_status(str(data_dir), None)
    assert not (data_dir / "runtime.sqlite3").exists()


def test_actual_cli_command_retry_is_idempotent_despite_new_request_clock(
    tmp_path, monkeypatch, capsys
) -> None:
    from auto_trade.app import __main__ as cli

    harness = _accept_entry(tmp_path)
    assert harness.effect_store.mark_passive_coverage_conflict(
        harness.client_order_id,
        detail="gap",
        expected_version=0,
        conflict_kind="aggregate_gap",
        expected_aggregate_id=6,
        observed_aggregate_id=7,
        target_aggregate_id=7,
    )
    monkeypatch.setattr(
        cli, "_effect_store", lambda _data_dir, **_kwargs: harness.effect_store
    )
    args = SimpleNamespace(
        command="passive-conflict-recover",
        data_dir="unused",
        client_order_id=harness.client_order_id,
        expected_version=1,
        command_id="cli-retry-1",
        operator="ops-test",
        reason="retry same command",
        apply=True,
        ack_unknown_fills=False,
    )
    cli._stage_passive_resolution(args, PassiveConflictResolutionAction.RECOVER)
    capsys.readouterr()
    cli._stage_passive_resolution(args, PassiveConflictResolutionAction.RECOVER)
    assert '"created": false' in capsys.readouterr().out
