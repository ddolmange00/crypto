"""IMP-B2 (2026-05-25) — ALMA + Stochastic 1m scalp signal.

리포트 §3.1 (3번 권장 조합):
    "ALMA + Stochastic — ALMA선 돌파와 Stochastic 교차를 이용해 진입하고,
     Stochastic이 극단 영역에 도달하면 청산"

기존 ``Scalp1mSignalEngine`` (EMA9/21 cross) 와 독립 엔진. EMA 보다 lag 적은
ALMA 로 1m 노이즈 false-positive 감소를 목표.

진입 조건 (Bull):
    1. ``analyze_snapshot()`` long 미차단
    2. 직전 봉 close ≤ ALMA, 현재 봉 close > ALMA (ALMA breakout)
    3. Stochastic %K 직전 ≤ %D 직전, 현재 %K > %D (golden cross)
    4. 현재 %K < 80 (과매수 회피)
    5. 거래량(현재봉) ≥ vol_mult × prev-5 평균
Bear: mirror.

ATR(14) SL + R:R 1:1.5 / TP2 1:2.5 (Scalp1m 와 동일 구조).

trade_style="scalp", engine_name="Scalp1mAlma".

Environment variables:
    CRYPTO_ALMA_STOCH_ENABLED      (default 0)   ON/OFF
    CRYPTO_ALMA_WINDOW             (default 9)
    CRYPTO_ALMA_OFFSET             (default 0.85)
    CRYPTO_ALMA_SIGMA              (default 6.0)
    CRYPTO_ALMA_STOCH_PERIOD       (default 14)
    CRYPTO_ALMA_STOCH_VOL_MULT     (default 1.5)
    CRYPTO_ALMA_STOCH_RR_TARGET    (default 1.5)
"""
from __future__ import annotations

import logging
import os
from typing import Optional, Sequence

from trade.observe.analysis.confluence import analyze_snapshot
from trade.observe.analysis.indicators import stochastic_series
from trade.observe.analysis.technical import alma_series, wilder_atr
from trade.observe.analysis.volatility import apply_sltp_multiplier
from trade.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf._common import (
    ALLOWED_SYMBOLS,
    average_volume,
    env_flag,
    env_float,
    env_int,
    htf_trend_bias,
    lowtf_htf_align_enabled,
)
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)

_DEFAULT_WINDOW = 9
_DEFAULT_OFFSET = 0.85
_DEFAULT_SIGMA = 6.0
_DEFAULT_STOCH_PERIOD = 14
_DEFAULT_VOL_MULT = 1.5
_DEFAULT_RR_TARGET = 1.5
_ATR_PERIOD = 14
_ATR_SL_MULT = 1.0
_TP2_RR = 2.5
_VOL_LOOKBACK = 5
_STOCH_HIGH = 80.0
_STOCH_LOW = 20.0


def is_enabled() -> bool:
    # 폐기(2026-07-13 대표님 승인): 게이트 진단 EV_mgmt −1.12R(우리 관리 후에도 net-neg). 1m ALMA 돌파는
    # fee 후 방향 edge 없음(수리불가). default OFF=cull. env=1 로 재활성(가역).
    raw = os.getenv("CRYPTO_ALMA_STOCH_ENABLED", "0")
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _alma_offset() -> float:
    raw = os.getenv("CRYPTO_ALMA_OFFSET")
    if raw is None or raw.strip() == "":
        return _DEFAULT_OFFSET
    try:
        v = float(raw)
        return v if 0.0 <= v <= 1.0 else _DEFAULT_OFFSET
    except (TypeError, ValueError):
        return _DEFAULT_OFFSET


