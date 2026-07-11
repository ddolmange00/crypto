"""trade/strategy/engines/chart_patterns/wedge_cup.py — Rising/Falling Wedge + Cup&Handle (Phase 5; W2-S4 이주).

  - RisingWedge (숏): 고점·저점 둘 다 상승하나 수렴(지지 기울기 > 저항 기울기) → 지지 이탈 시 반전 숏.
  - FallingWedge (롱): 둘 다 하락 수렴(저항 기울기 < 지지) → 저항 돌파 시 반전 롱.
  - CupAndHandle (롱): U자 베이스(좌림→바닥→우림≈좌림) + 소폭 손잡이 → 림 돌파(롱).
anti-FOMO=base. wedge=swing 최소제곱 기울기. cup=좌/우 림 대칭 + 깊이 휴리스틱(보수).
"""
from __future__ import annotations

from typing import Any, List, Optional

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows
from trade.strategy.engines.chart_patterns.base import ChartPatternEngine, PatternResult, _TP1_FRAC, _TP2_FRAC, _SWING_LR
from trade.strategy.engines.chart_patterns.triangle import _slope_per_bar, _recent_swings

_SL_BUFFER_ATR = 0.5
_WINDOW = 45
_CONV_SLOPE_ATR = 0.03


class RisingWedgeEngine(ChartPatternEngine):
    """Rising Wedge → 반전 숏(상승 수렴 후 지지 이탈)."""

    engine_name = "RisingWedge"
    trade_style = "swing"
    requires_trend = False

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        ws = max(0, len(candles) - _WINDOW)
        sh = _recent_swings(highs, find_swing_highs(highs, _SWING_LR, _SWING_LR), ws)
        sl = _recent_swings(lows, find_swing_lows(lows, _SWING_LR, _SWING_LR), ws)
        if len(sh) < 3 or len(sl) < 3:
            return None
        rs, ss = _slope_per_bar(sh), _slope_per_bar(sl)
        if rs is None or ss is None:
            return None
        thr = _CONV_SLOPE_ATR * atr
        # 둘 다 상승 + 수렴(지지가 더 가파름)
        if not (rs > thr and ss > thr and ss > rs):
            return None
        support = min(l for _, l in sl)
        last_close = float(candles[-1].close)
        if last_close >= support:
            return None  # 지지 이탈 전
        height = max(h for _, h in sh) - support
        if height <= 0:
            return None
        return PatternResult(
            side="short", entry=last_close, neckline=support,
            stop_loss=max(h for _, h in sh) + _SL_BUFFER_ATR * atr,
            take_profit_1=support - _TP1_FRAC * height,
            take_profit_2=support - _TP2_FRAC * height,
            confirm_key=f"RWEDGE|{round(support, 4)}",
            reason=f"RisingWedge 지지 {support:.4f} 이탈(수렴 반전)",
            entry_factors=("상승 수렴 wedge", f"지지 {support:.4f} 이탈"))


class FallingWedgeEngine(ChartPatternEngine):
    """Falling Wedge → 반등 롱(하락 수렴 후 저항 돌파)."""

    engine_name = "FallingWedge"
    trade_style = "swing"
    requires_trend = False

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        ws = max(0, len(candles) - _WINDOW)
        sh = _recent_swings(highs, find_swing_highs(highs, _SWING_LR, _SWING_LR), ws)
        sl = _recent_swings(lows, find_swing_lows(lows, _SWING_LR, _SWING_LR), ws)
        if len(sh) < 3 or len(sl) < 3:
            return None
        rs, ss = _slope_per_bar(sh), _slope_per_bar(sl)
        if rs is None or ss is None:
            return None
        thr = _CONV_SLOPE_ATR * atr
        # 둘 다 하락 + 수렴(저항이 더 가파르게 하락)
        if not (rs < -thr and ss < -thr and rs < ss):
            return None
        resistance = max(h for _, h in sh)
        last_close = float(candles[-1].close)
        if last_close <= resistance:
            return None  # 저항 돌파 전
        height = resistance - min(l for _, l in sl)
        if height <= 0:
            return None
        return PatternResult(
            side="long", entry=last_close, neckline=resistance,
            stop_loss=min(l for _, l in sl) - _SL_BUFFER_ATR * atr,
            take_profit_1=resistance + _TP1_FRAC * height,
            take_profit_2=resistance + _TP2_FRAC * height,
            confirm_key=f"FWEDGE|{round(resistance, 4)}",
            reason=f"FallingWedge 저항 {resistance:.4f} 돌파(수렴 반전)",
            entry_factors=("하락 수렴 wedge", f"저항 {resistance:.4f} 돌파"))


class CupAndHandleEngine(ChartPatternEngine):
    """Cup & Handle → 롱(U자 베이스 + 손잡이 후 림 돌파). 보수 휴리스틱."""

    engine_name = "CupAndHandle"
    trade_style = "swing"
    requires_trend = False
    _min_bars = 50
    _handle_bars = 6
    _rim_tol_atr = 1.5     # 좌/우 림 대칭 허용
    _min_depth_atr = 2.0   # 최소 컵 깊이

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        n = len(candles)
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        closes = [float(c.close) for c in candles]
        # 좌림 = 컵 시작 전 swing high(윈도우 앞부분), 바닥 = 최저, 우림 = 바닥 이후 회복 고점
        cup_zone = slice(max(0, n - 50), n - self._handle_bars)
        sh = find_swing_highs(highs, _SWING_LR, _SWING_LR)
        left_rims = [i for i in sh if cup_zone.start <= i < cup_zone.start + 15]
        if not left_rims:
            return None
        left_rim_i = left_rims[0]
        left_rim = highs[left_rim_i]
        bottom_i = min(range(left_rim_i, cup_zone.stop), key=lambda i: lows[i])
        bottom = lows[bottom_i]
        depth = left_rim - bottom
        if depth < self._min_depth_atr * atr:
            return None  # 컵 깊이 부족
        # 우림 = 바닥 이후 회복 고점이 좌림 근처
        right_zone_hi = max(highs[bottom_i:cup_zone.stop])
        if abs(right_zone_hi - left_rim) > self._rim_tol_atr * atr:
            return None  # 좌/우 림 비대칭
        # 손잡이 = 최근 handle_bars 소폭 조정, 마지막봉이 림 돌파
        handle_lo = min(lows[n - self._handle_bars:n - 1])
        last_close = closes[-1]
        rim = left_rim
        if last_close <= rim:
            return None  # 림 돌파 전
        return PatternResult(
            side="long", entry=last_close, neckline=rim,
            stop_loss=handle_lo - _SL_BUFFER_ATR * atr,
            take_profit_1=rim + _TP1_FRAC * depth,
            take_profit_2=rim + _TP2_FRAC * depth,
            confirm_key=f"CUP|{candles[bottom_i].timestamp}|{round(rim, 4)}",
            reason=f"Cup&Handle 림 {rim:.4f} 돌파 (depth {depth:.4f})",
            entry_factors=(f"컵 깊이 {depth:.4f}", f"림 {rim:.4f} 돌파"))
