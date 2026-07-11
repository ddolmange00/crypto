"""trade/strategy/engines/chart_patterns/breakout_patterns.py — RangeBreakout / Bull·Bear Flag (Phase 5; W2-S4 이주).

  - RangeBreakout (양방향): 수평 레인지(저항·지지 둘 다 평탄, 다중 터치) → close 가 한쪽 돌파.
  - BullFlag (롱): 강한 상승 pole + 소폭 하락/횡보 flag → flag 고점 돌파(연속).
  - BearFlag (숏): 미러 — 강한 하락 pole + 소폭 반등 flag → flag 저점 이탈.
연속/돌파라 ADX 게이트 적용. anti-FOMO=base. 기울기=swing 최소제곱(triangle 헬퍼 재사용).
"""
from __future__ import annotations

from typing import Any, List, Optional

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows
from trade.strategy.engines.chart_patterns.base import ChartPatternEngine, PatternResult, _TP1_FRAC, _TP2_FRAC, _SWING_LR
from trade.strategy.engines.chart_patterns.triangle import _slope_per_bar, _recent_swings

_SL_BUFFER_ATR = 0.5


class RangeBreakoutEngine(ChartPatternEngine):
    """수평 레인지(저항·지지 평탄·다중 터치) 돌파 → 돌파 방향."""

    engine_name = "RangeBreakout"
    trade_style = "swing"
    requires_trend = False   # 레인지는 추세 없음(ADX 게이트 미적용)
    _window = 45
    _flat_slope_atr = 0.05

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        ws = max(0, len(candles) - self._window)
        sh = _recent_swings(highs, find_swing_highs(highs, _SWING_LR, _SWING_LR), ws)
        sl = _recent_swings(lows, find_swing_lows(lows, _SWING_LR, _SWING_LR), ws)
        if len(sh) < 2 or len(sl) < 2:
            return None
        res_slope, sup_slope = _slope_per_bar(sh), _slope_per_bar(sl)
        if res_slope is None or sup_slope is None:
            return None
        # 저항·지지 둘 다 평탄(수평 레인지)
        if not (abs(res_slope) < self._flat_slope_atr * atr and abs(sup_slope) < self._flat_slope_atr * atr):
            return None
        resistance = max(h for _, h in sh)
        support = min(l for _, l in sl)
        height = resistance - support
        if height <= 0:
            return None
        last_close = float(candles[-1].close)
        if last_close > resistance:
            return PatternResult(
                side="long", entry=last_close, neckline=resistance,
                stop_loss=support - _SL_BUFFER_ATR * atr,
                take_profit_1=resistance + _TP1_FRAC * height,
                take_profit_2=resistance + _TP2_FRAC * height,
                confirm_key=f"RNG_U|{round(resistance, 4)}",
                reason=f"RangeBreakout 상방 {resistance:.4f} 돌파", entry_factors=("수평 레인지 상방 돌파",))
        if last_close < support:
            return PatternResult(
                side="short", entry=last_close, neckline=support,
                stop_loss=resistance + _SL_BUFFER_ATR * atr,
                take_profit_1=support - _TP1_FRAC * height,
                take_profit_2=support - _TP2_FRAC * height,
                confirm_key=f"RNG_D|{round(support, 4)}",
                reason=f"RangeBreakout 하방 {support:.4f} 이탈", entry_factors=("수평 레인지 하방 이탈",))
        return None


class _FlagBase(ChartPatternEngine):
    requires_trend = True
    trade_style = "swing"
    _pole_bars = 8       # pole 측정 봉수
    _flag_bars = 6       # flag 소폭 조정 봉수
    _pole_min_atr = 2.5  # pole 최소 이동(ATR배수)
    _flag_max_atr = 1.5  # flag 최대 되돌림(ATR배수)


class BullFlagEngine(_FlagBase):
    """Bull Flag → 롱(강한 상승 pole + 소폭 조정 + flag 고점 돌파)."""

    engine_name = "BullFlag"

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        n = len(candles)
        if n < self._pole_bars + self._flag_bars + 1:
            return None
        closes = [float(c.close) for c in candles]
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        flag_start = n - self._flag_bars
        pole_start = flag_start - self._pole_bars
        pole_move = closes[flag_start - 1] - closes[pole_start]
        if pole_move < self._pole_min_atr * atr:       # 강한 상승 pole 아님
            return None
        flag_hi = max(highs[flag_start:n - 1])          # flag 구간(마지막봉 제외) 고점
        flag_lo = min(lows[flag_start:n - 1])
        if (flag_hi - flag_lo) > self._flag_max_atr * atr:  # flag 조정 과대(=추세붕괴)
            return None
        last_close = closes[-1]
        if last_close <= flag_hi:                        # flag 고점 돌파 전
            return None
        return PatternResult(
            side="long", entry=last_close, neckline=flag_hi,
            stop_loss=flag_lo - _SL_BUFFER_ATR * atr,
            take_profit_1=flag_hi + _TP1_FRAC * pole_move,
            take_profit_2=flag_hi + _TP2_FRAC * pole_move,
            confirm_key=f"BFLAG|{round(flag_hi, 4)}",
            reason=f"BullFlag pole {pole_move:.4f} + flag 고점 {flag_hi:.4f} 돌파",
            entry_factors=(f"상승 pole {pole_move:.4f}", f"flag 고점 {flag_hi:.4f} 돌파"))


class BearFlagEngine(_FlagBase):
    """Bear Flag → 숏(강한 하락 pole + 소폭 반등 + flag 저점 이탈)."""

    engine_name = "BearFlag"

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        n = len(candles)
        if n < self._pole_bars + self._flag_bars + 1:
            return None
        closes = [float(c.close) for c in candles]
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        flag_start = n - self._flag_bars
        pole_start = flag_start - self._pole_bars
        pole_move = closes[pole_start] - closes[flag_start - 1]
        if pole_move < self._pole_min_atr * atr:
            return None
        flag_hi = max(highs[flag_start:n - 1])
        flag_lo = min(lows[flag_start:n - 1])
        if (flag_hi - flag_lo) > self._flag_max_atr * atr:
            return None
        last_close = closes[-1]
        if last_close >= flag_lo:
            return None
        return PatternResult(
            side="short", entry=last_close, neckline=flag_lo,
            stop_loss=flag_hi + _SL_BUFFER_ATR * atr,
            take_profit_1=flag_lo - _TP1_FRAC * pole_move,
            take_profit_2=flag_lo - _TP2_FRAC * pole_move,
            confirm_key=f"BRFLAG|{round(flag_lo, 4)}",
            reason=f"BearFlag pole {pole_move:.4f} + flag 저점 {flag_lo:.4f} 이탈",
            entry_factors=(f"하락 pole {pole_move:.4f}", f"flag 저점 {flag_lo:.4f} 이탈"))
