"""S6 geometry for A6_breakdown_short_swing dead-cat breakdown entries.

The STRUCTURE detector owns the dead-cat breakdown leg (trigger close -> rejected
15m EMA20, the full break leg per the BM2/A5 IMPULSE_LEG convention — not the BM3
upper-half truncation) and the re-anchored breakdown stop (rejected 15m EMA20 +
1.50·ATR, a single hard price — the legacy trigger-close anchor translated onto the
V3 retest-limit entry reference line, so ATR > 0 keeps the stop above entry.high
even for deep breakdowns). This blueprint places one retest-limit entry leg on that
break leg, invalidation at that ATR stop, and one target at the nearest LevelBook
support below the entry (the legacy fixed-R:R target is replaced by the LevelBook,
per the slice brief). The stop is degenerate (no separate cushion), so the
invalidation noise buffer is zero. Geometry is fail-closed (04 contract).
"""

from __future__ import annotations

import hashlib
import json

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.scenario.blueprint import (
    AnchorContract,
    BlueprintCannotMaterialize,
    ScenarioBlueprint,
)
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_micro_anchor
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


_TRIGGER_KEY = ("a6_breakdown_retest_limit", "mark_inside_breakdown_leg")
_INVALIDATION_RULE = "a6_closed_bar_recovers_breakdown_stop"
# Mirrors the detector gate: a 1h downtrend premise, so {TREND, TRANSITION} is
# allowed and RANGE/UNKNOWN stay fail-closed (slice-23 design pass).
_ALLOWED_REGIMES = frozenset({MarketRegime.TREND, MarketRegime.TRANSITION})
_RETEST_BARS = 5  # 5 * 900s = 4500s swing patience, mirroring C1/C2
_MAX_HOLDING_BARS = 8
_TF_SECONDS = 900  # M15 trigger cadence


class BreakdownShortSwingBlueprint(ScenarioBlueprint):
    declared_trigger_keys = frozenset({_TRIGGER_KEY})
    declared_invalidation_rules = frozenset({_INVALIDATION_RULE})

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="A6_BREAKDOWN_SHORT_SWING_V1",
            version=1,
            owner_strategy_id="A6_breakdown_short_swing",
            supported_sides=frozenset({Side.SHORT}),
            anchor_contract=AnchorContract(
                all_of=frozenset(
                    {AnchorKind.IMPULSE_LEG.value, AnchorKind.PRIOR_STOP.value}
                )
            ),
        )

    def materialize(self, opinion, level_book, snapshot):
        if snapshot.market_conditions.primary_regime not in _ALLOWED_REGIMES:
            raise BlueprintCannotMaterialize("a6_regime_unsupported", defer=True)
        if opinion.side is not Side.SHORT:
            raise BlueprintCannotMaterialize("a6_side_unsupported")
        leg = require_micro_anchor(opinion, AnchorKind.IMPULSE_LEG)
        stop = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        if any(
            anchor.owner_strategy_id != self.owner_strategy_id
            for anchor in (leg, stop)
        ):
            raise BlueprintCannotMaterialize("a6_micro_anchor_owner_mismatch")

        entry = PriceBand(leg.band.low, leg.band.high, leg.band.mid)
        boundary = stop.band.mid  # degenerate PRIOR_STOP band carries the SL price
        if boundary <= entry.high:
            raise BlueprintCannotMaterialize("a6_short_stop_invalid")

        target = self._select_target(entry, level_book)
        if target is None:
            raise BlueprintCannotMaterialize("a6_no_valid_target")
        target_anchor_id, target_band = target

        created_at = snapshot.captured_at
        # 셋업은 시계가 아니라 가격이 죽인다 (대표님 2026-07-22: "수명을 없애 ... 무효화되면
        # 없애"). expires_at=None = 시간 만료 없음 — 이 시나리오는 invalidation 경계를
        # 가격이 깰 때만 죽는다. 라이브 실측이 근거: scenario_expired 5444 vs
        # structural_invalidation 14 — 타이머가 실제 논제 검증을 388:1로 앞질러 죽였다.
        expires_at = None

        payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "leg": leg.anchor_id,
            "stop": stop.anchor_id,
            "target": target_anchor_id,
            "boundary": boundary,
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        evidence_refs = tuple(item.detector_id for item in opinion.detections)
        legs = (
            LegSpec(
                leg_id="leg1",
                role=LegRole.LEG1,
                anchor_id=leg.anchor_id,
                band=entry,
                trigger=TriggerSpec(
                    _TRIGGER_KEY[0],
                    _TRIGGER_KEY[1],
                    _TF_SECONDS * _RETEST_BARS,
                    Timeframe.M15.value,
                    leg.confirmed_at,
                ),
                allocation_frac=1.0,
                on_fail="cancel_scenario",
            ),
        )
        claim = (
            "a 1h downtrend rejects a 15m dead-cat bounce at the EMA20 and continues "
            "down toward the nearest structural support"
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
            legs=legs,
            invalidation=InvalidationSpec(
                anchor_id=stop.anchor_id,
                boundary=boundary,
                observation_rule=_INVALIDATION_RULE,
                noise_buffer=0.0,
            ),
            payoff=PayoffPlan(
                (TargetSpec("tp1", target_anchor_id, target_band, 1.0),),
                "structure_trail_while_downtrend_holds",
                _TF_SECONDS * _MAX_HOLDING_BARS,
            ),
            allocation=AllocationPlan(
                {LegRole.LEG1: 1.0},
                0.0,
                "single closed-bar dead-cat breakdown entry toward the nearest support",
            ),
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=claim,
                evidence_refs=evidence_refs + (leg.anchor_id, stop.anchor_id),
                disqualifiers=(
                    "downtrend_bias_flipped",
                    "dead_cat_bounce_reclaimed_ema20",
                    "target_distance_consumed_by_execution_cost",
                ),
                eligibility_conditions=(
                    "closed_bar_data_healthy",
                    "risk_overlays_absent",
                    "cost_edge_pending",
                ),
                geometry_refs=(leg.anchor_id, stop.anchor_id, target_anchor_id),
                expected_path="the dead-cat rejection holds and price extends to the nearest support",
                invalidation_ref=stop.anchor_id,
            ),
        )

    @staticmethod
    def _select_target(entry, level_book):
        candidates = [level for level in level_book.supports if level.hi < entry.low]
        if candidates:
            level = max(candidates, key=lambda item: item.hi)
            return level.id, PriceBand(level.lo, level.hi, level.mid)
        return None


__all__ = ["BreakdownShortSwingBlueprint"]
