"""Liquidation Recovery (Stop Hunt Reversal) signal engine.

Detects forced liquidation sweeps followed by rapid recovery — a common
pattern where market makers flush stop-losses below a support level
before reversing sharply upward (or above resistance before reversing down).

Long entry conditions (stop-hunt low → recovery):
1. snapshot.liquidation_usdt >= +200_000   — long 청산(양수) 발생 (IMP-249: 부호=방향)
2. candles_15m[-2].low < min(candles_15m[-12:-2], key=.low).low
   — second-to-last candle punched below the prior 10-candle range (stop sweep)
3. candles_15m[-1].close > candles_15m[-2].high
   — latest candle closed above the sweep candle's high (recovery complete)
4. candles_15m[-1].volume >= avg_volume * 1.2
   — recovery backed by above-average volume

Short entry conditions (stop-hunt high → reversal):
1. snapshot.liquidation_usdt <= -200_000   — short 청산(음수) 발생 (IMP-249: 부호=방향)
2. candles_15m[-2].high > max(candles_15m[-12:-2], key=.high).high
   — spike above prior 10-candle range (stop sweep above resistance)
3. candles_15m[-1].close < candles_15m[-2].low
   — recovery candle closed below sweep candle's low (reversal confirmed)
4. candles_15m[-1].volume >= avg_volume * 1.2

Stop loss: ATR-based, placed beyond the sweep extreme.
TP: 1× and 2× risk.
"""

from __future__ import annotations

from typing import List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from engine.observe.analysis.technical import wilder_atr
from trade.strategy.engines.trend_pullback import TradeSignal


_ATR_SL_MULTIPLIER: dict = {
    "BTCUSDT": 1.5,
    "ETHUSDT": 1.3,
    "SOLUSDT": 2.0,
    "XRPUSDT": 1.8,
}

_LIQ_THRESHOLD_USDT = 200_000.0
_PRIOR_RANGE_CANDLES = 10
_VOL_MULT = 1.2


def _avg_volume(candles: List[Candle], period: int = 20) -> float:
    vols = [c.volume for c in candles[-period:] if c.volume > 0]
    if not vols:
        return 0.0
    return sum(vols) / len(vols)


