"""P2-D0/DC1 decision context: exact-input codec and atomic parent/child durability."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.infra.decision_journal import (
    DecisionContextConflict,
    DecisionJournalCorruption,
    SqliteDecisionJournal,
)
from auto_trade.learn.capture_completeness import (
    CaptureCoordinator,
    CapturePlane,
    CaptureStatus,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.manage.conviction import Conviction, ConvictionGroup, GroupEvidence
from auto_trade.manage.flow_facts import (
    AdverseFlowConfig,
    FlowMetricEvidence,
    FlowReads,
    evaluate_flow_factors,
)
from auto_trade.manage.journal import (
    ManageDecisionRecord,
    build_decision_context_snapshot,
    decision_context_digest,
    deserialize_decision_context,
    serialize_decision_context,
)
from auto_trade.manage.models import (
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    Priority,
    Situation,
    SituationFact,
)
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.strategy.models import Side


T0 = datetime(2026, 8, 9, 6, 0, tzinfo=timezone.utc)


def _frame() -> ManageFrame:
    position = PositionSnapshot(
        position_id="pos-1",
        position_version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
    )
    return ManageFrame(
        frame_id="frame-1",
        observed_at=T0,
        mark_price=99.0,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position,
    )


def _bundle():
    frame = _frame()
    fact = SituationFact(
        situation=Situation.ADVERSE_LIQUIDITY_SHIFT,
        observed_at=T0,
        evidence_refs=("frame:frame-1", "oi_unwind:z=-3,dprice=-0.01", "taker_flip:run=-4,z=-2"),
    )
    decision = ManageDecision(
        decision_id="manage-dc1",
        position_id="pos-1",
        frame_id="frame-1",
        position_version=1,
        situation=Situation.ADVERSE_LIQUIDITY_SHIFT,
        action=ManageAction.PARTIAL_EXIT,
        priority=Priority.P2_FORCED_REDUCE,
        evidence_refs=fact.evidence_refs,
        suppressed_situations=(),
        required_downstream_route=DownstreamRoute.RISK_REDUCE,
        policy_version="manage:resolve:v2",
    )
    record = ManageDecisionRecord(
        decision_id=decision.decision_id,
        position_id=decision.position_id,
        frame_id=decision.frame_id,
        observed_at=T0,
        available_at=T0,
        position_version=1,
        situation=decision.situation.value,
        action=decision.action.value,
        route=decision.required_downstream_route.value,
        reason="accepted",
        suppressed_situations=(),
        favorable_r=-0.2,
        max_favorable_r=0.1,
    )
    values = {
        "oi_delta_z": -3.0,
        "price_change_frac": -0.01,
        "taker_ratio_z": -2.0,
        "taker_ratio_run_signed": -4,
        "funding_pct_rank": None,
    }
    evidence = tuple(
        FlowMetricEvidence(
            metric_id=metric_id,
            status="measured" if value is not None else "unevaluable",
            value=value,
            sample_n=20,
            baseline_n=19,
            minimum_n=10,
            window_seconds=3600.0,
            window_start_epoch=(T0 - timedelta(hours=1)).timestamp(),
            window_end_epoch=T0.timestamp(),
            support_start_epoch=(T0 - timedelta(hours=2)).timestamp(),
            support_end_epoch=T0.timestamp(),
            available_at_epoch=T0.timestamp(),
            sample_digest=f"sample:{metric_id}",
            missing_reason=None if value is not None else "missing_current",
        )
        for metric_id, value in values.items()
    )
    reads = FlowReads(
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
        taker_ratio_z=-2.0,
        taker_ratio_run_signed=-4,
        funding_pct_rank=None,
        evidence=evidence,
        source_status="measured",
    )
    flow_config = AdverseFlowConfig()
    evaluations = evaluate_flow_factors(frame, reads, flow_config)
    group_evidence = {
        ConvictionGroup.MOMENTUM: GroupEvidence(
            value=-0.5, age_sec=10.0, half_life_sec=60.0
        )
    }
    conviction = Conviction(
        delta=-0.5,
        n_groups=1,
        contributions={ConvictionGroup.MOMENTUM.value: -0.5},
        reason="measured",
    )
    context = build_decision_context_snapshot(
        record=record,
        decision=decision,
        evaluated_at=T0,
        available_at=T0 + timedelta(seconds=2),
        runtime_config_digest="config-sha256",
        frame=frame,
        adverse_flow_config=flow_config,
        firing_facts=(fact,),
        flow_reads=reads,
        flow_factor_evaluations=evaluations,
        group_evidence=group_evidence,
        conviction=conviction,
    )
    return record, context


def test_context_codec_is_byte_stable_and_preserves_three_state_inputs() -> None:
    _, context = _bundle()
    encoded = serialize_decision_context(context)
    decoded = deserialize_decision_context(encoded)
    assert decoded == context
    assert serialize_decision_context(decoded) == encoded
    assert decision_context_digest(decoded) == decision_context_digest(context)
    assert {item.factor_id: item.state.value for item in decoded.flow_factor_evaluations} == {
        "oi_unwind": "fired",
        "taker_flip": "fired",
        "funding_crowding": "unevaluable",
    }


def test_context_builder_rejects_missing_elected_fact() -> None:
    record, context = _bundle()
    with pytest.raises(ValueError, match="closed by firing_facts"):
        build_decision_context_snapshot(
            record=record,
            decision=ManageDecision(
                decision_id=record.decision_id,
                position_id=record.position_id,
                frame_id=record.frame_id,
                position_version=1,
                situation=Situation.ADVERSE_LIQUIDITY_SHIFT,
                action=ManageAction.PARTIAL_EXIT,
                priority=Priority.P2_FORCED_REDUCE,
                evidence_refs=context.elected_evidence_refs,
                suppressed_situations=(),
                required_downstream_route=DownstreamRoute.RISK_REDUCE,
                policy_version=context.policy_version,
            ),
            evaluated_at=context.evaluated_at,
            available_at=context.available_at,
            runtime_config_digest=context.runtime_config_digest,
            frame=_frame(),
            adverse_flow_config=AdverseFlowConfig(),
            firing_facts=(),
            flow_reads=context.flow_reads,
            flow_factor_evaluations=context.flow_factor_evaluations,
            group_evidence={},
            conviction=Conviction(delta=0.0, n_groups=0),
        )


def test_parent_and_context_commit_atomically_and_reopen(tmp_path) -> None:
    record, context = _bundle()
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    assert journal.record_bundle(record, context) is True
    assert journal.record_bundle(record, context) is False
    reopened = SqliteDecisionJournal(path)
    assert reopened.read(record.decision_id) == record
    assert reopened.read_context(record.decision_id) == context


def test_decision_bundle_receipt_distinguishes_full_context_from_parent_only(
    tmp_path,
) -> None:
    record, context = _bundle()
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    coordinator = CaptureCoordinator(
        manifest, runtime_id="runtime-manage", worker="manage-decision"
    )

    full = coordinator.begin(
        tick_id=record.decision_id,
        plane=CapturePlane.MANAGE_DECISION,
        source_store=journal.capture_source_store,
        scope_key=record.decision_id,
        expected=2,
        expected_digest=record.decision_id,
        opened_at=record.available_at,
        settle_after=record.available_at + timedelta(seconds=30),
    )
    journal.record_bundle(record, context, capture_expectation=full.receipt_intent)
    coordinator.reconcile(journal.capture_receipt(full.attempt_id))

    parent_only_record = replace(
        record, decision_id="manage-parent-only", reason="context_build_failed"
    )
    partial = coordinator.begin(
        tick_id=parent_only_record.decision_id,
        plane=CapturePlane.MANAGE_DECISION,
        source_store=journal.capture_source_store,
        scope_key=parent_only_record.decision_id,
        expected=2,
        expected_digest=parent_only_record.decision_id,
        opened_at=parent_only_record.available_at,
        settle_after=parent_only_record.available_at + timedelta(seconds=30),
    )
    journal.record(
        parent_only_record, capture_expectation=partial.receipt_intent
    )
    coordinator.reconcile(journal.capture_receipt(partial.attempt_id))

    results = manifest.results(
        as_of=T0 + timedelta(days=365),
        runtime_id="runtime-manage",
        worker="manage-decision",
    )
    assert [item.status for item in results] == [
        CaptureStatus.COMPLETE,
        CaptureStatus.ERROR,
    ]
    assert results[1].written == 1 and results[1].error == 1


def test_context_insert_fault_rolls_back_parent(tmp_path) -> None:
    record, context = _bundle()
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TRIGGER force_context_failure
            BEFORE INSERT ON decision_contexts
            BEGIN SELECT RAISE(ABORT, 'forced context failure'); END
            """
        )
    with pytest.raises(sqlite3.IntegrityError, match="forced context failure"):
        journal.record_bundle(record, context)
    assert journal.read(record.decision_id) is None
    assert journal.read_context(record.decision_id) is None


