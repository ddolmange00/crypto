"""Costs: fees + slippage. Spread/slippage embedded in fill price is NOT
re-subtracted as cash (ACCOUNT-01: no double counting)."""
from __future__ import annotations

from ..config import CostConfig


def fee(notional: float, cfg: CostConfig) -> float:
    return abs(notional) * cfg.fee_bps / 10_000.0


def slip_fill_price(side: str, ref: float, cfg: CostConfig, is_buy: bool) -> float:
    slip = ref * cfg.slippage_bps / 10_000.0
    return ref + slip if is_buy else ref - slip
