"""engine/decide/signal/chart_patterns/double_pattern.py — Double Bottom/Top (Phase 5, 2026-06-13 재설계).

고전 반전 패턴(reversal):
  - DoubleBottom (롱): 비슷한 가격의 swing low 2개 + 사이 swing high(넥라인). close 가 넥라인 돌파 시
    반등 롱. 하락추세서 형성 = 지지반등 엣지 보존(regime 방향차단 soft 와 정합).
  - DoubleTop (숏): 미러 — swing high 2개 + 사이 swing low(넥라인). close 가 넥라인 이탈 시 반전 숏.
geometry = measured move(패턴 높이 투영). reversal 이라 ADX 게이트 없음(고ADX서 형성). anti-FOMO
계약은 base.ChartPatternEngine 이 강제(넥라인 0.5ATR 초과추격 skip·confirm 봉 쿨다운·lookahead 0).
"""
from __future__ import annotations

from typing import Any, List, Optional

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows
from engine.decide.signal.chart_patterns.base import ChartPatternEngine, PatternResult

_SWING_LR = 3            # swing 좌우 봉수(15m 견고성)
_MIN_SEP = 5             # 두 극단 사이 최소 봉 간격(같은 극단 방지)
_MAX_LOOKBACK = 40       # 2차 극단이 최근 N봉 내(stale 패턴 배제)
_PRICE_TOL_ATR = 1.0     # 두 극단 가격 유사 허용(ATR배수)
_PRICE_TOL_PCT = 0.015   # 또는 1.5%(둘 중 큰 값)
_SL_BUFFER_ATR = 0.25
_TP1_FRAC = 0.6          # measured move 부분
_TP2_FRAC = 1.0


class DoubleBottomEngine(ChartPatternEngine):
    """Double Bottom → 반등 롱(넥라인 돌파)."""

    engine_name = "DoubleBottom"
    trade_style = "swing"
    requires_trend = False  # reversal — ADX 게이트 없음

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        lows = [float(c.low) for c in candles]
        highs = [float(c.high) for c in candles]
        last_close = float(candles[-1].close)
        idx = find_swing_lows(lows, _SWING_LR, _SWING_LR)
        if len(idx) < 2:
            return None
        i1, i2 = idx[-2], idx[-1]
        if i2 - i1 < _MIN_SEP or (len(candles) - 1 - i2) > _MAX_LOOKBACK:
            return None
        low1, low2 = lows[i1], lows[i2]
        tol = max(_PRICE_TOL_ATR * atr, _PRICE_TOL_PCT * low2)
        if abs(low1 - low2) > tol:
            return None
        neckline = max(highs[i1:i2 + 1])
        if last_close <= neckline:      # 아직 돌파 전
            return None
        height = neckline - min(low1, low2)
        if height <= 0:
            return None
        sl = min(low1, low2) - _SL_BUFFER_ATR * atr
        return PatternResult(
            side="long",
            entry=last_close,
            neckline=neckline,
            stop_loss=sl,
            take_profit_1=neckline + _TP1_FRAC * height,
            take_profit_2=neckline + _TP2_FRAC * height,
            confirm_key=f"DB|{candles[i2].timestamp}|{round(neckline, 4)}",
            reason=f"DoubleBottom 넥라인 {neckline:.4f} 돌파 (height {height:.4f})",
            entry_factors=(
                f"swing low 2개 ≈{low2:.4f}",
                f"넥라인 {neckline:.4f} 돌파",
                f"measured move height {height:.4f}",
            ),
        )


class DoubleTopEngine(ChartPatternEngine):
    """Double Top → 반전 숏(넥라인 이탈)."""

    engine_name = "DoubleTop"
    trade_style = "swing"
    requires_trend = False

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        last_close = float(candles[-1].close)
        idx = find_swing_highs(highs, _SWING_LR, _SWING_LR)
        if len(idx) < 2:
            return None
        i1, i2 = idx[-2], idx[-1]
        if i2 - i1 < _MIN_SEP or (len(candles) - 1 - i2) > _MAX_LOOKBACK:
            return None
        high1, high2 = highs[i1], highs[i2]
        tol = max(_PRICE_TOL_ATR * atr, _PRICE_TOL_PCT * high2)
        if abs(high1 - high2) > tol:
            return None
        neckline = min(lows[i1:i2 + 1])
        if last_close >= neckline:      # 아직 이탈 전
            return None
        height = max(high1, high2) - neckline
        if height <= 0:
            return None
        sl = max(high1, high2) + _SL_BUFFER_ATR * atr
        return PatternResult(
            side="short",
            entry=last_close,
            neckline=neckline,
            stop_loss=sl,
            take_profit_1=neckline - _TP1_FRAC * height,
            take_profit_2=neckline - _TP2_FRAC * height,
            confirm_key=f"DT|{candles[i2].timestamp}|{round(neckline, 4)}",
            reason=f"DoubleTop 넥라인 {neckline:.4f} 이탈 (height {height:.4f})",
            entry_factors=(
                f"swing high 2개 ≈{high2:.4f}",
                f"넥라인 {neckline:.4f} 이탈",
                f"measured move height {height:.4f}",
            ),
        )
