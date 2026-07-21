"""Trigger and invalidation evaluators owned by A6_breakdown_short_swing."""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import (
    ladder_add_never_arms_evaluator,
    mark_inside_band_evaluator,
)
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY


TRIGGER_EVALUATORS = {
    (
        "a6_breakdown_retest_limit",
        "mark_inside_breakdown_leg",
    ): mark_inside_band_evaluator,
    # 2차 진입 rung 은 05 워처가 무장하지 않는다 — 08 관리 레인이 동적 판정으로 발화시킨다
    # (A5/L1 과 동일 규약). 이것이 '무지성 물타기'가 아니라 조건부 분할인 이유다.
    LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
}
INVALIDATION_EVALUATORS = {
    "a6_closed_bar_recovers_breakdown_stop": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
