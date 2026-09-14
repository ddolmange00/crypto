"""Isolated-margin stop buffer calculation for one venue risk bracket."""

from __future__ import annotations

import math

from auto_trade.risk.models import VenueBracket
from auto_trade.risk.units import RiskGeometry
from auto_trade.strategies.models import Side


def projected_liquidation_price(
    *,
    side: Side,
    entry_price: float,
    quantity: float,
    margin: float,
    bracket_mmr: float,
) -> float:
    """Isolated-margin projected liquidation price for an open position (slice 42h, 08 manage).

    Same isolated-margin model as :func:`isolated_stop_leverage_cap` (posted ``margin`` +
    unrealized pnl = maintenance margin at the liquidation price), solved for the price instead
    of the leverage. ``maintenance_amount`` is deliberately OMITTED (the lead's 42h contract): the
    notional offset only REDUCES required maintenance margin, so dropping it moves the liquidation
    price toward entry = an earlier, more conservative force-exit guard.

    * LONG:  ``m + q(P - E) = qP·mmr``  →  ``P = (qE - m) / (q(1 - mmr))``
    * SHORT: ``m + q(E - P) = qP·mmr``  →  ``P = (m + qE) / (q(1 + mmr))``

    The caller (08 manage frame assembly) posts ``margin = quantity·entry / leverage`` from the
    durable entry leverage and adds ``limits.liquidation_buffer_fraction`` on top to get the guard
    price. Raises ``ValueError`` on a malformed input or a non-finite result; a non-positive LONG
    result (an effectively unleveraged position with no liquidation risk) is returned as computed
    so the caller can abstain (guard=None) rather than fabricate a wrong-side guard.
    """
    if not isinstance(side, Side):
        raise ValueError("side must be a Side")
    for name, value in (
        ("entry_price", entry_price),
        ("quantity", quantity),
        ("margin", margin),
    ):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")
    if not math.isfinite(bracket_mmr) or not 0 <= bracket_mmr < 1:
        raise ValueError("bracket_mmr must be in [0, 1)")
    notional = quantity * entry_price
    if side is Side.LONG:
        price = (notional - margin) / (quantity * (1.0 - bracket_mmr))
    else:
        price = (margin + notional) / (quantity * (1.0 + bracket_mmr))
    if not math.isfinite(price):
        raise ValueError("projected liquidation price is not finite")
    return price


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


__all__ = ["isolated_stop_leverage_cap", "projected_liquidation_price"]
