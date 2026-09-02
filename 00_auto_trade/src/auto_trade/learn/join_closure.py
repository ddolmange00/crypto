"""Read-only closure of risk/manage decisions to execution and position outcomes.

This module owns no economic facts.  It joins immutable identities already persisted by the
risk, manage, effect, calibration, and exit-review planes and labels missing edges explicitly.
Mutable effect state is never presented as historical point-in-time truth: until the runtime
tables carry transition clocks, any closure that relies on it is ``LEGACY_UNVERIFIED``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
import hashlib
import json
import math
from typing import Iterable, Optional, Protocol, Tuple

from auto_trade.infra.effect_store import ExecutionTraceV1, PostRiskDispositionV1
from auto_trade.infra.capture_receipts import CapturePlane
from auto_trade.execute.models import OrderKind
from auto_trade.learn.calibration import CalibrationOutcomeRefV1
from auto_trade.learn.capture_completeness import CaptureResult, CaptureStatus
from auto_trade.learn.exit_review import ExitReviewRecord
from auto_trade.learn.risk_decisions import RiskDecisionRecord, RiskVerdict
from auto_trade.manage.journal import ManageDecisionRecord, decision_record_digest


class EdgeStatus(str, Enum):
    PRESENT = "present"
    NOT_APPLICABLE = "not_applicable"
    PENDING = "pending"
    MISSING = "missing"
    CONFLICT = "conflict"
    LEGACY_UNVERIFIED = "legacy_unverified"


class ClosureStatus(str, Enum):
    COMPLETE_NO_EFFECT = "complete_no_effect"
    COMPLETE_NO_FILL = "complete_no_fill"
    POSITION_OPEN = "position_open"
    POSITION_CLOSED = "position_closed"
    GAP = "gap"
    PENDING_CROSS_WAL = "pending_cross_wal"
    CONFLICT = "conflict"
    LEGACY_UNVERIFIED = "legacy_unverified"


@dataclass(frozen=True)
class JoinEdgeV1:
    edge: str
    status: EdgeStatus
    evidence_id: Optional[str] = None
    reason: Optional[str] = None


@dataclass(frozen=True)
class JoinClosureManifestV1:
    """One versioned root-to-outcome closure result; facts remain in their source stores."""

    as_of: datetime
    root_kind: str
    root_id: str
    root_digest: Optional[str]
    source_decision_id: Optional[str]
    client_order_id: Optional[str]
    position_id: Optional[str]
    fill_event_ids: Tuple[str, ...]
    edges: Tuple[JoinEdgeV1, ...]
    closure_status: ClosureStatus
    schema_version: int = 1

    def __post_init__(self) -> None:
        if self.as_of.tzinfo is None or self.as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        if not self.root_kind.strip() or not self.root_id.strip():
            raise ValueError("join root identity is required")
        names = tuple(edge.edge for edge in self.edges)
        if len(names) != len(set(names)):
            raise ValueError("join edges must be unique")

    @property
    def semantic_digest(self) -> str:
        payload = {
            "schema_version": self.schema_version,
            "root_kind": self.root_kind,
            "root_id": self.root_id,
            "root_digest": self.root_digest,
            "source_decision_id": self.source_decision_id,
            "client_order_id": self.client_order_id,
            "position_id": self.position_id,
            "fill_event_ids": list(self.fill_event_ids),
            "edges": [
                {
                    "edge": edge.edge,
                    "status": edge.status.value,
                    "evidence_id": edge.evidence_id,
                    "reason": edge.reason,
                }
                for edge in self.edges
            ],
            "closure_status": self.closure_status.value,
        }
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        return hashlib.sha256(encoded).hexdigest()


class RiskDecisionReader(Protocol):
    def records(self) -> list[RiskDecisionRecord]: ...


class ManageDecisionReader(Protocol):
    def records(self) -> Tuple[ManageDecisionRecord, ...]: ...


class ExecutionTraceReader(Protocol):
    def read_execution_traces(self, *, as_of: datetime) -> tuple[ExecutionTraceV1, ...]: ...

    def read_post_risk_dispositions(
        self, *, as_of: datetime
    ) -> tuple[PostRiskDispositionV1, ...]: ...


class CalibrationOutcomeReader(Protocol):
    def position_outcomes(
        self, *, as_of: datetime
    ) -> tuple[CalibrationOutcomeRefV1, ...]: ...

    def position_outcome_ids(self, *, as_of: datetime) -> tuple[str, ...]: ...


class ExitReviewReader(Protocol):
    def reviews(self, *, as_of: datetime) -> Tuple[ExitReviewRecord, ...]: ...


class CaptureManifestReader(Protocol):
    def result(self, attempt_id: str, *, as_of: datetime) -> Optional[CaptureResult]: ...

    def results(self, *, as_of: datetime) -> Tuple[CaptureResult, ...]: ...


def _edge(
    name: str,
    status: EdgeStatus,
    evidence_id: Optional[str] = None,
    reason: Optional[str] = None,
) -> JoinEdgeV1:
    return JoinEdgeV1(name, status, evidence_id, reason)


def _id_set_digest(values: Iterable[str]) -> str:
    encoded = json.dumps(
        sorted(str(value) for value in values),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _executable_manage(record: ManageDecisionRecord) -> bool:
    # ADD is a 06 risk root and must never be duplicated as a risk-N/A manage root.
    return record.directive_action is not None


def _trace_matches_risk_identity(
    trace: ExecutionTraceV1, record: RiskDecisionRecord
) -> bool:
    return (
        trace.source_decision_id == record.decision_id
        and trace.source_intent_id == record.intent_id
        and trace.source_intent_digest == record.intent_payload_digest
    )


def _trace_matches_allowed_risk(
    trace: ExecutionTraceV1, record: RiskDecisionRecord
) -> bool:
    return (
        _trace_matches_risk_identity(trace, record)
        and trace.source_approval_id == record.approval_id
        and trace.source_reservation_id == record.reservation_id
    )


def _execution_edges(
    trace: ExecutionTraceV1,
    *,
    outcome: Optional[CalibrationOutcomeRefV1],
    legacy_outcome_present: bool,
    outcome_source_conflict: bool,
    review: Optional[ExitReviewRecord],
    review_source_conflict: bool,
    risk_required: bool,
) -> tuple[Tuple[JoinEdgeV1, ...], ClosureStatus]:
    approval_conflict = (
        trace.actual_approval_id is None
        or trace.source_approval_id is None
        or trace.actual_approval_id != trace.source_approval_id
    )
    if risk_required:
        reservation_conflict = (
            trace.actual_reservation_id is None
            or trace.source_reservation_id is None
            or trace.actual_reservation_id != trace.source_reservation_id
        )
    else:
        # Risk-reducing management approvals deliberately own no 06 reservation.  The synthetic
        # reservation carried in compatibility payloads is provenance only, never a real edge.
        reservation_conflict = trace.actual_reservation_id is not None
    edges = [
        _edge(
            "approval",
            EdgeStatus.CONFLICT if approval_conflict else EdgeStatus.PRESENT,
            trace.actual_approval_id,
            "stored provenance differs from effect approval" if approval_conflict else None,
        ),
        _edge(
            "reservation",
            (
                EdgeStatus.CONFLICT
                if reservation_conflict
                else (EdgeStatus.PRESENT if risk_required else EdgeStatus.NOT_APPLICABLE)
            ),
            trace.actual_reservation_id if risk_required else None,
            "stored provenance differs from actual reservation"
            if reservation_conflict
            else None,
        ),
        _edge(
            "effect",
            EdgeStatus.PRESENT if trace.effect_id is not None else EdgeStatus.CONFLICT,
            trace.effect_id,
            None if trace.effect_id is not None else "execution facts have no effect row",
        ),
        _edge("client_order", EdgeStatus.PRESENT, trace.client_order_id),
    ]
    if trace.fill_event_ids:
        edges.append(_edge("fills", EdgeStatus.PRESENT, trace.fill_event_ids[0]))
        edges.append(
            _edge(
                "position",
                EdgeStatus.PRESENT,
                trace.position_id,
                "open" if trace.position_open else "closed_or_absent_current_row",
            )
        )
    else:
        edges.append(_edge("fills", EdgeStatus.PENDING, reason="no fill observed by as_of"))
        edges.append(_edge("position", EdgeStatus.PENDING, trace.position_id))
    outcome_conflict = bool(outcome is not None and outcome_source_conflict)
    outcome_present = outcome is not None or legacy_outcome_present
    edges.append(
        _edge(
            "calibration_outcome",
            (
                EdgeStatus.CONFLICT
                if outcome_conflict
                else (EdgeStatus.PRESENT if outcome_present else EdgeStatus.PENDING)
            ),
            (
                outcome.semantic_digest
                if outcome is not None
                else (trace.position_id if legacy_outcome_present else None)
            ),
            (
                "calibration source_event_ids differ from the complete position fill set"
                if outcome_conflict
                else None
            ),
        )
    )
    review_legacy = review is not None and (
        not review.source_fill_economics_refs
        or review.source_decision_record_digest is None
        or review.review_code_digest is None
        or review.review_config_digest is None
        or (
            bool(review.kill_episode_count)
            and not review.kill_episode_source_refs
        )
    )
    edges.append(
        _edge(
            "exit_review",
            (
                EdgeStatus.CONFLICT
                if review_source_conflict
                else (
                    EdgeStatus.LEGACY_UNVERIFIED
                    if review_legacy
                    else (EdgeStatus.PRESENT if review is not None else EdgeStatus.PENDING)
                )
            ),
            (
                review.source_fill_economics_digest or review.source_fill_digest
                if review is not None and review.source_fill_digest is not None
                else (trace.position_id if review is not None else None)
            ),
            (
                "exit-review source fills differ from the complete position fill set"
                if review_source_conflict
                else (
                    "legacy review lacks exact content/code/config provenance"
                    if review_legacy
                    else None
                )
            ),
        )
    )
    if (
        approval_conflict
        or reservation_conflict
        or trace.effect_id is None
        or outcome_conflict
        or review_source_conflict
    ):
        return tuple(edges), ClosureStatus.CONFLICT
    # Approval/outbox/projection rows expose current state but not every transition clock.  Even a
    # fully joined current row must therefore refuse a historical-PIT completion claim.
    if trace.state_clock_quality != "pit_complete":
        edges.append(
            _edge(
                "effect_state_clock",
                EdgeStatus.LEGACY_UNVERIFIED,
                reason=trace.state_clock_quality,
            )
        )
        return tuple(edges), ClosureStatus.LEGACY_UNVERIFIED
    if trace.fill_event_ids:
        return (
            tuple(edges),
            ClosureStatus.POSITION_OPEN if trace.position_open else ClosureStatus.POSITION_CLOSED,
        )
    return tuple(edges), ClosureStatus.COMPLETE_NO_FILL


def _require_protection_children(
    edges: Tuple[JoinEdgeV1, ...],
    status: ClosureStatus,
    *,
    expected: bool,
    expected_topology: Optional[tuple[tuple[str, str, float], ...]],
    children: tuple[ExecutionTraceV1, ...],
) -> tuple[Tuple[JoinEdgeV1, ...], ClosureStatus]:
    if not expected:
        return edges + (_edge("protection_children", EdgeStatus.NOT_APPLICABLE),), status
    if expected_topology is None:
        if not children:
            return (
                edges
                + (_edge("protection_children", EdgeStatus.MISSING,
                         reason="residual position has no protective child"),),
                ClosureStatus.GAP,
            )
        valid_children = all(
            child.action.value == "protect"
            and child.order_kind is OrderKind.STOP_MARKET
            and child.requested_quantity > 0
            and child.projection_status in {"new", "partially_filled"}
            for child in children
        )
        return (
            edges
            + (
                _edge(
                    "protection_children",
                    EdgeStatus.LEGACY_UNVERIFIED if valid_children else EdgeStatus.CONFLICT,
                    reason=(
                        "manage record lacks an authoritative parent/quantity topology"
                        if valid_children
                        else "manage protection children are not live typed PROTECT orders"
                    ),
                ),
            ),
            ClosureStatus.LEGACY_UNVERIFIED if valid_children else ClosureStatus.CONFLICT,
        )
    if not expected_topology:
        return (
            edges
            + (
                _edge(
                    "protection_children",
                    EdgeStatus.CONFLICT if children else EdgeStatus.MISSING,
                    reason=(
                        "protective children exist without a parent projection"
                        if children
                        else "open funded parent has no protective child"
                    ),
                ),
            ),
            ClosureStatus.CONFLICT if children else ClosureStatus.GAP,
        )
    expected_map = {
        child_id: (parent_id, quantity)
        for parent_id, child_id, quantity in expected_topology
    }
    expected_parent_ids = tuple(parent_id for parent_id, _, _ in expected_topology)
    invalid_expected = (
        len(expected_map) != len(expected_topology)
        or len(expected_parent_ids) != len(set(expected_parent_ids))
        or any(
            not math.isfinite(quantity) or quantity <= 0
            for _, quantity in expected_map.values()
        )
    )
    child_map = {child.client_order_id: child for child in children}
    # One funded parent owns exactly one live protective order.  Replaced/canceled children are
    # excluded by the caller; a second live or merely PREPARED child is an integrity conflict.
    exact = (
        not invalid_expected
        and len(child_map) == len(children)
        and set(child_map) == set(expected_map)
    )
    if exact:
        exact = all(
            child.action.value == "protect"
            and child.order_kind is OrderKind.STOP_MARKET
            and child.parent_client_order_id == expected_map[client_order_id][0]
            and abs(child.requested_quantity - expected_map[client_order_id][1]) <= 1e-9
            and child.projection_status in {"new", "partially_filled"}
            and child.source_approval_id is not None
            and child.actual_approval_id == child.source_approval_id
            and child.actual_reservation_id is None
            and child.effect_id is not None
            and child.state_clock_quality == "pit_complete"
            for client_order_id, child in child_map.items()
        )
    if exact:
        topology = tuple(
            sorted(
                (parent_id, child_id, quantity)
                for child_id, (parent_id, quantity) in expected_map.items()
            )
        )
        topology_digest = hashlib.sha256(
            json.dumps(topology, separators=(",", ":")).encode()
        ).hexdigest()
        return (
            edges
            + (
                _edge(
                    "protection_children",
                    EdgeStatus.PRESENT,
                    topology_digest,
                    f"count={len(topology)};quantity={math.fsum(value[1] for value in expected_map.values()):.12g}",
                ),
            ),
            status,
        )
    return (
        edges
        + (
            _edge(
                "protection_children",
                EdgeStatus.CONFLICT if children or invalid_expected else EdgeStatus.MISSING,
                reason=(
                    "active protection topology differs from the parent projection"
                    if children or invalid_expected
                    else "open funded parent has no protective child"
                ),
            ),
        ),
        (
            ClosureStatus.CONFLICT
            if children or invalid_expected or status is ClosureStatus.CONFLICT
            else ClosureStatus.GAP
        ),
    )


def build_join_closure_manifests(
    *,
    as_of: datetime,
    risk_records: Iterable[RiskDecisionRecord] = (),
    manage_records: Iterable[ManageDecisionRecord] = (),
    execution_traces: Iterable[ExecutionTraceV1] = (),
    post_risk_dispositions: Iterable[PostRiskDispositionV1] = (),
    calibration_outcomes: Iterable[CalibrationOutcomeRefV1] = (),
    calibration_position_ids: Iterable[str] = (),
    exit_reviews: Iterable[ExitReviewRecord] = (),
) -> Tuple[JoinClosureManifestV1, ...]:
    """Union-root join that preserves risk-only and effect-only orphans.

    The caller obtains each source with that source's own PIT reader.  This pure join filters the
    durable risk/manage/review clocks again and never re-reads live state during replay.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    risks = tuple(record for record in risk_records if record.available_at <= as_of)
    manages = tuple(record for record in manage_records if record.available_at <= as_of)
    traces = tuple(execution_traces)
    trace_ids = frozenset(item.client_order_id for item in traces)
    fill_ids_by_position: dict[str, frozenset[str]] = {}
    fill_economics_by_position: dict[
        str, tuple[tuple[str, str, bool], ...]
    ] = {}
    for trace in traces:
        fill_ids_by_position[trace.position_id] = frozenset(
            set(fill_ids_by_position.get(trace.position_id, frozenset()))
            | set(trace.fill_event_ids)
        )
        fill_economics_by_position[trace.position_id] = tuple(sorted({
            *fill_economics_by_position.get(trace.position_id, ()),
            *trace.fill_economics_refs,
        }))
    dispositions = tuple(
        item for item in post_risk_dispositions if item.available_at <= as_of
    )
    outcome_rows = tuple(
        outcome for outcome in calibration_outcomes if outcome.available_at <= as_of
    )
    outcome_by_position = {item.position_id: item for item in outcome_rows}
    if len(outcome_by_position) != len(outcome_rows):
        raise ValueError("calibration outcomes must be unique by position_id")
    outcome_conflicts = {
        position_id: (
            tuple(outcome.source_economics_refs)
            != fill_economics_by_position.get(position_id, ())
            if outcome.source_economics_refs
            else frozenset(outcome.source_event_ids)
            != fill_ids_by_position.get(position_id, frozenset())
        )
        for position_id, outcome in outcome_by_position.items()
    }
    legacy_outcome_ids = frozenset(str(value) for value in calibration_position_ids)
    review_rows = tuple(record for record in exit_reviews if record.reviewed_at <= as_of)
    review_by_position = {record.position_id: record for record in review_rows}
    if len(review_by_position) != len(review_rows):
        raise ValueError("exit reviews must be unique by position_id")
    review_conflicts = {
        position_id: bool(review.source_fill_digest)
        and (
            frozenset(review.source_fill_event_ids)
            != fill_ids_by_position.get(position_id, frozenset())
            or review.source_fill_digest
            != _id_set_digest(fill_ids_by_position.get(position_id, frozenset()))
            or (
                bool(review.source_fill_economics_refs)
                and tuple(review.source_fill_economics_refs)
                != fill_economics_by_position.get(position_id, ())
            )
        )
        for position_id, review in review_by_position.items()
    }
    consumed_orders: set[str] = set()
    results: list[JoinClosureManifestV1] = []

    for record in risks:
        identity_matches = tuple(
            trace for trace in traces if _trace_matches_risk_identity(trace, record)
        )
        if record.verdict in (RiskVerdict.DENY, RiskVerdict.NO_INPUTS):
            conflict = bool(identity_matches)
            results.append(
                JoinClosureManifestV1(
                    as_of=as_of,
                    root_kind="risk",
                    root_id=record.row_digest,
                    root_digest=record.row_digest,
                    source_decision_id=record.decision_id,
                    client_order_id=(
                        identity_matches[0].client_order_id if identity_matches else None
                    ),
                    position_id=record.position_id,
                    fill_event_ids=(
                        identity_matches[0].fill_event_ids if identity_matches else ()
                    ),
                    edges=(
                        _edge("risk", EdgeStatus.PRESENT, record.row_digest),
                        _edge(
                            "effect",
                            EdgeStatus.CONFLICT if conflict else EdgeStatus.NOT_APPLICABLE,
                            identity_matches[0].effect_id if identity_matches else None,
                            "refused risk verdict produced an effect" if conflict else None,
                        ),
                    ),
                    closure_status=(
                        ClosureStatus.CONFLICT if conflict else ClosureStatus.COMPLETE_NO_EFFECT
                    ),
                )
            )
            consumed_orders.update(trace.client_order_id for trace in identity_matches)
            continue
        matches = tuple(
            trace for trace in identity_matches if _trace_matches_allowed_risk(trace, record)
        )
        matching_dispositions = tuple(
            item
            for item in dispositions
            if item.decision_id == record.decision_id
            and item.intent_id == record.intent_id
            and item.intent_digest == record.intent_payload_digest
            and item.approval_id == record.approval_id
            and item.reservation_id == record.reservation_id
        )
        if not matches and matching_dispositions:
            conflict = (
                len(matching_dispositions) != 1
                or matching_dispositions[0].reason != "reservation_contention"
            )
            item = matching_dispositions[0]
            results.append(
                JoinClosureManifestV1(
                    as_of=as_of,
                    root_kind="risk",
                    root_id=record.row_digest,
                    root_digest=record.row_digest,
                    source_decision_id=record.decision_id,
                    client_order_id=None,
                    position_id=record.position_id,
                    fill_event_ids=(),
                    edges=(
                        _edge("risk", EdgeStatus.PRESENT, record.row_digest),
                        _edge(
                            "post_risk_disposition",
                            EdgeStatus.CONFLICT if conflict else EdgeStatus.PRESENT,
                            item.semantic_digest,
                            item.reason,
                        ),
                        _edge("effect", EdgeStatus.NOT_APPLICABLE),
                    ),
                    closure_status=(
                        ClosureStatus.CONFLICT
                        if conflict
                        else ClosureStatus.COMPLETE_NO_EFFECT
                    ),
                )
            )
            continue
        if len(matches) != 1:
            identity_conflict = bool(identity_matches) and not matches
            status = (
                ClosureStatus.CONFLICT
                if len(matches) > 1 or identity_conflict
                else ClosureStatus.GAP
            )
            results.append(
                JoinClosureManifestV1(
                    as_of=as_of,
                    root_kind="risk",
                    root_id=record.row_digest,
                    root_digest=record.row_digest,
                    source_decision_id=record.decision_id,
                    client_order_id=None,
                    position_id=record.position_id,
                    fill_event_ids=(),
                    edges=(
                        _edge("risk", EdgeStatus.PRESENT, record.row_digest),
                        _edge(
                            "effect",
                            EdgeStatus.CONFLICT
                            if len(matches) > 1 or identity_conflict
                            else EdgeStatus.MISSING,
                            reason=(
                                "execution identity exists but approval/reservation provenance differs"
                                if identity_conflict
                                else "allowed risk verdict must join exactly one execution attempt"
                            ),
                        ),
                    ),
                    closure_status=status,
                )
            )
            consumed_orders.update(trace.client_order_id for trace in matches)
            continue
        trace = matches[0]
        consumed_orders.add(trace.client_order_id)
        execution_edges, status = _execution_edges(
            trace,
            outcome=outcome_by_position.get(trace.position_id),
            legacy_outcome_present=trace.position_id in legacy_outcome_ids,
            outcome_source_conflict=outcome_conflicts.get(trace.position_id, False),
            review=review_by_position.get(trace.position_id),
            review_source_conflict=review_conflicts.get(trace.position_id, False),
            risk_required=True,
        )
        execution_edges, status = _require_protection_children(
            execution_edges,
            status,
            expected=bool(trace.fill_event_ids) and trace.position_open,
            expected_topology=tuple(
                (trace.client_order_id, child_id, quantity)
                for child_id, quantity in trace.active_protection_quantities
            ),
            children=tuple(
                item
                for item in traces
                if item.parent_client_order_id == trace.client_order_id
                and item.position_id == trace.position_id
                and item.action.value == "protect"
                and item.order_kind is OrderKind.STOP_MARKET
                and item.projection_status in {"new", "partially_filled"}
            ),
        )
        results.append(
            JoinClosureManifestV1(
                as_of=as_of,
                root_kind="risk",
                root_id=record.row_digest,
                root_digest=record.row_digest,
                source_decision_id=record.decision_id,
                client_order_id=trace.client_order_id,
                position_id=trace.position_id,
                fill_event_ids=trace.fill_event_ids,
                edges=(_edge("risk", EdgeStatus.PRESENT, record.row_digest),)
                + execution_edges,
                closure_status=status,
            )
        )

    for record in manages:
        if not _executable_manage(record):
            continue
        decision_matches = tuple(
            trace for trace in traces if trace.source_decision_id == record.decision_id
        )
        matches = tuple(
            trace
            for trace in decision_matches
            if trace.position_id == record.position_id
            and trace.action.value == record.directive_action
        )
        if len(matches) != 1:
            conflict = bool(decision_matches)
            duplicate = len(matches) > 1
            results.append(
                JoinClosureManifestV1(
                    as_of=as_of,
                    root_kind="manage",
                    root_id=record.decision_id,
                    root_digest=decision_record_digest(record),
                    source_decision_id=record.decision_id,
                    client_order_id=None,
                    position_id=record.position_id,
                    fill_event_ids=(),
                    edges=(
                        _edge("manage_decision", EdgeStatus.PRESENT, record.decision_id),
                        _edge(
                            "effect",
                            EdgeStatus.CONFLICT if conflict else EdgeStatus.MISSING,
                            reason=(
                                "manage decision produced multiple matching execution attempts"
                                if duplicate
                                else (
                                    "manage execution position/action differs from durable decision"
                                    if conflict
                                    else "executable manage decision has no execution attempt"
                                )
                            ),
                        ),
                    ),
                    closure_status=ClosureStatus.CONFLICT if conflict else ClosureStatus.GAP,
                )
            )
            consumed_orders.update(trace.client_order_id for trace in matches)
            continue
        for trace in matches:
            consumed_orders.add(trace.client_order_id)
            execution_edges, status = _execution_edges(
                trace,
                outcome=outcome_by_position.get(trace.position_id),
                legacy_outcome_present=trace.position_id in legacy_outcome_ids,
                outcome_source_conflict=outcome_conflicts.get(trace.position_id, False),
                review=review_by_position.get(trace.position_id),
                review_source_conflict=review_conflicts.get(trace.position_id, False),
                risk_required=False,
            )
            if (
                trace.action.value == "reduce"
                and trace.fill_event_ids
                and trace.projection_status != "partially_filled"
                and trace.position_open
            ):
                execution_edges, status = _require_protection_children(
                    execution_edges,
                    status,
                    expected=True,
                    expected_topology=(
                        None
                        if record.expected_protection_topology is None
                        else tuple(
                            (
                                item.parent_client_order_id,
                                item.protective_client_order_id,
                                item.protected_quantity,
                            )
                            for item in record.expected_protection_topology
                        )
                    ),
                    children=tuple(
                        item
                        for item in decision_matches
                        if item.action.value == "protect"
                        and item.position_id == trace.position_id
                    ),
                )
            results.append(
                JoinClosureManifestV1(
                    as_of=as_of,
                    root_kind="manage",
                    root_id=record.decision_id,
                    root_digest=decision_record_digest(record),
                    source_decision_id=record.decision_id,
                    client_order_id=trace.client_order_id,
                    position_id=trace.position_id,
                    fill_event_ids=trace.fill_event_ids,
                    edges=(
                        _edge("manage_decision", EdgeStatus.PRESENT, record.decision_id),
                        _edge("risk", EdgeStatus.NOT_APPLICABLE),
                    )
                    + execution_edges,
                    closure_status=status,
                )
            )

    for trace in traces:
        if trace.client_order_id in consumed_orders:
            continue
        if (
            trace.action.value == "protect"
            and
            trace.parent_client_order_id is not None
            and trace.parent_client_order_id in trace_ids
        ):
            execution_edges, status = _execution_edges(
                trace,
                outcome=outcome_by_position.get(trace.position_id),
                legacy_outcome_present=trace.position_id in legacy_outcome_ids,
                outcome_source_conflict=outcome_conflicts.get(trace.position_id, False),
                review=review_by_position.get(trace.position_id),
                review_source_conflict=review_conflicts.get(trace.position_id, False),
                risk_required=False,
            )
            results.append(
                JoinClosureManifestV1(
                    as_of=as_of,
                    root_kind="protection_child",
                    root_id=trace.parent_client_order_id,
                    root_digest=None,
                    source_decision_id=trace.source_decision_id,
                    client_order_id=trace.client_order_id,
                    position_id=trace.position_id,
                    fill_event_ids=trace.fill_event_ids,
                    edges=(
                        _edge(
                            "parent_client_order",
                            EdgeStatus.PRESENT,
                            trace.parent_client_order_id,
                        ),
                    )
                    + execution_edges,
                    closure_status=status,
                )
            )
            consumed_orders.add(trace.client_order_id)
            continue
        execution_edges, execution_status = _execution_edges(
            trace,
            outcome=outcome_by_position.get(trace.position_id),
            legacy_outcome_present=trace.position_id in legacy_outcome_ids,
            outcome_source_conflict=outcome_conflicts.get(trace.position_id, False),
            review=review_by_position.get(trace.position_id),
            review_source_conflict=review_conflicts.get(trace.position_id, False),
            risk_required=trace.action.value in {"entry", "add"},
        )
        results.append(
            JoinClosureManifestV1(
                as_of=as_of,
                root_kind="execution_orphan",
                root_id=trace.client_order_id,
                root_digest=None,
                source_decision_id=trace.source_decision_id,
                client_order_id=trace.client_order_id,
                position_id=trace.position_id,
                fill_event_ids=trace.fill_event_ids,
                edges=(
                    _edge(
                        "decision_or_risk_root",
                        EdgeStatus.MISSING,
                        reason="execution provenance has no matching supplied durable root",
                    ),
                ) + execution_edges,
                closure_status=(
                    ClosureStatus.CONFLICT
                    if execution_status is ClosureStatus.CONFLICT
                    else ClosureStatus.GAP
                ),
            )
        )
    return tuple(results)


