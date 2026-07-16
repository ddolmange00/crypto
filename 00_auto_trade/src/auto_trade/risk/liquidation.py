"""Isolated-margin stop buffer calculation for one venue risk bracket."""

from __future__ import annotations

import math

from auto_trade.risk.models import VenueBracket
from auto_trade.risk.units import RiskGeometry


def isolated_stop_leverage_cap(
    *,
    geometry: RiskGeometry,
    bracket: VenueBracket,
    max_leverage: int,
    notional_cap: float,
    available_margin_cash: float,
    liquidation_buffer_fraction: float,
) -> int:
    """Return the highest leverage whose planned stop remains above MM+buffer."""
    if isinstance(max_leverage, bool) or not isinstance(max_leverage, int):
        return 0
    if max_leverage < 1:
        return 0
    if (
        not math.isfinite(notional_cap)
        or not math.isfinite(available_margin_cash)
        or not math.isfinite(liquidation_buffer_fraction)
        or notional_cap <= 0
        or available_margin_cash <= 0
        or not 0 <= liquidation_buffer_fraction <= 1
    ):
        return 0
    stop_notional_ratio = geometry.stop_price / geometry.entry_price
    ceiling = min(max_leverage, bracket.max_leverage)
    for leverage in range(ceiling, 0, -1):
        candidate_notional = min(
            notional_cap,
            available_margin_cash * leverage,
            bracket.max_notional,
        )
        if candidate_notional <= 0:
            continue
        isolated_margin = candidate_notional / leverage
        stop_loss_cash = candidate_notional * geometry.stop_fraction
        maintenance_margin = max(
            0.0,
            candidate_notional
            * stop_notional_ratio
            * bracket.maintenance_margin_rate
            - bracket.maintenance_amount,
        )
        required_buffer = candidate_notional * liquidation_buffer_fraction
        equity_at_stop = isolated_margin - stop_loss_cash
        if equity_at_stop + 1e-12 >= maintenance_margin + required_buffer:
            return leverage
    return 0


__all__ = ["isolated_stop_leverage_cap"]
