"""US index and macro-release bias component."""

from __future__ import annotations

from typing import Mapping, Optional, Sequence

from engine.observe.analysis.event_hierarchy import event_is_active, event_severity
from engine.observe.analysis.market_bias.types import BiasComponentResult
from engine.observe.analysis.market_bias.utils import confidence_from_score, safe_float


def score_us_indices(indices: Optional[Mapping[str, object]]) -> BiasComponentResult:
    if not indices:
        return BiasComponentResult(
            name="us_indices",
            reasons=("US index data unavailable",),
            components={},
        )

    nasdaq = safe_float(
        indices.get("nasdaq_change_pct", indices.get("qqq_change_pct", 0.0))
    )
    sp500 = safe_float(
        indices.get("sp500_change_pct", indices.get("spy_change_pct", 0.0))
    )
    vix = safe_float(indices.get("vix_change_pct", 0.0))
    dollar = safe_float(indices.get("dollar_index_change_pct", 0.0))
    yield_10y_bps = safe_float(indices.get("ten_year_yield_change_bps", 0.0))

    score = 0
    components: dict[str, int] = {}
    reasons: list[str] = []

    risk_asset_move = (nasdaq * 0.6) + (sp500 * 0.4)
    if risk_asset_move >= 1.0:
        components["us_indices_risk_on"] = 24
        score += 24
        reasons.append("Nasdaq/S&P risk-on impulse")
    elif risk_asset_move >= 0.35:
        components["us_indices_positive"] = 12
        score += 12
        reasons.append("US indices positive")
    elif risk_asset_move <= -1.0:
        components["us_indices_risk_off"] = -24
        score -= 24
        reasons.append("Nasdaq/S&P risk-off impulse")
    elif risk_asset_move <= -0.35:
        components["us_indices_negative"] = -12
        score -= 12
        reasons.append("US indices negative")

    if vix <= -5:
        components["vix_relief"] = 8
        score += 8
        reasons.append("VIX falling")
    elif vix >= 8:
        components["vix_spike"] = -16
        score -= 16
        reasons.append("VIX spike")
    elif vix >= 4:
        components["vix_firm"] = -8
        score -= 8
        reasons.append("VIX firming")

    if dollar >= 0.4:
        components["dollar_strength"] = -8
        score -= 8
        reasons.append("USD strength pressures crypto")
    elif dollar <= -0.4:
        components["dollar_weakness"] = 6
        score += 6
        reasons.append("USD weakness supports crypto")

    if yield_10y_bps >= 8:
        components["yield_shock"] = -8
        score -= 8
        reasons.append("10Y yield shock")
    elif yield_10y_bps <= -8:
        components["yield_relief"] = 6
        score += 6
        reasons.append("10Y yield relief")

    return BiasComponentResult(
        name="us_indices",
        score=score,
        confidence=confidence_from_score(score),
        reasons=tuple(reasons),
        components=components,
    )


def score_macro_events(events: Sequence[Mapping[str, object]]) -> BiasComponentResult:
    score = 0
    reasons: list[str] = []
    components: dict[str, int] = {}
    stand_down = False

    for event in events:
        if not event_is_active(event):
            continue
        impact = int(safe_float(event.get("impact"), 1))
        severity = event_severity(event)
        minutes_to_release = event.get("minutes_to_release")
        if minutes_to_release is not None:
            minutes = safe_float(minutes_to_release, 9999)
            if (impact >= 4 or severity >= 75) and -15 <= minutes <= 60:
                stand_down = True
                name = str(event.get("name") or "high-impact macro")
                reasons.append(f"{name} release window")
                components["macro_release_window"] = (
                    components.get("macro_release_window", 0) - 20
                )

        direction = str(event.get("direction") or "").lower()
        surprise = safe_float(event.get("surprise_score"), 0.0)
        if direction == "risk_on":
            points = 10 + max(0, impact - 2) * 4 + int(max(0.0, surprise) * 10)
            score += points
            components["macro_risk_on"] = components.get("macro_risk_on", 0) + points
            reasons.append(str(event.get("name") or "macro risk-on"))
        elif direction == "risk_off":
            points = -(
                10 + max(0, impact - 2) * 4 + int(max(0.0, abs(surprise)) * 10)
            )
            score += points
            components["macro_risk_off"] = components.get("macro_risk_off", 0) + points
            reasons.append(str(event.get("name") or "macro risk-off"))

    return BiasComponentResult(
        name="macro_events",
        score=score,
        confidence=confidence_from_score(score, stand_down=stand_down),
        stand_down=stand_down,
        reasons=tuple(reasons),
        components=components,
    )