def read_join_closure_manifests(
    *,
    as_of: datetime,
    risk_store: RiskDecisionReader,
    decision_journal: ManageDecisionReader,
    effect_store: ExecutionTraceReader,
    calibration_store: Optional[CalibrationOutcomeReader] = None,
    exit_review_store: Optional[ExitReviewReader] = None,
    capture_manifest: Optional[CaptureManifestReader] = None,
    capture_attempt_ids: Iterable[str] = (),
) -> Tuple[JoinClosureManifestV1, ...]:
    """Offline source-store adapter; every source is read once at the caller's cut.

    Cross-WAL atomicity is deliberately not asserted. CaptureCompleteness accounts for each source
    write, while this adapter uses their durable availability clocks and leaves runtime mutable state
    as ``LEGACY_UNVERIFIED``.
    """
    manifests = build_join_closure_manifests(
        as_of=as_of,
        risk_records=tuple(risk_store.records()),
        manage_records=tuple(decision_journal.records()),
        execution_traces=tuple(effect_store.read_execution_traces(as_of=as_of)),
        post_risk_dispositions=(
            tuple(effect_store.read_post_risk_dispositions(as_of=as_of))
            if hasattr(effect_store, "read_post_risk_dispositions")
            else ()
        ),
        calibration_outcomes=(
            ()
            if calibration_store is None
            else (
                calibration_store.position_outcomes(as_of=as_of)
                if hasattr(calibration_store, "position_outcomes")
                else ()
            )
        ),
        calibration_position_ids=(
            ()
            if calibration_store is None
            or hasattr(calibration_store, "position_outcomes")
            else calibration_store.position_outcome_ids(as_of=as_of)
        ),
        exit_reviews=(
            ()
            if exit_review_store is None
            else tuple(exit_review_store.reviews(as_of=as_of))
        ),
    )
    attempt_ids = tuple(str(value).strip() for value in capture_attempt_ids)
    if any(not value for value in attempt_ids) or len(attempt_ids) != len(set(attempt_ids)):
        raise ValueError("capture_attempt_ids must be non-empty and unique")
    if capture_manifest is None:
        capture_results = ()
    elif hasattr(capture_manifest, "results"):
        # Production path: consume the manifest's complete visible cut.  Correctness must not
        # depend on a caller remembering or cherry-picking attempt ids.
        capture_results = tuple(capture_manifest.results(as_of=as_of))
    else:
        # Narrow compatibility seam for existing adapters/tests.  New operational callers expose
        # ``results(as_of=...)`` and therefore cannot settle a GAP with an arbitrary subset.
        capture_results = tuple(
            capture_manifest.result(value, as_of=as_of) for value in attempt_ids
        )
    edge_planes = {
        "risk": CapturePlane.RISK_DECISION,
        "manage_decision": CapturePlane.MANAGE_DECISION,
        "approval": CapturePlane.EFFECT,
        "reservation": CapturePlane.EFFECT,
        "effect": CapturePlane.EFFECT,
        "execution": CapturePlane.EFFECT,
        "execution_projection": CapturePlane.EFFECT,
        "protection_children": CapturePlane.EFFECT,
        "fills": CapturePlane.FILL,
        "calibration_outcome": CapturePlane.OUTCOME,
        "exit_review": CapturePlane.EXIT_REVIEW,
    }

    def capture_proves(manifest: JoinClosureManifestV1) -> bool:
        required = {
            edge_planes[edge.edge]
            for edge in manifest.edges
            if edge.status is EdgeStatus.MISSING and edge.edge in edge_planes
        }
        if not required:
            return True
        scopes = {
            value
            for value in (
                manifest.root_id,
                manifest.source_decision_id,
                manifest.client_order_id,
                manifest.position_id,
                *manifest.fill_event_ids,
            )
            if value
        }
        proven = set()
        for result in capture_results:
            if (
                result is None
                or result.status is not CaptureStatus.COMPLETE
                or result.expectation is None
                or result.receipt is None
                or result.expectation.scope_key not in scopes
                or result.receipt.source_key != result.expectation.scope_key
            ):
                continue
            proven.add(result.expectation.plane)
        return required.issubset(proven)

    # These stores commit independently.  Before the capture manifest proves that the cut settled,
    # a missing cross-WAL edge is a publication race, not a final orphan/gap.
    return tuple(
        replace(
            manifest,
            edges=tuple(
                replace(
                    edge,
                    status=EdgeStatus.PENDING,
                    reason="cross-WAL cut is not settled",
                )
                if edge.status is EdgeStatus.MISSING
                else edge
                for edge in manifest.edges
            ),
            closure_status=ClosureStatus.PENDING_CROSS_WAL,
        )
        if manifest.closure_status is ClosureStatus.GAP and not capture_proves(manifest)
        else manifest
        for manifest in manifests
    )


__all__ = [
    "ClosureStatus",
    "EdgeStatus",
    "JoinClosureManifestV1",
    "JoinEdgeV1",
    "build_join_closure_manifests",
    "read_join_closure_manifests",
]
