"""Shared single-leg assembly mechanics for weapon-owned geometry."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Optional

from auto_trade.scenario.blueprint import BlueprintCannotMaterialize, ScenarioBlueprint
from auto_trade.scenario.models import (
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)


def build_single_leg_candidate(
    *,
    blueprint: ScenarioBlueprint,
    opinion,
    snapshot,
    entry,
    invalidation_anchor,
    target,
    boundary: float,
    trigger_event: str,
    confirmation: str,
    trigger_max_wait_seconds: int,
    trigger_timeframe: str,
    trigger_not_before: Optional[datetime],
    claim: str,
    expected_path: str,
    eligibility: tuple[str, ...],
    max_holding_seconds: int,
) -> ScenarioCandidate:
    if entry is None or invalidation_anchor is None or target is None:
        raise BlueprintCannotMaterialize("scenario_geometry_incomplete", defer=True)
    if boundary <= 0:
        raise BlueprintCannotMaterialize("invalidation_boundary_invalid")
    payload = {
        "blueprint": blueprint.blueprint_id,
        "version": blueprint.version,
        "opinion": opinion.opinion_id,
        "frame": opinion.frame_id,
        "entry": entry.id,
        "invalidation": invalidation_anchor.id,
        "target": target.id,
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    created_at = snapshot.captured_at
    # 셋업은 시계가 아니라 가격이 죽인다 (대표님 2026-07-22: "수명을 없애 ... 무효화되면 없애").
    # expires_at=None = 시간 만료 없음 — invalidation 경계를 가격이 깰 때만 죽는다. 이 공통
    # primitive 는 여러 weapon 이 공유하므로, 여기 한 줄이 남아 있으면 클래스 해결이 반쪽이 된다.
    expires_at = None

    # S12 집행 성격: closed-bar 확정(reclaim/돌파)이 트리거다 — 확정 순간 시장은 이미 밴드
    # 밖이고 논지는 그 순간부터 소멸하므로 대기가 곧 기회 소실이다. 그래서 총비용 비교에
    # 넘기지 않고 ``AGGRESSIVE_REQUIRED``(기본값) 을 유지한다 = resolver 첫 분기에서 taker.
    leg = LegSpec(
        leg_id="leg1",
        role=LegRole.LEG1,
        anchor_id=entry.id,
        band=PriceBand(entry.lo, entry.hi, entry.mid),
        trigger=TriggerSpec(
            trigger_event,
            confirmation,
            trigger_max_wait_seconds,
            trigger_timeframe,
            trigger_not_before,
        ),
        allocation_frac=0.90,
        on_fail="cancel_leg",
    )
    evidence_refs = tuple(item.detector_id for item in opinion.detections)
    thesis = ThesisPlan(
        thesis_id=f"thesis-{digest[:16]}",
        claim=claim,
        evidence_refs=evidence_refs + (entry.id,),
        disqualifiers=("closed_bar_invalidates_structure",),
        eligibility_conditions=eligibility,
        geometry_refs=(entry.id, invalidation_anchor.id, target.id),
        expected_path=expected_path,
        invalidation_ref=invalidation_anchor.id,
    )
    return ScenarioCandidate(
        scenario_id=f"scenario-{digest[:20]}",
        input_digest=digest,
        strategy_id=opinion.strategy_id,
        blueprint_id=blueprint.blueprint_id,
        blueprint_version=blueprint.version,
        opinion_id=opinion.opinion_id,
        frame_id=opinion.frame_id,
        symbol=opinion.symbol,
        side=opinion.side,
        style=opinion.style,
        created_at=created_at,
        expires_at=expires_at,
        legs=(leg,),
        invalidation=InvalidationSpec(
            anchor_id=invalidation_anchor.id,
            boundary=boundary,
            observation_rule="closed_bar_beyond_boundary",
            noise_buffer=invalidation_anchor.uncertainty,
        ),
        payoff=PayoffPlan(
            (
                TargetSpec(
                    target_id="tp1",
                    anchor_id=target.id,
                    band=PriceBand(target.lo, target.hi, target.mid),
                    exit_frac=0.60,
                ),
            ),
            "structure_trail",
            max_holding_seconds,
        ),
        allocation=AllocationPlan(
            {LegRole.LEG1: 0.90},
            0.10,
            "single strategy-owned structural entry",
        ),
        thesis_plan=thesis,
    )
