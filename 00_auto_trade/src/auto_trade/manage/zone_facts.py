"""Pure strategy-coordinate observations for the single 08 judgment lattice.

Reaching a target or approaching invalidation does not itself submit, reduce, or add an order.
The facts are deliberately P4 HOLD observations: existing higher-priority signal decay, barrier
rejection, hard invalidation, liquidation, protection and kill facts decide risk reduction, while
the existing P5 augmentation lane may still assemble a separately confirmed/re-approved ADD.
"""

from __future__ import annotations

from typing import List

from auto_trade.manage.models import Situation, SituationFact
from auto_trade.manage.evaluations import (
    PredicateState,
    ProducerEvaluationBatchV1,
    build_producer_batch,
)
from auto_trade.manage.ports import ManageFrame
from auto_trade.strategy.models import Side


def evaluate_judgment_zone_situations(
    frame: ManageFrame,
) -> ProducerEvaluationBatchV1:
    position = frame.position
    side = position.side
    mark = frame.mark_price
    frame_ref = f"frame:{frame.frame_id}"
    rows = []

    policy = position.exit_policy
    ceiling = None if policy is None else policy.structural_ceiling
    if ceiling is None:
        rows.append(("target_zone_reached", Situation.TARGET_ZONE_REACHED,
                     PredicateState.UNEVALUABLE, "structural_ceiling_unavailable", ()))
    else:
        target_edge = ceiling.low if side is Side.LONG else ceiling.high
        target_is_gain_side = (
            target_edge > position.entry_price
            if side is Side.LONG
            else target_edge < position.entry_price
        )
        reached = mark >= target_edge if side is Side.LONG else mark <= target_edge
        fired = target_is_gain_side and reached
        rows.append((
            "target_zone_reached", Situation.TARGET_ZONE_REACHED,
            PredicateState.FIRED if fired else PredicateState.NOT_FIRED,
            "target_zone_reached" if fired else "target_zone_not_reached",
            (frame_ref, f"mark:{mark}", f"target_zone_near_edge:{target_edge}") if fired else (),
        ))

    judgment = position.invalidation_judgment_price
    if judgment is None:
        rows.append(("invalidation_zone_approached", Situation.INVALIDATION_ZONE_APPROACHED,
                     PredicateState.UNEVALUABLE, "invalidation_judgment_unavailable", ()))
    else:
        approached = mark <= judgment if side is Side.LONG else mark >= judgment
        rows.append((
            "invalidation_zone_approached", Situation.INVALIDATION_ZONE_APPROACHED,
            PredicateState.FIRED if approached else PredicateState.NOT_FIRED,
            "invalidation_zone_approached" if approached else "invalidation_zone_not_approached",
            (frame_ref, f"mark:{mark}", f"invalidation_judgment:{judgment}",
             f"hard_invalidation:{position.invalidation_price}") if approached else (),
        ))

    return build_producer_batch(
        producer_id="manage.judgment_zone",
        producer_version="judgment_zone.v2",
        observed_at=frame.observed_at,
        input_payload=frame,
        rows=rows,
    )


def classify_judgment_zone_situations(frame: ManageFrame) -> tuple[SituationFact, ...]:
    return evaluate_judgment_zone_situations(frame).facts


__all__ = ["classify_judgment_zone_situations", "evaluate_judgment_zone_situations"]
