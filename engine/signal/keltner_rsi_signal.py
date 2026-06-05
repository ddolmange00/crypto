"""IMP-B1 (2026-05-25) — Keltner Channel + RSI confluence signal.

리포트 §3.1 (3번 권장 조합) Keltner Channel + RSI:
    "가격이 켈트너 채널 바깥으로 닫히고 RSI가 50선을 상향 돌파(매수) 또는
     하향 돌파(매도)하면 포지션 진입; 채널 중앙선이나 RSI가 과매수/과매도
     구간에 도달하면 청산"

구현된 진입 조건 (mean-reversion + momentum confluence):
    Bull (long):
        1. 직전 봉 close < Keltner.lower (채널 밖 닫힘)
        2. 현재 봉 close > Keltner.lower (채널 안 복귀)
        3. RSI(14) > 50 + 직전 봉 RSI <= 50 (50선 상향 돌파)
        4. RSI(14) < 70 (과매수 회피)
    Bear (short): mirror.

ATR-based SL:
    Long  SL = entry - ATR(14) × 1.0
    Short SL = entry + ATR(14) × 1.0
    TP1 = entry ± risk × R:R_target (default 1.5)
    TP2 = entry ± risk × 2.5

trade_style="scalp" — 5m~30m hold (Keltner middle 복귀까지).

Environment variables:
    CRYPTO_KELTNER_RSI_ENABLED         (default 0)   ON/OFF
    CRYPTO_KELTNER_PERIOD              (default 20)
    CRYPTO_KELTNER_ATR_PERIOD          (default 14)
    CRYPTO_KELTNER_MULTIPLIER          (default 2.0)
    CRYPTO_KELTNER_RSI_PERIOD          (default 14)
    CRYPTO_KELTNER_RSI_OVERBOUGHT      (default 70)
    CRYPTO_KELTNER_RSI_OVERSOLD        (default 30)
    CRYPTO_KELTNER_RR_TARGET           (default 1.5)
"""
from __future__ import annotations

import logging
import os
from typing import Optional, Sequence

from engine.analysis.confluence import analyze_snapshot
from engine.analysis.indicators import keltner_channel, rsi_series
from engine.analysis.technical import wilder_atr
from engine.analysis.volatility import apply_sltp_multiplier
from engine.scanner.market_data import Candle, MarketSnapshot
from engine.signal.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        v = float(raw)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        v = int(raw)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def is_enabled() -> bool:
    return _env_flag("CRYPTO_KELTNER_RSI_ENABLED", default=False)


