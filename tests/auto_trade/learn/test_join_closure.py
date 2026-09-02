from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.execute.models import OrderAction, OrderKind
from auto_trade.execute.protection import ProtectionExpectationV1
from auto_trade.infra.effect_store import ExecutionTraceV1, PostRiskDispositionV1
from auto_trade.learn.calibration import CalibrationOutcomeRefV1
from auto_trade.learn.capture_completeness import CaptureResult, CaptureStatus
from auto_trade.learn.join_closure import (
    ClosureStatus,
    EdgeStatus,
    build_join_closure_manifests,
    read_join_closure_manifests,
)
from tests.auto_trade.infra.test_decision_journal import T0, _record as manage_record
from tests.auto_trade.learn.test_risk_decision_contract import (
    BASE,
    _allowed,
    _record as risk_record,
)


def _trace(**overrides) -> ExecutionTraceV1:
    payload = dict(
        client_order_id="coid-1",
        source_decision_id="decision-1",
        source_intent_id="intent-1",
        source_intent_digest=None,
        source_approval_id="approval-1",
        source_reservation_id="reservation-1",
        actual_approval_id="approval-1",
        actual_reservation_id="reservation-1",
        parent_client_order_id=None,
        action=OrderAction.ENTRY,
        approval_state="approved",
        effect_id="effect-1",
        effect_state="ready",
        projection_status=None,
        position_id="position-1",
        position_open=False,
        fill_event_ids=(),
        approved_at=T0,
        prepared_at=T0,
        reference_price=100.0,
        feasibility_digest="feasible-1",
    )
    payload.update(overrides)
    payload.setdefault(
        "order_kind",
        OrderKind.STOP_MARKET
        if payload["action"] is OrderAction.PROTECT
        else OrderKind.MARKET,
    )
    return ExecutionTraceV1(**payload)


def test_refused_risk_root_closes_without_an_effect() -> None:
    (manifest,) = build_join_closure_manifests(as_of=BASE, risk_records=(risk_record(),))

    assert manifest.closure_status is ClosureStatus.COMPLETE_NO_EFFECT
    assert manifest.edges[-1].status is EdgeStatus.NOT_APPLICABLE


def test_allowed_risk_joins_exact_provenance_but_refuses_historical_state_claim() -> None:
    record = _allowed(intent_payload_digest="intent-digest-1")
    trace = _trace(source_intent_digest="intent-digest-1", fill_event_ids=("fill-1",))
    child = _trace(
        client_order_id="protect-1",
        source_decision_id=None,
        source_intent_id="management-protect",
        source_intent_digest="management-protect-digest",
        source_approval_id="protect-approval",
        source_reservation_id=None,
        actual_approval_id="protect-approval",
        actual_reservation_id=None,
        parent_client_order_id=trace.client_order_id,
        action=OrderAction.PROTECT,
        effect_id="protect-effect",
        fill_event_ids=(),
    )

    manifests = build_join_closure_manifests(
        as_of=BASE,
        risk_records=(record,),
        execution_traces=(trace, child),
        calibration_position_ids=("position-1",),
    )
    manifest = next(item for item in manifests if item.root_kind == "risk")

    assert manifest.client_order_id == "coid-1"
    assert manifest.fill_event_ids == ("fill-1",)
    assert manifest.closure_status is ClosureStatus.LEGACY_UNVERIFIED
    assert any(
        edge.edge == "effect_state_clock" and edge.status is EdgeStatus.LEGACY_UNVERIFIED
        for edge in manifest.edges
    )
    assert any(
        edge.edge == "protection_children" and edge.status is EdgeStatus.NOT_APPLICABLE
        for edge in manifest.edges
    )


