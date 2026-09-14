"""Shared ladder (2nd-entry / ADD leg) assembly for weapon-owned geometry.

WHY (대표님 2026-07-21): pullback/continuation weapons should plan a *conditional* second
entry — a scale-in at a better price on a healthy pullback, NOT a martingale average-down. The
firing decision is a DYNAMIC composite judgment made in the 08 manage lane
(:func:`auto_trade.position.adds.classify_add_situations` + :func:`~auto_trade.position.adds.add_favorability`);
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

from auto_trade.setup.models import (
    AllocationPlan,
    LegRole,
    LegSpec,
    PriceBand,
    ScenarioCandidate,
    TriggerSpec,
)
from auto_trade.strategies.models import EvidenceGroup, Side

# The (event, confirmation) trigger key stamped on every ADD rung leg. A weapon that opts into a
# ladder MUST add this to its ``declared_trigger_keys`` so the blueprint-declaration contract accepts
# the ADD leg. The rung is consumed by the 08 manage lane, not the 05 entry watcher, so the key is
# declaration bookkeeping — never actually evaluated by an entry trigger registry.
LADDER_ADD_TRIGGER_KEY = ("ladder_add_rung", "manage_lane_dip_hold_resume_in_band")


@dataclass(frozen=True)
class LadderPolicy:
    """Minimum planned improvement, already resolved from the runtime round-trip cost."""

    min_rung_improvement_fraction: float

    def __post_init__(self) -> None:
        value = self.min_rung_improvement_fraction
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0.0):
            raise ValueError("min_rung_improvement_fraction must be finite and non-negative")


DEFAULT_LADDER_POLICY = LadderPolicy(0.0)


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
    # -- rung 실익은 여기서 판정하지 않는다 (S03 교정 3차 C, 2026-09-08) --------------
    # 2026-07-22 판은 rung 깊이가 왕복 수수료의 ``1 / max_entry_cost_r`` (= 3.03) 배를 넘어야
    # 통과시켰다. 그 배수는 06 진입 게이트에서 빌려온 임의값이었고, **구조적으로 유효한 rung 을
    # 도면 단계에서 통째로 없애** 08 관리 레인이 그 band 를 아예 받지 못하게 만들었다(실측:
    # A materializer LONG 진입밴드 [100, 100.1] · 무효화 99.6 · 목표 101 → 개선폭 0.20% <
    # 0.10%/0.33 = 0.30303% 로 ADD leg 소멸. 그 rung 의 공용 계약 순보상은 **+1.031**, 즉
    # 실제로는 비용을 갚고도 남는 자리였다).
    #
    # 도면은 **구조**를 선언하고 경제·자원 판정은 공용 계약이 소유한다: 06 ADD 레인이 그 rung 을
    # 살아 있는 스톱 좌표로 다시 풀어 순보상이 왕복 집행 비용을 갚는지 보고
    # (``risk/management.py`` ``add_rung_reward_under_fee_floor`` — 저장된 rung 도 **현재** 요율로
    # 재평가된다), 사이징·증거금·청산 버퍼가 min-combine 과 체결 시 자원 재검
    # (``app/manage_execution._add_allocation_reason``)에서 다시 걸린다. 그러므로 여기서 한 번 더
    # 임의 배수로 거르는 것은 보호가 아니라 **공급 차단**이다(새 고정 배수로 바꾸는 것도 같은 병).
    #
    # 2026-07-22 조사(41일 BTC/ETH 1m, 사이즈 정규화 + 블록 부트스트랩)의 결론은 그대로 유효하고,
    # 오히려 이 삭제의 근거다: "평단 개선"은 회계 산물이라 판정 기준이 될 수 없고, 2 번째 진입은
    # **자기 가격에서 독립적으로 +EV** 여야 한다 — 그 판정을 하는 곳이 06 이지 04 의 배수가 아니다.
    # 그때 관측된 rung-체결 시 승률 저하(8~27% vs 55~85%)는 08 ADD 발화 조건(dip-hold-resume)과
    # 09 귀인이 재는 축이며, 도면에서 rung 을 지워 버리면 그 축을 잴 표본 자체가 생기지 않는다.

    def __post_init__(self) -> None:
        for name in (
            "leg1_frac_high_conf",
            "leg1_frac_low_conf",
            "cash_reserve_frac",
            "rung_depth_frac",
            "rung_half_width_frac",
            "boundary_margin_frac",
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

    이 함수는 **구조만** 판정한다 — 이 rung 이 비용을 갚는가 · 자본이 받치는가는 06 ADD 레인과
    체결 시 자원 재검이 공용 계약으로 소유한다(``LadderConfig`` 의 "rung 실익은 여기서 판정하지
    않는다" 참조).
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
            f"ladder_geometry_unavailable:{single_leg_reason}",
        )
    low, high, ref = band
    confidence = opinion_confidence(opinion)
    leg1_frac, add_frac = ladder_split(confidence, config)
    graded_leg1 = dataclasses.replace(leg1, allocation_frac=leg1_frac)
    # S12 집행 성격: ADD 는 이번 슬라이스에서도 항상 taker 다(설계 §① — ADD 는 fresh MARKET
    # 재승인 계약). 기본값 ``AGGRESSIVE_REQUIRED`` 를 그대로 두고 06/07 은 ENTRY 에서만
    # passive 를 조립한다(``app/entry_service`` 의 ``action is OrderAction.ENTRY`` 조건).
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


def apply_ladder_economics(
    candidate: ScenarioCandidate, policy: LadderPolicy,
) -> ScenarioCandidate:
    """Deepen an under-cost rung without crossing structural clearance, else reserve it.

    Like 06 ADD (risk/management.py), compare the conservative LEG1 reference with the
    rung's adverse edge. Birth has no fill yet: LEG1's band reference stands in for
    position.entry_price. The final materializer identity binds the changed legs.
    """
    if policy.min_rung_improvement_fraction == 0.0 or candidate.second_entry == "NONE":
        return candidate
    leg1 = next((leg for leg in candidate.legs if leg.role is LegRole.LEG1), None)
    if leg1 is None or not any(leg.role is LegRole.ADD for leg in candidate.legs):
        return candidate
    is_long = candidate.side is Side.LONG
    economic_reference = (
        min(leg1.band.low, leg1.band.reference) if is_long
        else max(leg1.band.high, leg1.band.reference)
    )
    required = policy.min_rung_improvement_fraction * economic_reference
    boundary = candidate.invalidation.boundary
    gap = economic_reference - boundary if is_long else boundary - economic_reference
    margin = LadderConfig().boundary_margin_frac * gap
    legs = []
    for leg in candidate.legs:
        if leg.role is not LegRole.ADD:
            legs.append(leg)
            continue
        adverse_entry = leg.band.high if is_long else leg.band.low
        rung_improvement = abs(economic_reference - adverse_entry)
        favorable = adverse_entry < economic_reference if is_long else adverse_entry > economic_reference
        if favorable and rung_improvement >= required:
            legs.append(leg)
            continue
        half_width = (leg.band.high - leg.band.low) / 2.0
        # One representable step deeper prevents subtraction rounding below the floor.
        adverse_entry = math.nextafter(
            economic_reference - required if is_long else economic_reference + required,
            -math.inf if is_long else math.inf,
        )
        low, high = (
            (adverse_entry - 2.0 * half_width, adverse_entry) if is_long
            else (adverse_entry, adverse_entry + 2.0 * half_width)
        )
        fits = (
            gap > 0 and math.isfinite(low) and math.isfinite(high) and 0 < low < high
            and (boundary + margin < low < high < economic_reference if is_long
                 else economic_reference < low < high < boundary - margin)
        )
        if not fits:
            # Keep the admitted LEG1 size; the removed ADD budget becomes cash reserve.
            # Preserve the existing single-leg fallback reason-prefix contract.
            return dataclasses.replace(
                candidate,
                legs=(leg1,),
                allocation=AllocationPlan(
                    {LegRole.LEG1: leg1.allocation_frac},
                    1.0 - leg1.allocation_frac,
                    "ladder_geometry_unavailable:ladder_economics_under_fee_floor",
                ),
            )
        center = adverse_entry - half_width if is_long else adverse_entry + half_width
        legs.append(dataclasses.replace(leg, band=PriceBand(low, high, center)))
    if tuple(legs) == candidate.legs:
        return candidate
    return dataclasses.replace(candidate, legs=tuple(legs))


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
    "DEFAULT_LADDER_POLICY",
    "LADDER_ADD_TRIGGER_KEY",
    "LadderConfig",
    "LadderPolicy",
    "add_rung_band",
    "apply_ladder_economics",
    "ALLOCATION_CONFIDENCE_GROUPS",
    "ladder_add_trigger",
    "ladder_legs_and_allocation",
    "ladder_split",
    "opinion_confidence",
]
