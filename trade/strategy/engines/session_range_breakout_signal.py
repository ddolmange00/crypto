"""Default-off session range breakout candidate signal.

This Phase 4 candidate targets intraday volatility expansion after a defined
UTC range window. The default setup treats 00:00-06:00 UTC as the range-building
window and 07:00-16:00 UTC as the trade window.

Long setup:
    - current UTC time is inside the configured trade window
    - latest close breaks above the configured session range high
    - latest volume confirms the breakout
    - range width is neither too small nor too large versus ATR
    - 1h EMA20 is above EMA50

Short setup mirrors the long side.

Environment variables:
    CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED       (default 0)
    CRYPTO_SESSION_RANGE_BREAKOUT_START_UTC     (default 0)
    CRYPTO_SESSION_RANGE_BREAKOUT_END_UTC       (default 6)
    CRYPTO_SESSION_RANGE_BREAKOUT_TRADE_START_UTC     (default 7)
    CRYPTO_SESSION_RANGE_BREAKOUT_TRADE_END_UTC       (default 16)
    CRYPTO_SESSION_RANGE_BREAKOUT_VOL_MULT      (default 1.3)
    CRYPTO_SESSION_RANGE_BREAKOUT_MIN_ATR       (default 0.35)
    CRYPTO_SESSION_RANGE_BREAKOUT_MAX_ATR       (default 3.0)
    CRYPTO_SESSION_RANGE_BREAKOUT_BREAK_BPS     (default 1.0)
    CRYPTO_SESSION_RANGE_BREAKOUT_ATR_SL_MULT   (default 1.1)
    CRYPTO_SESSION_RANGE_BREAKOUT_RR_TARGET     (default 1.5)
    CRYPTO_SESSION_RANGE_BREAKOUT_RSI_LONG_MAX  (default 78)
    CRYPTO_SESSION_RANGE_BREAKOUT_RSI_SHORT_MIN (default 22)
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.rvol_tod_provider import gate_volume_baseline
from engine.observe.analysis.technical import ema_series, rsi as calc_rsi, wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import Candle, MarketSnapshot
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


def _env_hour(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if 0 <= value <= 23 else default


def is_enabled() -> bool:
    return _env_flag("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", default=True)


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _minute_of_day(ts: datetime) -> int:
    utc = _as_utc(ts)
    return utc.hour * 60 + utc.minute


def _in_window(value_minute: int, start_hour: int, end_hour: int) -> bool:
    start = start_hour * 60
    end = end_hour * 60
    if start == end:
        return True
    if start < end:
        return start <= value_minute < end
    return value_minute >= start or value_minute < end


def _same_range_day(ts: datetime, current: datetime, start_hour: int, end_hour: int) -> bool:
    ts_utc = _as_utc(ts)
    current_utc = _as_utc(current)
    if start_hour < end_hour:
        return ts_utc.date() == current_utc.date()
    if ts_utc.date() == current_utc.date() and ts_utc.hour < end_hour:
        return True
    previous_date = current_utc.date() - timedelta(days=1)
    return ts_utc.date() == previous_date and ts_utc.hour >= start_hour


def _session_range_candles(
    candles: Sequence[Candle],
    current_ts: datetime,
    *,
    range_start_utc: int,
    range_end_utc: int,
) -> list[Candle]:
    out: list[Candle] = []
    current_utc = _as_utc(current_ts)
    for candle in candles:
        ts = _as_utc(candle.timestamp)
        if ts >= current_utc:
            continue
        if not _same_range_day(ts, current_utc, range_start_utc, range_end_utc):
            continue
        if _in_window(_minute_of_day(ts), range_start_utc, range_end_utc):
            out.append(candle)
    return out


def _avg_volume(candles: Sequence[Candle], period: int = 20) -> float:
    window = [c.volume for c in candles[-period:] if c.volume > 0]
    if not window:
        return 0.0
    return sum(window) / len(window)


class SessionRangeBreakoutSignalEngine:
    """UTC session range breakout + volume confirmation, default-off."""

    def __init__(
        self,
        *,
        enabled: Optional[bool] = None,
        range_start_utc: Optional[int] = None,
        range_end_utc: Optional[int] = None,
        trade_start_utc: Optional[int] = None,
        trade_end_utc: Optional[int] = None,
        volume_mult: Optional[float] = None,
        min_range_atr: Optional[float] = None,
        max_range_atr: Optional[float] = None,
        breakout_bps: Optional[float] = None,
        atr_sl_mult: Optional[float] = None,
        rr_target: Optional[float] = None,
        rsi_long_max: Optional[float] = None,
        rsi_short_min: Optional[float] = None,
    ) -> None:
        self._enabled = enabled
        self._range_start_utc = (
            range_start_utc if range_start_utc is not None else _env_hour("CRYPTO_SESSION_RANGE_BREAKOUT_START_UTC", 0)
        )
        self._range_end_utc = (
            range_end_utc if range_end_utc is not None else _env_hour("CRYPTO_SESSION_RANGE_BREAKOUT_END_UTC", 6)
        )
        self._trade_start_utc = (
            trade_start_utc if trade_start_utc is not None else _env_hour("CRYPTO_SESSION_RANGE_BREAKOUT_TRADE_START_UTC", 7)
        )
        self._trade_end_utc = (
            trade_end_utc if trade_end_utc is not None else _env_hour("CRYPTO_SESSION_RANGE_BREAKOUT_TRADE_END_UTC", 16)
        )
        self._volume_mult = (
            volume_mult
            if volume_mult is not None and volume_mult > 0
            else _env_float("CRYPTO_SESSION_RANGE_BREAKOUT_VOL_MULT", 1.3)
        )
        self._min_range_atr = (
            min_range_atr
            if min_range_atr is not None and min_range_atr > 0
            else _env_float("CRYPTO_SESSION_RANGE_BREAKOUT_MIN_ATR", 0.35)
        )
        self._max_range_atr = (
            max_range_atr
            if max_range_atr is not None and max_range_atr > 0
            else _env_float("CRYPTO_SESSION_RANGE_BREAKOUT_MAX_ATR", 3.0)
        )
        self._breakout_bps = (
            breakout_bps
            if breakout_bps is not None and breakout_bps >= 0
            else _env_float("CRYPTO_SESSION_RANGE_BREAKOUT_BREAK_BPS", 1.0)
        )
        self._atr_sl_mult = (
            atr_sl_mult
            if atr_sl_mult is not None and atr_sl_mult > 0
            else _env_float("CRYPTO_SESSION_RANGE_BREAKOUT_ATR_SL_MULT", 1.1)
        )
        self._rr_target = (
            rr_target
            if rr_target is not None and rr_target > 0
            else _env_float("CRYPTO_SESSION_RANGE_BREAKOUT_RR_TARGET", 1.5)
        )
        self._tp2_rr = 2.4
        self._rsi_long_max = (
            rsi_long_max
            if rsi_long_max is not None and rsi_long_max > 0
            else _env_float("CRYPTO_SESSION_RANGE_BREAKOUT_RSI_LONG_MAX", 78.0)
        )
        self._rsi_short_min = (
            rsi_short_min
            if rsi_short_min is not None and rsi_short_min >= 0
            else _env_float("CRYPTO_SESSION_RANGE_BREAKOUT_RSI_SHORT_MIN", 22.0)
        )

    def _is_enabled(self) -> bool:
        return is_enabled() if self._enabled is None else bool(self._enabled)

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not self._is_enabled():
            return None

        candles = list(snapshot.candles_15m or ())
        if len(candles) < 64 or len(snapshot.candles_1h) < 52:
            return None

        latest = candles[-1]
        current_utc = _as_utc(latest.timestamp)
        if not _in_window(_minute_of_day(current_utc), self._trade_start_utc, self._trade_end_utc):
            return None

        range_candles = _session_range_candles(
            candles[:-1],
            current_utc,
            range_start_utc=self._range_start_utc,
            range_end_utc=self._range_end_utc,
        )
        if len(range_candles) < 4:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        range_high = max(c.high for c in range_candles)
        range_low = min(c.low for c in range_candles)
        range_width = range_high - range_low
        if range_high <= 0 or range_low <= 0 or range_width <= 0:
            return None

        atr = wilder_atr(candles, 14)
        if atr is None or atr <= 0:
            return None

        range_atr = range_width / atr
        if range_atr < self._min_range_atr or range_atr > self._max_range_atr:
            return None

        prior = candles[:-1]
        avg_vol = _avg_volume(prior, period=20)
        if avg_vol <= 0:
            return None
        # D3 (AB-0027): time-of-day baseline (시각·요일군 중앙값) — observe/enforce, default=avg20.
        vol_baseline = gate_volume_baseline(
            snapshot.symbol, candles, "15m", avg_vol, latest.volume,
            self._volume_mult, "SessionRangeBreakout",
        )
        if latest.volume < vol_baseline * self._volume_mult:
            return None

        closes = [c.close for c in candles]
        rsi14 = calc_rsi(closes, 14)
        closes_1h = [c.close for c in snapshot.candles_1h]
        ema20_1h = ema_series(closes_1h, 20)[-1]
        ema50_1h = ema_series(closes_1h, 50)[-1]
        trend_bull = ema20_1h > ema50_1h
        trend_bear = ema20_1h < ema50_1h

        buffer = self._breakout_bps / 10_000.0
        long_setup = (
            latest.close > range_high * (1.0 + buffer)
            and trend_bull
            and not analysis.block_long
        )
        short_setup = (
            latest.close < range_low * (1.0 - buffer)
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
                range_high=range_high,
                range_low=range_low,
                range_atr=range_atr,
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
                range_high=range_high,
                range_low=range_low,
                range_atr=range_atr,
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
        range_high: float,
        range_low: float,
        range_atr: float,
        atr: float,
        analysis,
        volume_ratio: float,
        rsi14: Optional[float],
    ) -> Optional[TradeSignal]:
        if entry <= 0:
            return None
        range_mid = (range_high + range_low) / 2.0
        if side == "long":
            atr_stop = entry - self._atr_sl_mult * atr
            stop_loss = max(range_mid, atr_stop)
            if stop_loss >= entry:
                stop_loss = atr_stop
            risk = entry - stop_loss
            if risk <= 0:
                return None
            tp1 = entry + self._rr_target * risk
            tp2 = entry + self._tp2_rr * risk
            if not (stop_loss < entry < tp1 < tp2):
                return None
            range_break = range_high
        else:
            atr_stop = entry + self._atr_sl_mult * atr
            stop_loss = min(range_mid, atr_stop)
            if stop_loss <= entry:
                stop_loss = atr_stop
            risk = stop_loss - entry
            if risk <= 0:
                return None
            tp1 = entry - self._rr_target * risk
            tp2 = entry - self._tp2_rr * risk
            if not (stop_loss > entry > tp1 > tp2):
                return None
            range_break = range_low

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
            f"SessionRangeBreakout {side}: {self._range_start_utc:02d}-"
            f"{self._range_end_utc:02d}UTC range break {range_break:.4f}, "
            f"rangeATR={range_atr:.2f}, vol={volume_ratio:.2f}x{rsi_part}"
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
            engine_name="SessionRangeBreakout",
            entry_factors=(
                f"range {self._range_start_utc:02d}-{self._range_end_utc:02d}UTC break {range_break:.4f}",
                f"range/ATR {range_atr:.2f}",
                f"volume {volume_ratio:.2f}x",
            ),
        )


__all__ = ("SessionRangeBreakoutSignalEngine", "is_enabled")
