"""1-minute scalp signal: EMA(9/21) crossover + Stochastic RSI + volume filter.

Strategy (report §4.1.1 — momentum scalp):
    1. ``analyze_snapshot()`` must not block the intended side.
    2. EMA(9) crosses EMA(21) on the most recent two bars
       (bull: prev ema9<ema21 → curr ema9>ema21; bear: mirror).
    3. Stochastic %K confirms the side
       (bull: %K rising AND %K > 20  — not collapsing out of overbought;
        bear: %K falling AND %K < 80 — not bouncing out of oversold).
       This filters opposite-side exhaustion while letting fresh momentum
       crosses through.
    4. Volume filter: current bar's volume >= ×_VOL_MULT * mean of the
       previous 5 bars.
    5. ATR-based stop:  bull SL = entry - ATR*1.0, bear SL = entry + ATR*1.0.
    6. R:R 1:1.5 / TP2 at 1:2.5 (tight scalp runner).

trade_style="scalp" — 5m~15m hold.

Bar source: ``snapshot.candles_1m`` (fallback ``candles_15m``) — see ``multi_tf/__init__.py``
for the project-wide data-layer policy.

Environment variables:
    CRYPTO_SCALP_1M_ENABLED   (default 1)   ON/OFF
    CRYPTO_SCALP_1M_VOL_MULT  (default 1.5) volume vs prev-5 mean threshold
    CRYPTO_SCALP_1M_RR_TARGET (default 1.5) TP1 R:R
"""

from __future__ import annotations

import logging
from typing import Optional, Sequence

from trade.observe.analysis.confluence import analyze_snapshot
from trade.observe.analysis.indicators import stochastic_series
from trade.observe.analysis.technical import ema_series, wilder_atr
from trade.observe.analysis.volatility import apply_sltp_multiplier
from trade.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf._common import (
    ALLOWED_SYMBOLS,
    average_volume,
    env_flag,
    env_float,
    htf_trend_bias,
    lowtf_htf_align_enabled,
)
from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)


_DEFAULT_VOL_MULT = 1.5
_DEFAULT_RR_TARGET = 1.5
_ATR_PERIOD = 14
_ATR_SL_MULT = 1.0
_TP2_RR = 2.5
_VOL_LOOKBACK = 5
_EMA_FAST = 9
_EMA_SLOW = 21
_STOCH_PERIOD = 14
_STOCH_HIGH = 80.0
_STOCH_LOW = 20.0
_MIN_BARS = max(_EMA_SLOW, _STOCH_PERIOD) + _ATR_PERIOD + 10


class Scalp1mSignalEngine:
    """EMA(9/21) cross + Stoch %K + volume burst scalp."""

    def __init__(
        self,
        vol_mult: Optional[float] = None,
        rr_target: Optional[float] = None,
    ) -> None:
        self._vol_mult = (
            vol_mult
            if vol_mult is not None and vol_mult > 0
            else env_float("CRYPTO_SCALP_1M_VOL_MULT", _DEFAULT_VOL_MULT)
        )
        self._rr_target = (
            rr_target
            if rr_target is not None and rr_target > 0
            else env_float("CRYPTO_SCALP_1M_RR_TARGET", _DEFAULT_RR_TARGET)
        )

    def _select_candles(self, snapshot: MarketSnapshot) -> Sequence[Candle]:
        # IMP-060: prefer native 1m series; fallback to candles_15m for
        # backtest simulator / static client which only populate the primary slot.
        if snapshot.candles_1m:
            return snapshot.candles_1m
        return snapshot.candles_15m

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        # 폐기(2026-07-13 대표님 승인): 게이트 진단 EV_mgmt −2.19R(최악, 우리 관리 후에도 net-neg).
        # 1m EMA(9/21) cross = 최노이즈 트리거, 방향 WR(0.36)<breakeven(0.40)=fee 전에도 구조적 -EV,
        # 수리불가(트리거 자체 방향 edge 부재). default OFF=cull. env=1 로 재활성(가역).
        if not env_flag("CRYPTO_SCALP_1M_ENABLED", default=False):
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
        highs = [c.high for c in candles]
        lows = [c.low for c in candles]
        volumes = [c.volume for c in candles]

        ema_fast = ema_series(closes, _EMA_FAST)
        ema_slow = ema_series(closes, _EMA_SLOW)
        if len(ema_fast) < 2 or len(ema_slow) < 2:
            return None

        bull_cross = ema_fast[-2] < ema_slow[-2] and ema_fast[-1] > ema_slow[-1]
        bear_cross = ema_fast[-2] > ema_slow[-2] and ema_fast[-1] < ema_slow[-1]
        if not (bull_cross or bear_cross):
            return None

        side = "long" if bull_cross else "short"
        if side == "long" and analysis.block_long:
            return None
        if side == "short" and analysis.block_short:
            return None

        # RC-1 (진단 2026-07-06): 1h 추세 역행 저TF 진입 차단. htf_bias None(1h 불충분/flat)
        # =fail-open(backtest/static 거동보존). 라이브에선 1h EMA20/50 정렬만 통과.
        if lowtf_htf_align_enabled():
            htf_bias = htf_trend_bias(snapshot.candles_1h)
            if htf_bias is not None and side != htf_bias:
                return None

        stoch_vals = stochastic_series(highs, lows, closes, _STOCH_PERIOD, 3, 3)
        if len(stoch_vals) < 2:
            return None
        stoch_prev, stoch_curr = stoch_vals[-2], stoch_vals[-1]
        if side == "long":
            # Bull: rising %K AND not collapsing out of overbought.
            stoch_ok = stoch_curr.k_fast > stoch_prev.k_fast and stoch_curr.k_fast > _STOCH_LOW
        else:
            # Bear: falling %K AND not bouncing out of oversold.
            stoch_ok = stoch_curr.k_fast < stoch_prev.k_fast and stoch_curr.k_fast < _STOCH_HIGH
        if not stoch_ok:
            return None

        avg_vol = average_volume(volumes, _VOL_LOOKBACK)
        if avg_vol is None or avg_vol <= 0:
            return None
        if volumes[-1] < self._vol_mult * avg_vol:
            return None

        atr_value = wilder_atr(candles, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        last = candles[-1]
        entry = last.close
        if entry <= 0:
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

        vol_ratio = volumes[-1] / avg_vol
        reason = (
            f"Scalp1m {side}: EMA{_EMA_FAST}/{_EMA_SLOW} cross, "
            f"Stoch %K={stoch_curr.k_fast:.0f}, vol×{vol_ratio:.2f}; "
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
            engine_name="Scalp1m",
            entry_factors=(
                f"EMA{_EMA_FAST}/{_EMA_SLOW} {'bull' if side == 'long' else 'bear'} cross",
                f"Stoch %K={stoch_curr.k_fast:.0f}",
                f"vol×{vol_ratio:.2f} (>{self._vol_mult:.2f})",
                f"R:R 1:{self._rr_target:.1f} / TP2 1:{_TP2_RR:.1f}",
            ),
            # IMP-329: 자기 측정봉(1m, 직전 5봉) volume_surge 강도 emit. setup_quality 가
            # generic 15m 측정봉 대신 이 값을 우선 사용 → cond_sat 측정봉 불일치 해소.
            # 강도 = clamp01(vol_ratio − 1.0) (cond_volume_surge 와 동일 form, 1배→0/2배→1).
            # 신호 조건이 vol_ratio ≥ vol_mult(1.5) 이므로 emit 값 ≥ 0.5 → cond_min 0.5 통과.
            setup_conditions={"volume_surge": max(0.0, min(1.0, vol_ratio - 1.0))},
        )
