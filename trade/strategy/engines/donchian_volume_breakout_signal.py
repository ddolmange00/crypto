"""Default-off Donchian channel + volume breakout candidate signal.

This is a Phase 4 algorithm-lab candidate while Phase 3 management evidence
accumulates. It is intentionally candle-only so the current simulator can
validate it without enriched orderbook/OI replay data.

Long setup:
    - latest close breaks above the previous Donchian upper channel
    - latest volume confirms the breakout
    - 1h EMA20 is above EMA50
    - RSI is not already extremely overbought

Short setup mirrors the long side.

Environment variables:
    CRYPTO_DONCHIAN_VOLUME_ENABLED     (default 0)
    CRYPTO_DONCHIAN_VOLUME_LOOKBACK    (default 20)
    CRYPTO_DONCHIAN_VOLUME_VOL_MULT    (default 1.4)
    CRYPTO_DONCHIAN_VOLUME_ATR_SL_MULT (default 1.2)
    CRYPTO_DONCHIAN_VOLUME_RR_TARGET   (default 1.6)
    CRYPTO_DONCHIAN_VOLUME_RSI_LONG_MAX(default 78)
    CRYPTO_DONCHIAN_VOLUME_RSI_SHORT_MIN(default 22)
"""

from __future__ import annotations

import os
from typing import Optional, Sequence

from trade.observe.analysis.confluence import analyze_snapshot
from trade.observe.analysis.rvol_tod_provider import gate_volume_baseline
from trade.observe.analysis.technical import ema_series, rsi as calc_rsi, wilder_atr
from trade.observe.analysis.volatility import apply_sltp_multiplier
from trade.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal


_FALSEY = {"", "0", "false", "no", "off"}


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in _FALSEY


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 1 else default


def is_enabled() -> bool:
    return _env_flag("CRYPTO_DONCHIAN_VOLUME_ENABLED", default=True)


def _avg_volume(candles: Sequence[Candle], period: int = 20) -> float:
    window = [c.volume for c in candles[-period:] if c.volume > 0]
    if not window:
        return 0.0
    return sum(window) / len(window)


def _donchian_bounds(candles: Sequence[Candle], lookback: int) -> Optional[tuple[float, float]]:
    if len(candles) < lookback:
        return None
    window = candles[-lookback:]
    upper = max(c.high for c in window)
    lower = min(c.low for c in window)
    if upper <= 0 or lower <= 0 or upper <= lower:
        return None
    return upper, lower


