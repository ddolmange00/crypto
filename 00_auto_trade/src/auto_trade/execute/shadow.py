"""Deterministic public-book shadow fills with no network effect capability."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Tuple

from auto_trade.strategy.models import Side


@dataclass(frozen=True)
class ShadowLevel:
    price: float
    quantity: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("shadow level price must be finite and positive")
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("shadow level quantity must be finite and positive")


@dataclass(frozen=True)
class ShadowBook:
    bids: Tuple[ShadowLevel, ...]
    asks: Tuple[ShadowLevel, ...]
    source_frame_id: str

    def __post_init__(self) -> None:
        bids = tuple(self.bids)
        asks = tuple(self.asks)
        if not bids or not asks:
            raise ValueError("shadow book requires both bid and ask depth")
        if any(left.price < right.price for left, right in zip(bids, bids[1:])):
            raise ValueError("bids must be sorted descending")
        if any(left.price > right.price for left, right in zip(asks, asks[1:])):
            raise ValueError("asks must be sorted ascending")
        if bids[0].price >= asks[0].price:
            raise ValueError("shadow book is crossed")
        if not self.source_frame_id.strip():
            raise ValueError("source frame id must be non-empty")
        object.__setattr__(self, "bids", bids)
        object.__setattr__(self, "asks", asks)


@dataclass(frozen=True)
class ShadowFill:
    requested_quantity: float
    filled_quantity: float
    unfilled_quantity: float
    average_fill_price: float
    filled_notional: float
    fee_quote: float
    slippage_bps: float
    source_frame_id: str

    @property
    def partial(self) -> bool:
        return 0 < self.filled_quantity < self.requested_quantity


def simulate_aggressive_fill(
    *,
    side: Side,
    requested_quantity: float,
    reference_price: float,
    book: ShadowBook,
    taker_fee_rate: float,
    latency_adverse_move_bps: float,
) -> ShadowFill:
    for name, value in (
        ("requested_quantity", requested_quantity),
        ("reference_price", reference_price),
    ):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")
    if not math.isfinite(taker_fee_rate) or not 0 <= taker_fee_rate < 1:
        raise ValueError("taker fee rate must be in [0, 1)")
    if not math.isfinite(latency_adverse_move_bps) or latency_adverse_move_bps < 0:
        raise ValueError("latency adverse move must be finite and non-negative")

    levels = book.asks if side is Side.LONG else book.bids
    adverse_multiplier = (
        1 + latency_adverse_move_bps / 10_000
        if side is Side.LONG
        else 1 - latency_adverse_move_bps / 10_000
    )
    if adverse_multiplier <= 0:
        raise ValueError("latency adverse move produces a non-positive price")

    remaining = requested_quantity
    notional = 0.0
    filled = 0.0
    for level in levels:
        take = min(remaining, level.quantity)
        if take <= 0:
            break
        effective_price = level.price * adverse_multiplier
        notional += take * effective_price
        filled += take
        remaining -= take
        if remaining <= 1e-15:
            remaining = 0.0
            break
    if filled <= 0:
        raise ValueError("visible depth produced no fill")
    average = notional / filled
    slippage = (
        (average / reference_price - 1) * 10_000
        if side is Side.LONG
        else (1 - average / reference_price) * 10_000
    )
    return ShadowFill(
        requested_quantity=requested_quantity,
        filled_quantity=filled,
        unfilled_quantity=remaining,
        average_fill_price=average,
        filled_notional=notional,
        fee_quote=notional * taker_fee_rate,
        slippage_bps=slippage,
        source_frame_id=book.source_frame_id,
    )


__all__ = [
    "ShadowBook",
    "ShadowFill",
    "ShadowLevel",
    "simulate_aggressive_fill",
]
