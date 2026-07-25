"""Pure strategy-coordinate observations for the single 08 judgment lattice.

Reaching a target or approaching invalidation does not itself submit, reduce, or add an order.
The facts are deliberately P4 HOLD observations: existing higher-priority signal decay, barrier
rejection, hard invalidation, liquidation, protection and kill facts decide risk reduction, while
the existing P5 augmentation lane may still assemble a separately confirmed/re-approved ADD.
"""

from __future__ import annotations

from typing import List

from auto_trade.manage.models import Situation, SituationFact
from auto_trade.manage.ports import ManageFrame
from auto_trade.strategy.models import Side


def classify_judgment_zone_situations(
    frame: ManageFrame,
) -> tuple[SituationFact, ...]:
    position = frame.position
    side = position.side
    mark = frame.mark_price
    frame_ref = f"frame:{frame.frame_id}"
    facts: List[SituationFact] = []

    policy = position.exit_policy
    ceiling = None if policy is None else policy.structural_ceiling
    if ceiling is not None:
        target_edge = ceiling.low if side is Side.LONG else ceiling.high
        target_is_gain_side = (
            target_edge > position.entry_price
            if side is Side.LONG
            else target_edge < position.entry_price
        )
        reached = mark >= target_edge if side is Side.LONG else mark <= target_edge
        if target_is_gain_side and reached:
            facts.append(
                SituationFact(
                    situation=Situation.TARGET_ZONE_REACHED,
                    observed_at=frame.observed_at,
                    evidence_refs=(
                        frame_ref,
                        f"mark:{mark}",
                        f"target_zone_near_edge:{target_edge}",
                    ),
                )
            )

    judgment = position.invalidation_judgment_price
    if judgment is not None:
        approached = mark <= judgment if side is Side.LONG else mark >= judgment
        if approached:
            facts.append(
                SituationFact(
                    situation=Situation.INVALIDATION_ZONE_APPROACHED,
                    observed_at=frame.observed_at,
                    evidence_refs=(
                        frame_ref,
                        f"mark:{mark}",
                        f"invalidation_judgment:{judgment}",
                        f"hard_invalidation:{position.invalidation_price}",
                    ),
                )
            )

    return tuple(facts)


__all__ = ["classify_judgment_zone_situations"]
