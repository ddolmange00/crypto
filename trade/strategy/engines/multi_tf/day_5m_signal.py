"""5-minute day signal: Supertrend flip + volume confirmation.

Strategy (report §4.1.2 — trend-flip catch):
    1. ``analyze_snapshot()`` must not block the intended side.
    2. Supertrend (ATR period 10, multiplier 3.0) just FLIPPED on the
       current bar — trend on bar[-2] differs from trend on bar[-1].
    3. Volume confirmation: current bar's volume >= 1.2× mean of the
       previous 10 bars (flip without volume = often a fake).
    4. ATR-based stop: SL = Supertrend line value on the entry bar.
       (For a long flip, ST flips below price; SL sits there. Mirror short.)
    5. R:R 1:1.5 to TP1, 1:2.5 to TP2.

trade_style="day" — 15m~1h hold.

Bar source: ``snapshot.candles_5m`` (fallback ``candles_15m``) — see package __init__.

Environment variables:
    CRYPTO_DAY_5M_ENABLED         (default 1)
    CRYPTO_DAY_5M_ST_PERIOD       (default 10)
    CRYPTO_DAY_5M_ST_MULT         (default 3.0)
    CRYPTO_DAY_5M_VOL_MULT        (default 1.2)
    CRYPTO_DAY_5M_RR_TARGET       (default 1.5)
"""

from __future__ import annotations

import logging
from typing import List, Optional, Sequence, Tuple

from trade.observe.analysis.confluence import analyze_snapshot
from trade.observe.analysis.technical import true_ranges, wilder_atr
from trade.observe.analysis.volatility import apply_sltp_multiplier
from trade.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf._common import (
    ALLOWED_SYMBOLS,
    average_volume,
    env_flag,
    env_float,
    env_int,
    htf_trend_bias,
    htf_chop,
    htf_chop_enabled,
    lowtf_htf_align_enabled,
)
from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)


_DEFAULT_ST_PERIOD = 10
_DEFAULT_ST_MULT = 3.0
_DEFAULT_VOL_MULT = 1.2
_DEFAULT_RR_TARGET = 1.5
_VOL_LOOKBACK = 10
_TP2_RR = 2.5


def _wilder_atr_series(candles: Sequence[Candle], period: int) -> List[float]:
    """Compute a Wilder ATR series aligned with the input candles.

    Returns ``[atr_at_bar_i for i in range(len(candles))]`` with leading
    entries filled with the SMA-init value (consistent with Supertrend
    references that need a per-bar ATR).
    """
    if len(candles) < period + 1:
        return []
    trs = true_ranges(candles)
    if len(trs) < period:
        return []
    out: List[float] = []
    atr_val = sum(trs[:period]) / period
    out.append(atr_val)
    for tr in trs[period:]:
        atr_val = (atr_val * (period - 1) + tr) / period
        out.append(atr_val)
    # trs has len = len(candles)-1. atr series in `out` starts at bar index
    # `period` (i.e. corresponds to candles[period:]). For Supertrend we
    # only need the values aligned with bars from index `period` onwards.
    return out


def _supertrend(
    candles: Sequence[Candle], period: int, mult: float
) -> Tuple[List[float], List[str]]:
    """Compute Supertrend line + trend label series aligned with candles[period:].

    Returns ``(line, trend)`` where ``trend[i]`` is 'long' or 'short' and
    ``line[i]`` is the supertrend support/resistance value for the bar at
    index ``i + period`` in the original candles.
    """
    atrs = _wilder_atr_series(candles, period)
    if not atrs:
        return [], []
    n = len(candles)
    if n < period + 2:
        return [], []

    line: List[float] = []
    trend: List[str] = []
    final_upper_prev: Optional[float] = None
    final_lower_prev: Optional[float] = None
    trend_prev: str = "long"  # initial guess; corrected by close-vs-band on first bar

    for k, atr_val in enumerate(atrs):
        bar_idx = period + k
        if bar_idx >= n:
            break
        c = candles[bar_idx]
        hl2 = (c.high + c.low) / 2.0
        basic_upper = hl2 + mult * atr_val
        basic_lower = hl2 - mult * atr_val

        if final_upper_prev is None:
            final_upper = basic_upper
            final_lower = basic_lower
        else:
            prev_close = candles[bar_idx - 1].close
            # Final upper: tighter unless prev close broke the prev upper
            if basic_upper < final_upper_prev or prev_close > final_upper_prev:
                final_upper = basic_upper
            else:
                final_upper = final_upper_prev
            if basic_lower > final_lower_prev or prev_close < final_lower_prev:
                final_lower = basic_lower
            else:
                final_lower = final_lower_prev

        # Determine trend.
        if k == 0:
            # Bootstrap trend on first computable bar.
            trend_curr = "long" if c.close >= final_upper else "short"
        else:
            if trend_prev == "long":
                if c.close < final_lower:
                    trend_curr = "short"
                else:
                    trend_curr = "long"
            else:
                if c.close > final_upper:
                    trend_curr = "long"
                else:
                    trend_curr = "short"

        st_line = final_lower if trend_curr == "long" else final_upper
        line.append(st_line)
        trend.append(trend_curr)

        final_upper_prev = final_upper
        final_lower_prev = final_lower
        trend_prev = trend_curr

    return line, trend