class KeltnerRSISignalEngine:
    """Keltner channel reversal + RSI 50-line cross confluence."""

    def __init__(
        self,
        *,
        period: Optional[int] = None,
        atr_period: Optional[int] = None,
        multiplier: Optional[float] = None,
        rsi_period: Optional[int] = None,
        rsi_ob: Optional[float] = None,
        rsi_os: Optional[float] = None,
        rr_target: Optional[float] = None,
    ) -> None:
        self._period = period or _env_int("CRYPTO_KELTNER_PERIOD", 20)
        self._atr_period = atr_period or _env_int("CRYPTO_KELTNER_ATR_PERIOD", 14)
        self._multiplier = multiplier or _env_float("CRYPTO_KELTNER_MULTIPLIER", 2.0)
        self._rsi_period = rsi_period or _env_int("CRYPTO_KELTNER_RSI_PERIOD", 14)
        self._rsi_ob = rsi_ob or _env_float("CRYPTO_KELTNER_RSI_OVERBOUGHT", 70.0)
        self._rsi_os = rsi_os or _env_float("CRYPTO_KELTNER_RSI_OVERSOLD", 30.0)
        self._rr_target = rr_target or _env_float("CRYPTO_KELTNER_RR_TARGET", 1.5)
        self._tp2_rr = 2.5
        self._atr_sl_mult = 1.0

    def _select_candles(self, snapshot: MarketSnapshot) -> Sequence[Candle]:
        # 5m 우선 → 15m fallback (1m 은 노이즈, 1h 는 단타용 아님)
        if snapshot.candles_5m:
            return snapshot.candles_5m
        return snapshot.candles_15m

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not is_enabled():
            return None
        candles = list(self._select_candles(snapshot))
        min_bars = max(self._period, self._atr_period, self._rsi_period) + 5
        if len(candles) < min_bars:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        kc = keltner_channel(
            candles,
            period=self._period,
            atr_period=self._atr_period,
            multiplier=self._multiplier,
        )
        if kc is None:
            return None

        closes = [c.close for c in candles]
        rsi_vals = rsi_series(closes, self._rsi_period)
        if len(rsi_vals) < 2:
            return None
        rsi_prev, rsi_curr = rsi_vals[-2], rsi_vals[-1]

        prev_close = closes[-2]
        curr_close = closes[-1]

        # Bull: 직전봉 채널 밖 + 현재봉 채널 안 + RSI 50선 상향 돌파.
        bull = (
            prev_close < kc.lower
            and curr_close >= kc.lower
            and rsi_prev <= 50.0
            and rsi_curr > 50.0
            and rsi_curr < self._rsi_ob  # 과매수 회피
        )
        # Bear: 직전봉 채널 밖 + 현재봉 채널 안 + RSI 50선 하향 돌파.
        bear = (
            prev_close > kc.upper
            and curr_close <= kc.upper
            and rsi_prev >= 50.0
            and rsi_curr < 50.0
            and rsi_curr > self._rsi_os  # 과매도 회피
        )

        if not (bull or bear):
            return None
        side = "long" if bull else "short"
        if side == "long" and analysis.block_long:
            return None
        if side == "short" and analysis.block_short:
            return None

        atr_val = wilder_atr(candles, self._atr_period)
        if atr_val is None or atr_val <= 0:
            return None

        entry = curr_close
        if side == "long":
            stop_loss = entry - self._atr_sl_mult * atr_val
            risk = entry - stop_loss
            if risk <= 0:
                return None
            tp1 = entry + self._rr_target * risk
            tp2 = entry + self._tp2_rr * risk
            if not (stop_loss < entry < tp1 <= tp2):
                return None
        else:
            stop_loss = entry + self._atr_sl_mult * atr_val
            risk = stop_loss - entry
            if risk <= 0:
                return None
            tp1 = entry - self._rr_target * risk
            tp2 = entry - self._tp2_rr * risk
            if not (stop_loss > entry > tp1 >= tp2):
                return None

        adjusted = apply_sltp_multiplier(
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=tp1,
            take_profit_2=tp2,
            multiplier=analysis.volatility.sltp_multiplier,
            side=side,
        )

        reason = (
            f"KeltnerRSI {side}: Keltner({self._period},{self._atr_period}) "
            f"mid={kc.middle:.4f} reversal, RSI {rsi_prev:.0f}→{rsi_curr:.0f} "
            f"crossed 50; analysis={analysis.verdict}"
        )

        # 심화 배치5: MR-band graded 조건 emit (측정봉 [-2]밖→[-1]복귀 일치).
        from engine.signal.setup_primitives import mr_band_conditions
        _penetration = (kc.lower - prev_close) if side == "long" else (prev_close - kc.upper)
        _setup_cond = mr_band_conditions(
            penetration=_penetration,
            atr=atr_val,
            rsi_curr=rsi_curr,
            rsi_ob=self._rsi_ob,
            rsi_os=self._rsi_os,
            side=side,
        )

        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or tp1,
            take_profit_2=adjusted["take_profit_2"] or tp2,
            reason=reason,
            analysis_score=analysis.score,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="scalp",
            engine_name="KeltnerRSI",
            entry_factors=(
                f"Keltner({self._period},{self._multiplier:.1f}) {'lower' if side == 'long' else 'upper'} reversal",
                f"RSI({self._rsi_period}) {rsi_prev:.0f}→{rsi_curr:.0f} cross 50",
                f"R:R 1:{self._rr_target:.1f} / TP2 1:{self._tp2_rr:.1f}",
            ),
            setup_conditions=_setup_cond,
        )


__all__ = ("KeltnerRSISignalEngine", "is_enabled")
