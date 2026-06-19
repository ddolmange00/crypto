"""Multi-timeframe trend synthesis for crypto futures."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, Mapping, Optional, Sequence

from engine.observe.analysis.technical import candle_values, ema, rsi


TIMEFRAME_WEIGHTS: Dict[str, float] = {
    "15m": 0.20,
    "1h": 0.35,
    "4h": 0.30,
    "1d": 0.15,
}


@dataclass(frozen=True)
class TimeframeReport:
    timeframe: str
    valid: bool
    price: float = 0.0
    ema20: Optional[float] = None
    ema50: Optional[float] = None
    rsi14: Optional[float] = None
    trend: str = "neutral"
    trend_score: int = 0
    summary: str = "data unavailable"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class MultiTimeframeReport:
    reports: Mapping[str, TimeframeReport]
    verdict: str
    weighted_score: float
    short_trend: str
    long_trend: str
    recommendation: str

    def to_dict(self) -> dict:
        return {
            "reports": {key: report.to_dict() for key, report in self.reports.items()},
            "verdict": self.verdict,
            "weighted_score": self.weighted_score,
            "short_trend": self.short_trend,
            "long_trend": self.long_trend,
            "recommendation": self.recommendation,
        }


def analyze_timeframe(candles: Sequence[object], timeframe: str) -> TimeframeReport:
    closes = candle_values(candles, "close")
    if len(closes) < 20:
        return TimeframeReport(
            timeframe=timeframe,
            valid=False,
            summary="not enough candles",
        )

    price = closes[-1]
    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50) if len(closes) >= 50 else None
    rsi14 = rsi(closes, 14)

    score = 0
    if ema20 is not None:
        score += 1 if price > ema20 else -1
    if ema20 is not None and ema50 is not None:
        score += 1 if ema20 > ema50 else -1
    if rsi14 is not None:
        if rsi14 >= 60:
            score += 1
        elif rsi14 <= 40:
            score -= 1

    score = max(-3, min(3, score))
    if score >= 2:
        trend = "bull"
    elif score <= -2:
        trend = "bear"
    else:
        trend = "neutral"

    ema20_dev = ((price - ema20) / ema20 * 100) if ema20 else 0.0
    summary = (
        f"{trend} score={score:+d}, "
        f"rsi={rsi14:.1f}, ema20_dev={ema20_dev:+.2f}%"
        if rsi14 is not None
        else f"{trend} score={score:+d}, ema20_dev={ema20_dev:+.2f}%"
    )
    return TimeframeReport(
        timeframe=timeframe,
        valid=True,
        price=round(price, 8),
        ema20=round(ema20, 8) if ema20 is not None else None,
        ema50=round(ema50, 8) if ema50 is not None else None,
        rsi14=round(rsi14, 2) if rsi14 is not None else None,
        trend=trend,
        trend_score=score,
        summary=summary,
    )


def synthesize(reports: Mapping[str, TimeframeReport]) -> MultiTimeframeReport:
    valid = [report for report in reports.values() if report.valid]
    if not valid:
        return MultiTimeframeReport(
            reports=reports,
            verdict="MIXED",
            weighted_score=0.0,
            short_trend="neutral",
            long_trend="neutral",
            recommendation="wait for usable candles",
        )

    weighted_sum = 0.0
    weight_total = 0.0
    for report in valid:
        weight = TIMEFRAME_WEIGHTS.get(report.timeframe, 0.5)
        weighted_sum += report.trend_score * weight
        weight_total += weight
    weighted_score = weighted_sum / weight_total if weight_total else 0.0

    short_report = reports.get("15m")
    long_report = reports.get("1h")
    higher_report = reports.get("4h")
    daily_report = reports.get("1d")

    short_trend = short_report.trend if short_report and short_report.valid else "neutral"
    long_trend = long_report.trend if long_report and long_report.valid else "neutral"
    higher_trend = higher_report.trend if higher_report and higher_report.valid else "neutral"
    daily_trend = daily_report.trend if daily_report and daily_report.valid else "neutral"

    # Use 1h as the primary decision timeframe, enhanced by 4h/1d context
    # Full alignment across all timeframes gets the strongest verdict
    bull_count = sum(1 for t in [daily_trend, higher_trend, long_trend, short_trend] if t == "bull")
    bear_count = sum(1 for t in [daily_trend, higher_trend, long_trend, short_trend] if t == "bear")

    if bull_count >= 3 and long_trend == "bull":
        verdict = "BULL_ALIGNED"
        recommendation = "trend-follow entries allowed after risk gate"
    elif short_trend in {"bear", "neutral"} and long_trend == "bull" and higher_trend != "bear":
        verdict = "BULL_PULLBACK"
        recommendation = "pullback setup; require reclaim confirmation"
    elif short_trend == "bull" and long_trend == "bear":
        verdict = "DEAD_CAT"
        recommendation = "avoid long entries until higher timeframe recovers"
    elif bear_count >= 3 and long_trend == "bear":
        verdict = "BEAR_ALIGNED"
        recommendation = "block long entries; short conditions may apply"
    elif short_trend == "bear" and long_trend == "bear":
        verdict = "BEAR_ALIGNED"
        recommendation = "block long entries"
    else:
        verdict = "MIXED"
        recommendation = "wait for clearer timeframe agreement"

    return MultiTimeframeReport(
        reports=reports,
        verdict=verdict,
        weighted_score=round(weighted_score, 2),
        short_trend=short_trend,
        long_trend=long_trend,
        recommendation=recommendation,
    )


def analyze_multi_timeframe(candles_by_timeframe: Mapping[str, Sequence[object]]) -> MultiTimeframeReport:
    reports = {
        timeframe: analyze_timeframe(candles, timeframe)
        for timeframe, candles in candles_by_timeframe.items()
    }
    return synthesize(reports)