class Scalp1mAlmaSignalEngine:
    """ALMA breakout + Stoch %K/%D cross 1m scalp."""

    def __init__(
        self,
        *,
        window: Optional[int] = None,
        offset: Optional[float] = None,
        sigma: Optional[float] = None,
        stoch_period: Optional[int] = None,
        vol_mult: Optional[float] = None,
        rr_target: Optional[float] = None,
    ) -> None:
        self._window = window or env_int("CRYPTO_ALMA_WINDOW", _DEFAULT_WINDOW)
        self._offset = offset if offset is not None else _alma_offset()
        self._sigma = sigma or env_float("CRYPTO_ALMA_SIGMA", _DEFAULT_SIGMA)
        self._stoch_period = stoch_period or env_int(
            "CRYPTO_ALMA_STOCH_PERIOD", _DEFAULT_STOCH_PERIOD,
        )
        self._vol_mult = vol_mult or env_float(
            "CRYPTO_ALMA_STOCH_VOL_MULT", _DEFAULT_VOL_MULT,
        )
        self._rr_target = rr_target or env_float(
            "CRYPTO_ALMA_STOCH_RR_TARGET", _DEFAULT_RR_TARGET,
        )
        self._min_bars = max(self._window, self._stoch_period) + _ATR_PERIOD + 10

    def _select_candles(self, snapshot: MarketSnapshot) -> Sequence[Candle]:
        if snapshot.candles_1m:
            return snapshot.candles_1m
        return snapshot.candles_15m

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not is_enabled():
            return None
        if snapshot.symbol not in ALLOWED_SYMBOLS:
            return None
        candles = list(self._select_candles(snapshot))
        if len(candles) < self._min_bars:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        closes = [c.close for c in candles]
        highs = [c.high for c in candles]
        lows = [c.low for c in candles]
        volumes = [c.volume for c in candles]

        alma_vals = alma_series(
            closes,
            window=self._window,
            offset=self._offset,
            sigma=self._sigma,
        )
        if len(alma_vals) < 2:
            return None

        # ALMA breakout: close cross ALMA last bar.
        # ALMA series 마지막 = closes 마지막에 대응. ALMA_prev = alma_vals[-2] (closes[-2] 기준).
        alma_curr = alma_vals[-1]
        alma_prev = alma_vals[-2]
        close_prev = closes[-2]
        close_curr = closes[-1]

        bull_breakout = close_prev <= alma_prev and close_curr > alma_curr
        bear_breakout = close_prev >= alma_prev and close_curr < alma_curr
        if not (bull_breakout or bear_breakout):
            return None
        side = "long" if bull_breakout else "short"
        if side == "long" and analysis.block_long:
            return None
        if side == "short" and analysis.block_short:
            return None

        # RC-1 (진단 2026-07-06): 1h 추세 역행 저TF 진입 차단(Scalp1m 과 동일 게이트).
        # htf_bias None(1h 불충분/flat)=fail-open. 라이브에선 1h EMA20/50 정렬만 통과.
        if lowtf_htf_align_enabled():
            htf_bias = htf_trend_bias(snapshot.candles_1h)
            if htf_bias is not None and side != htf_bias:
                return None

        # Stochastic %K/%D cross 확인 (3,3 smoothing 기본)
        stoch_vals = stochastic_series(highs, lows, closes, self._stoch_period, 3, 3)
        if len(stoch_vals) < 2:
            return None
        s_prev, s_curr = stoch_vals[-2], stoch_vals[-1]
        if side == "long":
            # %K cross above %D + not overbought.
            stoch_ok = (
                s_prev.k_fast <= s_prev.d_fast
                and s_curr.k_fast > s_curr.d_fast
                and s_curr.k_fast < _STOCH_HIGH
            )
        else:
            stoch_ok = (
                s_prev.k_fast >= s_prev.d_fast
                and s_curr.k_fast < s_curr.d_fast
                and s_curr.k_fast > _STOCH_LOW
            )
        if not stoch_ok:
            return None

        avg_vol = average_volume(volumes, _VOL_LOOKBACK)
        if avg_vol is None or avg_vol <= 0:
            return None
        if volumes[-1] < self._vol_mult * avg_vol:
            return None

        atr_val = wilder_atr(candles, _ATR_PERIOD)
        if atr_val is None or atr_val <= 0:
            return None

        entry = close_curr
        if entry <= 0:
            return None
        if side == "long":
            stop_loss = entry - _ATR_SL_MULT * atr_val
            risk = entry - stop_loss
            if risk <= 0:
                return None
            tp1 = entry + self._rr_target * risk
            tp2 = entry + _TP2_RR * risk
            if not (stop_loss < entry < tp1 <= tp2):
                return None
        else:
            stop_loss = entry + _ATR_SL_MULT * atr_val
            risk = stop_loss - entry
            if risk <= 0:
                return None
            tp1 = entry - self._rr_target * risk
            tp2 = entry - _TP2_RR * risk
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

        vol_ratio = volumes[-1] / avg_vol
        reason = (
            f"Scalp1mAlma {side}: ALMA({self._window},{self._offset:.2f}) "
            f"breakout {close_prev:.4f}→{close_curr:.4f}, "
            f"Stoch %K/%D cross ({s_curr.k_fast:.0f}/{s_curr.d_fast:.0f}), "
            f"vol×{vol_ratio:.2f}; analysis={analysis.verdict}"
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
            engine_name="Scalp1mAlma",
            entry_factors=(
                f"ALMA({self._window},{self._offset:.2f}) breakout",
                f"Stoch %K={s_curr.k_fast:.0f} %D={s_curr.d_fast:.0f}",
                f"vol×{vol_ratio:.2f} (>{self._vol_mult:.2f})",
                f"R:R 1:{self._rr_target:.1f} / TP2 1:{_TP2_RR:.1f}",
            ),
            # IMP-329: 자기 측정봉(1m, 직전 5봉) volume_surge 강도 emit (Scalp1m 과 동일 form).
            # setup_quality 가 generic 15m 측정봉 대신 이 값 우선 → cond_sat 측정봉 불일치 해소.
            # 신호 조건 vol_ratio ≥ vol_mult(1.5) → emit ≥ 0.5 → cond_min 0.5 통과.
            setup_conditions={"volume_surge": max(0.0, min(1.0, vol_ratio - 1.0))},
        )


__all__ = ("Scalp1mAlmaSignalEngine", "is_enabled")