def test_open_funded_parent_requires_exact_active_protection_topology() -> None:
    record = _allowed(intent_payload_digest="intent-digest-1")
    trace = _trace(
        source_intent_digest="intent-digest-1",
        fill_event_ids=("fill-1",),
        position_open=True,
        active_protection_quantities=(("protect-1", 0.75),),
    )
    child = _trace(
        client_order_id="protect-1",
        source_decision_id=None,
        source_intent_id="management-protect",
        source_intent_digest="management-protect-digest",
        source_approval_id="protect-approval",
        source_reservation_id=None,
        actual_approval_id="protect-approval",
        actual_reservation_id=None,
        parent_client_order_id=trace.client_order_id,
        action=OrderAction.PROTECT,
        effect_id="protect-effect",
        projection_status="new",
        requested_quantity=0.75,
        state_clock_quality="pit_complete",
    )
    manifest = next(
        item
        for item in build_join_closure_manifests(
            as_of=BASE,
            risk_records=(record,),
            execution_traces=(trace, child),
        )
        if item.root_kind == "risk"
    )
    assert any(
        edge.edge == "protection_children" and edge.status is EdgeStatus.PRESENT
        for edge in manifest.edges
    )

    wrong_quantity = replace(child, requested_quantity=0.5)
    conflict = next(
        item
        for item in build_join_closure_manifests(
            as_of=BASE,
            risk_records=(record,),
            execution_traces=(trace, wrong_quantity),
        )
        if item.root_kind == "risk"
    )
    assert conflict.closure_status is ClosureStatus.CONFLICT

    # A take-profit child is useful execution lineage, but it is not the stop-loss protection
    # required by the parent's active stop topology.
    take_profit_only = replace(child, order_kind=OrderKind.TAKE_PROFIT_MARKET)
    missing_stop = next(
        item
        for item in build_join_closure_manifests(
            as_of=BASE,
            risk_records=(record,),
            execution_traces=(trace, take_profit_only),
        )
        if item.root_kind == "risk"
    )
    assert any(
        edge.edge == "protection_children" and edge.status is EdgeStatus.MISSING
        for edge in missing_stop.edges
    )


def test_execution_without_a_supplied_root_is_preserved_as_an_orphan() -> None:
    (manifest,) = build_join_closure_manifests(as_of=BASE, execution_traces=(_trace(),))

    assert manifest.root_kind == "execution_orphan"
    assert manifest.closure_status is ClosureStatus.GAP
    assert manifest.edges[0].status is EdgeStatus.MISSING


def test_manage_reduce_joins_by_the_real_manage_decision_id() -> None:
    record = manage_record(
        directive_action="reduce",
        directive_quantity=0.5,
        directive_close_position=True,
        directive_residual_quantity=0.0,
        directive_full_close=True,
    )
    trace = _trace(
        source_decision_id=record.decision_id,
        source_intent_id="management-intent-1",
        source_intent_digest="management-intent-digest-1",
        source_reservation_id=None,
        action=OrderAction.REDUCE,
        position_id=record.position_id,
    )

    (manifest,) = build_join_closure_manifests(
        as_of=BASE,
        manage_records=(record,),
        execution_traces=(trace,),
    )

    assert manifest.root_kind == "manage"
    assert manifest.source_decision_id == record.decision_id
    assert manifest.client_order_id == trace.client_order_id
    assert manifest.edges[1].status is EdgeStatus.NOT_APPLICABLE


def test_allowed_risk_without_effect_and_refused_risk_with_effect_are_not_hidden() -> None:
    missing, conflict = build_join_closure_manifests(
        as_of=BASE,
        risk_records=(
            _allowed(intent_payload_digest="different"),
            risk_record(decision_id="decision-2", intent_id="intent-2"),
        ),
        execution_traces=(
            replace(
                _trace(),
                source_decision_id="decision-2",
                source_intent_id="intent-2",
                source_approval_id="approval-denied-should-not-exist",
                source_reservation_id="reservation-denied-should-not-exist",
                actual_approval_id="approval-denied-should-not-exist",
                actual_reservation_id="reservation-denied-should-not-exist",
            ),
        ),
    )[:2]

    assert missing.closure_status is ClosureStatus.GAP
    assert conflict.closure_status is ClosureStatus.CONFLICT


def test_store_adapter_reads_each_plane_once_at_the_same_cut() -> None:
    calls = []

    class Risks:
        def records(self):
            calls.append(("risk", None))
            return [risk_record()]

    class Decisions:
        def records(self):
            calls.append(("decision", None))
            return ()

    class Effects:
        def read_execution_traces(self, *, as_of):
            calls.append(("effect", as_of))
            return ()

    class Outcomes:
        def position_outcome_ids(self, *, as_of):
            calls.append(("outcome", as_of))
            return ()

    class Reviews:
        def reviews(self, *, as_of):
            calls.append(("review", as_of))
            return ()

    manifests = read_join_closure_manifests(
        as_of=BASE,
        risk_store=Risks(),
        decision_journal=Decisions(),
        effect_store=Effects(),
        calibration_store=Outcomes(),
        exit_review_store=Reviews(),
    )

    assert len(manifests) == 1
    assert calls == [
        ("risk", None),
        ("decision", None),
        ("effect", BASE),
        ("outcome", BASE),
        ("review", BASE),
    ]


