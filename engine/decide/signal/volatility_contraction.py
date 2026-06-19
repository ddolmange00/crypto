"""Volatility Contraction (Bollinger Band Squeeze Breakout) signal engine.

Entry conditions:
Long:
1. BB width (20-period) is contracting: current BB_width < 0.6 × avg BB_width[-20:]
2. Last 15m close > BB upper band (squeeze breakout upward)
3. Volume on breakout candle >= 1.3 × average volume (last 20 candles)
4. RSI(14) < 75: not chasing overbought breakout
5. 1h EMA(20) > EMA(50): higher-TF not bearish

Short:
1. Same BB squeeze condition
2. Last 15m close < BB lower band (squeeze breakdown)
3. Volume >= 1.3 × average
4. RSI(14) > 25: not bouncing off oversold
5. 1h EMA(20) < EMA(50): higher-TF not bullish
"""

from __future__ import annotations

import math
import os
from typing import List, Optional, Sequence

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.divergence import (
    DIV_BEARISH_HIDDEN,
    DIV_BEARISH_REGULAR,
    DIV_BULLISH_HIDDEN,
    DIV_BULLISH_REGULAR,
    find_divergence,
)
from engine.observe.analysis.indicators import rsi_series
from engine.observe.analysis.rvol_tod_provider import gate_volume_baseline
from engine.observe.analysis.technical import ema_series, rsi as calc_rsi, wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from engine.decide.signal.trend_pullback import TradeSignal


_ATR_SL_MULTIPLIER: dict = {
    "BTCUSDT": 1.2,
    "ETHUSDT": 1.0,
    "SOLUSDT": 1.5,
    "XRPUSDT": 1.4,
}

_BB_PERIOD = 20
_BB_STD_MULT = 2.0
# 하이리턴 모드: 분출 확정도를 높이고 R:R을 확장
_SQUEEZE_RATIO = 0.55     # 0.6 → 0.55 (더 좁은 스퀴즈만 인정)
_VOL_MULT = 1.5           # 1.3 → 1.5 (분출 강도 강화)
_RSI_LONG_MAX = 78.0      # 약간 완화 — 분출 모멘텀 캐치
_RSI_SHORT_MIN = 22.0
# 하이리턴 TP: R:R 1:1.5 / 1:3.5 (기존 1:1 / 1:2 → 확장)
_TP1_R_MULT = 1.5
_TP2_R_MULT = 3.5


def _sl_floor_enabled() -> bool:
    # IMP-251: closest-SL(max/min) 가 risk_per_unit 를 과도 압축 → 명목 R:R 인플레·whipsaw.
    # ON 시 risk 를 ATR 분수로 floor. default OFF(기존 동작 보존, 백테 검증 후 ON 전환).
    return os.getenv("CRYPTO_VOLCON_SL_FLOOR_ENABLED", "0").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
        "",
    )


def _sl_floor_atr_frac() -> float:
    try:
        v = float(os.getenv("CRYPTO_VOLCON_SL_MIN_ATR_FRAC", "0.5"))
    except (TypeError, ValueError):
        return 0.5
    return v if v > 0 else 0.5


def _bollinger_bands(closes: List[float], period: int = _BB_PERIOD) -> Optional[dict]:
    if len(closes) < period:
        return None
    window = closes[-period:]
    middle = sum(window) / period
    variance = sum((c - middle) ** 2 for c in window) / period
    std = math.sqrt(variance)
    return {
        "middle": middle,
        "upper": middle + _BB_STD_MULT * std,
        "lower": middle - _BB_STD_MULT * std,
        "width": (4 * _BB_STD_MULT * std) / middle if middle > 0 else 0.0,
    }


def _bb_squeeze(closes: List[float], period: int = _BB_PERIOD, lookback: int = 20) -> bool:
    """True if current BB width is contracted relative to recent history."""
    min_len = period + lookback
    if len(closes) < min_len:
        return False

    widths: List[float] = []
    for i in range(lookback):
        end = len(closes) - lookback + i
        bb = _bollinger_bands(closes[:end], period)
        if bb is not None:
            widths.append(bb["width"])

    current_bb = _bollinger_bands(closes, period)
    if current_bb is None or not widths:
        return False

    avg_width = sum(widths) / len(widths)
    return avg_width > 0 and current_bb["width"] < _SQUEEZE_RATIO * avg_width


