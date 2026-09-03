"""Trigger and invalidation evaluators owned by B_breakout_day.

Two entry paths, both served by EXISTING primitives (no new evaluator):

* ``breakout_retest`` — 밴드 = 돌파 레벨. 새 확정봉이 밴드로 되돌아와 너머로 닫혀야 확정
  (``new_closed_reclaim_evaluator``). 종전 그대로.
* ``breakout_acceptance`` — 밴드 = ``[돌파 레벨, 수용 확정봉 종가 + 버퍼]``. 확정봉 요건은
  **밴드를 만드는 시점**(``blueprint._acceptance_zone``, coherent watermark 이하 봉만)에서
  이미 집행됐으므로 05 가 다시 봉을 요구할 이유가 없다 — 남은 질문은 "시장이 아직 그 존에
  있는가" 하나이고, 그 술어는 ``mark_inside_band_evaluator`` 다. 이 evaluator 는
  ``confirmed_beyond_band=False`` 를 선언하므로 07 의 허용 영역이 밴드 자체가 되어
  (``entry/execution_policy.entry_region_verdict``) 확정이 곧 집행 가능이 된다.
"""

from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
from auto_trade.entry.trigger import (
    mark_inside_band_evaluator,
    new_closed_reclaim_evaluator,
)


TRIGGER_EVALUATORS = {
    (
        "breakout_retest",
        "close_accepts_beyond_broken_level",
    ): new_closed_reclaim_evaluator,
    (
        "breakout_acceptance",
        "mark_inside_accepted_break_zone",
    ): mark_inside_band_evaluator,
}
INVALIDATION_EVALUATORS = {
    "closed_bar_beyond_boundary": closed_boundary_invalidation_evaluator,
}


__all__ = ["INVALIDATION_EVALUATORS", "TRIGGER_EVALUATORS"]
