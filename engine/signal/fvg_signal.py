"""FVG (Fair Value Gap) / ICT signal engine — bullish & bearish 3-bar gap fade.

Concept (ICT / Smart Money Concepts):
-------------------------------------
A 3-bar Fair Value Gap is a price imbalance where the middle candle (bar[-2])
moves so aggressively that bar[-1] and bar[-3] do not overlap:

* Bullish FVG : ``bar[-1].low > bar[-3].high``
  → gap zone = ``[bar[-3].high, bar[-1].low]`` (price moved up too fast).

* Bearish FVG : ``bar[-1].high < bar[-3].low``
  → gap zone = ``[bar[-1].high, bar[-3].low]`` (price moved down too fast).

Entry trigger:
    The current bar (the most recent candle in the snapshot) revisits the FVG
    *mid* — ``(top + bottom) / 2`` — while still closing in the direction of
    the original imbalance:

    * bullish entry : ``low <= mid <= high`` AND ``close >= mid``
    * bearish entry : ``low <= mid <= high`` AND ``close <= mid``

The engine searches the last ``lookback`` bars for the *most recent* fresh FVG
(one that the market has not already fully traded through) and triggers on
mid revisit.

Risk model:
    * Bullish: SL = gap bottom - ATR(14) × 0.3, TP = entry + R × rr_target
    * Bearish: SL = gap top    + ATR(14) × 0.3, TP = entry - R × rr_target
    * TP2 always sits at ``2 × R`` from entry regardless of rr_target so the
      runner aligns with the rest of the engine suite.

Environment variables:
    CRYPTO_FVG_SIGNAL_ENABLED  (default 1)   ON/OFF
    CRYPTO_FVG_LOOKBACK        (default 50)  bars to search for a fresh FVG
    CRYPTO_FVG_TF_PRIMARY      (default 5m)  '15m'|'1h' (5m and 15m both
                                              consume snapshot.candles_15m —
                                              this project standardises lower
                                              TF on candles_15m)
    CRYPTO_FVG_RR_TARGET       (default 1.5) R:R for TP1

trade_style="day" (5min~4h hold). confluence.block_long / block_short honoured.
"""

from __future__ import annotations

import logging
import os
from typing import List, Optional, Sequence, Tuple

from engine.analysis.confluence import analyze_snapshot
from engine.analysis.technical import wilder_atr
from engine.analysis.volatility import apply_sltp_multiplier
from engine.scanner.market_data import Candle, MarketSnapshot
from engine.signal.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)



# Defaults (overridable via env)
_DEFAULT_LOOKBACK = 50
_DEFAULT_TF_PRIMARY = "5m"
_DEFAULT_RR_TARGET = 1.5

# Hard-coded structural constants
_ATR_PERIOD = 14
_SL_ATR_MULT = 0.3
_MIN_BARS_BUFFER = 5   # safety margin on top of (lookback + ATR + 3-bar pattern)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def _env_flag(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _select_candles(snapshot: MarketSnapshot, tf: str) -> Sequence[Candle]:
    """Map env TF token to a snapshot candle series.

    The project standardises low-TF analysis on ``candles_15m`` (a 15m series
    is the lowest TF the live data layer fetches). For ``CRYPTO_FVG_TF_PRIMARY``
    we honour ``1h`` explicitly; everything else (5m / 15m / blank) falls back
    to ``candles_15m``.
    """
    token = (tf or "").strip().lower()
    if token == "1h":
        return snapshot.candles_1h
    return snapshot.candles_15m


