"""Structural trend-pullback blueprint for A_pullback_swing."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

from auto_trade.levels.models import LevelRole
from auto_trade.levels.query import nearest_resistance, nearest_support
from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_opinion_anchor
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
from auto_trade.strategy.models import Side


class PullbackSwingBlueprint(ScenarioBlueprint):
    declared_trigger_keys = frozenset(
        {("touch_anchor", "close_reclaims_anchor")}
    )
    declared_invalidation_rules = frozenset({"closed_bar_beyond_boundary"})

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="A_PULLBACK_SWING_V1",
            version=1,
            owner_strategy_id="A_pullback_swing",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(all_of=frozenset({"swing"})),
        )

    def materialize(self, opinion, level_book, snapshot):
        if snapshot.market_conditions.primary_regime is not MarketRegime.TREND:
            raise BlueprintCannotMaterialize("pullback_requires_trend", defer=True)
        mark_observed = snapshot.fields.get("mark")
        if mark_observed is None or not isinstance(mark_observed.value, (int, float)):
            raise BlueprintCannotMaterialize("mark_unavailable", defer=True)
        mark = float(mark_observed.value)
        source_boundary = max(item.observed_at for item in opinion.detections)

        if opinion.side is Side.LONG:
            entry = require_opinion_anchor(opinion, level_book, LevelRole.SUPPORT)
            deeper = [level for level in level_book.supports if entry and level.hi < entry.lo]
            invalidation_anchor = max(deeper, key=lambda level: level.mid) if deeper else entry
            target = nearest_resistance(level_book, mark)
            boundary = (
                invalidation_anchor.lo - max(invalidation_anchor.uncertainty, 1e-12)
                if invalidation_anchor
                else 0.0
            )
            claim = "trend pullback holds structural support and resumes higher"
            expected_path = "support reclaim then continuation to overhead resistance"
        else:
            entry = require_opinion_anchor(opinion, level_book, LevelRole.RESISTANCE)
            deeper = [level for level in level_book.resistances if entry and level.lo > entry.hi]
            invalidation_anchor = min(deeper, key=lambda level: level.mid) if deeper else entry
            target = nearest_support(level_book, mark)
            boundary = (
                invalidation_anchor.hi + max(invalidation_anchor.uncertainty, 1e-12)
                if invalidation_anchor
                else 0.0
            )
            claim = "trend pullback rejects structural resistance and resumes lower"
            expected_path = "resistance rejection then continuation to underlying support"

        if entry is None or invalidation_anchor is None or target is None:
            raise BlueprintCannotMaterialize("pullback_geometry_incomplete", defer=True)
        if boundary <= 0:
            raise BlueprintCannotMaterialize("invalidation_boundary_invalid")

        digest_payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "frame": opinion.frame_id,
            "entry": entry.id,
            "invalidation": invalidation_anchor.id,
            "target": target.id,
        }
        digest = hashlib.sha256(
            json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode()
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
                "touch_anchor",
                "close_reclaims_anchor",
                900,
                "1h",
                not_before=source_boundary,
            ),
            allocation_frac=0.90,
            on_fail="cancel_leg",
        )
        invalidation = InvalidationSpec(
            anchor_id=invalidation_anchor.id,
            boundary=boundary,
            observation_rule="closed_bar_beyond_boundary",
            noise_buffer=invalidation_anchor.uncertainty,
        )
        target_spec = TargetSpec(
            target_id="tp1",
            anchor_id=target.id,
            band=PriceBand(target.lo, target.hi, target.mid),
            exit_frac=0.60,
        )
        evidence_refs = tuple(item.detector_id for item in opinion.detections)
        thesis = ThesisPlan(
            thesis_id=f"thesis-{digest[:16]}",
            claim=claim,
            evidence_refs=evidence_refs + (entry.id,),
            disqualifiers=("closed_bar_invalidates_structure",),
            eligibility_conditions=("data_healthy", "trend_regime", "cost_edge_pending"),
            geometry_refs=(entry.id, invalidation_anchor.id, target.id),
            expected_path=expected_path,
            invalidation_ref=invalidation_anchor.id,
        )
        return ScenarioCandidate(
            scenario_id=f"scenario-{digest[:20]}",
            input_digest=digest,
            strategy_id=opinion.strategy_id,
            blueprint_id=self.blueprint_id,
            blueprint_version=self.version,
            opinion_id=opinion.opinion_id,
            frame_id=opinion.frame_id,
            symbol=opinion.symbol,
            side=opinion.side,
            style=opinion.style,
            created_at=created_at,
            expires_at=expires_at,
            legs=(leg,),
            invalidation=invalidation,
            payoff=PayoffPlan((target_spec,), "structure_trail", 14400),
            allocation=AllocationPlan(
                {LegRole.LEG1: 0.90}, 0.10, "single structural pullback entry"
            ),
            thesis_plan=thesis,
        )


__all__ = ["PullbackSwingBlueprint"]
