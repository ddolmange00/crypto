"""Volatility regime and SL/TP multiplier logic."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional, Sequence

from engine.observe.analysis.technical import atr, candle_values, rolling_atr_pct


@dataclass(frozen=True)
class VolatilityReport:
    zone: str
    atr: Optional[float]
    atr_pct: Optional[float]
    percentile: Optional[float]
    sltp_multiplier: float
    block_entry: bool
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)


def _percentile_rank(values: Sequence[float], current: float) -> float:
    if not values:
        return 50.0
    below = sum(1 for value in values if value <= current)
    return below / len(values) * 100


def classify_volatility_regime(candles: Sequence[object], period: int = 14) -> VolatilityReport:
    current_atr = atr(candles, period)
    closes = candle_values(candles, "close")
    if current_atr is None or not closes or closes[-1] <= 0:
        return VolatilityReport(
            zone="unknown",
            atr=None,
            atr_pct=None,
            percentile=None,
            sltp_multiplier=1.0,
            block_entry=False,
            reason="volatility unavailable",
        )

    current_atr_pct = current_atr / closes[-1] * 100
    history = rolling_atr_pct(candles, period)
    percentile = _percentile_rank(history, current_atr_pct)

    if percentile < 25:
        zone = "quiet"
        multiplier = 0.85
        block = False
    elif percentile < 65:
        zone = "normal"
        multiplier = 1.0
        block = False
    elif percentile < 85:
        zone = "elevated"
        multiplier = 1.25
        block = False
    elif percentile < 95:
        zone = "extreme"
        multiplier = 1.6
        block = False
    else:
        zone = "crisis"
        multiplier = 2.0
        block = current_atr_pct >= 8.0

    reason = f"ATR {current_atr_pct:.2f}% at {percentile:.1f} percentile"
    if block:
        reason += "; crisis volatility entry block"

    return VolatilityReport(
        zone=zone,
        atr=round(current_atr, 8),
        atr_pct=round(current_atr_pct, 4),
        percentile=round(percentile, 2),
        sltp_multiplier=multiplier,
        block_entry=block,
        reason=reason,
    )


def apply_sltp_multiplier(
    entry_price: float,
    stop_loss: Optional[float],
    take_profit_1: Optional[float],
    take_profit_2: Optional[float],
    multiplier: float,
    side: str = "long",
) -> dict:
    if entry_price <= 0 or multiplier <= 0:
        return {
            "stop_loss": stop_loss,
            "take_profit_1": take_profit_1,
            "take_profit_2": take_profit_2,
        }

    def adjust_down(price: Optional[float]) -> Optional[float]:
        if price is None or price <= 0:
            return price
        distance = max(0.0, entry_price - price)
        return entry_price - distance * multiplier

    def adjust_up(price: Optional[float]) -> Optional[float]:
        if price is None or price <= 0:
            return price
        distance = max(0.0, price - entry_price)
        return entry_price + distance * multiplier

    if side == "short":
        # For shorts: SL is above entry (widen upward), TPs are below entry (widen downward)
        return {
            "stop_loss": adjust_up(stop_loss),
            "take_profit_1": adjust_down(take_profit_1),
            "take_profit_2": adjust_down(take_profit_2),
        }

    return {
        "stop_loss": adjust_down(stop_loss),
        "take_profit_1": adjust_up(take_profit_1),
        "take_profit_2": adjust_up(take_profit_2),
    }
