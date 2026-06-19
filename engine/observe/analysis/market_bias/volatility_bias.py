"""Volatility bias component."""

from __future__ import annotations

from typing import Mapping, Optional

from engine.observe.analysis.market_bias.types import BiasComponentResult
from engine.observe.analysis.market_bias.utils import confidence_from_score


def score_volatility_context(context: Optional[Mapping[str, object]]) -> BiasComponentResult:
    if not context:
        return BiasComponentResult(name="volatility_context", components={})

    zone = str(context.get("zone") or "unknown")
    score = 0
    components: dict[str, int] = {}
    reasons: list[str] = []
    stand_down = False

    if zone == "quiet":
        components["quiet_volatility"] = 3
        score += 3
        reasons.append("quiet volatility")
    elif zone == "elevated":
        components["elevated_volatility"] = -4
        score -= 4
        reasons.append("elevated volatility")
    elif zone == "extreme":
        components["extreme_volatility"] = -8
        score -= 8
        reasons.append("extreme volatility")
    elif zone == "crisis":
        components["crisis_volatility"] = -15
        score -= 15
        stand_down = bool(context.get("block_entry", False))
        reasons.append("crisis volatility")

    return BiasComponentResult(
        name="volatility_context",
        score=score,
        confidence=confidence_from_score(score, stand_down=stand_down),
        stand_down=stand_down,
        reasons=tuple(reasons),
        components=components,
    )
