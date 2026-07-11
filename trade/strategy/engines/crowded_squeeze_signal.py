"""Default-off crowded positioning squeeze candidate signal.

This is a candidate engine for research/backtest/shadow evaluation. It only
fires when positioning data agrees across funding, long/short ratio, OI
expansion, and a fresh price-confirmation candle.

Long setup:
    - negative funding suggests short crowding
    - long/short ratio is short-heavy
    - open interest is expanding
    - latest 15m candle breaks above the prior high and EMA20

Short setup:
    - positive funding suggests long crowding
    - long/short ratio is long-heavy
    - open interest is expanding
    - latest 15m candle breaks below the prior low and EMA20

Environment variables:
    CRYPTO_CROWDED_SQUEEZE_ENABLED       (default 0)
    CRYPTO_CROWDED_SQUEEZE_FUNDING_ABS  (default 0.0003)
    CRYPTO_CROWDED_SQUEEZE_OI_MIN_PCT   (default 2.0)
    CRYPTO_CROWDED_SQUEEZE_LONG_LSR_MIN (default 1.15)
    CRYPTO_CROWDED_SQUEEZE_SHORT_LSR_MAX(default 0.85)
    CRYPTO_CROWDED_SQUEEZE_VOL_MULT     (default 1.2)
    CRYPTO_CROWDED_SQUEEZE_ATR_SL_MULT  (default 1.1)
    CRYPTO_CROWDED_SQUEEZE_RR_TARGET    (default 1.6)
"""

from __future__ import annotations

import os
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.technical import ema_series, rsi as calc_rsi, wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import MarketSnapshot
from engine.decide.signal.threshold_resolver import (
    resolve as _resolve_th,
    funding_extreme_dynamic_enabled as _funding_dyn_on,
)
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


def is_enabled() -> bool:
    return _env_flag("CRYPTO_CROWDED_SQUEEZE_ENABLED", default=True)


