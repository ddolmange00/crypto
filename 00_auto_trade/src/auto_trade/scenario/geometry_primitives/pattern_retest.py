"""Shared fail-closed materialization for direction-symmetric chart-pattern retests."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from typing import FrozenSet, Optional

from auto_trade.levels.models import LevelKind, LevelRole
from auto_trade.observe.models import MarketRegime, Timeframe, candle_cadence_errors
from auto_trade.scenario.blueprint import BlueprintCannotMaterialize
from auto_trade.scenario.geometry_primitives.ladder import (
    LadderConfig,
    ladder_add_trigger,
    ladder_legs_and_allocation,
)
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_micro_anchor
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    StructuralTargetPolicy,
    target_clears_cost,
)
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
from auto_trade.strategy.models import AnchorKind, Side
from auto_trade.strategy.pattern_primitives import PatternGeometry


_PATTERN_INVALIDITY = AnchorKind("pattern_invalidity")
_APEX_PATTERNS = frozenset(
    {"rising_wedge", "falling_wedge", "descending_triangle", "ascending_triangle"}
)
# ``book.nodes`` carries only {VPVR_LVN, VPVR_POC} (HVN is emitted with an S/R role — levels/
# book.py), so this node-target scan admits exactly the POC magnet. HVN sat here as a dead member
# (the inverse of the manage-side POC 사문) — narrowed 2026-07-28 (B6 이월 판정); the consumer-set
# ⊆ surface-kinds contract is locked in tests/auto_trade/levels/test_architecture.py.
_NODE_TARGET_KINDS = frozenset({LevelKind.VPVR_POC})


def _optional_measured_anchor(opinion):
    matched = tuple(
        anchor for anchor in opinion.micro_anchors if anchor.kind == AnchorKind.MEASURED_MOVE
    )
    if len(matched) > 1:
        raise BlueprintCannotMaterialize("pattern_measured_move_conflict")
    return matched[0] if matched else None


def _require_pattern_anchor(
    anchor,
    *,
    owner_strategy_id: str,
    opinion,
    snapshot,
    expected_role: LevelRole,
    geometry: PatternGeometry | None = None,
) -> PatternGeometry:
    payload = anchor.geometry_payload
    if not isinstance(payload, PatternGeometry):
        raise BlueprintCannotMaterialize("pattern_geometry_missing")
    if geometry is not None and payload != geometry:
        raise BlueprintCannotMaterialize("pattern_geometry_conflict")
    if anchor.owner_strategy_id != owner_strategy_id:
        raise BlueprintCannotMaterialize("pattern_anchor_owner_mismatch")
    if anchor.symbol != opinion.symbol or anchor.symbol != snapshot.symbol:
        raise BlueprintCannotMaterialize("pattern_anchor_symbol_mismatch")
    if anchor.frame_id != opinion.frame_id or anchor.frame_id != snapshot.frame_id:
        raise BlueprintCannotMaterialize("pattern_anchor_frame_mismatch")
    if anchor.role is not expected_role:
        raise BlueprintCannotMaterialize("pattern_anchor_role_mismatch")
    if anchor.confirmed_at != payload.break_bar_close_time:
        raise BlueprintCannotMaterialize("pattern_anchor_confirmation_mismatch")
    if anchor.confirmed_at > snapshot.coherent_watermark:
        raise BlueprintCannotMaterialize("pattern_anchor_future_confirmed")
    if anchor.expires_at <= snapshot.captured_at:
        raise BlueprintCannotMaterialize("pattern_anchor_expired")
    return payload


def _break_bar(snapshot, geometry: PatternGeometry):
    if geometry.timeframe is not Timeframe.M15:
        raise BlueprintCannotMaterialize("pattern_trigger_timeframe_unsupported")
    source = tuple(snapshot.candles.get(geometry.timeframe, ()))
    if not source:
        raise BlueprintCannotMaterialize("pattern_breakdown_bar_missing", defer=True)
    if candle_cadence_errors(source, geometry.timeframe):
        raise BlueprintCannotMaterialize("pattern_breakdown_cadence_invalid")
    matched = tuple(
        candle
        for candle in source
        if candle.close_time == geometry.break_bar_close_time
        and candle.close_time <= snapshot.coherent_watermark
    )
    if len(matched) != 1:
        raise BlueprintCannotMaterialize("pattern_breakdown_bar_missing")
    return matched[0]


def _nearest_structural_target(
    level_book,
    entry: PriceBand,
    measured,
    *,
    side: Side,
    target_policy: StructuralTargetPolicy,
    style: Optional[str] = None,
):
    directional = level_book.supports if side is Side.SHORT else level_book.resistances
    candidates = tuple(directional) + tuple(
        level for level in level_book.nodes if level.kind in _NODE_TARGET_KINDS
    )
    candidates = tuple(
        level
        for level in candidates
        if (level.hi < entry.low if side is Side.SHORT else level.lo > entry.high)
    )
    reference = entry.low if side is Side.SHORT else entry.high
    candidates = tuple(
        level
        for level in candidates
        if target_clears_cost(
            level,
            reference=reference,
            side=side,
            policy=target_policy,
            # 자는 하나(2026-09-05): 스타일별 RR 하한(무장 스톱 × min_reward_to_risk)을 06 과 같이 적용.
            style=style,
        )
    )
    if measured is not None:
        cap = measured.band.mid
        if (side is Side.SHORT and cap >= entry.low) or (
            side is Side.LONG and cap <= entry.high
        ):
            raise BlueprintCannotMaterialize("pattern_measured_move_wrong_side")
        candidates = tuple(
            level
            for level in candidates
            if (level.lo >= cap if side is Side.SHORT else level.hi <= cap)
        )
    if not candidates:
        raise BlueprintCannotMaterialize("pattern_target_missing")
    if side is Side.SHORT:
        return max(candidates, key=lambda level: (level.mid, level.id))
    return min(candidates, key=lambda level: (level.mid, level.id))


def build_pattern_retest_candidate(
    *,
    blueprint,
    opinion,
    level_book,
    snapshot,
    allowed_regimes: FrozenSet[MarketRegime],
    allowed_pattern_types: FrozenSet[str],
    trigger_event: str,
    trigger_confirmation: str,
    invalidation_rule: str,
    invalidation_buffer_atr: float,
    trigger_patience_seconds: int,
    claim: str,
    expected_path: str,
    enable_ladder: bool = False,
    ladder_config: Optional[LadderConfig] = None,
    target_policy: StructuralTargetPolicy = DEFAULT_STRUCTURAL_TARGET_POLICY,
) -> ScenarioCandidate:
    if opinion.side not in (Side.LONG, Side.SHORT):
        raise BlueprintCannotMaterialize("pattern_side_unsupported")
    side = opinion.side
    if snapshot.market_conditions.primary_regime not in allowed_regimes:
        raise BlueprintCannotMaterialize("pattern_regime_unsupported", defer=True)

    neckline = require_micro_anchor(opinion, AnchorKind.PATTERN_NECKLINE)
    invalidation = require_micro_anchor(opinion, _PATTERN_INVALIDITY)
    measured = _optional_measured_anchor(opinion)
    geometry = _require_pattern_anchor(
        neckline,
        owner_strategy_id=blueprint.owner_strategy_id,
        opinion=opinion,
        snapshot=snapshot,
        expected_role=(LevelRole.SUPPORT if side is Side.SHORT else LevelRole.RESISTANCE),
    )
    _require_pattern_anchor(
        invalidation,
        owner_strategy_id=blueprint.owner_strategy_id,
        opinion=opinion,
        snapshot=snapshot,
        expected_role=(LevelRole.RESISTANCE if side is Side.SHORT else LevelRole.SUPPORT),
        geometry=geometry,
    )
    if measured is not None:
        _require_pattern_anchor(
            measured,
            owner_strategy_id=blueprint.owner_strategy_id,
            opinion=opinion,
            snapshot=snapshot,
            expected_role=(LevelRole.SUPPORT if side is Side.SHORT else LevelRole.RESISTANCE),
            geometry=geometry,
        )
    if geometry.pattern_type not in allowed_pattern_types:
        raise BlueprintCannotMaterialize("pattern_subtype_unsupported")
    if geometry.pattern_type in _APEX_PATTERNS and (
        geometry.upper_line is None
        or geometry.lower_line is None
        or geometry.apex_index is None
    ):
        raise BlueprintCannotMaterialize("pattern_boundary_geometry_missing")
    if neckline.band.mid != geometry.neckline.value_at_confirmation:
        raise BlueprintCannotMaterialize("pattern_neckline_geometry_mismatch")

    entry = PriceBand(neckline.band.low, neckline.band.high, neckline.band.mid)
    break_bar = _break_bar(snapshot, geometry)
    if side is Side.SHORT and break_bar.close >= entry.low:
        raise BlueprintCannotMaterialize("pattern_breakdown_not_confirmed")
    if side is Side.LONG and break_bar.close <= entry.high:
        raise BlueprintCannotMaterialize("pattern_breakout_not_confirmed")

    target = _nearest_structural_target(
        level_book,
        entry,
        measured,
        side=side,
        target_policy=target_policy,
        style=opinion.style,
    )
    target_band = PriceBand(target.lo, target.hi, target.mid)
    buffer = geometry.atr_at_confirmation * invalidation_buffer_atr
    boundary = invalidation.band.mid + (buffer if side is Side.SHORT else -buffer)
    if side is Side.SHORT and boundary <= entry.high:
        raise BlueprintCannotMaterialize("pattern_invalidation_geometry_invalid")
    if side is Side.LONG and (boundary >= entry.low or boundary <= 0):
        raise BlueprintCannotMaterialize("pattern_invalidation_geometry_invalid")

    anchors = (neckline, invalidation) + (() if measured is None else (measured,))
    expires_at = min(
        snapshot.captured_at + timedelta(seconds=trigger_patience_seconds),
        min(item.expires_at for item in opinion.detections),
        *(anchor.expires_at for anchor in anchors),
    )
    if expires_at <= snapshot.captured_at:
        raise BlueprintCannotMaterialize("pattern_opinion_expired")

    payload = {
        "blueprint": blueprint.blueprint_id,
        "version": blueprint.version,
        "opinion": opinion.opinion_id,
        "pattern": geometry.fingerprint,
        "entry": neckline.anchor_id,
        "invalidation": invalidation.anchor_id,
        "target": target.id,
        "measured": None if measured is None else measured.anchor_id,
        "buffer_atr": invalidation_buffer_atr,
        "trigger_patience_seconds": trigger_patience_seconds,
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    evidence_refs = tuple(item.detector_id for item in opinion.detections)
    geometry_refs = tuple(anchor.anchor_id for anchor in anchors) + (target.id,)
    # S12 집행 성격: closed-bar 확정(reclaim/돌파)이 트리거다 — 확정 순간 시장은 이미 밴드
    # 밖이고 논지는 그 순간부터 소멸하므로 대기가 곧 기회 소실이다. 그래서 총비용 비교에
    # 넘기지 않고 ``AGGRESSIVE_REQUIRED``(기본값) 을 유지한다 = resolver 첫 분기에서 taker.
    leg1 = LegSpec(
        leg_id="leg1",
        role=LegRole.LEG1,
        anchor_id=neckline.anchor_id,
        band=entry,
        trigger=TriggerSpec(
            trigger_event,
            trigger_confirmation,
            trigger_patience_seconds,
            Timeframe.M15.value,
            geometry.break_bar_close_time,
        ),
        allocation_frac=1.0,
        on_fail="cancel_scenario",
    )
    if enable_ladder:
        # Opt-in grade-differentiated conditional 2nd-entry rung lies between the broken-level entry
        # and the pattern invalidation boundary (fires only under the 08 dynamic
        # composite). A degenerate gap falls back to the single leg (byte-identical). Callers that do
        # NOT opt in keep the exact single-leg candidate below. Current production callers opt in;
        # the branch remains the primitive's explicit compatibility contract for direct callers.
        legs, allocation = ladder_legs_and_allocation(
            leg1=leg1,
            side=opinion.side,
            invalidation_boundary=boundary,
            opinion=opinion,
            config=ladder_config or LadderConfig(),
            add_trigger=ladder_add_trigger(
                timeframe=Timeframe.M15.value,
                max_wait_seconds=trigger_patience_seconds,
                not_before=geometry.break_bar_close_time,
            ),
            add_anchor_id=invalidation.anchor_id,
            fallback_reserve_frac=0.0,
            single_leg_reason="single post-break retest; no immediate chase and no averaging leg",
            ladder_reason="post-break retest with a conditional 2nd-entry ladder rung",
        )
    else:
        legs = (leg1,)
        allocation = AllocationPlan(
            {LegRole.LEG1: 1.0},
            0.0,
            "single post-break retest; no immediate chase and no averaging leg",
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
        created_at=snapshot.captured_at,
        expires_at=expires_at,
        legs=legs,
        invalidation=InvalidationSpec(
            anchor_id=invalidation.anchor_id,
            boundary=boundary,
            observation_rule=invalidation_rule,
            noise_buffer=buffer,
        ),
        payoff=PayoffPlan(
            (TargetSpec("tp1", target.id, target_band, 0.70),),
            "structure_target_then_trail_while_pattern_thesis_holds",
            14400,
        ),
        allocation=allocation,
        thesis_plan=ThesisPlan(
            thesis_id=f"thesis-{digest[:16]}",
            claim=claim,
            evidence_refs=evidence_refs + tuple(anchor.anchor_id for anchor in anchors),
            disqualifiers=(
                "pattern_invalidation_boundary_recovered",
                "level_target_became_unavailable",
            ),
            eligibility_conditions=(
                (
                    "closed_m15_breakdown_reverified"
                    if side is Side.SHORT
                    else "closed_m15_breakout_reverified"
                ),
                "new_closed_m15_retest_required",
                "levelbook_target_within_measured_cap",
            ),
            geometry_refs=geometry_refs,
            expected_path=expected_path,
            invalidation_ref=invalidation.anchor_id,
        ),
    )


def build_short_pattern_retest_candidate(**kwargs) -> ScenarioCandidate:
    """Compatibility wrapper for the historical short-only primitive."""
    opinion = kwargs.get("opinion")
    if opinion is None or opinion.side is not Side.SHORT:
        raise BlueprintCannotMaterialize("pattern_side_unsupported")
    return build_pattern_retest_candidate(**kwargs)


__all__ = ["build_pattern_retest_candidate", "build_short_pattern_retest_candidate"]
