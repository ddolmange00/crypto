from dataclasses import replace
from datetime import timedelta

from auto_trade.research.learn.attribution import replay_decision_journal
from auto_trade.research.learn.semantic_replay import (
    EXPECTED_PRODUCER_VERSIONS,
    SemanticReplayScope,
    SemanticReplayStatus,
    replay_manage_decision,
)
from auto_trade.position.evaluations import (
    PredicateState,
    ResolverReplayInputsV1,
    build_producer_batch,
    evaluation_input_digest,
    manage_semantic_code_digest,
    manage_semantic_source_identities,
    replay_payload_json,
)
from auto_trade.position.llm import (
    ClampedManagementProposal,
    LLMClampReplayV1,
    LLMManagementProposal,
    ProposalSource,
    clamp_management_proposal,
)
from auto_trade.position.flow_facts import AdverseFlowConfig, FlowReads
from auto_trade.position.journal import (
    ManageDecisionRecord,
    build_decision_context_snapshot,
)
from auto_trade.position.models import ManageAction, Situation, SituationFact
from auto_trade.position.priority import resolve_manage_action
from auto_trade.position.service import run_manage_tick
from auto_trade.market_data.models import CandleBar

from tests.auto_trade.position.test_decision_context_snapshot import T0, _bundle
from tests.auto_trade.position.test_service import (
    NOW,
    _CONFIG,
    _NEUTRAL,
    _TTL,
    _frame,
    _level_book,
    _position,
)


def _v2_bundle():
    record, context = _bundle()
    facts = tuple(
        SituationFact(
            situation=Situation(item.situation),
            observed_at=item.observed_at,
            evidence_refs=item.evidence_refs,
        )
        for item in context.firing_facts
    )
    decision = resolve_manage_action(
        record.position_id,
        record.frame_id,
        record.position_version,
        facts,
    )
    record = replace(
        record,
        decision_id=decision.decision_id,
        situation=decision.situation.value,
        action=decision.action.value,
        route=decision.required_downstream_route.value,
        suppressed_situations=tuple(
            item.value for item in decision.suppressed_situations
        ),
    )
    resolver_batch = build_producer_batch(
        producer_id="manage.resolver",
        producer_version="resolver.v1",
        observed_at=T0,
        input_payload={"decision_id": record.decision_id},
        rows=((
            "single_action_resolution",
            None,
            PredicateState.FIRED,
            "resolved",
            (f"decision:{record.decision_id}",),
        ),),
    )
    fact_batch = build_producer_batch(
        producer_id="manage.hard",
        producer_version="hard.v1",
        observed_at=T0,
        input_payload={"decision_id": record.decision_id, "facts": facts},
        rows=tuple(
            (
                f"fact:{fact.situation.value}",
                fact.situation,
                PredicateState.FIRED,
                "fixture_fact",
                fact.evidence_refs,
            )
            for fact in facts
        ),
    )
    empty_batches = tuple(
        build_producer_batch(
            producer_id=producer_id,
            producer_version=producer_version,
            observed_at=T0,
            input_payload={"decision_id": record.decision_id, "producer": producer_id},
            rows=(("fixture_not_fired", None, PredicateState.NOT_FIRED, "fixture", ()),),
        )
        for producer_id, producer_version in EXPECTED_PRODUCER_VERSIONS.items()
        if producer_id not in {"manage.hard", "manage.resolver"}
    )
    return record, replace(
        context,
        decision_id=decision.decision_id,
        policy_version=decision.policy_version,
        producer_evaluations=(fact_batch, *empty_batches, resolver_batch),
        resolver_replay_inputs=ResolverReplayInputsV1(
            degree_permits_alternate=False,
            risk_increase_conviction_permits=False,
            time_axis_hold_permitted=False,
            realized_reduce_soften_permitted=False,
            p1_full_exit_overrides_protection_debt=False,
            manual_kill_overrides_degraded=False,
            proposed_geometry=None,
            lifecycle_before=None,
            lifecycle_after=None,
        ),
        schema_version=2,
    )


