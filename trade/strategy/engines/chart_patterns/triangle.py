"""trade/strategy/engines/chart_patterns/triangle.py — Ascending/Descending/Symmetrical Triangle (Phase 5; W2-S4 이주).

연속/돌파 패턴:
  - AscendingTriangle (롱): 저항 ≈ 평탄(동일 고점 다수) + 지지 상승(higher low). close 가 저항 돌파.
  - DescendingTriangle (숏): 지지 ≈ 평탄 + 저항 하락(lower high). close 가 지지 이탈.
  - SymmetricalTriangle (양방향): 수렴(lower high + higher low). 돌파 방향으로. ⚠️ 양방향=추격위험 →
    기본 OFF·관측 우선(블루프린트). breakout 방향만 발화하되 보수.
연속 패턴이라 ADX 게이트 적용(추세 존재). 기울기는 swing 점 최소제곱(직관 아님). anti-FOMO=base.
"""
from __future__ import annotations

from typing import Any, List, Optional, Tuple

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows
from trade.strategy.engines.chart_patterns.base import ChartPatternEngine, PatternResult, _TP1_FRAC, _TP2_FRAC, _SWING_LR

_WINDOW = 45                 # 삼각형 형성 관측 윈도우(봉)
_MIN_PTS = 3                 # 추세선 최소 swing 점수
_FLAT_SLOPE_ATR = 0.05       # |기울기|(ATR/bar) < 이값 = 평탄
_TREND_SLOPE_ATR = 0.05      # |기울기| ≥ 이값 = 추세선(상승/하락)
_SL_BUFFER_ATR = 0.5


def _slope_per_bar(points: List[Tuple[int, float]]) -> Optional[float]:
    """(idx, price) 최소제곱 기울기(price/bar). 점<2 → None."""
    n = len(points)
    if n < 2:
        return None
    sx = sum(p[0] for p in points)
    sy = sum(p[1] for p in points)
    sxx = sum(p[0] * p[0] for p in points)
    sxy = sum(p[0] * p[1] for p in points)
    denom = n * sxx - sx * sx
    if denom == 0:
        return None
    return (n * sxy - sx * sy) / denom


def _recent_swings(values: List[float], idxs: List[int], window_start: int):
    return [(i, values[i]) for i in idxs if i >= window_start]


class _TriangleBase(ChartPatternEngine):
    requires_trend = True   # 연속 패턴 — 추세 존재(ADX) 요구
    trade_style = "swing"

    def _common(self, candles, atr):
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        ws = max(0, len(candles) - _WINDOW)
        sh = _recent_swings(highs, find_swing_highs(highs, _SWING_LR, _SWING_LR), ws)
        sl = _recent_swings(lows, find_swing_lows(lows, _SWING_LR, _SWING_LR), ws)
        if len(sh) < _MIN_PTS or len(sl) < _MIN_PTS:
            return None
        res_slope = _slope_per_bar(sh)
        sup_slope = _slope_per_bar(sl)
        if res_slope is None or sup_slope is None:
            return None
        resistance = max(h for _, h in sh)   # 평탄 저항 수준
        support = min(l for _, l in sl)
        return highs, lows, sh, sl, res_slope, sup_slope, resistance, support


class AscendingTriangleEngine(_TriangleBase):
    """Ascending Triangle → 롱(평탄 저항 돌파 + higher low)."""

    engine_name = "AscendingTriangle"

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        c = self._common(candles, atr)
        if c is None:
            return None
        _, _, _, sl, res_slope, sup_slope, resistance, support = c
        flat = abs(res_slope) < _FLAT_SLOPE_ATR * atr
        rising = sup_slope >= _TREND_SLOPE_ATR * atr
        if not (flat and rising):
            return None
        last_close = float(candles[-1].close)
        if last_close <= resistance:
            return None  # 저항 돌파 전
        height = resistance - support
        if height <= 0:
            return None
        return PatternResult(
            side="long", entry=last_close, neckline=resistance,
            stop_loss=min(l for _, l in sl) - _SL_BUFFER_ATR * atr,
            take_profit_1=resistance + _TP1_FRAC * height,
            take_profit_2=resistance + _TP2_FRAC * height,
            confirm_key=f"ASCT|{round(resistance, 4)}",
            reason=f"AscendingTriangle 저항 {resistance:.4f} 돌파 (higher-low)",
            entry_factors=(f"평탄 저항 {resistance:.4f}", "지지 상승(higher low)"),
        )


class DescendingTriangleEngine(_TriangleBase):
    """Descending Triangle → 숏(평탄 지지 이탈 + lower high)."""

    engine_name = "DescendingTriangle"

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        c = self._common(candles, atr)
        if c is None:
            return None
        _, _, sh, _, res_slope, sup_slope, resistance, support = c
        flat = abs(sup_slope) < _FLAT_SLOPE_ATR * atr
        falling = res_slope <= -_TREND_SLOPE_ATR * atr
        if not (flat and falling):
            return None
        last_close = float(candles[-1].close)
        if last_close >= support:
            return None  # 지지 이탈 전
        height = resistance - support
        if height <= 0:
            return None
        return PatternResult(
            side="short", entry=last_close, neckline=support,
            stop_loss=max(h for _, h in sh) + _SL_BUFFER_ATR * atr,
            take_profit_1=support - _TP1_FRAC * height,
            take_profit_2=support - _TP2_FRAC * height,
            confirm_key=f"DESCT|{round(support, 4)}",
            reason=f"DescendingTriangle 지지 {support:.4f} 이탈 (lower-high)",
            entry_factors=(f"평탄 지지 {support:.4f}", "저항 하락(lower high)"),
        )


class SymmetricalTriangleEngine(_TriangleBase):
    """Symmetrical Triangle → 돌파 방향(수렴). ⚠️ folklore(C등급, 순수 geometry·방향 edge 없음 Lo 2000)
    → C-5 default-OFF(weapon-toggle, env=1 가역). 양방향=추격위험."""

    engine_name = "SymmetricalTriangle"

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        c = self._common(candles, atr)
        if c is None:
            return None
        _, _, sh, sl, res_slope, sup_slope, resistance, support = c
        converging = (res_slope <= -_TREND_SLOPE_ATR * atr) and (sup_slope >= _TREND_SLOPE_ATR * atr)
        if not converging:
            return None
        last_close = float(candles[-1].close)
        height = resistance - support
        if height <= 0:
            return None
        if last_close > resistance:      # 상방 돌파
            return PatternResult(
                side="long", entry=last_close, neckline=resistance,
                stop_loss=min(l for _, l in sl) - _SL_BUFFER_ATR * atr,
                take_profit_1=resistance + _TP1_FRAC * height,
                take_profit_2=resistance + _TP2_FRAC * height,
                confirm_key=f"SYMT_U|{round(resistance, 4)}",
                reason=f"SymmetricalTriangle 상방돌파 {resistance:.4f}",
                entry_factors=("수렴 삼각형 상방 돌파",),
            )
        if last_close < support:         # 하방 이탈
            return PatternResult(
                side="short", entry=last_close, neckline=support,
                stop_loss=max(h for _, h in sh) + _SL_BUFFER_ATR * atr,
                take_profit_1=support - _TP1_FRAC * height,
                take_profit_2=support - _TP2_FRAC * height,
                confirm_key=f"SYMT_D|{round(support, 4)}",
                reason=f"SymmetricalTriangle 하방이탈 {support:.4f}",
                entry_factors=("수렴 삼각형 하방 이탈",),
            )
        return None
