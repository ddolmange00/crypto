"""Campaign + Layer models. One position is NOT a single entry/exit trade."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..state.models import CampaignLifecycle, Protection


@dataclass
class Layer:
    layer_id: str
    purpose: str  # INITIAL | BUILD | PYRAMID | REENTRY
    entry_event: str
    entry_time: int
    entry_price: float
    quantity: float
    side: str  # LONG | SHORT
    protection: float  # current stop price
    exit_time: int | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    effect_lineage: tuple[str, ...] = ()


@dataclass
class Campaign:
    campaign_id: str
    symbol: str
    side: str
    lifecycle: str = CampaignLifecycle.PLANNED.value
    protection_state: str = Protection.PENDING.value
    layers: list[Layer] = field(default_factory=list)
    thesis: str = ""
    invalidate_price: float = 0.0
    consumed_keys: set[str] = field(default_factory=set)
    realized_pnl: float = 0.0
    fees_paid: float = 0.0

    def open_qty(self) -> float:
        return sum(l.quantity for l in self.layers if l.exit_time is None)

    def is_open(self) -> bool:
        return self.lifecycle in (CampaignLifecycle.OPEN.value,
                                  CampaignLifecycle.REDUCING.value,
                                  CampaignLifecycle.WORKING.value)