def _v3_bundle(**tick_kwargs):
    frame = tick_kwargs.pop("frame", None) or _frame(_position())
    code_digest = manage_semantic_code_digest()
    flow_reads = FlowReads(source_status="unwired", source_reason="fixture_unwired")
    plan = run_manage_tick(
        frame,
        candles=(),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        flow_reads=flow_reads,
        semantic_replay_code_digest=code_digest,
        **tick_kwargs,
    )
    decision = plan.decision
    record = ManageDecisionRecord(
        decision_id=decision.decision_id,
        position_id=decision.position_id,
        frame_id=decision.frame_id,
        observed_at=frame.observed_at,
        available_at=NOW,
        position_version=decision.position_version,
        situation=decision.situation.value,
        action=decision.action.value,
        route=decision.required_downstream_route.value,
        reason=plan.reason,
        suppressed_situations=tuple(
            item.value for item in decision.suppressed_situations
        ),
        favorable_r=None,
        max_favorable_r=None,
        suppressed_action=(
            None if plan.suppressed_action is None else plan.suppressed_action.value
        ),
        suppressed_action_verified=True,
    )
    context = build_decision_context_snapshot(
        record=record,
        decision=decision,
        evaluated_at=NOW,
        available_at=NOW,
        runtime_config_digest="runtime-config-v3",
        frame=frame,
        adverse_flow_config=AdverseFlowConfig(),
        firing_facts=plan.firing_facts,
        flow_reads=flow_reads,
        flow_factor_evaluations=plan.flow_factor_evaluations,
        group_evidence={},
        conviction=_NEUTRAL,
        producer_evaluations=plan.producer_evaluations,
        resolver_replay_inputs=plan.resolver_replay_inputs,
        semantic_replay_input_json=plan.semantic_replay_input_json,
        semantic_replay_code_digest=plan.semantic_replay_code_digest,
        semantic_replay_overlay_kind=plan.semantic_replay_overlay_kind,
        semantic_replay_overlay_input_json=plan.semantic_replay_overlay_input_json,
        semantic_plan_digest=evaluation_input_digest(plan),
    )
    return record, context


def test_empty_secondary_projection_is_measured_not_fired() -> None:
    _, context = _v3_bundle()
    batch = next(
        item for item in context.producer_evaluations
        if item.producer_id == "manage.secondary"
    )

    assert len(batch.evaluations) == 1
    assert batch.evaluations[0].state is PredicateState.NOT_FIRED
    assert batch.evaluations[0].reason == "no_eligible_same_side_secondary"


def test_measured_absence_is_not_mislabeled_unavailable() -> None:
    _, context = _v3_bundle()
    by_producer = {
        batch.producer_id: batch for batch in context.producer_evaluations
    }

    disqualifier = by_producer["manage.disqualifier"].evaluations
    assert [(item.state, item.reason) for item in disqualifier] == [
        (PredicateState.NOT_FIRED, "no_declared_predicates")
    ]
    add = by_producer["manage.add"].evaluations
    assert all(item.state is PredicateState.NOT_FIRED for item in add)
    # S1′ (2026-09-14): a position whose scenario declared no second-entry policy (fixture has no
    # charter → "NONE") is refused BEFORE the candidate search — still a measured NOT_FIRED with
    # its own reason, never "unavailable".
    assert {item.reason for item in add} == {"second_entry_not_permitted"}


def test_structure_abstention_is_preserved_as_unevaluable_barrier() -> None:
    frame = _frame(_position())
    candle = CandleBar(
        open_time=NOW - timedelta(minutes=3),
        close_time=NOW,
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.0,
        volume=1.0,
    )
    plan = run_manage_tick(
        frame,
        candles=(candle,),
        level_book=replace(
            _level_book(), structure_abstained_timeframes=("1h",)
        ),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        flow_reads=FlowReads(source_status="unwired", source_reason="fixture_unwired"),
        semantic_replay_code_digest=manage_semantic_code_digest(),
    )
    batch = next(
        item for item in plan.producer_evaluations
        if item.producer_id == "manage.profit_barrier"
    )

    assert batch.evaluations[0].state is PredicateState.UNEVALUABLE
    assert batch.evaluations[0].reason == "barrier_inputs_unavailable"


