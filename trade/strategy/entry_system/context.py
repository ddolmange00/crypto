from __future__ import annotations

from typing import Any, Optional

from trade.strategy.entry_system.types import MarketContext


def _float_or(default: float, value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def build_market_context(
    snapshot: Any,
    *,
    price: Optional[float] = None,
    regime: Optional[str] = None,
    news_risk: Optional[float] = None,
) -> MarketContext:
    """Build the entry facade context from the existing MarketSnapshot shape."""
    symbol = str(getattr(snapshot, "symbol", "") or "").upper()
    resolved_price = price
    if resolved_price is None:
        resolved_price = getattr(snapshot, "mark_price", None)
    if resolved_price is None:
        resolved_price = getattr(snapshot, "price", None)
    if resolved_price is None:
        last_candle = None
        candles = getattr(snapshot, "candles_15m", None) or ()
        if candles:
            last_candle = candles[-1]
        resolved_price = getattr(last_candle, "close", 0.0)

    resolved_regime = regime
    if resolved_regime is None:
        resolved_regime = getattr(snapshot, "regime", "neutral")

    resolved_news_risk = news_risk
    if resolved_news_risk is None:
        resolved_news_risk = getattr(snapshot, "news_risk", 0.0)

    features = {
        "vol_state": getattr(snapshot, "vol_state", None),
        "funding_rate": getattr(snapshot, "funding_rate", None),
        "long_short_ratio": getattr(snapshot, "long_short_ratio", None),
        "open_interest_change_pct": getattr(snapshot, "open_interest_change_pct", None),
    }

    return MarketContext(
        symbol=symbol,
        price=_float_or(0.0, resolved_price),
        snapshot=snapshot,
        regime=str(resolved_regime or "neutral").lower(),
        news_risk=_float_or(0.0, resolved_news_risk),
        features=features,
    )
