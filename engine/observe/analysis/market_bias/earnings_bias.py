"""Major earnings and earnings-call bias component."""

from __future__ import annotations

from typing import Mapping, Sequence

from engine.observe.analysis.event_hierarchy import event_is_active
from engine.observe.analysis.market_bias.types import BiasComponentResult
from engine.observe.analysis.market_bias.utils import confidence_from_score, safe_float


MEGA_TECH = {"AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "GOOG", "TSLA"}


def score_earnings_events(events: Sequence[Mapping[str, object]]) -> BiasComponentResult:
    score = 0
    reasons: list[str] = []
    components: dict[str, int] = {}

    for event in events:
        if not event_is_active(event):
            continue
        ticker = str(event.get("ticker") or "").upper()
        tier = str(event.get("tier") or "").lower()
        direction = str(event.get("direction") or "").lower()
        sentiment = safe_float(event.get("sentiment"), 0.0)
        weight = 16 if ticker in MEGA_TECH or tier in {"mega", "mega_tech"} else 8
        if direction == "risk_on" or sentiment >= 0.6:
            score += weight
            components["earnings_risk_on"] = components.get("earnings_risk_on", 0) + weight
            reasons.append(f"{ticker or 'mega-cap'} earnings risk-on")
        elif direction == "risk_off" or sentiment <= -0.6:
            score -= weight
            components["earnings_risk_off"] = components.get("earnings_risk_off", 0) - weight
            reasons.append(f"{ticker or 'mega-cap'} earnings risk-off")

    return BiasComponentResult(
        name="earnings",
        score=score,
        confidence=confidence_from_score(score),
        reasons=tuple(reasons),
        components=components,
    )
