"""PB04 contract stub — NOT optimized (PB01 first). Returns WAIT only.

PB04 rule preserved: TRAIL forbidden, fixed targets only (MGMT-07)."""
from __future__ import annotations

from ..state.models import ManagementAction
from ..playbooks.base import ActionIntent


def evaluate(*args, **kwargs) -> ActionIntent:
    return ActionIntent(action=ManagementAction.WAIT.value, reason="PB04:STUB",
                        bar_idx=kwargs.get("as_of", -1))
