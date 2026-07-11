"""IMP-275 — Multi-TF Confluence Swing (A-1 Pullback continuation).

매매 0건 근본대응 A (대표님 설계). 다중 팩터가 *모두 같은 방향*일 때만 발화하는
고확신 스윙 엔진. 작은 스캘프 TP 가 수수료(왕복 0.13%)에 막혀 전량 차단되던 문제
(2026-05-31)를 "적게·크게·고품질" 진입으로 해소 — SL 1.8×ATR(1h) / TP 2.5R·3.5R,
``trade_style="swing"`` 으로 태깅해 IMP-273 persona-preserve 가 geometry 를 보존한다.

발화 조건 (long; short 는 대칭)
--------------------------------
1. HTF 추세정렬: 4H EMA20>EMA50 **그리고** 1H EMA20>EMA50 (둘 다 정렬).
2. 상대강도(RS): ``snapshot.relative_strength`` 가 BTC 아웃퍼폼 + percentile≥임계
   ("주도주" 게이트). RS 미산출(None)이면 발화 보류(보수).
3. 거래량 확장: 1h RVOL = last / prev-N 평균 ≥ 임계(1.5×).
4. 눌림 존: 직전 1h 종가가 1H EMA20 의 ±tol 이내(평균회귀 눌림).
5. 트리거: 마지막 1h 종가 > 직전봉 고가 **그리고** > EMA20-1h (추세 재개).
6. 섹터강도(soft): ``snapshot.sector_strength`` 강하면 score 보너스(차단 아님 —
   유니버스 작아 순위 거침).

env
---
- CRYPTO_MTF_SWING_ENABLED            (default 0 = OFF)
- CRYPTO_MTF_SWING_RR_TARGET          (default 2.5)  TP1 = risk × this
- CRYPTO_MTF_SWING_SL_ATR_MULT        (default 1.8)  SL = entry ∓ mult × ATR(1h)
- CRYPTO_MTF_SWING_PULLBACK_TOL       (default 0.015) ±1.5% to 1H EMA20
- CRYPTO_MTF_SWING_MIN_RVOL           (default 1.5)
- CRYPTO_MTF_SWING_RS_MIN_PERCENTILE  (default 60.0)
- CRYPTO_MTF_SWING_SECTOR_MIN_PERCENTILE (default 60.0, soft 보너스 기준)

전제: cross-symbol RS 를 받으려면 ``CRYPTO_RS_ENABLED=1`` (bot.py 스캔루프 배선, IMP-274).
"""

from __future__ import annotations

import logging
from typing import Any, Optional, Sequence

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.technical import ema_series, wilder_atr
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf._common import (
    ALLOWED_SYMBOLS,
    average_volume,
    env_flag,
    env_float,
)
from trade.strategy.engines.setup_primitives import mtf_confluence_conditions
from trade.strategy.engines.trend_pullback import TradeSignal


logger = logging.getLogger(__name__)

_EMA_FAST = 20
_EMA_SLOW = 50
_ATR_PERIOD = 14
_TP2_RR = 3.5
_RVOL_LOOKBACK = 20
_MIN_BARS_1H = 51
_MIN_BARS_4H = 51

_DEFAULT_RR_TARGET = 2.5
_DEFAULT_SL_ATR_MULT = 1.8
_DEFAULT_PULLBACK_TOL = 0.015
_DEFAULT_MIN_RVOL = 1.5
_DEFAULT_RS_MIN_PCT = 60.0
_DEFAULT_SECTOR_MIN_PCT = 60.0
_SECTOR_SCORE_BONUS = 5


