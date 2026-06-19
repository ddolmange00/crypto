"""Volume analysis for crypto futures.

Detects:
- Volume anomalies (spikes vs rolling average)
- Volume climax (high volume + price reversal — potential exhaustion)
- Stealth distribution (price up + volume declining — weakness)
- VWAP position (price above/below intraday VWAP)

Returns a VolumeReport with a directional bias signal and confluence score.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class VolumeReport:
    signal: str               # strong_buy | buy | neutral | sell | strong_sell
    score: int                # -20 to +20
    vwap: Optional[float]
    price_vs_vwap: str        # above | below | at
    anomaly_detected: bool
    climax_detected: bool
    stealth_distribution: bool
    reasons: Tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "signal": self.signal,
            "score": self.score,
            "vwap": self.vwap,
            "price_vs_vwap": self.price_vs_vwap,
            "anomaly_detected": self.anomaly_detected,
            "climax_detected": self.climax_detected,
            "stealth_distribution": self.stealth_distribution,
            "reasons": list(self.reasons),
        }


def analyze_volume(
    candles: Sequence[object],
    lookback: int = 20,
) -> VolumeReport:
    """Analyze volume patterns on candle data.

    Args:
        candles: sequence of Candle objects with open/high/low/close/volume
        lookback: rolling window for average volume calculation
    """
    closes = _field(candles, "close")
    volumes = _field(candles, "volume")
    highs = _field(candles, "high")
    lows = _field(candles, "low")

    if len(closes) < 5 or len(volumes) < 5:
        return VolumeReport(
            signal="neutral",
            score=0,
            vwap=None,
            price_vs_vwap="at",
            anomaly_detected=False,
            climax_detected=False,
            stealth_distribution=False,
            reasons=("insufficient candle data",),
        )

    score = 0
    reasons: List[str] = []
    anomaly = False
    climax = False
    stealth = False

    current_price = closes[-1]
    current_vol = volumes[-1]
    recent_vols = volumes[-lookback:-1]
    avg_vol = sum(recent_vols) / len(recent_vols) if recent_vols else current_vol

    # ------------------------------------------------------------------
    # 1. Volume anomaly: spike > 2σ above average
    # ------------------------------------------------------------------
    if avg_vol > 0:
        vol_ratio = current_vol / avg_vol
        if vol_ratio >= 3.0:
            anomaly = True
            reasons.append(f"거래량 급등 (평균 {vol_ratio:.1f}배)")
        elif vol_ratio >= 2.0:
            anomaly = True
            reasons.append(f"거래량 이상 (평균 {vol_ratio:.1f}배)")

    # ------------------------------------------------------------------
    # 2. Volume climax: very high volume + price reversal
    # ------------------------------------------------------------------
    if anomaly and len(closes) >= 3:
        price_change_pct = (closes[-1] - closes[-2]) / closes[-2] * 100 if closes[-2] != 0 else 0
        # Climax: huge volume but price reversal or doji (indecision)
        candle_body = abs(closes[-1] - _field(candles, "open")[-1])
        candle_range = highs[-1] - lows[-1]
        is_doji = candle_range > 0 and candle_body / candle_range < 0.2
        if is_doji:
            climax = True
            reasons.append("거래량 클라이맥스 — 고점/저점 탈진 가능성")

    # ------------------------------------------------------------------
    # 3. Stealth distribution: price rising but volume declining
    # ------------------------------------------------------------------
    if len(closes) >= 10:
        price_trend = _slope(closes[-10:])
        vol_trend = _slope(volumes[-10:])
        if price_trend > 0 and vol_trend < -0.05:
            stealth = True
            score -= 8
            reasons.append("스텔스 분산: 가격 상승 + 거래량 감소 (약세 경고)")
        elif price_trend < 0 and vol_trend < -0.05:
            score += 5
            reasons.append("하락 거래량 감소: 하락 모멘텀 약화 (반등 가능)")

    # ------------------------------------------------------------------
    # 4. VWAP calculation (intraday approximation using recent candles)
    # ------------------------------------------------------------------
    vwap = _calc_vwap(candles, lookback=lookback)
    price_vs_vwap = "at"
    if vwap is not None and vwap > 0:
        deviation_pct = (current_price - vwap) / vwap * 100
        if deviation_pct >= 0.3:
            price_vs_vwap = "above"
            score += 6
            reasons.append(f"VWAP 위 ({deviation_pct:+.2f}%) — 강세")
        elif deviation_pct <= -0.3:
            price_vs_vwap = "below"
            score -= 6
            reasons.append(f"VWAP 아래 ({deviation_pct:+.2f}%) — 약세")

    # ------------------------------------------------------------------
    # 5. Volume-price agreement on last 3 candles
    # ------------------------------------------------------------------
    if len(closes) >= 4 and len(volumes) >= 4:
        up_candles = sum(
            1 for i in [-3, -2, -1]
            if closes[i] > closes[i - 1]
        )
        up_vol = sum(
            volumes[i] for i in [-3, -2, -1]
            if closes[i] > closes[i - 1]
        )
        down_vol = sum(
            volumes[i] for i in [-3, -2, -1]
            if closes[i] <= closes[i - 1]
        )
        if up_candles >= 2 and up_vol > down_vol * 1.5:
            score += 5
            reasons.append("최근 3봉 거래량 우위 — 상승 지지")
        elif up_candles <= 1 and down_vol > up_vol * 1.5:
            score -= 5
            reasons.append("최근 3봉 매도 거래량 우위 — 하락 압력")

    score = max(-20, min(20, score))

    if score >= 12:
        signal = "strong_buy"
    elif score >= 5:
        signal = "buy"
    elif score <= -12:
        signal = "strong_sell"
    elif score <= -5:
        signal = "sell"
    else:
        signal = "neutral"

    if not reasons:
        reasons.append("거래량 정상 범위")

    return VolumeReport(
        signal=signal,
        score=score,
        vwap=round(vwap, 2) if vwap else None,
        price_vs_vwap=price_vs_vwap,
        anomaly_detected=anomaly,
        climax_detected=climax,
        stealth_distribution=stealth,
        reasons=tuple(reasons),
    )


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _field(candles: Sequence[object], name: str) -> List[float]:
    result = []
    for c in candles:
        val = getattr(c, name, None)
        if val is not None:
            try:
                result.append(float(val))
            except (TypeError, ValueError):
                pass
    return result


def _slope(values: List[float]) -> float:
    """Simple linear regression slope (normalized)."""
    n = len(values)
    if n < 2 or values[0] == 0:
        return 0.0
    x_mean = (n - 1) / 2
    y_mean = sum(values) / n
    numerator = sum((i - x_mean) * (v - y_mean) for i, v in enumerate(values))
    denominator = sum((i - x_mean) ** 2 for i in range(n))
    if denominator == 0:
        return 0.0
    return numerator / denominator / (abs(y_mean) or 1.0)


def _calc_vwap(candles: Sequence[object], lookback: int = 20) -> Optional[float]:
    """VWAP using typical price × volume, over the lookback window."""
    recent = list(candles)[-lookback:]
    total_pv = 0.0
    total_vol = 0.0
    for c in recent:
        h = float(getattr(c, "high", 0) or 0)
        l = float(getattr(c, "low", 0) or 0)
        cl = float(getattr(c, "close", 0) or 0)
        v = float(getattr(c, "volume", 0) or 0)
        typical = (h + l + cl) / 3 if (h + l + cl) > 0 else cl
        total_pv += typical * v
        total_vol += v
    if total_vol <= 0:
        return None
    return total_pv / total_vol