def test_unsettled_cross_wal_gap_is_pending_until_capture_settles() -> None:
    class Risks:
        def records(self):
            return [_allowed(intent_payload_digest="intent-digest-1")]

    class Decisions:
        def records(self):
            return ()

    class Effects:
        def read_execution_traces(self, *, as_of):
            return ()

    class Captures:
        def result(self, attempt_id, *, as_of):
            assert attempt_id == "risk-attempt-1"
            assert as_of == BASE
            from auto_trade.infra.capture_receipts import CapturePlane
            from auto_trade.learn.capture_completeness import CaptureExpectation
            from types import SimpleNamespace

            expectation = CaptureExpectation(
                attempt_id=attempt_id,
                runtime_id="runtime-1",
                worker="effect",
                worker_sequence=1,
                tick_id="tick-1",
                plane=CapturePlane.EFFECT,
                source_store="runtime.sqlite3",
                scope_key="decision-1",
                expected=1,
                expected_digest="expected-digest",
                opened_at=BASE,
                settle_after=BASE,
            )
            return CaptureResult(
                attempt_id=attempt_id,
                status=CaptureStatus.COMPLETE,
                expected=1,
                written=1,
                duplicate=0,
                conflict=0,
                error=0,
                accounted=1,
                missing=0,
                expectation=expectation,
                receipt=SimpleNamespace(source_key="decision-1"),
            )

    pending = read_join_closure_manifests(
        as_of=BASE,
        risk_store=Risks(),
        decision_journal=Decisions(),
        effect_store=Effects(),
    )
    settled = read_join_closure_manifests(
        as_of=BASE,
        risk_store=Risks(),
        decision_journal=Decisions(),
        effect_store=Effects(),
        capture_manifest=Captures(),
        capture_attempt_ids=("risk-attempt-1",),
    )

    assert pending[0].closure_status is ClosureStatus.PENDING_CROSS_WAL
    assert pending[0].edges[-1].status is EdgeStatus.PENDING
    assert settled[0].closure_status is ClosureStatus.GAP
    assert settled[0].edges[-1].status is EdgeStatus.MISSING


def test_unrelated_complete_capture_cannot_settle_an_execution_gap() -> None:
    class Risks:
        def records(self):
            return [_allowed(intent_payload_digest="intent-digest-1")]

    class Decisions:
        def records(self):
            return ()

    class Effects:
        def read_execution_traces(self, *, as_of):
            return ()

    class Captures:
        def result(self, attempt_id, *, as_of):
            from auto_trade.infra.capture_receipts import CapturePlane
            from auto_trade.learn.capture_completeness import CaptureExpectation
            from types import SimpleNamespace

            expectation = CaptureExpectation(
                attempt_id=attempt_id,
                runtime_id="runtime-1",
                worker="exit-review",
                worker_sequence=1,
                tick_id="tick-1",
                plane=CapturePlane.EXIT_REVIEW,
                source_store="learning.sqlite3",
                scope_key="another-position",
                expected=1,
                expected_digest="expected-digest",
                opened_at=BASE,
                settle_after=BASE,
            )
            return CaptureResult(
                attempt_id=attempt_id,
                status=CaptureStatus.COMPLETE,
                expected=1,
                written=1,
                duplicate=0,
                conflict=0,
                error=0,
                accounted=1,
                missing=0,
                expectation=expectation,
                receipt=SimpleNamespace(source_key="another-position"),
            )

    (manifest,) = read_join_closure_manifests(
        as_of=BASE,
        risk_store=Risks(),
        decision_journal=Decisions(),
        effect_store=Effects(),
        capture_manifest=Captures(),
        capture_attempt_ids=("unrelated",),
    )

    assert manifest.closure_status is ClosureStatus.PENDING_CROSS_WAL
    assert manifest.edges[-1].status is EdgeStatus.PENDING