def _find_latest_fvg(
    candles: Sequence[Candle], lookback: int, side: str
) -> Optional[Tuple[int, float, float]]:
    """Scan the last ``lookback`` bars for the most recent untraded FVG.

    Returns ``(middle_bar_index, gap_bottom, gap_top)`` or ``None``.

    The middle bar index points to ``bar[-2]`` of the 3-bar pattern at the time
    the FVG was created. The pattern uses indices ``(i-1, i, i+1)`` where ``i``
    is the middle bar:

    * Bullish FVG : ``candles[i+1].low > candles[i-1].high``
    * Bearish FVG : ``candles[i+1].high < candles[i-1].low``

    A gap is considered "fresh" if no intermediate candle between the gap's
    creation bar (``i+1``) and the current bar has fully traded through it.
    We allow the most recent bar (current) to touch the mid — that's exactly
    what we want as an entry trigger.
    """
    n = len(candles)
    if n < 3:
        return None

    # Iterate from most recent middle-bar candidate backwards.
    # Middle bar i must satisfy i-1 >= 0 and i+1 <= n-1. The most recent
    # creation moment is i = n - 2 (then i+1 = n-1 is the gap-creating bar).
    earliest_middle = max(1, n - 1 - lookback)
    for i in range(n - 2, earliest_middle - 1, -1):
        before = candles[i - 1]
        after = candles[i + 1]

        if side == "long":
            if after.low > before.high:
                gap_bottom = before.high
                gap_top = after.low
                if gap_top <= gap_bottom:
                    continue
                # Freshness: no bar between (i+2 .. n-2) has closed below
                # gap_bottom (which would mean a deep retrace through the gap).
                # The most-recent bar (n-1) is allowed to wick into the gap —
                # that's the entry trigger we want.
                if _gap_traded_through(candles, i + 2, n - 1, gap_bottom, "long"):
                    continue
                return i, gap_bottom, gap_top
        elif side == "short":
            if after.high < before.low:
                gap_bottom = after.high
                gap_top = before.low
                if gap_top <= gap_bottom:
                    continue
                if _gap_traded_through(candles, i + 2, n - 1, gap_top, "short"):
                    continue
                return i, gap_bottom, gap_top

    return None


def _gap_traded_through(
    candles: Sequence[Candle],
    start: int,
    end_exclusive: int,
    boundary: float,
    side: str,
) -> bool:
    """Has any bar in ``candles[start:end_exclusive]`` invalidated the gap?

    For a bullish gap, invalidation = any intermediate close below
    ``gap_bottom`` (the bullish imbalance has been fully filled & rejected).
    For bearish gap, mirror with close above ``gap_top``.

    The current bar (index ``end_exclusive``) is intentionally excluded — its
    revisit is the entry trigger.
    """
    if start >= end_exclusive:
        return False
    for bar in candles[start:end_exclusive]:
        if side == "long" and bar.close < boundary:
            return True
        if side == "short" and bar.close > boundary:
            return True
    return False


def _check_mid_revisit(
    last: Candle, gap_bottom: float, gap_top: float, side: str
) -> bool:
    """Did the current bar touch the FVG mid and close on the favourable side?"""
    mid = (gap_top + gap_bottom) / 2.0
    touched = last.low <= mid <= last.high
    if not touched:
        return False
    if side == "long":
        return last.close >= mid
    return last.close <= mid


