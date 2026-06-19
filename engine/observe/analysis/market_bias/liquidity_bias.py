"""Liquidity and positioning bias component.

This is intentionally light for now. Liquidation, OI, funding, and long/short
ratio data will become meaningful once the Binance public data provider is
connected.
"""

from __future__ import annotations

from typing import Mapping, Optional

from engine.observe.analysis.market_bias.types import BiasComponentResult
from engine.observe.analysis.market_bias.utils import confidence_from_score, safe_float


def score_liquidity_context(context: Optional[Mapping[str, object]]) -> BiasComponentResult:
    if not context:
        return BiasComponentResult(name="liquidity", components={})

    score = 0
    reasons: list[str] = []
    components: dict[str, int] = {}
    funding = safe_float(context.get("funding_rate"), 0.0)
    oi_change = safe_float(context.get("open_interest_change_pct"), 0.0)
    liquidation = safe_float(context.get("liquidation_usdt"), 0.0)

    if funding >= 0.003:
        components["crowded_longs"] = -8
        score -= 8
        reasons.append("funding shows crowded longs")
    elif funding <= -0.003:
        components["crowded_shorts"] = 8
        score += 8
        reasons.append("funding shows crowded shorts")

    if oi_change >= 10:
        components["oi_surge"] = -4
        score -= 4
        reasons.append("open interest surge raises squeeze risk")

    if liquidation >= 50_000_000:
        components["liquidation_cluster"] = -8
        score -= 8
        reasons.append("large liquidation cluster")

    return BiasComponentResult(
        name="liquidity",
        score=score,
        confidence=confidence_from_score(score),
        reasons=tuple(reasons),
        components=components,
    )
