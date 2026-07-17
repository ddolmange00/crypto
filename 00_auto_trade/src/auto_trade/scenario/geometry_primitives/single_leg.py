"""Shared single-leg assembly mechanics for weapon-owned geometry."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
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
    detection_expiry = min(item.expires_at for item in opinion.detections)
    expires_at = min(created_at + timedelta(hours=4), detection_expiry)
    if expires_at <= created_at:
        raise BlueprintCannotMaterialize("opinion_expired")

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
        eligibility_conditions=eligibility + ("cost_edge_pending",),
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