class LiquidationRecoverSignalEngine:
    """Stop-hunt + liquidation sweep reversal for BTC/ETH/SOL/XRP futures."""

    def __init__(self, liq_threshold: float = _LIQ_THRESHOLD_USDT) -> None:
        self._liq_threshold = liq_threshold

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        # Condition 1: significant liquidation activity
        # IMP-249: short 청산은 market_data 에서 음수(liquidation_usdt<0)로 인코딩됨.
        # 기존 `liq < threshold` 게이트가 음수를 전부 reject → SHORT 분기가 영구 死코드였음.
        # abs() 게이트 + 부호 바인딩(양수=long청산→long회복 / 음수=short청산→short반전).
        liq = snapshot.liquidation_usdt
        if liq is None or abs(liq) < self._liq_threshold:
            return None

        min_candles = _PRIOR_RANGE_CANDLES + 3
        if len(snapshot.candles_15m) < min_candles:
            return None

        candles = snapshot.candles_15m
        sweep = candles[-2]
        recovery = candles[-1]
        prior_range = candles[-(_PRIOR_RANGE_CANDLES + 2):-2]

        if len(prior_range) < 2:
            return None

        avg_vol = _avg_volume(candles)
        if avg_vol <= 0 or recovery.volume < _VOL_MULT * avg_vol:
            return None

        atr_value = wilder_atr(candles, 14)
        if atr_value is None or atr_value <= 0:
            return None

        sl_mult = _ATR_SL_MULTIPLIER.get(snapshot.symbol, 1.5)

        # --- LONG: sweep below range, then recover above sweep high ---
        prior_range_low = min(c.low for c in prior_range)
        # §16 B5 reversal-bear-bypass shadow: not block_long → 실발화(기존). *방향성* bear block 이면
        # SHADOW would-fire 만(실발화 X = real path byte-identical). 안전 하드블록/shadow off → long 차단(기존).
        _long_geom = (liq > 0 and sweep.low < prior_range_low and recovery.close > sweep.high)
        _long_shadow = False
        if _long_geom and analysis.block_long:
            from engine.risk.risk.direction_block import has_safety_block
            from engine.learn.review.reversal_bypass_shadow import reversal_bypass_shadow_enabled
            _long_shadow = reversal_bypass_shadow_enabled() and not has_safety_block(analysis)
        if _long_geom and (not analysis.block_long or _long_shadow):
            stop_loss = sweep.low - sl_mult * atr_value
            risk_per_unit = recovery.close - stop_loss
            if risk_per_unit <= 0:
                if not analysis.block_long:
                    return None              # 기존 real 동작 보존(block_long False 일 때만)
                # shadow: risk<=0 이면 would-fire 아님 → 아래 short 로 진행(liq>0 라 불성립)
            else:
                take_profit_1 = recovery.close + risk_per_unit
                take_profit_2 = recovery.close + 2 * risk_per_unit
                # 심화 배치5 (IMP-266): liquidation graded 조건 emit (측정봉 snapshot/[-2]sweep/[-1]recovery).
                from trade.strategy.engines.setup_primitives import liquidation_recover_conditions
                _setup_cond = liquidation_recover_conditions(
                    liq_magnitude=abs(liq),
                    threshold=self._liq_threshold,
                    sweep_depth=prior_range_low - sweep.low,
                    recovery=recovery.close - prior_range_low,
                    atr=atr_value,
                )
                adjusted = apply_sltp_multiplier(
                    entry_price=recovery.close,
                    stop_loss=stop_loss,
                    take_profit_1=take_profit_1,
                    take_profit_2=take_profit_2,
                    multiplier=analysis.volatility.sltp_multiplier,
                )
                _long_signal = TradeSignal(
                    symbol=snapshot.symbol,
                    side="long",
                    entry_price=recovery.close,
                    stop_loss=adjusted["stop_loss"] or stop_loss,
                    take_profit_1=adjusted["take_profit_1"] or take_profit_1,
                    take_profit_2=adjusted["take_profit_2"] or take_profit_2,
                    reason=(
                        f"liquidation recover long; liq={liq:,.0f}USDT"
                        f"; sweep_low={sweep.low:.2f} < range_low={prior_range_low:.2f}"
                    ),
                    analysis_score=analysis.score + 5,  # LiquidationRecover 이벤트 기반 최우선 보너스
                    analysis_verdict=analysis.verdict,
                    analysis_reasons=analysis.reasons,
                    trade_style="scalp",
                    engine_name="LiquidationRecover",
                    entry_factors=(
                        f"청산 {liq:,.0f}USDT 발생",
                        f"스위프 저가({sweep.low:.2f}) 회복",
                        f"회복 거래량 {recovery.volume / avg_vol:.1f}x",
                    ),
                    setup_conditions=_setup_cond,
                )
                if not analysis.block_long:
                    return _long_signal      # 실발화(기존)
                # shadow: 기록만 하고 short 경로로 진행(liq>0 라 short 불성립 → None)
                from engine.learn.review.reversal_bypass_shadow import record_reversal_bypass_would_fire
                record_reversal_bypass_would_fire(
                    snapshot, _long_signal, engine="LiquidationRecover", analysis=analysis)

        # --- SHORT: spike above range, then drop below sweep low ---
        prior_range_high = max(c.high for c in prior_range)
        if not analysis.block_short and liq < 0 and sweep.high > prior_range_high and recovery.close < sweep.low:
            stop_loss = sweep.high + sl_mult * atr_value
            risk_per_unit = stop_loss - recovery.close
            if risk_per_unit <= 0:
                return None

            take_profit_1 = recovery.close - risk_per_unit
            take_profit_2 = recovery.close - 2 * risk_per_unit
            # 심화 배치5 (IMP-266): liquidation graded 조건 emit (측정봉 snapshot/[-2]sweep/[-1]recovery).
            from trade.strategy.engines.setup_primitives import liquidation_recover_conditions
            _setup_cond = liquidation_recover_conditions(
                liq_magnitude=abs(liq),
                threshold=self._liq_threshold,
                sweep_depth=sweep.high - prior_range_high,
                recovery=prior_range_high - recovery.close,
                atr=atr_value,
            )
            adjusted = apply_sltp_multiplier(
                entry_price=recovery.close,
                stop_loss=stop_loss,
                take_profit_1=take_profit_1,
                take_profit_2=take_profit_2,
                multiplier=analysis.volatility.sltp_multiplier,
                side="short",
            )
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=recovery.close,
                stop_loss=adjusted["stop_loss"] or stop_loss,
                take_profit_1=adjusted["take_profit_1"] or take_profit_1,
                take_profit_2=adjusted["take_profit_2"] or take_profit_2,
                reason=(
                    f"liquidation recover short; liq={abs(liq):,.0f}USDT"
                    f"; sweep_high={sweep.high:.2f} > range_high={prior_range_high:.2f}"
                ),
                analysis_score=analysis.score + 5,  # LiquidationRecover 이벤트 기반 최우선 보너스
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="LiquidationRecover",
                entry_factors=(
                    f"청산 {abs(liq):,.0f}USDT 발생",
                    f"스위프 고가({sweep.high:.2f}) 반락",
                    f"회복 거래량 {recovery.volume / avg_vol:.1f}x",
                ),
                setup_conditions=_setup_cond,
            )

        return None