def test_join_reads_the_complete_manifest_cut_without_caller_attempt_ids() -> None:
    class Risks:
        def records(self):
            return [_allowed(intent_payload_digest="intent-digest-1")]

    class Decisions:
        def records(self):
            return ()

    class Effects:
        def read_execution_traces(self, *, as_of):
            return ()

    class Captures:
        def result(self, attempt_id, *, as_of):
            raise AssertionError("production join must not cherry-pick attempt ids")

        def results(self, *, as_of):
            from auto_trade.infra.capture_receipts import CapturePlane
            from auto_trade.learn.capture_completeness import CaptureExpectation
            from types import SimpleNamespace

            expectation = CaptureExpectation(
                attempt_id="effect-attempt-1",
                runtime_id="runtime-1",
                worker="effect",
                worker_sequence=1,
                tick_id="tick-1",
                plane=CapturePlane.EFFECT,
                source_store="runtime.sqlite3",
                scope_key="decision-1",
                expected=1,
                expected_digest="expected-digest",
                opened_at=BASE,
                settle_after=BASE,
            )
            return (
                CaptureResult(
                    attempt_id=expectation.attempt_id,
                    status=CaptureStatus.COMPLETE,
                    expected=1,
                    written=1,
                    duplicate=0,
                    conflict=0,
                    error=0,
                    accounted=1,
                    missing=0,
                    expectation=expectation,
                    receipt=SimpleNamespace(source_key="decision-1"),
                ),
            )

    (manifest,) = read_join_closure_manifests(
        as_of=BASE,
        risk_store=Risks(),
        decision_journal=Decisions(),
        effect_store=Effects(),
        capture_manifest=Captures(),
    )

    assert manifest.closure_status is ClosureStatus.GAP
    assert manifest.edges[-1].status is EdgeStatus.MISSING


def test_execution_provenance_must_match_actual_approval_and_reservation() -> None:
    record = _allowed(intent_payload_digest="intent-digest-1")
    trace = _trace(
        source_intent_digest="intent-digest-1",
        actual_approval_id="different-approval",
    )

    (manifest,) = build_join_closure_manifests(
        as_of=BASE, risk_records=(record,), execution_traces=(trace,)
    )

    assert manifest.closure_status is ClosureStatus.CONFLICT
    assert any(edge.edge == "approval" and edge.status is EdgeStatus.CONFLICT for edge in manifest.edges)


def test_reservation_contention_closes_allowed_risk_without_a_fake_effect() -> None:
    record = _allowed(intent_payload_digest="intent-digest-1")
    disposition = PostRiskDispositionV1(
        decision_id=record.decision_id,
        intent_id=record.intent_id,
        intent_digest=record.intent_payload_digest,
        approval_id=record.approval_id,
        reservation_id=record.reservation_id,
        action=OrderAction.ENTRY,
        reason="reservation_contention",
        available_at=BASE,
    )

    (manifest,) = build_join_closure_manifests(
        as_of=BASE,
        risk_records=(record,),
        post_risk_dispositions=(disposition,),
    )

    assert manifest.closure_status is ClosureStatus.COMPLETE_NO_EFFECT
    assert manifest.edges[-1].status is EdgeStatus.NOT_APPLICABLE


def test_filled_risk_increase_requires_a_same_position_protective_child() -> None:
    record = _allowed(intent_payload_digest="intent-digest-1")
    trace = _trace(
        source_intent_digest="intent-digest-1",
        fill_event_ids=("fill-1",),
        position_open=True,
    )
    wrong_position_child = _trace(
        client_order_id="protect-wrong-position",
        source_decision_id=None,
        source_intent_id="management-protect",
        source_intent_digest="management-protect-digest",
        source_approval_id="protect-approval",
        source_reservation_id=None,
        actual_approval_id="protect-approval",
        actual_reservation_id=None,
        parent_client_order_id=trace.client_order_id,
        action=OrderAction.PROTECT,
        effect_id="protect-effect",
        position_id="different-position",
    )

    manifests = build_join_closure_manifests(
        as_of=BASE,
        risk_records=(record,),
        execution_traces=(trace, wrong_position_child),
    )
    manifest = next(item for item in manifests if item.root_kind == "risk")

    assert manifest.closure_status is ClosureStatus.GAP
    assert any(
        edge.edge == "protection_children" and edge.status is EdgeStatus.MISSING
        for edge in manifest.edges
    )


