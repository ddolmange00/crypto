"""Campaign lifecycle engine (PLANNED->WORKING->OPEN->REDUCING->CLOSED/INVALIDATED)."""
from __future__ import annotations

from ..state.models import CampaignLifecycle
from .models import Campaign


def transition(c: Campaign, to: str) -> None:
    allowed: dict[str, set[str]] = {
        CampaignLifecycle.PLANNED.value: {CampaignLifecycle.WORKING.value,
                                          CampaignLifecycle.INVALIDATED.value},
        CampaignLifecycle.WORKING.value: {CampaignLifecycle.OPEN.value,
                                          CampaignLifecycle.INVALIDATED.value},
        CampaignLifecycle.OPEN.value: {CampaignLifecycle.REDUCING.value,
                                       CampaignLifecycle.CLOSED.value,
                                       CampaignLifecycle.INVALIDATED.value},
        CampaignLifecycle.REDUCING.value: {CampaignLifecycle.OPEN.value,
                                           CampaignLifecycle.CLOSED.value,
                                           CampaignLifecycle.INVALIDATED.value},
        CampaignLifecycle.CLOSED.value: set(),
        CampaignLifecycle.INVALIDATED.value: set(),
    }
    if to not in allowed[c.lifecycle]:
        raise ValueError(f"illegal transition {c.lifecycle}->{to}")
    c.lifecycle = to


def on_invalidate(c: Campaign) -> None:
    if c.is_open() or c.lifecycle == CampaignLifecycle.PLANNED.value:
        c.lifecycle = CampaignLifecycle.INVALIDATED.value