def test_semantic_replay_recomputes_resolver_from_stored_context_only() -> None:
    record, context = _v2_bundle()
    result = replay_manage_decision(record, context)
    assert result.status is SemanticReplayStatus.PARITY
    assert result.divergences == ()


def test_semantic_replay_v3_reexecutes_full_pipeline_from_stored_inputs() -> None:
    record, context = _v3_bundle()
    result = replay_manage_decision(record, context)
    assert result.status is SemanticReplayStatus.PARITY
    assert result.scope.value == "full_pipeline"
    assert result.divergences == ()

    journal = replay_decision_journal(
        (record,), contexts={record.decision_id: context}
    )
    assert journal.semantic_complete


def test_semantic_replay_v2_reproduces_a_manual_only_suppression() -> None:
    """판 2 resolver 입력(``manage_mode``)만으로 v2 리플레이가 억제를 재현한다.

    이 입력이 없으면 v2 경로는 억제된 틱을 격자로 재실행해 **모든 채점 결정을 DIVERGED** 로
    보고한다(거짓 발산 신호). 판 1(옛 행)은 LATTICE 라 이 분기 이전과 동일하다.
    """
    from auto_trade.position.models import ManageMode
    from auto_trade.position.priority import suppress_manual_only_decision

    record, context = _v2_bundle()
    facts = tuple(
        SituationFact(
            situation=Situation(item.situation),
            observed_at=item.observed_at,
            evidence_refs=item.evidence_refs,
        )
        for item in context.firing_facts
    )
    elected = resolve_manage_action(
        record.position_id, record.frame_id, record.position_version, facts
    )
    suppressed = suppress_manual_only_decision(elected)
    # 억제된 결정을 부모 행으로 삼고, 저장된 입력이 매뉴얼-only 였다고 말하게 한다.
    record = replace(
        record,
        decision_id=suppressed.decision_id,
        situation=suppressed.situation.value,
        action=suppressed.action.value,
        route=suppressed.required_downstream_route.value,
    )
    context = replace(
        context,
        decision_id=suppressed.decision_id,
        resolver_replay_inputs=replace(
            context.resolver_replay_inputs,
            manage_mode=ManageMode.PLAYBOOK_ONLY,
            schema_version=2,
        ),
    )

    result = replay_manage_decision(record, context)
    assert result.status is SemanticReplayStatus.PARITY
    assert result.divergences == ()


def test_semantic_replay_v3_reproduces_a_manual_only_suppression() -> None:
    """A4-b: 매뉴얼-only 로 억제된 결정도 저장된 패킷만으로 **그대로 재현**된다.

    채점 모드가 리플레이 패킷 밖에 있으면 억제된 틱이 격자 모드로 재실행돼 전부 DIVERGED 로
    읽힌다(의미 리플레이가 채점 런 전체를 거짓 발산으로 표시하는 잠재 결합). 여기서 그 경로를 잠근다.
    """
    from auto_trade.position.models import ManageMode
    from auto_trade.market_data.models import MarketRegime

    record, context = _v3_bundle(
        frame=_frame(_position(), mark_price=106.0),
        current_regime=MarketRegime.RANGE,
        birth_regime=MarketRegime.TREND,
        manage_mode=ManageMode.PLAYBOOK_ONLY,
    )

    assert record.situation == Situation.REGIME_TRANSITION.value
    # S1′ (2026-09-14): a pre-target REGIME_TRANSITION without invalidation/reversal evidence
    # elects TIGHTEN_STOP, not the P3 partial — so the manual-only lattice suppresses a tighten.
    assert record.action == ManageAction.HOLD.value       # 격자 tighten 이 억제된 틱
    assert record.reason == "manual_only_suppressed:tighten_stop"
    assert record.suppressed_action == ManageAction.TIGHTEN_STOP.value

    result = replay_manage_decision(record, context)
    assert result.status is SemanticReplayStatus.PARITY
    assert result.divergences == ()


