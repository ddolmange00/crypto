"""Trigger and invalidation evaluators owned by A6_breakdown_short_swing.

WPN-1 (2026-07-27): the entry leg is confirmed by a NEW closed 15m bar that trades back
up into the breakdown leg and closes below it, not by the mark merely sitting inside the
band. The leg IS the bar that just broke down, so a mark-inside confirmation reduces to
either an immediate chase (no confirmation at all) or a fill that only happens because
the breakdown is failing. The closed-bar reclaim is the same test A5 uses and mirrors
Brooks' "the break bar's extreme has to give way again".
"""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import (
    ladder_add_never_arms_evaluator,
    new_closed_reclaim_evaluator,
)
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY


TRIGGER_EVALUATORS = {
    (
        "a6_breakdown_retest_limit",
        "new_closed_15m_reclaims_breakdown_leg",
    ): new_closed_reclaim_evaluator,
    (
        "a6_breakout_retest_limit",
        "new_closed_15m_holds_breakout_leg",
    ): new_closed_reclaim_evaluator,
    # 2차 진입 rung 은 05 워처가 무장하지 않는다 — 08 관리 레인이 동적 판정으로 발화시킨다
    # (A5/L1 과 동일 규약). 이것이 '무지성 물타기'가 아니라 조건부 분할인 이유다.
    LADDER_ADD_TRIGGER_KEY: ladder_add_never_arms_evaluator,
}
INVALIDATION_EVALUATORS = {
    "a6_closed_bar_recovers_breakdown_stop": closed_boundary_invalidation_evaluator,
    "a6_closed_bar_loses_breakout_stop": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