class MTFConfluenceSwingSignal:
    """High-conviction multi-factor swing entry (A-1 pullback continuation)."""

    def __init__(
        self,
        *,
        rr_target: Optional[float] = None,
        sl_atr_mult: Optional[float] = None,
        pullback_tol: Optional[float] = None,
        min_rvol: Optional[float] = None,
        rs_min_percentile: Optional[float] = None,
        sector_min_percentile: Optional[float] = None,
    ) -> None:
        self._rr_target = (
            rr_target if rr_target is not None and rr_target > 0
            else env_float("CRYPTO_MTF_SWING_RR_TARGET", _DEFAULT_RR_TARGET)
        )
        self._sl_atr_mult = (
            sl_atr_mult if sl_atr_mult is not None and sl_atr_mult > 0
            else env_float("CRYPTO_MTF_SWING_SL_ATR_MULT", _DEFAULT_SL_ATR_MULT)
        )
        self._pullback_tol = (
            pullback_tol if pullback_tol is not None and pullback_tol > 0
            else env_float("CRYPTO_MTF_SWING_PULLBACK_TOL", _DEFAULT_PULLBACK_TOL)
        )
        self._min_rvol = (
            min_rvol if min_rvol is not None and min_rvol > 0
            else env_float("CRYPTO_MTF_SWING_MIN_RVOL", _DEFAULT_MIN_RVOL)
        )
        self._rs_min_pct = (
            rs_min_percentile if rs_min_percentile is not None
            else env_float("CRYPTO_MTF_SWING_RS_MIN_PERCENTILE", _DEFAULT_RS_MIN_PCT)
        )
        self._sector_min_pct = (
            sector_min_percentile if sector_min_percentile is not None
            else env_float("CRYPTO_MTF_SWING_SECTOR_MIN_PERCENTILE", _DEFAULT_SECTOR_MIN_PCT)
        )

    # ------------------------------------------------------------------

    def _rs_confirms(self, rs: Any, is_long: bool) -> bool:
        """RS 게이트. None(미산출) → False(보류). long=주도주 / short=약세."""
        if rs is None:
            return False
        try:
            outperforms = bool(getattr(rs, "outperforms_btc"))
            pct = float(getattr(rs, "percentile"))
        except (AttributeError, TypeError, ValueError):
            return False
        if is_long:
            return outperforms and pct >= self._rs_min_pct
        # short: BTC 언더퍼폼 + 하위 백분위
        return (not outperforms) and pct <= (100.0 - self._rs_min_pct)

    def _sector_bonus(self, sector: Any, is_long: bool) -> int:
        """섹터강도 soft 보너스 (long=강섹터 / short=약섹터)."""
        if sector is None:
            return 0
        try:
            pct = float(getattr(sector, "percentile"))
        except (AttributeError, TypeError, ValueError):
            return 0
        if is_long and pct >= self._sector_min_pct:
            return _SECTOR_SCORE_BONUS
        if (not is_long) and pct <= (100.0 - self._sector_min_pct):
            return _SECTOR_SCORE_BONUS
        return 0

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not env_flag("CRYPTO_MTF_SWING_ENABLED", default=False):
            return None
        if snapshot.symbol not in ALLOWED_SYMBOLS:
            return None

        candles_1h: Sequence[Candle] = snapshot.candles_1h or ()
        candles_4h: Sequence[Candle] = snapshot.candles_4h or ()
        if len(candles_1h) < _MIN_BARS_1H or len(candles_4h) < _MIN_BARS_4H:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        closes_1h = [c.close for c in candles_1h]
        closes_4h = [c.close for c in candles_4h]
        ema20_1h = ema_series(closes_1h, _EMA_FAST)[-1]
        ema50_1h = ema_series(closes_1h, _EMA_SLOW)[-1]
        ema20_4h = ema_series(closes_4h, _EMA_FAST)[-1]
        ema50_4h = ema_series(closes_4h, _EMA_SLOW)[-1]
        if ema20_1h <= 0:
            return None

        # IMP-276 관측 (행동 무관): 어느 게이트에서 막히는지 1줄 로깅 → A 튜닝 가시성.
        def _rej(reason: str) -> None:
            if env_flag("CRYPTO_MTF_SWING_OBSERVE", default=True):
                logger.info("[MTF-Swing-observe] %s skip — %s", snapshot.symbol, reason)
            return None

        htf_bull = (ema20_4h > ema50_4h) and (ema20_1h > ema50_1h)
        htf_bear = (ema20_4h < ema50_4h) and (ema20_1h < ema50_1h)
        if not (htf_bull or htf_bear):
            return _rej("htf_misalign (4H/1H EMA20·50 불일치)")

        last = candles_1h[-1]
        prev = candles_1h[-2]

        # 눌림 존: 직전봉 종가가 1H EMA20 ±tol 이내
        proximity = abs(prev.close - ema20_1h) / ema20_1h
        if proximity > self._pullback_tol:
            return _rej(f"no_pullback (prox {proximity * 100:.2f}% > {self._pullback_tol * 100:.1f}%)")

        # RVOL 게이트
        volumes_1h = [float(getattr(c, "volume", 0.0)) for c in candles_1h]
        avg_vol = average_volume(volumes_1h, _RVOL_LOOKBACK)
        if avg_vol is None or avg_vol <= 0:
            return _rej("rvol_unavailable")
        rvol = volumes_1h[-1] / avg_vol
        if rvol < self._min_rvol:
            return _rej(f"low_rvol ({rvol:.2f} < {self._min_rvol:.2f})")

        # 방향 + 트리거 + RS 게이트
        if htf_bull and not analysis.block_long:
            if not (last.close > prev.high and last.close > ema20_1h):
                return _rej("no_trigger (롱 재개 미발생)")
            if not self._rs_confirms(snapshot.relative_strength, is_long=True):
                _rs_pct = getattr(snapshot.relative_strength, "percentile", None)
                return _rej(f"rs_fail_long (주도주 미달, pct={_rs_pct})")
            side = "long"
        elif htf_bear and not analysis.block_short:
            if not (last.close < prev.low and last.close < ema20_1h):
                return _rej("no_trigger (숏 재개 미발생)")
            if not self._rs_confirms(snapshot.relative_strength, is_long=False):
                _rs_pct = getattr(snapshot.relative_strength, "percentile", None)
                return _rej(f"rs_fail_short (약세 미달, pct={_rs_pct})")
            side = "short"
        else:
            return _rej("htf_dir_blocked (analysis veto)")

        atr_value = wilder_atr(candles_1h, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None
        entry = last.close
        if entry <= 0:
            return None

        sl_dist = self._sl_atr_mult * atr_value
        if side == "long":
            stop_loss = entry - sl_dist
            risk = entry - stop_loss
            if risk <= 0:
                return None
            tp1 = entry + self._rr_target * risk
            tp2 = entry + _TP2_RR * risk
            if not (stop_loss < entry < tp1 <= tp2):
                return None
        else:
            stop_loss = entry + sl_dist
            risk = stop_loss - entry
            if risk <= 0:
                return None
            tp1 = entry - self._rr_target * risk
            tp2 = entry - _TP2_RR * risk
            if not (stop_loss > entry > tp1 >= tp2):
                return None

        is_long = side == "long"
        sector_bonus = self._sector_bonus(snapshot.sector_strength, is_long)
        score = min(100, max(int(analysis.score), 72) + sector_bonus)

        rs_pct = getattr(snapshot.relative_strength, "percentile", None)
        rs_txt = f"RS pct={rs_pct:.0f}" if rs_pct is not None else "RS n/a"
        sector_info = snapshot.sector_strength
        sector_txt = (
            f"sector {getattr(sector_info, 'sector', '?')} pct={getattr(sector_info, 'percentile', 0):.0f}"
            if sector_info is not None else "sector n/a"
        )
        reason = (
            f"MTF-Swing {side}: 4H+1H EMA{_EMA_FAST}{'>' if is_long else '<'}EMA{_EMA_SLOW} 정렬, "
            f"1H EMA{_EMA_FAST} 눌림({proximity * 100:.2f}%), RVOL {rvol:.2f}×, {rs_txt}, "
            f"트리거 재개; analysis={analysis.verdict}"
        )

        # 결정-증거 품질(measurement): 트리거봉 정확 conditions emit → conviction/attribution 이
        # generic DEFAULT 아닌 real edge(눌림타이트·RVOL확장·RS주도)로 strength 측정 (3-key, 게이트 임계 앵커).
        _setup_cond = mtf_confluence_conditions(
            proximity=proximity, pullback_tol=self._pullback_tol,
            rvol=rvol, min_rvol=self._min_rvol,
            rs_pct=rs_pct, rs_min_pct=self._rs_min_pct, side=side,
        )

        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=tp1,
            take_profit_2=tp2,
            reason=reason,
            analysis_score=score,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="swing",
            engine_name="MTFConfluenceSwing",
            setup_conditions=_setup_cond,
            entry_factors=(
                f"4H+1H EMA 정배열 ({'bull' if is_long else 'bear'})",
                f"1H EMA{_EMA_FAST} 눌림 {proximity * 100:.2f}%",
                f"RVOL {rvol:.2f}×",
                rs_txt,
                sector_txt,
                f"SL {self._sl_atr_mult:.1f}×ATR / R:R 1:{self._rr_target:.1f} / TP2 1:{_TP2_RR:.1f}",
            ),
        )


__all__ = ("MTFConfluenceSwingSignal",)
