"""Wyckoff UTAD (Upthrust After Distribution) short signal engine — mirror of Spring.

Entry conditions (BTC/ETH/SOL/XRP short):
1. swing_high = max(high) over the last 20~50 prior 15m bars (excluding the
   current two-candle pattern window).
2. A UTAD candle within the last 2 bars wicks ABOVE swing_high (high > swing_high)
   but closes AT OR BELOW swing_high on the same bar OR the next bar reclaims it
   from below (close <= swing_high).
3. The upthrust candle's volume >= avg_volume(prior 20) × 1.5.
4. The reclaim candle's volume < the upthrust candle's volume (effort-result drop).
5. Last candle close < swing_high (false breakout confirmed).

Risk:
- SL  = swing_high + ATR(14) × 0.3
- TP1 = entry - 1.5R
- TP2 = entry - 3.0R   (R = SL - entry)

trade_style="swing". confluence.block_short honoured.
"""

from __future__ import annotations

from typing import List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.technical import wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal
from engine.decide.signal.threshold_resolver import resolve as _resolve_th  # IMP-256: Spring 미러링



_SWING_LOOKBACK = 50
_SWING_LOOKBACK_MIN = 20
_PATTERN_WINDOW = 2
_VOL_AVG_PERIOD = 20
_UPTHRUST_VOL_MULT = 1.5
_ATR_PERIOD = 14
_SL_ATR_MULT = 0.3
_MIN_CANDLES = _SWING_LOOKBACK + _PATTERN_WINDOW + _ATR_PERIOD + 5

# H-04: TF별 swing lookback 고정 (검수 §H-04)
_BAR_SECONDS_15M = 15 * 60
_BAR_SECONDS_1H = 60 * 60


def _infer_bar_seconds(candles: List[Candle]) -> int:
    if len(candles) >= 2:
        delta = candles[-1].timestamp - candles[-2].timestamp
        seconds = int(delta.total_seconds())
        if seconds > 0:
            return seconds
    return _BAR_SECONDS_15M


def _swing_lookback_for(candles: List[Candle]) -> int:
    secs = _infer_bar_seconds(candles)
    if secs <= _BAR_SECONDS_15M:
        return 20
    if secs <= _BAR_SECONDS_1H:
        return 30
    return _SWING_LOOKBACK


def _avg_volume(candles: List[Candle], end_exclusive: int, period: int) -> Optional[float]:
    start = end_exclusive - period
    if start < 0:
        return None
    window = candles[start:end_exclusive]
    if len(window) < period:
        return None
    total = sum(c.volume for c in window)
    return total / period if period > 0 else None


class WyckoffUTADEngine:
    """Detect false breakout above a 20~50 bar swing high (Wyckoff Upthrust)."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:

        candles = snapshot.candles_15m
        if len(candles) < _MIN_CANDLES:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_short:
            return None

        last = candles[-1]
        prev = candles[-2]

        lookback = _swing_lookback_for(candles)
        swing_end = len(candles) - _PATTERN_WINDOW
        swing_start = max(0, swing_end - lookback)
        swing_window = candles[swing_start:swing_end]
        if len(swing_window) < min(lookback, _SWING_LOOKBACK_MIN):
            return None
        swing_high = max(c.high for c in swing_window)
        if swing_high <= 0:
            return None

        upthrust_idx: Optional[int] = None
        reclaim_idx: Optional[int] = None

        if prev.high > swing_high:
            upthrust_idx = len(candles) - 2
            if prev.close <= swing_high:
                reclaim_idx = upthrust_idx
            elif last.close <= swing_high:
                reclaim_idx = len(candles) - 1
        elif last.high > swing_high and last.close <= swing_high:
            upthrust_idx = len(candles) - 1
            reclaim_idx = upthrust_idx

        if upthrust_idx is None or reclaim_idx is None:
            return None

        if last.close >= swing_high:
            return None

        upthrust_candle = candles[upthrust_idx]
        reclaim_candle = candles[reclaim_idx]

        avg_vol = _avg_volume(candles, upthrust_idx, _VOL_AVG_PERIOD)
        if avg_vol is None or avg_vol <= 0:
            return None
        # IMP-256: Spring 미러링 — tier × style × regime 동적 임계(IMP-075). 이전엔 UTAD 만
        # 하드코딩이라 Spring(long)과 비대칭. BTC neutral 은 default(1.5/0.3)와 동일.
        try:
            _th = _resolve_th(snapshot.symbol, "scalp", getattr(snapshot, "regime", "neutral"), vol_state=getattr(snapshot, "vol_state", None))
            _vol_mult = float(_th.get("vol_mult", _UPTHRUST_VOL_MULT))
            _resolved_sl_mult = float(_th.get("atr_sl_mult", 1.50))
            _sl_atr_factor = _SL_ATR_MULT * (_resolved_sl_mult / 1.50)
        except (ImportError, KeyError, ValueError, TypeError):
            _vol_mult = _UPTHRUST_VOL_MULT
            _sl_atr_factor = _SL_ATR_MULT
        if upthrust_candle.volume < _vol_mult * avg_vol:
            return None

        if reclaim_idx != upthrust_idx:
            if reclaim_candle.volume >= upthrust_candle.volume:
                return None

        atr_value = wilder_atr(candles, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        entry = last.close
        stop_loss = swing_high + _sl_atr_factor * atr_value
        risk_per_unit = stop_loss - entry
        if risk_per_unit <= 0:
            return None
        take_profit_1 = entry - 1.5 * risk_per_unit
        take_profit_2 = entry - 3.0 * risk_per_unit

        adjusted = apply_sltp_multiplier(
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_2,
            multiplier=analysis.volatility.sltp_multiplier,
            side="short",
        )

        reason = (
            f"Wyckoff UTAD: swing_high={swing_high:.4f} fake-break, "
            f"upthrust_vol={upthrust_candle.volume:.0f} (>={_vol_mult:.1f}x avg), "
            f"reclaim_vol={reclaim_candle.volume:.0f}; analysis={analysis.verdict}"
        )

        # 심화 배치5: upthrust 봉 기준 graded setup 조건 emit (측정봉 일치). sweep_depth =
        # upthrust.high − swing_high (위쪽 침범 깊이). spring_bar_conditions 는 side-agnostic.
        from trade.strategy.engines.setup_primitives import spring_bar_conditions
        _setup_cond = spring_bar_conditions(
            spring_volume=upthrust_candle.volume,
            avg_volume=avg_vol,
            reclaim_volume=reclaim_candle.volume,
            same_bar=(reclaim_idx == upthrust_idx),
            sweep_depth=upthrust_candle.high - swing_high,
            atr=atr_value,
            vol_mult=_vol_mult,
        )

        return TradeSignal(
            symbol=snapshot.symbol,
            side="short",
            entry_price=entry,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or take_profit_1,
            take_profit_2=adjusted["take_profit_2"] or take_profit_2,
            reason=reason,
            analysis_score=analysis.score + 5,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="swing",
            engine_name="WyckoffUTAD",
            entry_factors=(
                f"UTAD: 스윙하이({swing_high:.2f}) 침범 후 반락",
                f"업스러스트 거래량 {upthrust_candle.volume:.0f} ({_vol_mult:.1f}x↑)",
                f"리클레임 거래량 감소(에포트-리절트)",
            ),
            setup_conditions=_setup_cond,
        )