class Day5mSignalEngine:
    """Supertrend flip + volume burst day-entry."""

    def __init__(
        self,
        st_period: Optional[int] = None,
        st_mult: Optional[float] = None,
        vol_mult: Optional[float] = None,
        rr_target: Optional[float] = None,
    ) -> None:
        self._st_period = (
            st_period
            if st_period is not None and st_period > 0
            else env_int("CRYPTO_DAY_5M_ST_PERIOD", _DEFAULT_ST_PERIOD)
        )
        self._st_mult = (
            st_mult
            if st_mult is not None and st_mult > 0
            else env_float("CRYPTO_DAY_5M_ST_MULT", _DEFAULT_ST_MULT)
        )
        self._vol_mult = (
            vol_mult
            if vol_mult is not None and vol_mult > 0
            else env_float("CRYPTO_DAY_5M_VOL_MULT", _DEFAULT_VOL_MULT)
        )
        self._rr_target = (
            rr_target
            if rr_target is not None and rr_target > 0
            else env_float("CRYPTO_DAY_5M_RR_TARGET", _DEFAULT_RR_TARGET)
        )

    def _select_candles(self, snapshot: MarketSnapshot) -> Sequence[Candle]:
        # IMP-060: prefer native 5m series; fallback to 15m for backtest/static.
        if snapshot.candles_5m:
            return snapshot.candles_5m
        return snapshot.candles_15m

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not env_flag("CRYPTO_DAY_5M_ENABLED", default=True):
            return None
        if snapshot.symbol not in ALLOWED_SYMBOLS:
            return None

        candles = list(self._select_candles(snapshot))
        min_bars = self._st_period + _VOL_LOOKBACK + 20
        if len(candles) < min_bars:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        line, trend = _supertrend(candles, self._st_period, self._st_mult)
        if len(trend) < 2:
            return None
        if trend[-1] == trend[-2]:
            return None  # no flip

        side = "long" if trend[-1] == "long" else "short"
        if side == "long" and analysis.block_long:
            return None
        if side == "short" and analysis.block_short:
            return None

        # RC-1 (진단 2026-07-06): 5m Supertrend flip 이 1h 추세 역행 시 chop whipsaw.
        # htf_bias None(1h 불충분/flat)=fail-open. 라이브에선 1h EMA20/50 정렬만 통과.
        if lowtf_htf_align_enabled():
            htf_bias = htf_trend_bias(snapshot.candles_1h)
            if htf_bias is not None and side != htf_bias:
                return None
        # slice3(2026-07-13): chop 억제 — 1h 약추세(EMA20/50 분리<0.5ATR)면 Supertrend flip whipsaw
        # → 발화 차단(fail-open 근본수정, 외부 SOTA: 돌파/모멘텀은 추세장에서만). ATR-상대 임계·env 가역.
        if htf_chop_enabled() and htf_chop(snapshot.candles_1h) is True:
            return None

        volumes = [c.volume for c in candles]
        avg_vol = average_volume(volumes, _VOL_LOOKBACK)
        if avg_vol is None or avg_vol <= 0:
            return None
        if volumes[-1] < self._vol_mult * avg_vol:
            return None

        atr_value = wilder_atr(candles, self._st_period)
        if atr_value is None or atr_value <= 0:
            return None

        last = candles[-1]
        entry = last.close
        if entry <= 0:
            return None

        st_line_now = line[-1]
        if side == "long":
            stop_loss = min(st_line_now, entry - 0.5 * atr_value)
            risk = entry - stop_loss
            if risk <= 0:
                return None
            take_profit_1 = entry + self._rr_target * risk
            take_profit_2 = entry + _TP2_RR * risk
            if not (stop_loss < entry < take_profit_1 <= take_profit_2):
                return None
        else:
            stop_loss = max(st_line_now, entry + 0.5 * atr_value)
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
            f"Day5m {side}: Supertrend({self._st_period},{self._st_mult:.1f}) "
            f"flip→{side}, vol×{vol_ratio:.2f}, ST line={st_line_now:.4f}; "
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
            trade_style="day",
            engine_name="Day5m",
            entry_factors=(
                f"Supertrend({self._st_period},{self._st_mult:.1f}) {side} flip",
                f"vol×{vol_ratio:.2f} (>{self._vol_mult:.2f})",
                f"ST line SL={st_line_now:.2f}",
                f"R:R 1:{self._rr_target:.1f} / TP2 1:{_TP2_RR:.1f}",
            ),
            # IMP-329: 주신호=Supertrend flip(여기 도달했으면 flip 확정 → 1.0) + 거래량 보조.
            # key_conditions {supertrend_flip, volume_confirm} 대응. volume_confirm 은
            # vol_mult(1.2) 정규화(임계 도달=0.5, 2×=1.0) → 보조조건 과장 없이 cond_sat≈0.75.
            # 둘 다 generic extractor 없음 → 이 emit 이 cond_sat 의 유일 소스.
            setup_conditions={
                "supertrend_flip": 1.0,
                "volume_confirm": max(0.0, min(1.0, 0.5 * vol_ratio / self._vol_mult)),
            },
        )