class CrowdedSqueezeSignalEngine:
    """Crowded positioning squeeze candidate, default-off."""

    def __init__(
        self,
        *,
        enabled: Optional[bool] = None,
        funding_abs_min: Optional[float] = None,
        oi_min_pct: Optional[float] = None,
        long_lsr_min: Optional[float] = None,
        short_lsr_max: Optional[float] = None,
        volume_mult: Optional[float] = None,
        atr_sl_mult: Optional[float] = None,
        rr_target: Optional[float] = None,
        rsi_long_max: float = 75.0,
        rsi_short_min: float = 25.0,
    ) -> None:
        self._enabled = enabled
        self._funding_abs_min = (
            funding_abs_min
            if funding_abs_min is not None and funding_abs_min > 0
            else _env_float("CRYPTO_CROWDED_SQUEEZE_FUNDING_ABS", 0.0003)
        )
        self._oi_min_pct = (
            oi_min_pct
            if oi_min_pct is not None and oi_min_pct > 0
            else _env_float("CRYPTO_CROWDED_SQUEEZE_OI_MIN_PCT", 2.0)
        )
        self._long_lsr_min = (
            long_lsr_min
            if long_lsr_min is not None and long_lsr_min > 0
            else _env_float("CRYPTO_CROWDED_SQUEEZE_LONG_LSR_MIN", 1.15)
        )
        self._short_lsr_max = (
            short_lsr_max
            if short_lsr_max is not None and short_lsr_max > 0
            else _env_float("CRYPTO_CROWDED_SQUEEZE_SHORT_LSR_MAX", 0.85)
        )
        self._volume_mult = (
            volume_mult
            if volume_mult is not None and volume_mult > 0
            else _env_float("CRYPTO_CROWDED_SQUEEZE_VOL_MULT", 1.2)
        )
        self._atr_sl_mult = (
            atr_sl_mult
            if atr_sl_mult is not None and atr_sl_mult > 0
            else _env_float("CRYPTO_CROWDED_SQUEEZE_ATR_SL_MULT", 1.1)
        )
        self._rr_target = (
            rr_target
            if rr_target is not None and rr_target > 0
            else _env_float("CRYPTO_CROWDED_SQUEEZE_RR_TARGET", 1.6)
        )
        self._tp2_rr = 2.6
        self._rsi_long_max = rsi_long_max
        self._rsi_short_min = rsi_short_min

    def _is_enabled(self) -> bool:
        return is_enabled() if self._enabled is None else bool(self._enabled)

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not self._is_enabled():
            return None
        if snapshot.funding_rate is None:
            return None
        if snapshot.long_short_ratio is None or snapshot.long_short_ratio <= 0:
            return None
        if snapshot.open_interest_change_pct is None:
            return None
        if snapshot.open_interest_change_pct < self._oi_min_pct:
            return None

        candles = list(snapshot.candles_15m or ())
        if len(candles) < 52:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        closes = [c.close for c in candles]
        ema20 = ema_series(closes, 20)[-1]
        rsi14 = calc_rsi(closes, 14)
        atr = wilder_atr(candles, 14)
        if atr is None or atr <= 0:
            return None

        latest = candles[-1]
        previous = candles[-2]
        avg_vol = sum(c.volume for c in candles[-21:-1]) / 20.0
        if avg_vol <= 0 or latest.volume < avg_vol * self._volume_mult:
            return None

        lsr = float(snapshot.long_short_ratio)
        funding = float(snapshot.funding_rate)
        oi_change = float(snapshot.open_interest_change_pct)

        # AB-0027 D2: regime/tier/vol_state 동적 비율로 funding 임계 스케일(calibration 보존, flag OFF면 무변경).
        funding_abs_min = self._funding_abs_min
        if _funding_dyn_on():
            try:
                _fe = float(_resolve_th(
                    snapshot.symbol, "scalp",
                    getattr(snapshot, "regime", "neutral"),
                    vol_state=getattr(snapshot, "vol_state", None),
                ).get("funding_extreme", 0.0005))
                if _fe > 0:
                    funding_abs_min = self._funding_abs_min * (_fe / 0.0005)
            except Exception:  # noqa: BLE001
                pass

        long_setup = (
            funding <= -funding_abs_min
            and lsr <= self._short_lsr_max
            and latest.close > ema20
            and latest.close > previous.high
            and not analysis.block_long
        )
        short_setup = (
            funding >= funding_abs_min
            and lsr >= self._long_lsr_min
            and latest.close < ema20
            and latest.close < previous.low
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
                atr=atr,
                analysis=analysis,
                funding=funding,
                lsr=lsr,
                oi_change=oi_change,
            )
        if short_setup:
            return self._build_signal(
                snapshot=snapshot,
                side="short",
                entry=latest.close,
                atr=atr,
                analysis=analysis,
                funding=funding,
                lsr=lsr,
                oi_change=oi_change,
            )
        return None

    def _build_signal(
        self,
        *,
        snapshot: MarketSnapshot,
        side: str,
        entry: float,
        atr: float,
        analysis,
        funding: float,
        lsr: float,
        oi_change: float,
    ) -> Optional[TradeSignal]:
        if side == "long":
            stop_loss = entry - self._atr_sl_mult * atr
            risk = entry - stop_loss
            if risk <= 0:
                return None
            tp1 = entry + self._rr_target * risk
            tp2 = entry + self._tp2_rr * risk
            if not (stop_loss < entry < tp1 < tp2):
                return None
        else:
            stop_loss = entry + self._atr_sl_mult * atr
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
        score = max(0, min(100, int(analysis.score) + 5))
        crowd = "short-heavy" if side == "long" else "long-heavy"
        reason = (
            f"CrowdedSqueeze {side}: {crowd} positioning, "
            f"funding={funding:+.5f}, LSR={lsr:.2f}, OI={oi_change:.1f}%"
        )
        # 심화 배치5 (IMP-267): crowded-squeeze graded 조건 emit (엔진 자기 임계 앵커 — generic
        # cond_funding_extreme/lsr_extreme 은 다른 임계라 발화 신호를 over-block 했던 사유 해소).
        from trade.strategy.engines.setup_primitives import crowded_squeeze_conditions
        _setup_cond = crowded_squeeze_conditions(
            funding=funding,
            funding_extreme=self._funding_abs_min,  # setup-quality 앵커는 엔진 calibration(entry gate만 D2 동적)
            lsr=lsr,
            lsr_high=self._long_lsr_min,
            lsr_low=self._short_lsr_max,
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
            analysis_score=score,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="scalp",
            engine_name="CrowdedSqueeze",
            entry_factors=(
                f"funding {funding:+.5f}",
                f"long_short_ratio {lsr:.2f}",
                f"OI expansion {oi_change:.1f}%",
                f"volume >= {self._volume_mult:.1f}x",
            ),
            setup_conditions=_setup_cond,
        )


__all__ = ("CrowdedSqueezeSignalEngine", "is_enabled")
