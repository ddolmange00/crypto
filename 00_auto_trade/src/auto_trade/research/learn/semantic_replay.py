"""Fail-closed semantic replay for stored management contexts.

The replay consumes only a journal parent and its atomically stored context.  It never consults a
market/data/config store. Schema-v3 re-runs the pure classifier/reducer pipeline and its typed
playbook overlay. Schema-v2 retains the narrower resolver-projection contract.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import Optional, Tuple

from auto_trade.position.evaluations import (
    compose_producer_facts,
    evaluation_input_digest,
    manage_semantic_code_digest,
    replay_payload_value,
)
from auto_trade.position.llm import LLMClampReplayV1, clamp_management_proposal
from auto_trade.position.journal import DecisionContextSnapshotV1, ManageDecisionRecord
from auto_trade.position.models import ManageMode, Situation, SituationFact
from auto_trade.position.priority import (
    is_manual_only_suppressed,
    resolve_manage_action,
    suppress_manual_only_decision,
)
from auto_trade.position.playbook import overlay_playbook
from auto_trade.position.service import run_manage_tick


class SemanticReplayStatus(str, Enum):
    PARITY = "parity"
    DIVERGED = "diverged"
    UNSUPPORTED = "unsupported"
    CORRUPT = "corrupt"


class SemanticReplayScope(str, Enum):
    RESOLVER_PROJECTION = "resolver_projection"
    FULL_PIPELINE = "full_pipeline"
    ADVISORY_SIDECAR = "advisory_sidecar"


EXPECTED_PRODUCER_VERSIONS = {
    "manage.hard": "hard.v1",
    "manage.soft": "soft.v1",
    "manage.signal_exit": "signal_exit.v2",
    "manage.disqualifier": "disqualifier.v3",
    "manage.adverse_flow": "adverse_flow.v2",
    "manage.reversal_categories": "reversal_categories.v1",
    "manage.reversal": "reversal.v2",
    "manage.profit_barrier": "profit_barrier.v2",
    "manage.judgment_zone": "judgment_zone.v2",
    "manage.add": "add.v2",
    "manage.secondary": "secondary.v2",
    "manage.scale_in_invalidation": "scale_in_invalidation.v2",
    "manage.lifecycle": "lifecycle.v1",
    "manage.outlook": "outlook.v1",
    "manage.resolver": "resolver.v1",
}


@dataclass(frozen=True)
class SemanticReplayResult:
    decision_id: str
    status: SemanticReplayStatus
    divergences: Tuple[str, ...] = ()
    reason: Optional[str] = None
    scope: SemanticReplayScope = SemanticReplayScope.RESOLVER_PROJECTION


def replay_manage_decision(
    record: ManageDecisionRecord,
    context: Optional[DecisionContextSnapshotV1],
) -> SemanticReplayResult:
    """Re-run the versioned resolver from stored facts and exact stored resolver inputs."""
    if context is None:
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.UNSUPPORTED,
            reason="decision_context_missing",
        )
    if context.decision_id != record.decision_id:
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.CORRUPT,
            reason="parent_child_identity_mismatch",
        )
    if context.schema_version == 3:
        return _replay_full_pipeline(record, context)
    if context.schema_version != 2 or context.resolver_replay_inputs is None:
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.UNSUPPORTED,
            reason="semantic_context_v2_required",
        )
    versions = {item.producer_id: item.producer_version for item in context.producer_evaluations}
    if versions != EXPECTED_PRODUCER_VERSIONS:
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.UNSUPPORTED,
            reason="producer_manifest_unsupported",
        )
    if context.policy_version.startswith("manage:playbook"):
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.UNSUPPORTED,
            reason="playbook_overlay_replay_unsupported",
        )
    stored_fact_rows = {
        (item.situation, item.observed_at, tuple(item.evidence_refs))
        for item in context.firing_facts
    }
    producer_fact_rows = {
        (fact.situation.value, fact.observed_at, tuple(fact.evidence_refs))
        for fact in compose_producer_facts(context.producer_evaluations)
    }
    if producer_fact_rows != stored_fact_rows:
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.CORRUPT,
            reason="producer_fact_lattice_mismatch",
        )
    try:
        facts = tuple(
            SituationFact(
                situation=Situation(item.situation),
                observed_at=item.observed_at,
                evidence_refs=item.evidence_refs,
            )
            for item in context.firing_facts
        )
        inputs = context.resolver_replay_inputs
        replayed = resolve_manage_action(
            record.position_id,
            record.frame_id,
            record.position_version,
            facts,
            degree_permits_alternate=inputs.degree_permits_alternate,
            risk_increase_conviction_permits=inputs.risk_increase_conviction_permits,
            time_axis_hold_permitted=inputs.time_axis_hold_permitted,
            realized_reduce_soften_permitted=inputs.realized_reduce_soften_permitted,
            p1_full_exit_overrides_protection_debt=(
                inputs.p1_full_exit_overrides_protection_debt
            ),
            manual_kill_overrides_degraded=inputs.manual_kill_overrides_degraded,
            proposed_geometry=inputs.proposed_geometry,
            lifecycle_before=inputs.lifecycle_before,
            lifecycle_after=inputs.lifecycle_after,
        )
        # 매뉴얼-only 채점(11_replay A4-b)은 선출 **뒤에** 재량 액션을 HOLD 로 강등한다. 저장된
        # 입력이 그 모드를 말하면 리플레이도 같은 강등을 적용해야 한다 — 아니면 채점된 런의 모든
        # 억제 틱이 phantom DIVERGED 로 읽힌다(그 자체가 거짓 신호다). 판 1(옛 행)은 LATTICE 라
        # 이 분기가 없던 때와 동일하다.
        replayed_suppressed_action = None
        if inputs.manage_mode is ManageMode.PLAYBOOK_ONLY and is_manual_only_suppressed(
            replayed.situation, replayed.action
        ):
            replayed_suppressed_action = replayed.action.value
            replayed = suppress_manual_only_decision(replayed)
    except Exception as exc:
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.CORRUPT,
            reason=f"resolver_replay_failed:{type(exc).__name__}",
        )
    checks = {
        "decision_id": (record.decision_id, replayed.decision_id),
        "situation": (record.situation, replayed.situation.value),
        "action": (record.action, replayed.action.value),
        "route": (record.route, replayed.required_downstream_route.value),
        "suppressed_situations": (
            tuple(record.suppressed_situations),
            tuple(item.value for item in replayed.suppressed_situations),
        ),
        "elected_evidence_refs": (
            tuple(context.elected_evidence_refs),
            tuple(replayed.evidence_refs),
        ),
        "policy_version": (context.policy_version, replayed.policy_version),
    }
    if record.suppressed_action_verified:
        checks["suppressed_action"] = (
            record.suppressed_action,
            replayed_suppressed_action,
        )
    divergences = tuple(
        f"{name}:stored={stored!r}:replayed={actual!r}"
        for name, (stored, actual) in checks.items()
        if stored != actual
    )
    return SemanticReplayResult(
        record.decision_id,
        SemanticReplayStatus.DIVERGED if divergences else SemanticReplayStatus.PARITY,
        divergences=divergences,
    )


def _replay_full_pipeline(
    record: ManageDecisionRecord,
    context: DecisionContextSnapshotV1,
) -> SemanticReplayResult:
    """Re-run classifier → resolver → typed overlay from only the stored v3 packet."""

    scope = (
        SemanticReplayScope.ADVISORY_SIDECAR
        if context.semantic_replay_overlay_kind == "llm_clamp"
        else SemanticReplayScope.FULL_PIPELINE
    )
    if context.semantic_replay_code_digest != manage_semantic_code_digest():
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.UNSUPPORTED,
            reason="semantic_code_digest_mismatch",
            scope=scope,
        )
    versions = {item.producer_id: item.producer_version for item in context.producer_evaluations}
    if versions != EXPECTED_PRODUCER_VERSIONS:
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.UNSUPPORTED,
            reason="producer_manifest_unsupported",
            scope=scope,
        )
    try:
        decoded = replay_payload_value(context.semantic_replay_input_json or "")
        if not isinstance(decoded, dict) or "frame" not in decoded:
            raise ValueError("semantic replay packet must be a mapping with frame")
        arguments = dict(decoded)
        frame = arguments.pop("frame")
        replayed_plan = run_manage_tick(
            frame,
            semantic_replay_code_digest=context.semantic_replay_code_digest,
            **arguments,
        )
        if context.semantic_replay_overlay_kind == "playbook":
            overlay = replay_payload_value(context.semantic_replay_overlay_input_json or "")
            required = {
                "frame",
                "playbook",
                "favorable_r",
                "max_favorable_r",
                "now",
                "directive_ttl_sec",
            }
            if (
                not isinstance(overlay, dict)
                or set(overlay) != required
                or overlay["frame"] != frame
            ):
                raise ValueError("playbook replay packet does not match the base frame")
            replayed_plan = overlay_playbook(
                replayed_plan,
                overlay["frame"],
                overlay["playbook"],
                favorable_r=overlay["favorable_r"],
                max_favorable_r=overlay["max_favorable_r"],
                now=overlay["now"],
                directive_ttl_sec=overlay["directive_ttl_sec"],
            )
            replayed_plan = replace(
                replayed_plan,
                semantic_replay_overlay_kind="playbook",
                semantic_replay_overlay_input_json=context.semantic_replay_overlay_input_json,
            )
        elif context.semantic_replay_overlay_kind == "llm_clamp":
            # The local-LLM lane is intentionally dormant/read-only in production.  Re-execute
            # its deterministic clamp for evidence integrity, but never claim that this synthetic
            # sidecar was part of the operational plan/effect pipeline.
            scope = SemanticReplayScope.ADVISORY_SIDECAR
            overlay = replay_payload_value(context.semantic_replay_overlay_input_json or "")
            if not isinstance(overlay, LLMClampReplayV1):
                raise ValueError("LLM clamp replay packet has the wrong type")
            replayed_clamp = clamp_management_proposal(
                replayed_plan.decision,
                overlay.proposal,
                side=overlay.side,
                current_stop=overlay.current_stop,
                mark_price=overlay.mark_price,
                now=overlay.now,
                confidence_floor=overlay.confidence_floor,
                max_stop_distance_fraction=overlay.max_stop_distance_fraction,
            )
            if replayed_clamp != overlay.expected:
                raise ValueError("LLM clamp replay output differs from stored expected output")
            replayed_plan = replace(
                replayed_plan,
                semantic_replay_overlay_kind="llm_clamp",
                semantic_replay_overlay_input_json=context.semantic_replay_overlay_input_json,
            )
    except Exception as exc:
        return SemanticReplayResult(
            record.decision_id,
            SemanticReplayStatus.CORRUPT,
            reason=(
                f"advisory_sidecar_replay_failed:{type(exc).__name__}"
                if scope is SemanticReplayScope.ADVISORY_SIDECAR
                else f"full_pipeline_replay_failed:{type(exc).__name__}"
            ),
            scope=scope,
        )

    replayed_digest = evaluation_input_digest(replayed_plan)
    divergences = []
    if replayed_digest != context.semantic_plan_digest:
        divergences.append(
            f"plan_digest:stored={context.semantic_plan_digest!r}:replayed={replayed_digest!r}"
        )
    typed_checks = {
        "producer_evaluations": (
            tuple(context.producer_evaluations),
            tuple(replayed_plan.producer_evaluations),
        ),
        "flow_factor_evaluations": (
            tuple(context.flow_factor_evaluations),
            tuple(replayed_plan.flow_factor_evaluations),
        ),
        "resolver_replay_inputs": (
            context.resolver_replay_inputs,
            replayed_plan.resolver_replay_inputs,
        ),
        "firing_facts": (
            tuple(
                (item.situation, item.observed_at, tuple(item.evidence_refs))
                for item in context.firing_facts
            ),
            tuple(
                (item.situation.value, item.observed_at, tuple(item.evidence_refs))
                for item in replayed_plan.firing_facts
            ),
        ),
    }
    divergences.extend(
        f"{name}:stored_typed_trace_differs_from_replay"
        for name, (stored, actual) in typed_checks.items()
        if stored != actual
    )
    checks = {
        "decision_id": (record.decision_id, replayed_plan.decision.decision_id),
        "situation": (record.situation, replayed_plan.decision.situation.value),
        "action": (record.action, replayed_plan.decision.action.value),
        "route": (record.route, replayed_plan.decision.required_downstream_route.value),
        "suppressed_situations": (
            tuple(record.suppressed_situations),
            tuple(item.value for item in replayed_plan.decision.suppressed_situations),
        ),
        "elected_evidence_refs": (
            tuple(context.elected_evidence_refs),
            tuple(replayed_plan.decision.evidence_refs),
        ),
        "policy_version": (context.policy_version, replayed_plan.decision.policy_version),
    }
    if record.suppressed_action_verified:
        checks["suppressed_action"] = (
            record.suppressed_action,
            None
            if replayed_plan.suppressed_action is None
            else replayed_plan.suppressed_action.value,
        )
    divergences.extend(
        f"{name}:stored={stored!r}:replayed={actual!r}"
        for name, (stored, actual) in checks.items()
        if stored != actual
    )
    return SemanticReplayResult(
        record.decision_id,
        SemanticReplayStatus.DIVERGED if divergences else SemanticReplayStatus.PARITY,
        divergences=tuple(divergences),
        scope=scope,
    )


__all__ = [
    "EXPECTED_PRODUCER_VERSIONS",
    "SemanticReplayResult",
    "SemanticReplayScope",
    "SemanticReplayStatus",
    "replay_manage_decision",
]
