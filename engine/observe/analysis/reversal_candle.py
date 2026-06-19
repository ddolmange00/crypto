"""Reversal candle pattern detection and pullback quality evaluation.

Ported from STOCKBOT_V2/bot/trade/buy_handler.py and adapted for CRYPTO_PROJECT's
Candle dataclass (not pandas DataFrames).

Patterns detected (last 3 candles):
  Hammer        — long lower shadow ≥ 2× body, short upper shadow
  Doji          — tiny body (< 10% of full range)
  Bullish Engulfing — today's bullish body fully wraps previous bearish body
  Morning Star  — 3-candle reversal (bear + small + bull above midpoint)

For shorts, the inverse patterns (shooting star, evening star, bearish engulfing)
are also detected via detect_reversal_candles(candles, side="short").
"""
from __future__ import annotations

import logging
from typing import List, TYPE_CHECKING

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from engine.observe.scanner.market_data import Candle


def detect_reversal_candles(candles: "List[Candle]", side: str = "long") -> List[str]:
    """Detect reversal candle patterns in the last 3 candles.

    Args:
        candles: list of Candle (chronological, most recent last)
        side:    "long" — bullish reversal patterns (default)
                 "short" — bearish reversal patterns

    Returns list of detected pattern names (empty = none found).
    """
    patterns: List[str] = []
    try:
        if not candles or len(candles) < 3:
            return patterns

        c = candles
        n = len(c)
        i = n - 1

        body = abs(c[i].close - c[i].open)
        full_range = c[i].high - c[i].low
        lower_shadow = min(c[i].close, c[i].open) - c[i].low
        upper_shadow = c[i].high - max(c[i].close, c[i].open)

        if side == "long":
            if full_range > 0:
                # Hammer: lower shadow ≥ 2× body, upper shadow ≤ 0.5× body
                if body > 0 and lower_shadow >= 2 * body and upper_shadow <= body * 0.5:
                    patterns.append("해머 캔들")

                # Doji: body < 10% of full range
                if body < full_range * 0.10:
                    patterns.append("도지 캔들")

                # Pin Bar bullish: 장꼬리(아래) + 작은 몸통 + 위 꼬리 미미
                # 하단꼬리 ≥ 전체의 60% (해머보다 약한 기준, 보조)
                if lower_shadow >= full_range * 0.60 and upper_shadow <= full_range * 0.20:
                    patterns.append("핀바 (상승)")

            # Inside Bar: 직전봉 high/low 범위 안에 현재봉 포함 → 컨솔리데이션
            if i >= 1 and c[i].high <= c[i-1].high and c[i].low >= c[i-1].low:
                patterns.append("인사이드바")

            # Bullish Engulfing: today's bull body wraps yesterday's bear body
            if i >= 1:
                prev_body_hi = max(c[i-1].open, c[i-1].close)
                prev_body_lo = min(c[i-1].open, c[i-1].close)
                today_bull = c[i].close > c[i].open
                prev_bear = c[i-1].close < c[i-1].open
                if (today_bull and prev_bear
                        and c[i].open <= prev_body_lo
                        and c[i].close >= prev_body_hi):
                    patterns.append("불리시 인글러핑")

            # Morning Star: 3-candle (bear + small + bull above midpoint)
            if i >= 2:
                day1_bear = c[i-2].close < c[i-2].open
                day2_small = abs(c[i-1].close - c[i-1].open) < (c[i-1].high - c[i-1].low) * 0.3
                day3_bull = c[i].close > c[i].open
                day3_up = c[i].close > (c[i-2].open + c[i-2].close) / 2
                if day1_bear and day2_small and day3_bull and day3_up:
                    patterns.append("모닝스타")

        else:  # short — bearish patterns
            if full_range > 0:
                # Shooting Star: upper shadow ≥ 2× body, lower shadow ≤ 0.5× body
                if body > 0 and upper_shadow >= 2 * body and lower_shadow <= body * 0.5:
                    patterns.append("슈팅스타")

                # Doji at resistance
                if body < full_range * 0.10:
                    patterns.append("도지 캔들")

                # Pin Bar bearish: 장꼬리(위) + 작은 몸통 + 아래 꼬리 미미
                if upper_shadow >= full_range * 0.60 and lower_shadow <= full_range * 0.20:
                    patterns.append("핀바 (하락)")

            # Inside Bar (양방향 동일)
            if i >= 1 and c[i].high <= c[i-1].high and c[i].low >= c[i-1].low:
                patterns.append("인사이드바")

            # Bearish Engulfing
            if i >= 1:
                prev_body_hi = max(c[i-1].open, c[i-1].close)
                prev_body_lo = min(c[i-1].open, c[i-1].close)
                today_bear = c[i].close < c[i].open
                prev_bull = c[i-1].close > c[i-1].open
                if (today_bear and prev_bull
                        and c[i].open >= prev_body_hi
                        and c[i].close <= prev_body_lo):
                    patterns.append("베어리시 인글러핑")

            # Evening Star
            if i >= 2:
                day1_bull = c[i-2].close > c[i-2].open
                day2_small = abs(c[i-1].close - c[i-1].open) < (c[i-1].high - c[i-1].low) * 0.3
                day3_bear = c[i].close < c[i].open
                day3_down = c[i].close < (c[i-2].open + c[i-2].close) / 2
                if day1_bull and day2_small and day3_bear and day3_down:
                    patterns.append("이브닝스타")

    except Exception as exc:
        logger.warning("detect_reversal_candles error: %s", exc)
    return patterns