def test_partial_reduce_requires_same_decision_same_position_protection() -> None:
    record = manage_record(
        directive_action="reduce",
        directive_quantity=0.5,
        directive_close_position=False,
        directive_residual_quantity=0.5,
        directive_full_close=False,
    )
    reduce_trace = _trace(
        source_decision_id=record.decision_id,
        source_intent_id="management-reduce",
        source_intent_digest="management-reduce-digest",
        source_reservation_id=None,
        actual_reservation_id=None,
        action=OrderAction.REDUCE,
        position_id=record.position_id,
        fill_event_ids=("reduce-fill",),
        position_open=True,
    )
    wrong_position_protect = _trace(
        client_order_id="protect-other-position",
        source_decision_id=record.decision_id,
        source_intent_id="management-protect",
        source_intent_digest="management-protect-digest",
        source_approval_id="protect-approval",
        source_reservation_id=None,
        actual_approval_id="protect-approval",
        actual_reservation_id=None,
        action=OrderAction.PROTECT,
        effect_id="protect-effect",
        position_id="different-position",
    )

    manifests = build_join_closure_manifests(
        as_of=BASE,
        manage_records=(record,),
        execution_traces=(reduce_trace, wrong_position_protect),
    )
    manifest = next(item for item in manifests if item.root_kind == "manage")

    assert manifest.closure_status is ClosureStatus.GAP
    assert any(
        edge.edge == "protection_children" and edge.status is EdgeStatus.MISSING
        for edge in manifest.edges
    )


def test_completed_partial_reduce_joins_exact_multi_parent_protection_topology() -> None:
    topology = (
        ProtectionExpectationV1("entry-a", "protect-a", 0.60),
        ProtectionExpectationV1("entry-b", "protect-b", 0.15),
    )
    record = manage_record(
        directive_action="reduce",
        directive_quantity=0.25,
        directive_close_position=False,
        directive_residual_quantity=0.75,
        directive_full_close=False,
        expected_protection_topology=topology,
    )
    reduce_trace = _trace(
        source_decision_id=record.decision_id,
        source_intent_id="management-reduce",
        source_intent_digest="management-reduce-digest",
        source_reservation_id=None,
        actual_reservation_id=None,
        action=OrderAction.REDUCE,
        position_id=record.position_id,
        fill_event_ids=("reduce-fill",),
        projection_status="filled",
        position_open=True,
    )
    children = tuple(
        _trace(
            client_order_id=item.protective_client_order_id,
            source_decision_id=record.decision_id,
            source_intent_id=f"management-protect-{index}",
            source_intent_digest=f"management-protect-digest-{index}",
            source_approval_id=f"protect-approval-{index}",
            source_reservation_id=None,
            actual_approval_id=f"protect-approval-{index}",
            actual_reservation_id=None,
            parent_client_order_id=item.parent_client_order_id,
            action=OrderAction.PROTECT,
            effect_id=f"protect-effect-{index}",
            position_id=record.position_id,
            projection_status="new",
            requested_quantity=item.protected_quantity,
            state_clock_quality="pit_complete",
        )
        for index, item in enumerate(topology)
    )

    manifest = next(
        item
        for item in build_join_closure_manifests(
            as_of=BASE,
            manage_records=(record,),
            execution_traces=(reduce_trace, *children),
        )
        if item.root_kind == "manage"
    )
    assert any(
        edge.edge == "protection_children" and edge.status is EdgeStatus.PRESENT
        for edge in manifest.edges
    )

    swapped_parent = replace(children[0], parent_client_order_id="entry-b")
    conflict = next(
        item
        for item in build_join_closure_manifests(
            as_of=BASE,
            manage_records=(record,),
            execution_traces=(reduce_trace, swapped_parent, children[1]),
        )
        if item.root_kind == "manage"
    )
    assert conflict.closure_status is ClosureStatus.CONFLICT
    assert any(
        edge.edge == "protection_children" and edge.status is EdgeStatus.CONFLICT
        for edge in conflict.edges
    )


