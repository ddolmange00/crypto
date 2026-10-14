"""Layer factory — every layer carries purpose/entry/protection/lineage."""
from __future__ import annotations

import itertools

from .models import Layer

_counter = itertools.count(1)


def build_layer(campaign_id: str, purpose: str, entry_event: str, entry_time: int,
                entry_price: float, quantity: float, side: str,
                protection: float) -> Layer:
    lid = f"{campaign_id}-L{next(_counter):03d}"
    return Layer(layer_id=lid, purpose=purpose, entry_event=entry_event,
                 entry_time=entry_time, entry_price=entry_price, quantity=quantity,
                 side=side, protection=protection,
                 effect_lineage=(f"{lid}:OPEN@{entry_time}@{entry_price}",))