def test_context_is_never_backfilled_onto_legacy_parent(tmp_path) -> None:
    record, context = _bundle()
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    assert journal.record(record) is True
    with pytest.raises(DecisionContextConflict, match="without an atomic context"):
        journal.record_bundle(record, context)
    assert journal.read_context(record.decision_id) is None


def test_context_tamper_fails_closed(tmp_path) -> None:
    record, context = _bundle()
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    journal.record_bundle(record, context)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE decision_contexts SET context_json = replace(context_json, ?, ?)",
            ("config-sha256", "forged-config"),
        )
    with pytest.raises(DecisionJournalCorruption, match="context digest mismatch"):
        journal.read_context(record.decision_id)


def test_context_read_rejects_tampered_parent(tmp_path) -> None:
    record, context = _bundle()
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    journal.record_bundle(record, context)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE manage_decisions SET record_json = replace(record_json, ?, ?)",
            ('"reason":"accepted"', '"reason":"forged"'),
        )
    with pytest.raises(DecisionJournalCorruption, match="digest mismatch"):
        journal.read_context(record.decision_id)


def test_different_context_under_same_decision_is_explicit_conflict(tmp_path) -> None:
    record, context = _bundle()
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    journal.record_bundle(record, context)
    changed = replace(context, runtime_config_digest="other-config")
    with pytest.raises(DecisionContextConflict, match="different context"):
        journal.record_bundle(record, changed)