def _avg_volume(candles: List[Candle], period: int = 20) -> float:
    vols = [c.volume for c in candles[-period:] if c.volume > 0]
    if not vols:
        return 0.0
    return sum(vols) / len(vols)


class VolatilityContractionSignalEngine:
    """BB squeeze breakout for BTC/ETH/SOL/XRP futures (long and short)."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:

        analysis = analyze_snapshot(snapshot)
        # 양방향 모두 막힌 경우만 조기 종료; 개별 방향은 각 분기에서 확인
        if analysis.block_long and analysis.block_short:
            return None

        if len(snapshot.candles_15m) < 45 or len(snapshot.candles_1h) < 52:
            return None

        closes_15m = [c.close for c in snapshot.candles_15m]
        last = snapshot.candles_15m[-1]

        # BB squeeze check
        if not _bb_squeeze(closes_15m):
            return None

        current_bb = _bollinger_bands(closes_15m)
        if current_bb is None:
            return None

        # Volume confirmation
        avg_vol = _avg_volume(snapshot.candles_15m)
        if avg_vol <= 0:
            return None
        # D3 (AB-0027): time-of-day baseline (시각·요일군 중앙값) — observe/enforce, default=avg20.
        vol_baseline = gate_volume_baseline(
            snapshot.symbol, snapshot.candles_15m, "15m", avg_vol, last.volume,
            _VOL_MULT, "VolatilityContraction",
        )
        if last.volume < _VOL_MULT * vol_baseline:
            return None

        # RSI filter
        rsi14 = calc_rsi(closes_15m, 14)

        # 1h trend direction
        closes_1h = [c.close for c in snapshot.candles_1h]
        ema20_1h = ema_series(closes_1h, 20)[-1]
        ema50_1h = ema_series(closes_1h, 50)[-1]
        trend_bull = ema20_1h > ema50_1h
        trend_bear = ema20_1h < ema50_1h

        atr_value = wilder_atr(snapshot.candles_15m, 14)
        if atr_value is None or atr_value <= 0:
            return None
        sl_mult = _ATR_SL_MULTIPLIER.get(snapshot.symbol, 1.5)

        # 다이버전스 검출 (RSI 기반) — 분출 시그널 품질 가산점
        div_long_bonus = 0
        div_short_bonus = 0
        div_note = ""
        if len(closes_15m) >= 60:
            rsi_vals = rsi_series(closes_15m, 14)
            if rsi_vals:
                div = find_divergence(closes_15m, rsi_vals, lookback=50, swing_left=2, swing_right=2)
                if div is not None:
                    if div.kind == DIV_BULLISH_REGULAR:
                        div_long_bonus = 8
                        div_note = "; div=bull_reg"
                    elif div.kind == DIV_BULLISH_HIDDEN:
                        div_long_bonus = 5
                        div_note = "; div=bull_hid"
                    elif div.kind == DIV_BEARISH_REGULAR:
                        div_short_bonus = 8
                        div_note = "; div=bear_reg"
                    elif div.kind == DIV_BEARISH_HIDDEN:
                        div_short_bonus = 5
                        div_note = "; div=bear_hid"

        # --- LONG breakout ---
        if not analysis.block_long and last.close > current_bb["upper"] and trend_bull:
            if rsi14 is not None and rsi14 >= _RSI_LONG_MAX:
                return None

            # SL = 직전 swing low 또는 BB 중앙선 또는 ATR — 가장 가까운 합리적 SL
            recent_low = min(c.low for c in snapshot.candles_15m[-5:])
            sl_atr = last.close - sl_mult * atr_value
            sl_mid = current_bb["middle"]
            stop_loss = max(recent_low, sl_atr, sl_mid)  # 가까운 SL → R 작아짐 → R:R ↑
            if stop_loss >= last.close:
                stop_loss = last.close - sl_mult * atr_value  # fallback
            # IMP-251: risk floor (옵션, default OFF) — 과도 압축 SL 로 인한 비현실 R:R 방지
            if _sl_floor_enabled():
                min_risk = atr_value * _sl_floor_atr_frac()
                if (last.close - stop_loss) < min_risk:
                    stop_loss = last.close - min_risk
            risk_per_unit = last.close - stop_loss
            if risk_per_unit <= 0:
                return None

            take_profit_1 = last.close + _TP1_R_MULT * risk_per_unit
            take_profit_2 = last.close + _TP2_R_MULT * risk_per_unit
            adjusted = apply_sltp_multiplier(
                entry_price=last.close,
                stop_loss=stop_loss,
                take_profit_1=take_profit_1,
                take_profit_2=take_profit_2,
                multiplier=analysis.volatility.sltp_multiplier,
            )
            rsi_note = f"; rsi={rsi14:.0f}" if rsi14 is not None else ""
            _factors_long = [
                f"BB 스퀴즈 상향 돌파",
                f"거래량 {last.volume / vol_baseline:.1f}x 분출",
            ]
            if rsi14 is not None:
                _factors_long.append(f"RSI {rsi14:.0f}")
            if div_note:
                _factors_long.append(div_note.lstrip("; "))
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=last.close,
                stop_loss=adjusted["stop_loss"] or stop_loss,
                take_profit_1=adjusted["take_profit_1"] or take_profit_1,
                take_profit_2=adjusted["take_profit_2"] or take_profit_2,
                reason=f"BB squeeze breakout long; vol={last.volume:.0f}{rsi_note}{div_note}",
                analysis_score=min(100, analysis.score + 5 + div_long_bonus),  # IMP-256: clamp ≤100
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="VolatilityContraction",
                entry_factors=tuple(_factors_long),
            )

        # --- SHORT breakdown ---
        if not analysis.block_short and last.close < current_bb["lower"] and trend_bear:
            if rsi14 is not None and rsi14 <= _RSI_SHORT_MIN:
                return None

            recent_high = max(c.high for c in snapshot.candles_15m[-5:])
            sl_atr = last.close + sl_mult * atr_value
            sl_mid = current_bb["middle"]
            stop_loss = min(recent_high, sl_atr, sl_mid)
            if stop_loss <= last.close:
                stop_loss = last.close + sl_mult * atr_value
            # IMP-251: risk floor (옵션, default OFF)
            if _sl_floor_enabled():
                min_risk = atr_value * _sl_floor_atr_frac()
                if (stop_loss - last.close) < min_risk:
                    stop_loss = last.close + min_risk
            risk_per_unit = stop_loss - last.close
            if risk_per_unit <= 0:
                return None

            take_profit_1 = last.close - _TP1_R_MULT * risk_per_unit
            take_profit_2 = last.close - _TP2_R_MULT * risk_per_unit
            adjusted = apply_sltp_multiplier(
                entry_price=last.close,
                stop_loss=stop_loss,
                take_profit_1=take_profit_1,
                take_profit_2=take_profit_2,
                multiplier=analysis.volatility.sltp_multiplier,
                side="short",
            )
            rsi_note = f"; rsi={rsi14:.0f}" if rsi14 is not None else ""
            _factors_short = [
                f"BB 스퀴즈 하향 이탈",
                f"거래량 {last.volume / vol_baseline:.1f}x 분출",
            ]
            if rsi14 is not None:
                _factors_short.append(f"RSI {rsi14:.0f}")
            if div_note:
                _factors_short.append(div_note.lstrip("; "))
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=last.close,
                stop_loss=adjusted["stop_loss"] or stop_loss,
                take_profit_1=adjusted["take_profit_1"] or take_profit_1,
                take_profit_2=adjusted["take_profit_2"] or take_profit_2,
                reason=f"BB squeeze breakdown short; vol={last.volume:.0f}{rsi_note}{div_note}",
                analysis_score=min(100, analysis.score + 5 + div_short_bonus),  # IMP-256: clamp ≤100
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="VolatilityContraction",
                entry_factors=tuple(_factors_short),
            )

        return None
