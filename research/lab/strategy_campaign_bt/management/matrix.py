"""Management matrix (STRATEGY.md §20 / MGMT-04).

Must distinguish:
- continuation_weakened -> HOLD, new ADD = 0
- opposite_structure_confirmed -> EXIT original, opposite = NEW campaign
- original_thesis_invalid -> EXIT + cancel pending ADD
- TARGET_REACHED -> compare HOLD / PARTIAL / TRAIL / EXIT (never auto full exit)
- 15m regime label flip alone never liquidates.
"""
from __future__ import annotations

from ..playbooks.base import ManagementEvent
from ..state.models import ManagementAction


def decide(event: str | None, target_reached: bool = False,
           ) -> list[str]:
    if event == ManagementEvent.ORIGINAL_THESIS_INVALID.value:
        return [ManagementAction.EXIT.value, ManagementAction.CANCEL_PENDING.value]
    if event == ManagementEvent.OPPOSITE_STRUCTURE_CONFIRMED.value:
        return [ManagementAction.EXIT.value, ManagementAction.REPLAN.value]
    if event == ManagementEvent.CONTINUATION_WEAKENED.value:
        return [ManagementAction.HOLD.value]  # new ADD = 0 enforced by caller
    if target_reached or event == ManagementEvent.TARGET_REACHED.value:
        return [ManagementAction.HOLD.value, ManagementAction.REDUCE.value,
                ManagementAction.ADJUST_PROTECTION.value, ManagementAction.EXIT.value]
    return [ManagementAction.HOLD.value]


def regime_flip_only() -> list[str]:
    """A lone regime label change must not liquidate."""
    return [ManagementAction.HOLD.value]
