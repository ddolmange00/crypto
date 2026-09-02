"""Shared ladder (2nd-entry / ADD leg) assembly for weapon-owned geometry.

WHY (대표님 2026-07-21): pullback/continuation weapons should plan a *conditional* second
entry — a scale-in at a better price on a healthy pullback, NOT a martingale average-down. The
firing decision is a DYNAMIC composite judgment made in the 08 manage lane
(:func:`auto_trade.manage.adds.classify_add_situations` + :func:`~auto_trade.manage.adds.add_favorability`);
this module only *plans* the reserved ADD rung + the grade-differentiated split.

TWO things this module produces, both fail-closed and structure-anchored (0-A — no fabricated level):

1. **The ADD rung band** = a PULLBACK zone anchored strictly BETWEEN the LEG1 entry and the
   scenario's invalidation boundary — two REAL structural levels the weapon already computed. The
   rung sits a configurable retrace-depth into that gap, kept clear of BOTH edges (never at the
   entry = not a chase, never at the invalidation = adding into a break). This is universal: every
   pullback/continuation weapon has an (entry band, adverse-side invalidation boundary) pair, so no
   per-weapon bespoke anchor is invented. A degenerate gap returns ``None`` → the weapon falls back
   to its single-leg candidate (byte-identical), never a fabricated rung.

2. **The grade-differentiated split** (feedback_high_return 차등 매매): a higher-confidence setup
   reserves MORE of the FIXED per-trade risk budget for the (better-priced) 2nd entry. This is
   expressed as a SMALLER ``LegRole.LEG1`` ``allocation_frac`` — which IS consumed at entry sizing
   (``risk/sizing.py`` ``risk_fraction * allocation_frac``), so the effect is REAL, not a facade.
   The 08 ADD then sizes to fill the REMAINING per-trade budget
   (``risk/management.py`` ``resolve_leg_sizing`` with ``allocation_frac=1.0`` minus
   ``existing_leg_risk_cash``), so LEG1 + ADD together stay at the SAME per-trade R regardless of
   grade (총 리스크 불변). The declared ``AllocationPlan`` ADD fraction documents the reserved split
   and satisfies the ``ScenarioCandidate`` leg==allocation invariant; the split is realized through
   LEG1's consumed fraction, and the consumer (06/07) is NOT touched. The declared ``cash_reserve_frac``
   defaults to ``0.0`` (grok+quant S2 정합) so the plan's declared reserve MATCHES the realized zero
   reserve — the 08 ADD deploys the full remaining R, reclaiming any nominal cash hold-back, so a
   non-zero declaration would misstate realization (a real hold-back would need the risk lane to honor
   ``1 - cash_reserve``, out of scope). The single-leg FALLBACK path keeps the weapon's own
   ``fallback_reserve_frac`` — genuinely realized there, since no ADD leg reclaims it.

The ADD leg is a **08-managed rung, never a 05 entry** — ``app/watch.py`` excludes ``LegRole.ADD``
from the entry-arming loop so it is never armed as a phantom isolated position; it lives as a
``LegState.WAITING`` scenario leg that ``_planned_add_leg`` surfaces to the manage tick.

Every default below cites a documented basis and is a forward-reweight target (09 IC), the same
discipline as the conviction / soft-fact / risk-score priors — NOT an intuited magic constant.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple

from auto_trade.scenario.models import (
    AllocationPlan,
    LegRole,
    LegSpec,
    PriceBand,
    TriggerSpec,
)
from auto_trade.scenario.geometry_primitives.structural_target import StructuralTargetPolicy
from auto_trade.strategy.models import EvidenceGroup, Side

# The (event, confirmation) trigger key stamped on every ADD rung leg. A weapon that opts into a
# ladder MUST add this to its ``declared_trigger_keys`` so the blueprint-declaration contract accepts
# the ADD leg. The rung is consumed by the 08 manage lane, not the 05 entry watcher, so the key is
# declaration bookkeeping — never actually evaluated by an entry trigger registry.
LADDER_ADD_TRIGGER_KEY = ("ladder_add_rung", "manage_lane_dip_hold_resume_in_band")


@dataclass(frozen=True)
class LadderConfig:
    """Validated ladder split + rung-geometry priors (documented, forward-reweight targets).

    Split (grade -> LEG1 fraction, DECREASING in confidence so a stronger setup reserves more for
    the 2nd entry): ``leg1_frac_high_conf`` at confidence 1.0, ``leg1_frac_low_conf`` at 0.0. The
    declared ADD fraction = ``(1 - cash_reserve_frac) - leg1_frac`` with ``cash_reserve_frac`` a
    DOCUMENTARY field (see below) defaulting to ``0.0`` so the declared plan matches the realized
    full-R deployment. Basis: a standard discretionary scale-in commits the majority-to-half at the
    first (worse) price and reserves the rest for a confirmed pullback; the band 0.55..0.80 keeps LEG1
    the majority at every grade while giving a strong setup a materially larger reserved 2nd entry.
    Only the LEG1 fraction is REALIZED (consumed at entry sizing); the declared ADD fraction is
    documentary (the 08 ADD sizes to the full remaining per-trade R, allocation_frac=1.0).

    Rung geometry (fractions of the entry->invalidation gap): ``rung_depth_frac`` = how deep into the
    gap the rung center sits (0.5 = a meaningful mid-pullback, neither a shallow touch nor near the
    invalidation), ``rung_half_width_frac`` = the rung band half-width, ``boundary_margin_frac`` =
    the minimum clearance kept from the invalidation boundary (so a filled rung never sits on the
    break). A rung that cannot satisfy both clearances is rejected (single-leg fallback).
    """

    leg1_frac_high_conf: float = 0.55
    leg1_frac_low_conf: float = 0.80
    # DOCUMENTARY ONLY (grok+quant S2 정합, 2026-07-21): the ladder's declared ADD ``add_reserve_frac``
    # is NOT realized as a held-back cash buffer. The 08 ADD sizes to fill the FULL per-trade R net of
    # the existing leg (``risk/management.py`` ``resolve_leg_sizing`` with ``allocation_frac=1.0`` minus
    # ``existing_leg_risk_cash``), so whatever the plan declares reserved is reclaimed by the ADD. The
    # only honest declared value that MATCHES realization is therefore ``0.0`` (declaration == the
    # realized zero reserve). Per-trade R stays ≤1R via ``existing_leg_risk_cash`` netting regardless
    # (총 리스크 불변), so this is a documentary/accounting reconciliation, not a risk change. (A real
    # 5% hold-back would require the sizing lane to honor ``1 - cash_reserve``; that is a risk-path
    # change out of this slice's scope. The single-leg fallback's ``fallback_reserve_frac`` IS genuinely
    # realized — no ADD leg exists there to reclaim it.)
    cash_reserve_frac: float = 0.0
    rung_depth_frac: float = 0.50
    rung_half_width_frac: float = 0.12
    boundary_margin_frac: float = 0.15
    # -- 수수료 대비 rung 실익 게이트 (2026-07-22) ---------------------------------
    # A 2nd entry only helps if the better average price it buys EXCEEDS what the extra round trip
    # costs. For one unit of ADD size the benefit is the rung's depth below/above entry and the cost
    # is that unit's round-trip fee, so ``add_frac`` cancels and the whole question reduces to
    #     rung_depth_fraction_of_price / round_trip_fee >= min_rung_fee_multiple
    #
    # Live measurement is why this exists (전 시나리오 실측): C1 median gap 1.149% -> rung depth
    # 0.574% -> 7.2x (worth it), but A6 gap 0.310% -> depth 0.155% -> 1.9x and RF3 gap 0.298% ->
    # 1.9x, i.e. the fee eats about half the averaging benefit. Wiring a ladder into those without
    # this gate would have shipped a straight -EV 2nd entry — the SAME failure mode as the protective
    # stop that got crushed inside the fee band earlier the same day.
    #
    # The multiple is NOT a new invented number: it is ``1 / RiskLimits.max_entry_cost_r`` (0.33),
    # the identical "a cost may not exceed a third of the benefit" invariant the 06 entry gate
    # already enforces. Failing the gate is not an error — ``add_rung_band`` returns ``None`` and the
    # caller falls back to its single leg, which is exactly the pre-existing degenerate-gap path.
    #
    # ⚠️ THIS IS A NECESSARY CONDITION, NOT A SUFFICIENT ONE (2026-07-22 조사 반증). A dedicated study
    # (41일 BTC/ETH 1m, 사이즈 정규화 + 블록 부트스트랩) showed the framing above is INCOMPLETE:
    #   * "Average-price improvement" is an ACCOUNTING ARTEFACT, not a gain. Adding lower always
    #     improves the average, so it cannot be the deciding metric. Leg 1 is sunk; the 2nd entry is
    #     justified only if it is INDEPENDENTLY +EV at ITS OWN price.
    #   * Measured adverse selection says it often is not: trades whose rung filled won 8~27% of the
    #     time versus 55~85% for trades whose rung did NOT fill. A rung fills precisely when the
    #     thesis is breaking (the Linnainmaa/Handa-Schwartz limit-order selection effect).
    #   * The only statistically significant benefit found was the maker/taker fee differential, and
    #     our entry path is TAKER-ONLY (``simulate_aggressive_fill``; ``app/fees`` states the maker
    #     rate has "no live consumer yet"), so that benefit does not exist for us today.
    # This gate is kept because it is strictly protective — it blocked A6 on 128/128 live scenarios —
    # but it must NOT be read as proof that a passing rung is profitable. Establishing that needs the
    # 2nd entry's own forward EV, which is not measured yet.
    # 위 실측 배수(C1 7.2x · A6 1.9x · RF3 1.9x)는 왕복 **0.08%** 시절 계산이다. 2026-07-26 실제
    # 수수료 확인으로 왕복은 0.10% 가 됐고(taker 0.05%), 같은 갭이면 배수는 0.8 배로 줄어든다
    # (C1 5.7x · A6 1.55x) — 게이트가 더 조여지는 방향이라 위 결론(A6/RF3 차단)은 유지된다.
    # 수수료만 계상한다(지연 슬리피지 제외): rung 실익 판정은 04 집행-가능성이 따로 소유하는
    # 집행 tail 과 이중 계상되면 안 된다.
    round_trip_fee_fraction: float = 0.0010
    min_rung_fee_multiple: float = 1.0 / 0.33

    @classmethod
    def from_target_policy(cls, policy: StructuralTargetPolicy) -> "LadderConfig":
        """Bind ADD economics to the composition-injected fee/benefit policy."""
        if not isinstance(policy, StructuralTargetPolicy):
            raise TypeError("policy must be a StructuralTargetPolicy")
        return cls(
            round_trip_fee_fraction=policy.round_trip_fee_fraction,
            min_rung_fee_multiple=1.0 / policy.max_cost_to_reward,
        )

    def __post_init__(self) -> None:
        for name in (
            "leg1_frac_high_conf",
            "leg1_frac_low_conf",
            "cash_reserve_frac",
            "rung_depth_frac",
            "rung_half_width_frac",
            "boundary_margin_frac",
            "round_trip_fee_fraction",
            "min_rung_fee_multiple",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if not 0.0 < self.leg1_frac_high_conf <= self.leg1_frac_low_conf < 1.0:
            raise ValueError("require 0 < leg1_frac_high_conf <= leg1_frac_low_conf < 1")
        if not 0.0 <= self.cash_reserve_frac < 1.0:
            raise ValueError("cash_reserve_frac must be in [0, 1)")
        # The largest LEG1 (low confidence) plus cash must leave a strictly positive ADD reserve.
        if self.leg1_frac_low_conf + self.cash_reserve_frac >= 1.0:
            raise ValueError("leg1_frac_low_conf + cash_reserve_frac must be below 1 (ADD needs room)")
        if not 0.0 < self.rung_depth_frac < 1.0:
            raise ValueError("rung_depth_frac must be in (0, 1)")
        if not 0.0 < self.rung_half_width_frac < 0.5:
            raise ValueError("rung_half_width_frac must be in (0, 0.5)")
        if not 0.0 <= self.boundary_margin_frac < 1.0:
            raise ValueError("boundary_margin_frac must be in [0, 1)")


ALLOCATION_CONFIDENCE_GROUPS = frozenset(
    {
        EvidenceGroup.STRUCTURE,
        EvidenceGroup.VOLUME_FLOW,
        EvidenceGroup.TREND_MOMENTUM,
        EvidenceGroup.POSITIONING_SENTIMENT,
        EvidenceGroup.EXECUTION_LIQUIDITY,
    }
)


def opinion_confidence(opinion) -> float:
    """A [0, 1] geometry confidence from explicitly admitted evidence groups.

    N5 introduces ``CROSS_ASSET_MACRO`` as contextual evidence.  It is deliberately excluded until
    its forward relation is measured: merely attaching a new evidence group must not silently alter
    LEG1/ADD allocation.  Adding a group to this allowlist is therefore an explicit allocation-policy
    change, not a side effect of detector registration.  An empty admitted mapping -> neutral 0.5.
    """
    scores = [
        float(v)
        for group, v in opinion.group_scores.items()
        if group in ALLOCATION_CONFIDENCE_GROUPS
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))
    ]
    if not scores:
        return 0.5
    return max(0.0, min(1.0, sum(scores) / len(scores)))


def ladder_split(confidence: float, config: LadderConfig) -> Tuple[float, float]:
    """(leg1_frac, add_frac) for a [0, 1] confidence — LEG1 shrinks as confidence rises.

    ``leg1_frac`` interpolates from ``leg1_frac_low_conf`` (confidence 0) down to
    ``leg1_frac_high_conf`` (confidence 1); ``add_frac = (1 - cash_reserve_frac) - leg1_frac`` is the
    reserved 2nd-entry split (grows with confidence). Both are in (0, 1] and, with the cash reserve,
    sum to ``1 - cash_reserve_frac <= 1`` (the ScenarioCandidate budget invariant).
    """
    c = 0.0 if not math.isfinite(confidence) else max(0.0, min(1.0, confidence))
    span = config.leg1_frac_low_conf - config.leg1_frac_high_conf
    leg1_frac = config.leg1_frac_low_conf - c * span
    add_frac = (1.0 - config.cash_reserve_frac) - leg1_frac
    return leg1_frac, add_frac


def _rung_clears_fee(entry_ref: float, depth: float, config: LadderConfig) -> bool:
    """True when averaging in at this rung earns materially more than the extra round trip costs.

    ``depth`` is the rung centre's distance from the entry reference, in price. Per unit of ADD size
    the benefit is ``depth / entry_ref`` and the cost is one round-trip fee, so the ADD fraction
    cancels and the test is a pure geometry-vs-fee ratio. See ``LadderConfig`` for why the multiple
    is the 06 entry gate's own invariant rather than a fresh constant.
    """
    if not (math.isfinite(entry_ref) and entry_ref > 0 and math.isfinite(depth) and depth > 0):
        return False
    benefit = depth / entry_ref
    return benefit >= config.round_trip_fee_fraction * config.min_rung_fee_multiple


def add_rung_band(
    side: Side,
    entry_band: PriceBand,
    invalidation_boundary: float,
    config: LadderConfig,
) -> Optional[Tuple[float, float, float]]:
    """The (low, high, reference) ADD rung band inside the entry->invalidation pullback gap, or None.

    LONG: anchored below ``entry_band.low`` toward the (lower) invalidation boundary. SHORT: anchored
    above ``entry_band.high`` toward the (higher) boundary. The rung center sits ``rung_depth_frac``
    into the gap, spans ``±rung_half_width_frac`` of the gap, and MUST stay clear of both the entry
    edge (a pullback, not a chase) and the boundary (``boundary_margin_frac`` clearance — not adding
    into a break). Returns ``None`` on any degenerate / non-finite geometry (single-leg fallback),
    never a fabricated rung.
    """
    if not isinstance(side, Side):
        raise ValueError("side must be a Side")
    for value in (entry_band.low, entry_band.high, invalidation_boundary):
        if not math.isfinite(value):
            return None
    if side is Side.LONG:
        entry_ref = entry_band.low
        gap = entry_ref - invalidation_boundary  # positive: boundary below entry
        if gap <= 0:
            return None
        center = entry_ref - config.rung_depth_frac * gap
        half = config.rung_half_width_frac * gap
        low, high = center - half, center + half
        floor = invalidation_boundary + config.boundary_margin_frac * gap
        if not (low > floor and high < entry_ref and low > 0):
            return None
        if not _rung_clears_fee(entry_ref, entry_ref - center, config):
            return None
    else:
        entry_ref = entry_band.high
        gap = invalidation_boundary - entry_ref  # positive: boundary above entry
        if gap <= 0:
            return None
        center = entry_ref + config.rung_depth_frac * gap
        half = config.rung_half_width_frac * gap
        low, high = center - half, center + half
        ceiling = invalidation_boundary - config.boundary_margin_frac * gap
        if not (high < ceiling and low > entry_ref and low > 0):
            return None
        if not _rung_clears_fee(entry_ref, center - entry_ref, config):
            return None
    if not (0 < low < high):
        return None
    return (float(low), float(high), float(center))


def ladder_legs_and_allocation(
    *,
    leg1: LegSpec,
    side: Side,
    invalidation_boundary: float,
    opinion,
    config: LadderConfig,
    add_trigger: TriggerSpec,
    add_anchor_id: str,
    fallback_reserve_frac: float,
    single_leg_reason: str,
    ladder_reason: str,
) -> Tuple[Tuple[LegSpec, ...], AllocationPlan]:
    """Return (legs, allocation): a 2-leg ladder when a valid rung anchors, else the single leg.

    Ladder path: rebuild ``leg1`` with the grade-differentiated ``leg1_frac`` (smaller for a stronger
    setup) and append a ``LegRole.ADD`` rung on the structure-anchored pullback band. Fallback path
    (no valid rung geometry): return ``(leg1,)`` with an ``AllocationPlan`` that reproduces the
    weapon's ORIGINAL split (``leg1.allocation_frac`` + ``fallback_reserve_frac``) — byte-identical to
    the pre-ladder candidate so a degenerate gap never changes existing behavior.
    """
    band = add_rung_band(side, leg1.band, invalidation_boundary, config)
    if band is None:
        return (leg1,), AllocationPlan(
            {LegRole.LEG1: leg1.allocation_frac},
            fallback_reserve_frac,
            single_leg_reason,
        )
    low, high, ref = band
    confidence = opinion_confidence(opinion)
    leg1_frac, add_frac = ladder_split(confidence, config)
    graded_leg1 = dataclasses.replace(leg1, allocation_frac=leg1_frac)
    add_leg = LegSpec(
        leg_id="add1",
        role=LegRole.ADD,
        anchor_id=add_anchor_id,
        band=PriceBand(low, high, ref),
        trigger=add_trigger,
        allocation_frac=add_frac,
        on_fail="cancel_leg",
    )
    allocation = AllocationPlan(
        {LegRole.LEG1: leg1_frac, LegRole.ADD: add_frac},
        config.cash_reserve_frac,
        ladder_reason,
    )
    return (graded_leg1, add_leg), allocation


def ladder_add_trigger(
    *,
    timeframe: str,
    max_wait_seconds: int,
    not_before: Optional[datetime],
) -> TriggerSpec:
    """The descriptive TriggerSpec stamped on the ADD rung leg.

    The rung is consumed by the 08 manage lane (a confirmed dip-hold-resume inside the band), NOT the
    05 entry watcher (``app/watch.py`` skips ``LegRole.ADD``), so this trigger is documentation of the
    intended fire condition — never evaluated by the entry lane. It still must be a valid TriggerSpec.
    """
    return TriggerSpec(
        LADDER_ADD_TRIGGER_KEY[0],
        LADDER_ADD_TRIGGER_KEY[1],
        max_wait_seconds,
        timeframe,
        not_before,
    )


__all__ = [
    "LADDER_ADD_TRIGGER_KEY",
    "LadderConfig",
    "add_rung_band",
    "ALLOCATION_CONFIDENCE_GROUPS",
    "ladder_add_trigger",
    "ladder_legs_and_allocation",
    "ladder_split",
    "opinion_confidence",
]