def test_manage_root_rejects_multiple_matching_execution_attempts() -> None:
    record = manage_record(
        directive_action="reduce",
        directive_quantity=0.25,
        directive_close_position=False,
        directive_residual_quantity=0.75,
        directive_full_close=False,
    )
    traces = tuple(
        _trace(
            client_order_id=f"reduce-{index}",
            source_decision_id=record.decision_id,
            source_intent_id=f"management-reduce-{index}",
            source_intent_digest=f"management-reduce-digest-{index}",
            source_reservation_id=None,
            actual_reservation_id=None,
            action=OrderAction.REDUCE,
            position_id=record.position_id,
            fill_event_ids=(f"reduce-fill-{index}",),
            projection_status="filled",
            position_open=True,
            state_clock_quality="pit_complete",
        )
        for index in range(2)
    )

    manifests = tuple(
        item
        for item in build_join_closure_manifests(
            as_of=BASE,
            manage_records=(record,),
            execution_traces=traces,
        )
        if item.root_kind == "manage"
    )
    assert len(manifests) == 1
    assert manifests[0].closure_status is ClosureStatus.CONFLICT
    assert any(
        edge.edge == "effect"
        and edge.status is EdgeStatus.CONFLICT
        and edge.reason == "manage decision produced multiple matching execution attempts"
        for edge in manifests[0].edges
    )


@pytest.mark.parametrize(
    "child_overrides",
    [
        {"state_clock_quality": "legacy_unverified"},
        {"effect_id": None},
        {"actual_approval_id": "different-approval"},
    ],
)
def test_manage_root_rejects_protection_child_without_pit_effect_lineage(
    child_overrides,
) -> None:
    topology = (
        ProtectionExpectationV1("entry-a", "protect-a", 0.75),
    )
    record = manage_record(
        directive_action="reduce",
        directive_quantity=0.25,
        directive_close_position=False,
        directive_residual_quantity=0.75,
        directive_full_close=False,
        expected_protection_topology=topology,
    )
    reduce_trace = _trace(
        source_decision_id=record.decision_id,
        source_intent_id="management-reduce",
        source_intent_digest="management-reduce-digest",
        source_reservation_id=None,
        actual_reservation_id=None,
        action=OrderAction.REDUCE,
        position_id=record.position_id,
        fill_event_ids=("reduce-fill",),
        projection_status="filled",
        position_open=True,
        state_clock_quality="pit_complete",
    )
    child_payload = dict(
        client_order_id="protect-a",
        source_decision_id=record.decision_id,
        source_intent_id="management-protect",
        source_intent_digest="management-protect-digest",
        source_approval_id="protect-approval",
        source_reservation_id=None,
        actual_approval_id="protect-approval",
        actual_reservation_id=None,
        parent_client_order_id="entry-a",
        action=OrderAction.PROTECT,
        effect_id="protect-effect",
        position_id=record.position_id,
        projection_status="new",
        requested_quantity=0.75,
        state_clock_quality="pit_complete",
    )
    child_payload.update(child_overrides)
    child = _trace(**child_payload)

    manifest = next(
        item
        for item in build_join_closure_manifests(
            as_of=BASE,
            manage_records=(record,),
            execution_traces=(reduce_trace, child),
        )
        if item.root_kind == "manage"
    )
    assert manifest.closure_status is ClosureStatus.CONFLICT
    assert any(
        edge.edge == "protection_children" and edge.status is EdgeStatus.CONFLICT
        for edge in manifest.edges
    )


def test_thin_partial_reduce_does_not_require_new_protection_children() -> None:
    record = manage_record(
        directive_action="reduce",
        directive_quantity=0.25,
        directive_close_position=False,
        directive_residual_quantity=0.75,
        directive_full_close=False,
        expected_protection_topology=(
            ProtectionExpectationV1("entry-a", "protect-a", 0.75),
        ),
    )
    reduce_trace = _trace(
        source_decision_id=record.decision_id,
        source_intent_id="management-reduce",
        source_intent_digest="management-reduce-digest",
        source_reservation_id=None,
        actual_reservation_id=None,
        action=OrderAction.REDUCE,
        position_id=record.position_id,
        fill_event_ids=("reduce-partial-fill",),
        projection_status="partially_filled",
        position_open=True,
    )

    manifest = next(
        item
        for item in build_join_closure_manifests(
            as_of=BASE,
            manage_records=(record,),
            execution_traces=(reduce_trace,),
        )
        if item.root_kind == "manage"
    )
    assert not any(edge.edge == "protection_children" for edge in manifest.edges)


