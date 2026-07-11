"""15-minute day signal: HTF trend alignment + 15m pullback + breakout trigger.

Strategy (report §4.3 — MTF pullback continuation):
    1. ``analyze_snapshot()`` must not block the intended side.
    2. HTF (1h) trend alignment via EMA(20) vs EMA(50):
        bull → ema20_1h > ema50_1h ; bear → mirror.
    3. 15m pullback: bar[-2] close is within ±1.0% of EMA(20)-15m
       (price has retraced to the dynamic mean).
    4. Trigger bar (last): close > bar[-2].high AND close > EMA(20)-15m
       (bull); mirror for bear.
    5. ATR-based stop: SL = swing low/high of the pullback bar - 0.5·ATR.
    6. R:R 1:2.0 to TP1, 1:3.5 to TP2.

trade_style="day" — 30m~2h hold.

Bar source: ``snapshot.candles_15m`` (and HTF read from ``candles_1h``).

Environment variables:
    CRYPTO_DAY_15M_ENABLED       (default 1)
    CRYPTO_DAY_15M_PULLBACK_TOL  (default 0.010)  ±1.0% to EMA(20) on pullback
    CRYPTO_DAY_15M_RR_TARGET     (default 2.0)
"""

from __future__ import annotations

import logging
from typing import Optional, Sequence

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.technical import ema_series, wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf._common import (
    ALLOWED_SYMBOLS,
    env_flag,
    env_float,
)
from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)


_DEFAULT_PULLBACK_TOL = 0.010
_DEFAULT_RR_TARGET = 2.0
_ATR_PERIOD = 14
_ATR_SL_BUFFER = 0.5
_TP2_RR = 3.5
_EMA_FAST_15M = 20
_EMA_FAST_1H = 20
_EMA_SLOW_1H = 50
_MIN_BARS_15M = 30
_MIN_BARS_1H = 50


class Day15mSignalEngine:
    """1h HTF aligned + 15m pullback + breakout trigger."""

    def __init__(
        self,
        pullback_tol: Optional[float] = None,
        rr_target: Optional[float] = None,
    ) -> None:
        self._pullback_tol = (
            pullback_tol
            if pullback_tol is not None and pullback_tol > 0
            else env_float("CRYPTO_DAY_15M_PULLBACK_TOL", _DEFAULT_PULLBACK_TOL)
        )
        self._rr_target = (
            rr_target
            if rr_target is not None and rr_target > 0
            else env_float("CRYPTO_DAY_15M_RR_TARGET", _DEFAULT_RR_TARGET)
        )

    def _select_candles_15m(self, snapshot: MarketSnapshot) -> Sequence[Candle]:
        return snapshot.candles_15m

    def _select_candles_1h(self, snapshot: MarketSnapshot) -> Sequence[Candle]:
        return snapshot.candles_1h

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not env_flag("CRYPTO_DAY_15M_ENABLED", default=True):
            return None
        if snapshot.symbol not in ALLOWED_SYMBOLS:
            return None

        candles_15m = list(self._select_candles_15m(snapshot))
        candles_1h = list(self._select_candles_1h(snapshot))
        if len(candles_15m) < _MIN_BARS_15M:
            return None
        if len(candles_1h) < _MIN_BARS_1H:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        closes_1h = [c.close for c in candles_1h]
        ema20_1h = ema_series(closes_1h, _EMA_FAST_1H)[-1]
        ema50_1h = ema_series(closes_1h, _EMA_SLOW_1H)[-1]
        htf_bull = ema20_1h > ema50_1h
        htf_bear = ema20_1h < ema50_1h

        if not (htf_bull or htf_bear):
            return None  # flat HTF — no clear alignment

        closes_15m = [c.close for c in candles_15m]
        ema20_15m_series = ema_series(closes_15m, _EMA_FAST_15M)
        if not ema20_15m_series:
            return None
        ema20_15m = ema20_15m_series[-1]

        last = candles_15m[-1]
        prev = candles_15m[-2]

        # Pullback check on bar[-2]: close within tolerance of EMA(20)-15m
        if ema20_15m <= 0:
            return None
        proximity = abs(prev.close - ema20_15m) / ema20_15m
        near_ema = proximity <= self._pullback_tol

        # Trigger bar: breakout in HTF direction
        if htf_bull and not analysis.block_long:
            breakout = last.close > prev.high and last.close > ema20_15m
            if near_ema and breakout:
                side = "long"
            else:
                side = None
        elif htf_bear and not analysis.block_short:
            breakout = last.close < prev.low and last.close < ema20_15m
            if near_ema and breakout:
                side = "short"
            else:
                side = None
        else:
            side = None

        if side is None:
            return None

        atr_value = wilder_atr(candles_15m, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        entry = last.close
        if entry <= 0:
            return None

        if side == "long":
            swing_low = min(prev.low, last.low)
            stop_loss = swing_low - _ATR_SL_BUFFER * atr_value
            risk = entry - stop_loss
            if risk <= 0:
                return None
            take_profit_1 = entry + self._rr_target * risk
            take_profit_2 = entry + _TP2_RR * risk
            if not (stop_loss < entry < take_profit_1 <= take_profit_2):
                return None
        else:
            swing_high = max(prev.high, last.high)
            stop_loss = swing_high + _ATR_SL_BUFFER * atr_value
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
            f"Day15m {side}: 1h EMA{_EMA_FAST_1H}{'>' if htf_bull else '<'}EMA{_EMA_SLOW_1H}, "
            f"15m EMA{_EMA_FAST_15M}={ema20_15m:.4f} pullback ({proximity * 100:.2f}%), "
            f"breakout; analysis={analysis.verdict}"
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
            trade_style="day",
            engine_name="Day15m",
            entry_factors=(
                f"1h EMA{_EMA_FAST_1H}{'>' if htf_bull else '<'}EMA{_EMA_SLOW_1H} ({'bull' if htf_bull else 'bear'})",
                f"15m EMA{_EMA_FAST_15M} pullback {proximity * 100:.2f}%",
                f"15m breakout 트리거",
                f"R:R 1:{self._rr_target:.1f} / TP2 1:{_TP2_RR:.1f}",
            ),
        )
