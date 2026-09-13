"""Exact S6 retrace geometry for BM1 controlled momentum impulses."""

from __future__ import annotations

import hashlib
import json

from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, LocationRule, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_micro_anchor
from auto_trade.scenario.models import AllocationPlan, InvalidationSpec, LegRole, LegSpec, PayoffPlan, PriceBand, ScenarioCandidate, TargetSpec, ThesisPlan, TriggerSpec
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import AnchorKind, Side


class MomentumBurstScalpBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 레벨북을 아예 읽지 않는다(``del level_book``) — 기하는 measured-move 원점 봉이다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset(
        {
            (
                "bm1_shallow_impulse_retrace",
                "new_closed_15m_reclaims_retrace_after_source_impulse",
            )
        }
    )
    declared_invalidation_rules = frozenset(
        {"closed_15m_breaks_impulse_origin_with_prior_atr_buffer"}
    )
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.MOMENTUM
    runner_fraction = 0.5
    # Impulse-origin invalidation and a single 7200s payoff plan: keep one entry.
    second_entry = "NONE"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="BM1_MOMENTUM_BURST_SCALP_V1",
            version=1,
            owner_strategy_id="BM1_momentum_burst_scalp",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(
                all_of=frozenset(
                    {
                        AnchorKind.IMPULSE_ORIGIN.value,
                        AnchorKind.IMPULSE_LEG.value,
                        AnchorKind.PRIOR_STOP.value,
                        AnchorKind.MEASURED_MOVE.value,
                    }
                )
            ),
        )

    def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
        del level_book
        if snapshot.market_conditions.primary_regime is not MarketRegime.TREND:
            raise BlueprintCannotMaterialize("bm1_regime_unsupported", defer=True)
        origin = require_micro_anchor(opinion, AnchorKind.IMPULSE_ORIGIN)
        impulse = require_micro_anchor(opinion, AnchorKind.IMPULSE_LEG)
        stop = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        projection = require_micro_anchor(opinion, AnchorKind.MEASURED_MOVE)
        anchors = (origin, impulse, stop, projection)
        if any(anchor.owner_strategy_id != self.owner_strategy_id for anchor in anchors):
            raise BlueprintCannotMaterialize("bm1_micro_anchor_owner_mismatch")

        if opinion.side is Side.LONG:
            amplitude = impulse.band.high - origin.band.high
            entry_low = impulse.band.high - 0.40 * amplitude
            entry_high = impulse.band.high - 0.25 * amplitude
            boundary = stop.band.low
            target = projection.band.mid
            valid = boundary < origin.band.low <= entry_low < entry_high < impulse.band.high < target
            claim = "a controlled upward M15 impulse resumes after a bounded shallow retrace"
        else:
            amplitude = origin.band.low - impulse.band.low
            entry_low = impulse.band.low + 0.25 * amplitude
            entry_high = impulse.band.low + 0.40 * amplitude
            boundary = stop.band.high
            target = projection.band.mid
            valid = target < impulse.band.low < entry_low < entry_high <= origin.band.high < boundary
            claim = "a controlled downward M15 impulse resumes after a bounded shallow rebound"
        if amplitude <= 0 or not valid:
            raise BlueprintCannotMaterialize("bm1_impulse_geometry_invalid")
        entry = PriceBand(entry_low, entry_high, (entry_low + entry_high) / 2.0)
        target_band = PriceBand(target, target, target)
        risk = entry.high - boundary if opinion.side is Side.LONG else boundary - entry.low
        reward = target - entry.high if opinion.side is Side.LONG else entry.low - target
        if risk <= 0 or reward <= 0 or reward < risk:
            raise BlueprintCannotMaterialize("bm1_gross_geometry_below_one_to_one")

        payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "origin": origin.anchor_id,
            "impulse": impulse.anchor_id,
            "stop": stop.anchor_id,
            "projection": projection.anchor_id,
            "entry": (entry.low, entry.reference, entry.high),
            "boundary": boundary,
            "target": target,
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        created_at = snapshot.captured_at
        # 셋업은 시계가 아니라 가격이 죽인다 (대표님 2026-07-22: "수명을 없애 ... 무효화되면
        # 없애"). expires_at=None = 시간 만료 없음 — 이 시나리오는 invalidation 경계를
        # 가격이 깰 때만 죽는다. 라이브 실측이 근거: scenario_expired 5444 vs
        # structural_invalidation 14 — 타이머가 실제 논제 검증을 388:1로 앞질러 죽였다.
        expires_at = None
        evidence_refs = tuple(item.detector_id for item in opinion.detections)
        # S12 집행 성격: closed-bar 확정(reclaim/돌파)이 트리거다 — 확정 순간 시장은 이미 밴드
        # 밖이고 논지는 그 순간부터 소멸하므로 대기가 곧 기회 소실이다. 그래서 총비용 비교에
        # 넘기지 않고 ``AGGRESSIVE_REQUIRED``(기본값) 을 유지한다 = resolver 첫 분기에서 taker.
        leg = LegSpec(
            leg_id="leg1",
            role=LegRole.LEG1,
            anchor_id=impulse.anchor_id,
            band=entry,
            trigger=TriggerSpec(
                "bm1_shallow_impulse_retrace",
                "new_closed_15m_reclaims_retrace_after_source_impulse",
                1800,
                "15m",
                impulse.confirmed_at,
            ),
            allocation_frac=1.0,
            on_fail="cancel_scenario",
        )
        return ScenarioCandidate(
            second_entry=self.second_entry,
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
            invalidation=InvalidationSpec(
                anchor_id=stop.anchor_id,
                boundary=boundary,
                observation_rule="closed_15m_breaks_impulse_origin_with_prior_atr_buffer",
                noise_buffer=abs(boundary - stop.band.mid),
            ),
            payoff=PayoffPlan(
                (TargetSpec("tp1", projection.anchor_id, target_band, 0.70),),
                "trail_remaining_30_percent_while_impulse_structure_and_trend_hold",
                7200,
            ),
            allocation=AllocationPlan(
                {LegRole.LEG1: 1.0},
                0.0,
                "single bounded retrace; no close chase and no averaging leg",
            ),
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=claim,
                evidence_refs=evidence_refs + tuple(anchor.anchor_id for anchor in anchors),
                disqualifiers=(
                    "impulse_origin_failed",
                    "relative_volume_became_climax_like",
                    "trend_alignment_ended",
                    "execution_cost_consumed_measured_move",
                ),
                eligibility_conditions=(
                    "closed_h1_m15_data_healthy",
                    "risk_overlays_absent",
                    "new_closed_retrace_reclaim_required",
                ),
                geometry_refs=tuple(anchor.anchor_id for anchor in anchors),
                expected_path="price retraces shallowly, reclaims the impulse leg, and extends toward one measured move",
                invalidation_ref=stop.anchor_id,
            ),
        )


__all__ = ["MomentumBurstScalpBlueprint"]
