"""Crypto futures event importance scoring."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Optional

from engine.observe.analysis.event_hierarchy import STAND_DOWN_SEVERITY, event_severity


@dataclass(frozen=True)
class EventRiskReport:
    score: int
    gate: str
    block_entry: bool
    breakdown: Mapping[str, int]

    def to_dict(self) -> dict:
        return asdict(self)


def _safe_float(value: object, default: float = 0.0) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


def score_crypto_event_risk(payload: Optional[Mapping[str, object]] = None) -> EventRiskReport:
    data = payload or {}
    flags = tuple(str(flag).lower() for flag in data.get("event_flags", ()) or ())
    funding_rate = _safe_float(data.get("funding_rate"), 0.0)
    open_interest_change_pct = abs(_safe_float(data.get("open_interest_change_pct"), 0.0))
    liquidation_usdt = abs(_safe_float(data.get("liquidation_usdt"), 0.0))
    basis_pct = abs(_safe_float(data.get("basis_pct"), 0.0))
    news_sentiment = _safe_float(data.get("news_sentiment"), 0.0)
    duplicate_count = int(_safe_float(data.get("duplicate_count"), 0.0))

    breakdown: dict[str, int] = {}
    score = 0

    if abs(funding_rate) >= 0.003:
        score += 30
        breakdown["funding_extreme"] = 30
    elif abs(funding_rate) >= 0.001:
        score += 15
        breakdown["funding_hot"] = 15

    if open_interest_change_pct >= 10:
        score += 20
        breakdown["open_interest_surge"] = 20
    elif open_interest_change_pct >= 5:
        score += 10
        breakdown["open_interest_move"] = 10

    if liquidation_usdt >= 50_000_000:
        score += 25
        breakdown["large_liquidation_cluster"] = 25
    elif liquidation_usdt >= 10_000_000:
        score += 15
        breakdown["liquidation_cluster"] = 15

    if basis_pct >= 1.5:
        score += 15
        breakdown["basis_dislocation"] = 15

    if news_sentiment <= -0.7:
        score += 20
        breakdown["negative_news_shock"] = 20
    elif news_sentiment >= 0.7:
        score -= 5
        breakdown["positive_news_buffer"] = -5

    if duplicate_count >= 3:
        score += 10
        breakdown["repeated_event_noise"] = 10

    critical_flags = {
        "exchange_incident",
        "exchange_halt",
        "systemic_risk",
        "stablecoin_depeg",
        "major_hack",
    }
    high_flags = {
        "macro_high_impact",
        "regulatory_shock",
        "etf_flow_shock",
        "funding_spike",
        "oi_squeeze",
    }
    for flag in flags:
        severity = event_severity({"event_key": flag})
        if flag in critical_flags:
            points = max(40, severity // 2)
            score += points
            breakdown[flag] = breakdown.get(flag, 0) + points
        elif flag in high_flags:
            points = max(20, severity // 3)
            score += points
            breakdown[flag] = breakdown.get(flag, 0) + points
        elif severity >= STAND_DOWN_SEVERITY:
            points = severity // 2
            score += points
            breakdown[flag] = breakdown.get(flag, 0) + points

    score = max(0, min(100, score))
    severe_flag = any(
        event_severity({"event_key": flag}) >= STAND_DOWN_SEVERITY for flag in flags
    )
    if critical_flags.intersection(flags) or severe_flag or score >= 80:
        gate = "BLOCK"
        block_entry = True
    elif score >= 50:
        gate = "WATCH"
        block_entry = False
    else:
        gate = "NORMAL"
        block_entry = False

    return EventRiskReport(
        score=score,
        gate=gate,
        block_entry=block_entry,
        breakdown=breakdown,
    )
