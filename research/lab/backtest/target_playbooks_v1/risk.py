"""Offline feasibility approval, NOT the production risk engine or optimal sizing."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from math import isfinite


@dataclass(frozen=True)
class ResearchProfile:
    initial_cash: float = 10000.0
    campaign_risk_seed: float = 100.0
    gross_limit_multiple: float = 1.0
    quantity_step: float = .00001
    min_notional: float = 5.0
    fill_fraction: float = 1.0
    funding_model: str = 'EXCLUDED_PRICE_ONLY'

    def __post_init__(self):
        vals = (self.initial_cash, self.campaign_risk_seed, self.gross_limit_multiple,
                self.quantity_step, self.min_notional, self.fill_fraction)
        if not all(isfinite(x) and x > 0 for x in vals) or self.fill_fraction > 1:
            raise ValueError('INVALID_RESEARCH_PROFILE')
        if self.funding_model != 'EXCLUDED_PRICE_ONLY':
            raise ValueError('FUNDING_SETTLEMENT_ADAPTER_NOT_BOUND')


def approve_quantity(price: float, stop: float, side: int, wanted: float,
                     equity: float, gross: float, fee_bps: float, p: ResearchProfile) -> float:
    if not all(isfinite(x) for x in (price, stop, wanted, equity, gross)):
        raise ValueError('NONFINITE_APPROVAL')
    if side not in (-1, 1) or side * (price - stop) <= 0 or min(price, wanted, equity) <= 0:
        return 0.0
    # All simulator campaigns share this available-capital check. No daily-loss/heat kill.
    capacity = max(0.0, equity * p.gross_limit_multiple - gross)
    quantity = min(wanted, capacity / (price * (1 + p.gross_limit_multiple * fee_bps / 10000)))
    step = Decimal(str(p.quantity_step))
    quantity = float((Decimal(str(quantity)) / step).to_integral_value(rounding=ROUND_FLOOR) * step)
    return quantity if quantity * price >= p.min_notional else 0.0
