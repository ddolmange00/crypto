"""3-minute scalp signal: Bollinger Band mean-reversion + RSI extreme.

Strategy (report §4.2.1 — mean reversion at band):
    1. ``analyze_snapshot()`` must not block the intended side.
    2. Bull entry: last bar's LOW touches or breaches lower BB(20,2σ),
       close is above the lower band (rejection wick), and RSI(14) < 35.
       Mirror for bear: HIGH touches upper band, close below upper band,
       RSI(14) > 65.
    3. ATR-based stop: ×1.5 ATR outside the entry.
    4. R:R 1:1.5 to TP1 (band midline target), 1:2.5 to TP2.

trade_style="scalp" — 10m~30m hold.

Bar source: ``snapshot.candles_3m`` (fallback ``candles_15m``) — see package __init__.

Environment variables:
    CRYPTO_SCALP_3M_ENABLED      (default 1)
    CRYPTO_SCALP_3M_RSI_LOW      (default 35.0)  bull entry RSI ceiling
    CRYPTO_SCALP_3M_RSI_HIGH     (default 65.0)  bear entry RSI floor
    CRYPTO_SCALP_3M_RR_TARGET    (default 1.5)
"""

from __future__ import annotations

import logging
from typing import Optional, Sequence

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.indicators import bollinger_band
from engine.observe.analysis.technical import rsi as calc_rsi, wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf._common import (
    ALLOWED_SYMBOLS,
    env_flag,
    env_float,
)
from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)


_BB_PERIOD = 20
_BB_STD = 2.0
_RSI_PERIOD = 14
_DEFAULT_RSI_LOW = 35.0
_DEFAULT_RSI_HIGH = 65.0
_DEFAULT_RR_TARGET = 1.5
_ATR_PERIOD = 14
_ATR_SL_MULT = 1.5
_TP2_RR = 2.5
_MIN_BARS = _BB_PERIOD + _ATR_PERIOD + 10


class Scalp3mSignalEngine:
    """Bollinger Band mean-reversion at extremes + RSI confirmation."""

    def __init__(
        self,
        rsi_low: Optional[float] = None,
        rsi_high: Optional[float] = None,
        rr_target: Optional[float] = None,
    ) -> None:
        self._rsi_low = (
            rsi_low
            if rsi_low is not None and rsi_low > 0
            else env_float("CRYPTO_SCALP_3M_RSI_LOW", _DEFAULT_RSI_LOW)
        )
        self._rsi_high = (
            rsi_high
            if rsi_high is not None and rsi_high > 0
            else env_float("CRYPTO_SCALP_3M_RSI_HIGH", _DEFAULT_RSI_HIGH)
        )
        self._rr_target = (
            rr_target
            if rr_target is not None and rr_target > 0
            else env_float("CRYPTO_SCALP_3M_RR_TARGET", _DEFAULT_RR_TARGET)
        )

    def _select_candles(self, snapshot: MarketSnapshot) -> Sequence[Candle]:
        # IMP-060: prefer native 3m series; fallback to 15m for backtest/static.
        if snapshot.candles_3m:
            return snapshot.candles_3m
        return snapshot.candles_15m

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not env_flag("CRYPTO_SCALP_3M_ENABLED", default=True):
            return None
        if snapshot.symbol not in ALLOWED_SYMBOLS:
            return None

        candles = list(self._select_candles(snapshot))
        if len(candles) < _MIN_BARS:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        closes = [c.close for c in candles]
        bb = bollinger_band(closes, _BB_PERIOD, _BB_STD)
        if bb is None:
            return None

        rsi_val = calc_rsi(closes, _RSI_PERIOD)
        if rsi_val is None:
            return None

        last = candles[-1]
        entry = last.close
        if entry <= 0:
            return None

        bull_touch = last.low <= bb.lower and last.close > bb.lower
        bear_touch = last.high >= bb.upper and last.close < bb.upper

        side: Optional[str] = None
        if bull_touch and rsi_val < self._rsi_low and not analysis.block_long:
            side = "long"
        elif bear_touch and rsi_val > self._rsi_high and not analysis.block_short:
            side = "short"

        if side is None:
            return None

        atr_value = wilder_atr(candles, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        if side == "long":
            stop_loss = entry - _ATR_SL_MULT * atr_value
            risk = entry - stop_loss
            if risk <= 0:
                return None
            take_profit_1 = entry + self._rr_target * risk
            take_profit_2 = entry + _TP2_RR * risk
            if not (stop_loss < entry < take_profit_1 <= take_profit_2):
                return None
        else:
            stop_loss = entry + _ATR_SL_MULT * atr_value
            risk = stop_loss - entry
            if risk <= 0:
                return None
            take_profit_1 = entry - self._rr_target * risk
            take_profit_2 = entry - _TP2_RR * risk
            if not (stop_loss > entry > take_profit_1 >= take_profit_2):
                return None

        adjusted = apply_sltp_multiplier(
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_2,
            multiplier=analysis.volatility.sltp_multiplier,
            side=side,
        )

        reason = (
            f"Scalp3m {side}: BB({_BB_PERIOD},{_BB_STD}σ) "
            f"{'lower' if side == 'long' else 'upper'} touch, "
            f"RSI={rsi_val:.0f}, mid={bb.middle:.4f}; "
            f"analysis={analysis.verdict}"
        )

        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or take_profit_1,
            take_profit_2=adjusted["take_profit_2"] or take_profit_2,
            reason=reason,
            analysis_score=analysis.score,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="scalp",
            engine_name="Scalp3m",
            entry_factors=(
                f"BB({_BB_PERIOD},{_BB_STD:.1f}σ) {'lower' if side == 'long' else 'upper'} touch",
                f"RSI={rsi_val:.0f} ({'<' if side == 'long' else '>'}{(self._rsi_low if side == 'long' else self._rsi_high):.0f})",
                f"ATR SL ×{_ATR_SL_MULT:.1f}",
                f"R:R 1:{self._rr_target:.1f} / TP2 1:{_TP2_RR:.1f}",
            ),
            # IMP-329: 자기 측정봉(3m) RSI 의 rsi_room 강도 emit. setup_quality 가 generic
            # 15m RSI 대신 이 값 우선 사용 → 측정봉 불일치 해소(3m 극단 신호인데 15m 중립이라
            # cond_sat 0.49 로 오차단되던 문제). form 은 cond_rsi_room 과 동일.
            # 신호 조건이 long r<35 / short r>65 이므로 emit 값 ≥ 0.875 → cond_min 0.5 통과.
            setup_conditions={
                "rsi_room": (
                    max(0.0, min(1.0, (70.0 - rsi_val) / 40.0))
                    if side == "long"
                    else max(0.0, min(1.0, (rsi_val - 30.0) / 40.0))
                )
            },
        )
