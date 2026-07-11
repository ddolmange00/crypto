"""Funding Flow (Neutral Funding + OI Expansion Breakout) signal engine.

When funding rate is nearly zero (neither longs nor shorts are crowded) AND
open interest is expanding, institutional money is flowing in without a clear
directional bias. The first candle that breaks above/below EMA(20) on 15m
with 1h trend alignment often starts a sustained directional move.

Long entry conditions:
1. abs(snapshot.funding_rate) < 0.0001   — neutral funding, no crowding
2. snapshot.open_interest_change_pct > 3.0  — OI expanding 1h 기준 (new money entering)
3. 1h EMA(20) > EMA(50)                  — higher-TF uptrend
4. 15m close > EMA(20) on 15m            — price breaking above near-term MA
5. RSI(14) on 15m < 72                   — not overbought

Short entry conditions:
1. abs(snapshot.funding_rate) < 0.0001
2. snapshot.open_interest_change_pct > 3.0  — OI expanding 1h 기준
3. 1h EMA(20) < EMA(50)                  — higher-TF downtrend
4. 15m close < EMA(20) on 15m            — price breaking below near-term MA
5. RSI(14) on 15m > 28                   — not oversold
"""

from __future__ import annotations

from typing import List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.technical import ema_series, rsi as calc_rsi, wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal


_ATR_SL_MULTIPLIER: dict = {
    "BTCUSDT": 1.5,
    "ETHUSDT": 1.3,
    "SOLUSDT": 2.0,
    "XRPUSDT": 1.8,
}

_FUNDING_NEUTRAL_MAX = 0.0001
_OI_EXPANSION_MIN_PCT = 3.0   # 1h 단위 OI 변화율 기준 (기존 5m 1.5% → 1h 3.0%로 상향)
_RSI_LONG_MAX = 72.0
_RSI_SHORT_MIN = 28.0


class FundingFlowSignalEngine:
    """Neutral-funding + OI expansion breakout for BTC/ETH/SOL/XRP futures."""

    def __init__(
        self,
        funding_neutral_max: float = _FUNDING_NEUTRAL_MAX,
        oi_expansion_min_pct: float = _OI_EXPANSION_MIN_PCT,
    ) -> None:
        self._funding_neutral_max = funding_neutral_max
        self._oi_expansion_min_pct = oi_expansion_min_pct

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        # Condition 1: neutral funding
        if snapshot.funding_rate is None or abs(snapshot.funding_rate) >= self._funding_neutral_max:
            return None

        # Condition 2: OI expanding
        oi_change = snapshot.open_interest_change_pct
        if oi_change is None or oi_change < self._oi_expansion_min_pct:
            return None

        if len(snapshot.candles_1h) < 52 or len(snapshot.candles_15m) < 22:
            return None

        # 1h trend direction
        closes_1h = [c.close for c in snapshot.candles_1h]
        ema20_1h = ema_series(closes_1h, 20)[-1]
        ema50_1h = ema_series(closes_1h, 50)[-1]
        trend_bull = ema20_1h > ema50_1h
        trend_bear = ema20_1h < ema50_1h

        if not trend_bull and not trend_bear:
            return None

        # 15m EMA20 and current close
        closes_15m = [c.close for c in snapshot.candles_15m]
        ema20_15m = ema_series(closes_15m, 20)[-1]
        last = snapshot.candles_15m[-1]
        previous = snapshot.candles_15m[-2]

        # 최소 거래량 기준: 최근 20봉 평균의 70%
        vols_15m = [c.volume for c in snapshot.candles_15m]
        avg_vol_20 = sum(vols_15m[-20:]) / min(20, len(vols_15m))

        rsi14 = calc_rsi(closes_15m, 14)

        atr_value = wilder_atr(snapshot.candles_15m, 14)
        if atr_value is None or atr_value <= 0:
            return None

        sl_mult = _ATR_SL_MULTIPLIER.get(snapshot.symbol, 1.5)

        funding_note = f"funding={snapshot.funding_rate:.5f}; oi_chg={oi_change:.1f}%"

        # --- LONG: price above 15m EMA20 + 1h uptrend ---
        if not analysis.block_long and trend_bull and last.close > ema20_15m:
            if rsi14 is not None and rsi14 >= _RSI_LONG_MAX:
                return None
            # 직전 봉 대비 상승 확인 (모멘텀 최소 조건)
            if last.close <= previous.close:
                return None
            # 최소 거래량 조건: 평균 거래량의 70% 이상
            if avg_vol_20 > 0 and last.volume < avg_vol_20 * 0.7:
                return None

            stop_loss = last.close - sl_mult * atr_value
            risk_per_unit = last.close - stop_loss
            if risk_per_unit <= 0:
                return None

            take_profit_1 = last.close + risk_per_unit
            take_profit_2 = last.close + 2 * risk_per_unit
            adjusted = apply_sltp_multiplier(
                entry_price=last.close,
                stop_loss=stop_loss,
                take_profit_1=take_profit_1,
                take_profit_2=take_profit_2,
                multiplier=analysis.volatility.sltp_multiplier,
            )
            rsi_note = f"; rsi={rsi14:.0f}" if rsi14 is not None else ""
            _factors_long = [
                f"펀딩 중립({snapshot.funding_rate:.5f})",
                f"OI 확장 {oi_change:.1f}%",
                f"15m EMA20 위 돌파",
            ]
            if rsi14 is not None:
                _factors_long.append(f"RSI {rsi14:.0f}")
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=last.close,
                stop_loss=adjusted["stop_loss"] or stop_loss,
                take_profit_1=adjusted["take_profit_1"] or take_profit_1,
                take_profit_2=adjusted["take_profit_2"] or take_profit_2,
                reason=f"funding flow long; {funding_note}{rsi_note}",
                analysis_score=analysis.score,  # FundingFlow 기본 신뢰도: 보너스 없음
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="FundingFlow",
                entry_factors=tuple(_factors_long),
            )

        # --- SHORT: price below 15m EMA20 + 1h downtrend ---
        if not analysis.block_short and trend_bear and last.close < ema20_15m:
            if rsi14 is not None and rsi14 <= _RSI_SHORT_MIN:
                return None
            # 직전 봉 대비 하락 확인 (모멘텀 최소 조건)
            if last.close >= previous.close:
                return None
            # 최소 거래량 조건: 평균 거래량의 70% 이상
            if avg_vol_20 > 0 and last.volume < avg_vol_20 * 0.7:
                return None

            stop_loss = last.close + sl_mult * atr_value
            risk_per_unit = stop_loss - last.close
            if risk_per_unit <= 0:
                return None

            take_profit_1 = last.close - risk_per_unit
            take_profit_2 = last.close - 2 * risk_per_unit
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
                f"펀딩 중립({snapshot.funding_rate:.5f})",
                f"OI 확장 {oi_change:.1f}%",
                f"15m EMA20 아래 이탈",
            ]
            if rsi14 is not None:
                _factors_short.append(f"RSI {rsi14:.0f}")
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=last.close,
                stop_loss=adjusted["stop_loss"] or stop_loss,
                take_profit_1=adjusted["take_profit_1"] or take_profit_1,
                take_profit_2=adjusted["take_profit_2"] or take_profit_2,
                reason=f"funding flow short; {funding_note}{rsi_note}",
                analysis_score=analysis.score,  # FundingFlow 기본 신뢰도: 보너스 없음
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="FundingFlow",
                entry_factors=tuple(_factors_short),
            )

        return None