def eval_pullback_quality(candles: "List[Candle]", price: float) -> dict:
    """Evaluate pullback health using volume trend and reversal candles.

    Returns dict:
        vol_label  : str   — description of volume state
        vol_pct    : float — recent 5-bar avg vs 20-bar avg (%)
        healthy    : bool  — True = healthy pullback (declining volume)
        candles    : list  — detected reversal pattern names
    """
    result = {"vol_label": "N/A", "vol_pct": 0.0, "healthy": False, "candles": []}
    try:
        if not candles or len(candles) < 10:
            return result

        n = len(candles)
        vols = [c.volume for c in candles]

        avg20 = sum(vols[-20:]) / min(20, n)
        avg5 = sum(vols[-5:]) / 5

        vol_pct = (avg5 / avg20 - 1) * 100 if avg20 > 0 else 0
        result["vol_pct"] = round(vol_pct, 1)

        # Is price pulling back from a recent high?
        recent_hi = max(c.close for c in candles[-10:])
        is_pulling_back = price < recent_hi * 0.98

        if is_pulling_back:
            if vol_pct <= -15:
                result["vol_label"] = f"✅ 눌림 중 거래량 감소 ({vol_pct:.0f}%) — 매도세 소진"
                result["healthy"] = True
            elif vol_pct <= 0:
                result["vol_label"] = f"✅ 거래량 소폭 감소 ({vol_pct:.0f}%)"
                result["healthy"] = True
            elif vol_pct <= 30:
                result["vol_label"] = f"⚠️ 거래량 소폭 증가 (+{vol_pct:.0f}%) — 주의"
                result["healthy"] = False
            else:
                result["vol_label"] = f"❌ 거래량 급증 (+{vol_pct:.0f}%) — 매도 압력"
                result["healthy"] = False
        else:
            if vol_pct >= 20:
                result["vol_label"] = f"✅ 거래량 증가 (+{vol_pct:.0f}%) — 수요 확인"
                result["healthy"] = True
            else:
                result["vol_label"] = f"거래량 보통 ({vol_pct:+.0f}%)"
                result["healthy"] = True

        result["candles"] = detect_reversal_candles(candles)

    except Exception as exc:
        logger.warning("eval_pullback_quality error: %s", exc)
    return result


def eval_short_setup_quality(candles: "List[Candle]", price: float) -> dict:
    """Evaluate short entry setup quality (dead-cat bounce rejection).

    Returns dict:
        vol_label  : str   — volume description
        vol_pct    : float — recent 5-bar avg vs 20-bar avg (%)
        healthy    : bool  — True = weak bounce (low-vol dead-cat)
        candles    : list  — detected bearish reversal patterns
    """
    result = {"vol_label": "N/A", "vol_pct": 0.0, "healthy": False, "candles": []}
    try:
        if not candles or len(candles) < 10:
            return result

        n = len(candles)
        vols = [c.volume for c in candles]
        avg20 = sum(vols[-20:]) / min(20, n)
        avg5 = sum(vols[-5:]) / 5
        vol_pct = (avg5 / avg20 - 1) * 100 if avg20 > 0 else 0
        result["vol_pct"] = round(vol_pct, 1)

        # For a short: a bounce on LOW volume is healthy (dead-cat, not real reversal)
        recent_lo = min(c.close for c in candles[-10:])
        is_bouncing = price > recent_lo * 1.02

        if is_bouncing:
            if vol_pct <= -10:
                result["vol_label"] = f"✅ 저거래량 데드캣 ({vol_pct:.0f}%) — 숏 진입 적합"
                result["healthy"] = True
            elif vol_pct <= 10:
                result["vol_label"] = f"⚠️ 보통 거래량 반등 ({vol_pct:+.0f}%) — 주의"
                result["healthy"] = False
            else:
                result["vol_label"] = f"❌ 고거래량 반등 (+{vol_pct:.0f}%) — 진짜 반전 가능"
                result["healthy"] = False
        else:
            result["vol_label"] = f"반등 아님 — 하락 중 ({vol_pct:+.0f}%)"
            result["healthy"] = True

        result["candles"] = detect_reversal_candles(candles, side="short")

    except Exception as exc:
        logger.warning("eval_short_setup_quality error: %s", exc)
    return result