def test_later_recapture_of_same_context_preserves_earliest_availability(tmp_path) -> None:
    record, context = _bundle()
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    assert journal.record_bundle(record, context) is True
    later = replace(context, available_at=context.available_at + timedelta(seconds=30))
    assert journal.record_bundle(record, later) is False
    assert journal.read_context(record.decision_id) == context


def test_retry_cannot_silently_omit_an_existing_context(tmp_path) -> None:
    record, context = _bundle()
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    assert journal.record_bundle(record, context) is True
    with pytest.raises(DecisionContextConflict, match="omitted"):
        journal.record(record)
    assert journal.read_context(record.decision_id) == context


def test_context_rejects_future_fact_and_mismatched_factor_binding() -> None:
    _, context = _bundle()
    future_fact = replace(
        context.firing_facts[0], observed_at=context.evaluated_at + timedelta(seconds=1)
    )
    with pytest.raises(ValueError, match="evaluated_at frame"):
        replace(context, firing_facts=(future_fact,))

    mismatched = replace(context.flow_factor_evaluations[0], input_digest="f" * 64)
    with pytest.raises(ValueError, match="common input digest"):
        replace(
            context,
            flow_factor_evaluations=(mismatched, *context.flow_factor_evaluations[1:]),
        )


def test_bundle_rejects_context_clock_before_parent(tmp_path) -> None:
    record, context = _bundle()
    later_parent = replace(record, available_at=context.available_at + timedelta(seconds=1))
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    with pytest.raises(ValueError, match="precedes parent"):
        journal.record_bundle(later_parent, context)
    assert journal.read(record.decision_id) is None