def test_semantic_replay_v3_rejects_tampered_typed_producer_trace() -> None:
    record, context = _v3_bundle()
    batches = list(context.producer_evaluations)
    index = next(
        index for index, batch in enumerate(batches)
        if batch.producer_id == "manage.secondary"
    )
    original = batches[index]
    evaluation = replace(
        original.evaluations[0],
        state=PredicateState.UNEVALUABLE,
        reason="forged_unavailable",
    )
    batches[index] = replace(original, evaluations=(evaluation,))

    result = replay_manage_decision(
        record,
        replace(context, producer_evaluations=tuple(batches)),
    )

    assert result.status is SemanticReplayStatus.DIVERGED
    assert (
        "producer_evaluations:stored_typed_trace_differs_from_replay"
        in result.divergences
    )


def test_semantic_replay_v3_rejects_tampered_resolver_inputs() -> None:
    record, context = _v3_bundle()
    assert context.resolver_replay_inputs is not None
    tampered_inputs = replace(
        context.resolver_replay_inputs,
        degree_permits_alternate=not context.resolver_replay_inputs.degree_permits_alternate,
    )

    result = replay_manage_decision(
        record,
        replace(context, resolver_replay_inputs=tampered_inputs),
    )

    assert result.status is SemanticReplayStatus.DIVERGED
    assert (
        "resolver_replay_inputs:stored_typed_trace_differs_from_replay"
        in result.divergences
    )


def test_semantic_replay_code_identity_includes_replay_and_promotion_logic() -> None:
    identities = set(manage_semantic_source_identities())

    assert "research/learn/semantic_replay.py" in identities
    assert "research/learn/attribution.py" in identities


def test_semantic_replay_v3_reexecutes_typed_llm_clamp_without_model_call() -> None:
    record, context = _v3_bundle()
    base_plan = run_manage_tick(
        _frame(_position()),
        candles=(),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        flow_reads=FlowReads(source_status="unwired", source_reason="fixture_unwired"),
        semantic_replay_code_digest=manage_semantic_code_digest(),
    )
    proposal = LLMManagementProposal(
        proposal_id="proposal-1",
        position_id=record.position_id,
        frame_id=record.frame_id,
        position_version=record.position_version,
        action=ManageAction.HOLD,
        confidence=0.9,
        proposed_stop=None,
        partial_exit_fraction=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(seconds=_TTL),
        model_version="fixture-model-v1",
        rationale="typed replay fixture",
    )
    expected = clamp_management_proposal(
        base_plan.decision,
        proposal,
        side=_position().side,
        current_stop=95.0,
        mark_price=100.0,
        now=NOW,
        confidence_floor=0.7,
        max_stop_distance_fraction=0.1,
    )
    overlay_json = replay_payload_json(
        LLMClampReplayV1(
            proposal=proposal,
            side=_position().side,
            current_stop=95.0,
            mark_price=100.0,
            now=NOW,
            confidence_floor=0.7,
            max_stop_distance_fraction=0.1,
            expected=expected,
        )
    )
    final_plan = replace(
        base_plan,
        semantic_replay_overlay_kind="llm_clamp",
        semantic_replay_overlay_input_json=overlay_json,
    )
    context = replace(
        context,
        semantic_replay_overlay_kind="llm_clamp",
        semantic_replay_overlay_input_json=overlay_json,
        semantic_plan_digest=evaluation_input_digest(final_plan),
    )

    result = replay_manage_decision(record, context)

    assert result.status is SemanticReplayStatus.PARITY
    assert result.scope.value == "advisory_sidecar"
    journal = replay_decision_journal((record,), contexts={record.decision_id: context})
    assert journal.resolver_projection_complete
    assert not journal.semantic_complete