def test_manage_execution_position_or_action_mismatch_is_a_conflict() -> None:
    record = manage_record(
        directive_action="reduce",
        directive_quantity=0.5,
        directive_close_position=True,
        directive_residual_quantity=0.0,
        directive_full_close=True,
    )
    wrong_trace = _trace(
        source_decision_id=record.decision_id,
        source_intent_id="management-reduce",
        source_intent_digest="management-reduce-digest",
        source_reservation_id=None,
        actual_reservation_id=None,
        action=OrderAction.PROTECT,
        position_id="different-position",
    )

    manifests = build_join_closure_manifests(
        as_of=BASE,
        manage_records=(record,),
        execution_traces=(wrong_trace,),
    )
    manifest = next(item for item in manifests if item.root_kind == "manage")

    assert manifest.closure_status is ClosureStatus.CONFLICT
    assert manifest.edges[-1].status is EdgeStatus.CONFLICT


def test_orphan_parent_and_child_are_order_independent() -> None:
    parent = _trace(client_order_id="parent-coid")
    child = _trace(
        client_order_id="child-coid",
        source_decision_id=None,
        source_intent_id="management-protect",
        source_intent_digest="management-protect-digest",
        source_approval_id="protect-approval",
        source_reservation_id=None,
        actual_approval_id="protect-approval",
        actual_reservation_id=None,
        parent_client_order_id=parent.client_order_id,
        action=OrderAction.PROTECT,
        effect_id="protect-effect",
    )

    manifests = build_join_closure_manifests(
        as_of=BASE,
        execution_traces=(child, parent),
    )

    assert {item.root_kind for item in manifests} == {
        "protection_child",
        "execution_orphan",
    }
    protection = next(item for item in manifests if item.root_kind == "protection_child")
    assert protection.root_id == parent.client_order_id
    assert protection.client_order_id == child.client_order_id


def test_calibration_outcome_must_exactly_match_the_position_fill_set() -> None:
    trace = _trace(fill_event_ids=("fill-1",), position_open=False)
    matching = CalibrationOutcomeRefV1(
        position_id=trace.position_id,
        source_event_ids=("fill-1",),
        available_at=BASE,
    )
    conflicting = replace(matching, source_event_ids=("different-fill",))

    matching_manifest = build_join_closure_manifests(
        as_of=BASE,
        execution_traces=(trace,),
        calibration_outcomes=(matching,),
    )[0]
    conflicting_manifest = build_join_closure_manifests(
        as_of=BASE,
        execution_traces=(trace,),
        calibration_outcomes=(conflicting,),
    )[0]

    matching_edge = next(
        edge for edge in matching_manifest.edges if edge.edge == "calibration_outcome"
    )
    conflicting_edge = next(
        edge for edge in conflicting_manifest.edges if edge.edge == "calibration_outcome"
    )
    assert matching_edge.status is EdgeStatus.PRESENT
    assert matching_edge.evidence_id == matching.semantic_digest
    assert conflicting_edge.status is EdgeStatus.CONFLICT
    assert conflicting_manifest.closure_status is ClosureStatus.CONFLICT


def test_future_calibration_outcome_is_not_visible_at_an_earlier_cut() -> None:
    trace = _trace(fill_event_ids=("fill-1",), position_open=False)
    future = CalibrationOutcomeRefV1(
        position_id=trace.position_id,
        source_event_ids=("fill-1",),
        available_at=BASE + timedelta(hours=1),
    )

    manifest = build_join_closure_manifests(
        as_of=BASE,
        execution_traces=(trace,),
        calibration_outcomes=(future,),
    )[0]

    outcome_edge = next(
        edge for edge in manifest.edges if edge.edge == "calibration_outcome"
    )
    assert outcome_edge.status is EdgeStatus.PENDING


def test_same_fill_ids_with_different_economics_are_a_conflict() -> None:
    trace = replace(
        _trace(fill_event_ids=("fill-1",), position_open=False),
        fill_economics_refs=(("fill-1", "economics-a", True),),
    )
    outcome = CalibrationOutcomeRefV1(
        position_id=trace.position_id,
        source_event_ids=("fill-1",),
        source_economics_refs=(("fill-1", "economics-b", True),),
        available_at=BASE,
    )

    manifest = build_join_closure_manifests(
        as_of=BASE,
        execution_traces=(trace,),
        calibration_outcomes=(outcome,),
    )[0]

    outcome_edge = next(
        edge for edge in manifest.edges if edge.edge == "calibration_outcome"
    )
    assert outcome_edge.status is EdgeStatus.CONFLICT
    assert manifest.closure_status is ClosureStatus.CONFLICT
