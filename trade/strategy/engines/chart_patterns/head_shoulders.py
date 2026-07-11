"""trade/strategy/engines/chart_patterns/head_shoulders.py — Head&Shoulders / Inverse (Phase 5, 2026-06-13; W2-S4 이주).

고전 반전 패턴(reversal):
  - HeadAndShoulders (숏): swing high 3개(좌깨·머리·우깨), 머리 최고·양 어깨 ≈, 사이 두 골=넥라인.
    close 가 넥라인 이탈 시 반전 숏.
  - InverseHeadAndShoulders (롱): 미러 — swing low 3개(머리 최저), 사이 두 봉=넥라인, close 돌파 시 롱.
reversal 이라 ADX 게이트 없음(H&S 는 고ADX 추세 끝에서 형성). geometry=measured move(머리−넥라인).
anti-FOMO 계약은 base 가 강제.
"""
from __future__ import annotations

from typing import Any, List, Optional

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows
from trade.strategy.engines.chart_patterns.base import ChartPatternEngine, PatternResult, _TP1_FRAC, _TP2_FRAC, _SWING_LR

_MIN_SEP = 4
_MAX_LOOKBACK = 45
_SHOULDER_TOL_ATR = 1.2     # 양 어깨 가격 유사(ATR배수)
_SHOULDER_TOL_PCT = 0.02
_HEAD_MARGIN_ATR = 0.5      # 머리가 어깨보다 최소 이만큼 높/낮아야(명확한 head)
_SL_BUFFER_ATR = 0.25


class HeadAndShouldersEngine(ChartPatternEngine):
    """Head & Shoulders → 반전 숏(넥라인 이탈)."""

    engine_name = "HeadAndShoulders"
    trade_style = "swing"
    requires_trend = False

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        last_close = float(candles[-1].close)
        idx = find_swing_highs(highs, _SWING_LR, _SWING_LR)
        if len(idx) < 3:
            return None
        ls, head, rs = idx[-3], idx[-2], idx[-1]
        if (head - ls) < _MIN_SEP or (rs - head) < _MIN_SEP:
            return None
        if (len(candles) - 1 - rs) > _MAX_LOOKBACK:
            return None
        h_ls, h_head, h_rs = highs[ls], highs[head], highs[rs]
        margin = _HEAD_MARGIN_ATR * atr
        if not (h_head > h_ls + margin and h_head > h_rs + margin):
            return None  # 머리가 명확히 최고
        tol = max(_SHOULDER_TOL_ATR * atr, _SHOULDER_TOL_PCT * h_head)
        if abs(h_ls - h_rs) > tol:
            return None  # 양 어깨 유사
        trough1 = min(lows[ls:head + 1])
        trough2 = min(lows[head:rs + 1])
        neckline = (trough1 + trough2) / 2.0
        if last_close >= neckline:
            return None  # 아직 넥라인 이탈 전
        height = h_head - neckline
        if height <= 0:
            return None
        return PatternResult(
            side="short",
            entry=last_close,
            neckline=neckline,
            stop_loss=h_rs + _SL_BUFFER_ATR * atr,
            take_profit_1=neckline - _TP1_FRAC * height,
            take_profit_2=neckline - _TP2_FRAC * height,
            confirm_key=f"HNS|{candles[rs].timestamp}|{round(neckline, 4)}",
            reason=f"H&S 넥라인 {neckline:.4f} 이탈 (머리 {h_head:.4f}, height {height:.4f})",
            entry_factors=(
                f"좌깨≈{h_ls:.4f} 머리{h_head:.4f} 우깨≈{h_rs:.4f}",
                f"넥라인 {neckline:.4f} 이탈",
            ),
        )


class InverseHeadAndShouldersEngine(ChartPatternEngine):
    """Inverse Head & Shoulders → 반등 롱(넥라인 돌파)."""

    engine_name = "InverseHeadAndShoulders"
    trade_style = "swing"
    requires_trend = False

    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        last_close = float(candles[-1].close)
        idx = find_swing_lows(lows, _SWING_LR, _SWING_LR)
        if len(idx) < 3:
            return None
        ls, head, rs = idx[-3], idx[-2], idx[-1]
        if (head - ls) < _MIN_SEP or (rs - head) < _MIN_SEP:
            return None
        if (len(candles) - 1 - rs) > _MAX_LOOKBACK:
            return None
        l_ls, l_head, l_rs = lows[ls], lows[head], lows[rs]
        margin = _HEAD_MARGIN_ATR * atr
        if not (l_head < l_ls - margin and l_head < l_rs - margin):
            return None  # 머리가 명확히 최저
        tol = max(_SHOULDER_TOL_ATR * atr, _SHOULDER_TOL_PCT * l_head)
        if abs(l_ls - l_rs) > tol:
            return None
        peak1 = max(highs[ls:head + 1])
        peak2 = max(highs[head:rs + 1])
        neckline = (peak1 + peak2) / 2.0
        if last_close <= neckline:
            return None  # 아직 넥라인 돌파 전
        height = neckline - l_head
        if height <= 0:
            return None
        return PatternResult(
            side="long",
            entry=last_close,
            neckline=neckline,
            stop_loss=l_rs - _SL_BUFFER_ATR * atr,
            take_profit_1=neckline + _TP1_FRAC * height,
            take_profit_2=neckline + _TP2_FRAC * height,
            confirm_key=f"iHNS|{candles[rs].timestamp}|{round(neckline, 4)}",
            reason=f"역H&S 넥라인 {neckline:.4f} 돌파 (머리 {l_head:.4f}, height {height:.4f})",
            entry_factors=(
                f"좌깨≈{l_ls:.4f} 머리{l_head:.4f} 우깨≈{l_rs:.4f}",
                f"넥라인 {neckline:.4f} 돌파",
            ),
        )