def test_semantic_replay_v3_rejects_tampered_llm_clamp_result() -> None:
    record, context = _v3_bundle()
    proposal = LLMManagementProposal(
        proposal_id="proposal-2",
        position_id=record.position_id,
        frame_id=record.frame_id,
        position_version=record.position_version,
        action=ManageAction.HOLD,
        confidence=0.9,
        proposed_stop=None,
        partial_exit_fraction=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(seconds=_TTL),
        model_version="fixture-model-v1",
        rationale="tampered expected output",
    )
    overlay_json = replay_payload_json(
        LLMClampReplayV1(
            proposal=proposal,
            side=_position().side,
            current_stop=95.0,
            mark_price=100.0,
            now=NOW,
            confidence_floor=0.7,
            max_stop_distance_fraction=0.1,
            expected=ClampedManagementProposal(
                action=ManageAction.FULL_EXIT,
                stop_price=None,
                partial_exit_fraction=None,
                source=ProposalSource.LLM_CLAMPED,
                reasons=("forged",),
                proposal_id=proposal.proposal_id,
            ),
        )
    )
    result = replay_manage_decision(
        record,
        replace(
            context,
            semantic_replay_overlay_kind="llm_clamp",
            semantic_replay_overlay_input_json=overlay_json,
        ),
    )
    assert result.status is SemanticReplayStatus.CORRUPT
    assert result.reason == "advisory_sidecar_replay_failed:ValueError"
    assert result.scope is SemanticReplayScope.ADVISORY_SIDECAR


def test_semantic_replay_v3_refuses_unknown_code_and_detects_plan_tamper() -> None:
    record, context = _v3_bundle()
    unsupported = replay_manage_decision(
        record, replace(context, semantic_replay_code_digest="f" * 64)
    )
    assert unsupported.status is SemanticReplayStatus.UNSUPPORTED
    assert unsupported.reason == "semantic_code_digest_mismatch"

    diverged = replay_manage_decision(
        record, replace(context, semantic_plan_digest="0" * 64)
    )
    assert diverged.status is SemanticReplayStatus.DIVERGED
    assert any(item.startswith("plan_digest:") for item in diverged.divergences)


def test_semantic_replay_refuses_legacy_or_missing_context() -> None:
    record, context = _bundle()
    assert replay_manage_decision(record, None).status is SemanticReplayStatus.UNSUPPORTED
    assert replay_manage_decision(record, context).status is SemanticReplayStatus.UNSUPPORTED


def test_semantic_replay_detects_parent_output_divergence() -> None:
    record, context = _v2_bundle()
    result = replay_manage_decision(replace(record, action="hold"), context)
    assert result.status is SemanticReplayStatus.DIVERGED
    assert any(item.startswith("action:") for item in result.divergences)


def test_attribution_replay_exposes_semantic_completeness_without_live_reads() -> None:
    record, context = _v2_bundle()

    result = replay_decision_journal(
        (record,), contexts={record.decision_id: context}
    )

    assert result.is_consistent
    assert not result.semantic_complete
    assert result.resolver_projection_complete
    assert result.semantic_results[0].status is SemanticReplayStatus.PARITY


def test_semantic_replay_refuses_unknown_or_incomplete_producer_manifest() -> None:
    record, context = _v2_bundle()
    result = replay_manage_decision(
        record, replace(context, producer_evaluations=context.producer_evaluations[:-1])
    )
    assert result.status is SemanticReplayStatus.UNSUPPORTED
    assert result.reason == "producer_manifest_unsupported"


def test_semantic_replay_refuses_playbook_overlay_until_versioned() -> None:
    record, context = _v2_bundle()
    result = replay_manage_decision(
        record, replace(context, policy_version="manage:playbook:v1")
    )
    assert result.status is SemanticReplayStatus.UNSUPPORTED