class DonchianVolumeBreakoutSignalEngine:
    """Previous-channel breakout + volume confirmation, default-off."""

    def __init__(
        self,
        *,
        enabled: Optional[bool] = None,
        lookback: Optional[int] = None,
        volume_mult: Optional[float] = None,
        atr_sl_mult: Optional[float] = None,
        rr_target: Optional[float] = None,
        rsi_long_max: Optional[float] = None,
        rsi_short_min: Optional[float] = None,
    ) -> None:
        self._enabled = enabled
        self._lookback = (
            lookback
            if lookback is not None and lookback > 1
            else _env_int("CRYPTO_DONCHIAN_VOLUME_LOOKBACK", 20)
        )
        self._volume_mult = (
            volume_mult
            if volume_mult is not None and volume_mult > 0
            else _env_float("CRYPTO_DONCHIAN_VOLUME_VOL_MULT", 1.4)
        )
        self._atr_sl_mult = (
            atr_sl_mult
            if atr_sl_mult is not None and atr_sl_mult > 0
            else _env_float("CRYPTO_DONCHIAN_VOLUME_ATR_SL_MULT", 1.2)
        )
        self._rr_target = (
            rr_target
            if rr_target is not None and rr_target > 0
            else _env_float("CRYPTO_DONCHIAN_VOLUME_RR_TARGET", 1.6)
        )
        self._tp2_rr = 2.6
        self._rsi_long_max = (
            rsi_long_max
            if rsi_long_max is not None and rsi_long_max > 0
            else _env_float("CRYPTO_DONCHIAN_VOLUME_RSI_LONG_MAX", 78.0)
        )
        self._rsi_short_min = (
            rsi_short_min
            if rsi_short_min is not None and rsi_short_min >= 0
            else _env_float("CRYPTO_DONCHIAN_VOLUME_RSI_SHORT_MIN", 22.0)
        )

    def _is_enabled(self) -> bool:
        return is_enabled() if self._enabled is None else bool(self._enabled)

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not self._is_enabled():
            return None

        candles = list(snapshot.candles_15m or ())
        min_bars = max(self._lookback + 22, 52)
        if len(candles) < min_bars or len(snapshot.candles_1h) < 52:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        latest = candles[-1]
        prior = candles[:-1]
        bounds = _donchian_bounds(prior, self._lookback)
        if bounds is None:
            return None
        upper, lower = bounds

        avg_vol = _avg_volume(prior, period=20)
        if avg_vol <= 0:
            return None
        # D3 (AB-0027): time-of-day baseline (시각·요일군 중앙값) — observe/enforce, default=avg20.
        vol_baseline = gate_volume_baseline(
            snapshot.symbol, candles, "15m", avg_vol, latest.volume,
            self._volume_mult, "DonchianVolumeBreakout",
        )
        if latest.volume < vol_baseline * self._volume_mult:
            return None

        closes_15m = [c.close for c in candles]
        rsi14 = calc_rsi(closes_15m, 14)

        closes_1h = [c.close for c in snapshot.candles_1h]
        ema20_1h = ema_series(closes_1h, 20)[-1]
        ema50_1h = ema_series(closes_1h, 50)[-1]
        trend_bull = ema20_1h > ema50_1h
        trend_bear = ema20_1h < ema50_1h

        atr = wilder_atr(candles, 14)
        if atr is None or atr <= 0:
            return None

        long_setup = (
            latest.close > upper
            and trend_bull
            and not analysis.block_long
        )
        short_setup = (
            latest.close < lower
            and trend_bear
            and not analysis.block_short
        )
        if rsi14 is not None:
            long_setup = long_setup and rsi14 < self._rsi_long_max
            short_setup = short_setup and rsi14 > self._rsi_short_min

        if long_setup:
            return self._build_signal(
                snapshot=snapshot,
                side="long",
                entry=latest.close,
                channel_bound=lower,
                channel_break=upper,
                atr=atr,
                analysis=analysis,
                volume_ratio=latest.volume / vol_baseline,
                rsi14=rsi14,
            )
        if short_setup:
            return self._build_signal(
                snapshot=snapshot,
                side="short",
                entry=latest.close,
                channel_bound=upper,
                channel_break=lower,
                atr=atr,
                analysis=analysis,
                volume_ratio=latest.volume / vol_baseline,
                rsi14=rsi14,
            )
        return None

    def _build_signal(
        self,
        *,
        snapshot: MarketSnapshot,
        side: str,
        entry: float,
        channel_bound: float,
        channel_break: float,
        atr: float,
        analysis,
        volume_ratio: float,
        rsi14: Optional[float],
    ) -> Optional[TradeSignal]:
        if entry <= 0:
            return None

        if side == "long":
            atr_stop = entry - self._atr_sl_mult * atr
            stop_loss = max(channel_bound, atr_stop)
            if stop_loss >= entry:
                stop_loss = atr_stop
            risk = entry - stop_loss
            if risk <= 0:
                return None
            tp1 = entry + self._rr_target * risk
            tp2 = entry + self._tp2_rr * risk
            if not (stop_loss < entry < tp1 < tp2):
                return None
        else:
            atr_stop = entry + self._atr_sl_mult * atr
            stop_loss = min(channel_bound, atr_stop)
            if stop_loss <= entry:
                stop_loss = atr_stop
            risk = stop_loss - entry
            if risk <= 0:
                return None
            tp1 = entry - self._rr_target * risk
            tp2 = entry - self._tp2_rr * risk
            if not (stop_loss > entry > tp1 > tp2):
                return None

        adjusted = apply_sltp_multiplier(
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=tp1,
            take_profit_2=tp2,
            multiplier=analysis.volatility.sltp_multiplier,
            side=side,
        )
        score = max(0, min(100, int(analysis.score) + 4))
        rsi_part = f", RSI={rsi14:.0f}" if rsi14 is not None else ""
        reason = (
            f"DonchianVolumeBreakout {side}: close broke {channel_break:.4f}, "
            f"vol={volume_ratio:.2f}x{rsi_part}"
        )
        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or tp1,
            take_profit_2=adjusted["take_profit_2"] or tp2,
            reason=reason,
            analysis_score=score,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="scalp",
            engine_name="DonchianVolumeBreakout",
            own_level=float(channel_break),   # ENTRY_ARCHITECTURE_REDESIGN: 돌파된 채널 레벨(retest-reclaim 확증 기준)
            entry_factors=(
                f"Donchian({self._lookback}) breakout {channel_break:.4f}",
                f"volume {volume_ratio:.2f}x",
                f"R:R 1:{self._rr_target:.1f} / TP2 1:{self._tp2_rr:.1f}",
            ),
        )


__all__ = ("DonchianVolumeBreakoutSignalEngine", "is_enabled")