class FVGSignalEngine:
    """ICT Fair Value Gap mid-revisit entry engine.

    Bullish: 3-bar bullish FVG detected within ``lookback``, current bar
    revisits ``mid`` and closes above it. confluence.block_long honoured.

    Bearish: mirror, confluence.block_short honoured.
    """

    def __init__(
        self,
        lookback: Optional[int] = None,
        tf_primary: Optional[str] = None,
        rr_target: Optional[float] = None,
    ) -> None:
        # Env-aware defaults — constructor args override env, env overrides hard default.
        self._lookback = (
            lookback
            if lookback is not None and lookback > 0
            else _env_int("CRYPTO_FVG_LOOKBACK", _DEFAULT_LOOKBACK)
        )
        self._tf_primary = (
            tf_primary
            if tf_primary
            else os.getenv("CRYPTO_FVG_TF_PRIMARY", _DEFAULT_TF_PRIMARY) or _DEFAULT_TF_PRIMARY
        )
        self._rr_target = (
            rr_target
            if rr_target is not None and rr_target > 0
            else _env_float("CRYPTO_FVG_RR_TARGET", _DEFAULT_RR_TARGET)
        )

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not _env_flag("CRYPTO_FVG_SIGNAL_ENABLED", default=True):
            return None

        candles = list(_select_candles(snapshot, self._tf_primary))
        min_bars = self._lookback + _ATR_PERIOD + _MIN_BARS_BUFFER
        if len(candles) < min_bars:
            return None

        analysis = analyze_snapshot(snapshot)

        last = candles[-1]

        # --- Try LONG first (only if not blocked) ---
        if not analysis.block_long:
            sig = self._try_side(snapshot, candles, last, analysis, side="long")
            if sig is not None:
                return sig

        if not analysis.block_short:
            sig = self._try_side(snapshot, candles, last, analysis, side="short")
            if sig is not None:
                return sig

        return None

    # ------------------------------------------------------------------
    def _try_side(
        self,
        snapshot: MarketSnapshot,
        candles: List[Candle],
        last: Candle,
        analysis,
        side: str,
    ) -> Optional[TradeSignal]:
        found = _find_latest_fvg(candles, self._lookback, side)
        if found is None:
            return None
        middle_idx, gap_bottom, gap_top = found

        if not _check_mid_revisit(last, gap_bottom, gap_top, side):
            return None

        atr_value = wilder_atr(candles, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        entry = last.close
        if entry <= 0:
            return None

        if side == "long":
            stop_loss = gap_bottom - _SL_ATR_MULT * atr_value
            risk_per_unit = entry - stop_loss
            if risk_per_unit <= 0:
                return None
            take_profit_1 = entry + self._rr_target * risk_per_unit
            take_profit_2 = entry + 2.0 * risk_per_unit
        else:
            stop_loss = gap_top + _SL_ATR_MULT * atr_value
            risk_per_unit = stop_loss - entry
            if risk_per_unit <= 0:
                return None
            take_profit_1 = entry - self._rr_target * risk_per_unit
            take_profit_2 = entry - 2.0 * risk_per_unit

        # Logic sanity (CLAUDE.md §0-C #24 — entry/SL/TP direction guard)
        if side == "long":
            if not (stop_loss < entry < take_profit_1 <= take_profit_2):
                return None
        else:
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

        mid = (gap_top + gap_bottom) / 2.0
        gap_pct = (gap_top - gap_bottom) / entry * 100.0
        reason = (
            f"FVG {'bullish' if side == 'long' else 'bearish'}: "
            f"gap=[{gap_bottom:.4f}, {gap_top:.4f}] ({gap_pct:.2f}%) "
            f"mid={mid:.4f} revisit, age={len(candles) - 1 - middle_idx} bars; "
            f"analysis={analysis.verdict}"
        )

        # 심화 배치5 (IMP-268): FVG graded 조건 emit (gap 3봉 + mid revisit [-1] 일치).
        from engine.signal.setup_primitives import fvg_conditions
        _setup_cond = fvg_conditions(
            gap_pct=gap_pct,
            gap_ref_pct=0.30,  # 기준 gap 0.3%(왕복 fee×3 수준) → 0.5 앵커
            mid_distance=last.close - mid,
            atr=atr_value,
        )

        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or take_profit_1,
            take_profit_2=adjusted["take_profit_2"] or take_profit_2,
            reason=reason,
            analysis_score=analysis.score + 3,  # ICT 미체결 갭 회귀 보너스 (소)
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="day",
            engine_name="FVGSignal",
            entry_factors=(
                f"FVG {'bull' if side == 'long' else 'bear'} gap=[{gap_bottom:.2f}, {gap_top:.2f}]",
                f"mid={mid:.2f} 회귀 진입",
                f"R:R 1:{self._rr_target:.1f} / TP2 1:2.0",
            ),
            setup_conditions=_setup_cond,
        )
