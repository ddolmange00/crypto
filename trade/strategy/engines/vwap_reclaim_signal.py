"""VWAP Reclaim / Rejection 시그널 엔진.

전략:
1. 15m 세션 VWAP 계산
2. 직전 봉이 VWAP 아래(or 위) → 현재 봉이 VWAP 위(or 아래) 돌파 → reclaim/rejection
3. 1h 추세 일치 필수 (역방향 진입 차단)
4. ADX ≥ 25 (방향성, IMP-252: trend-strength floor — resolver adx_min 보다 우선)
5. 거래량 평균 1.2배

(평균회귀 2σ 모드는 _ADX_MEAN_REVERT_MAX=0.0 게이트로 도달 불가 死코드였음 →
 IMP-252 에서 제거. 본 엔진은 추세장 reclaim/rejection 전용.)

SL: 1.0×ATR
TP1: 1.5R
TP2: 2σ 반대편 또는 2.5R (max)

trade_style="scalp" — 단기 진입
Refs: #79 VWAP Reclaim/Rejection
"""

from __future__ import annotations

import logging
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.indicators import adx
from engine.observe.analysis.technical import ema_series, wilder_atr
from engine.observe.analysis.vwap import compute_vwap
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


_MIN_BARS_15M = 60
_MIN_BARS_1H = 50
# IMP-075 (2026-05-24): _VOL_MULT, _ADX_TREND_MIN 하드코딩 → resolver SSOT.
_DEFAULT_VOL_MULT = 1.5         # 이전 하드코딩
_DEFAULT_ADX_TREND_MIN = 25.0   # 이전 하드코딩
# IMP-252: _ADX_MEAN_REVERT_MAX(=0.0) 상수 제거 — 평균회귀(2σ) 블록이 도달 불가 死코드여서 함께 제거.

from engine.decide.signal.threshold_resolver import resolve as _resolve_th


class VWAPReclaimSignalEngine:
    """VWAP 돌파 + 평균회귀 시그널."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if len(snapshot.candles_15m) < _MIN_BARS_15M:
            return None
        if len(snapshot.candles_1h) < _MIN_BARS_1H:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        # VWAP 계산 (직전 봉 = -2, 현재 봉 = -1)
        vwap_prev = compute_vwap(snapshot.candles_15m[:-1])
        vwap_curr = compute_vwap(snapshot.candles_15m)
        if vwap_prev is None or vwap_curr is None:
            return None

        last = snapshot.candles_15m[-1]
        prev = snapshot.candles_15m[-2]

        # 1h 추세
        closes_1h = [c.close for c in snapshot.candles_1h]
        highs_1h = [c.high for c in snapshot.candles_1h]
        lows_1h = [c.low for c in snapshot.candles_1h]
        ema20_1h = ema_series(closes_1h, 20)[-1]
        ema50_1h = ema_series(closes_1h, 50)[-1]
        trend_bull = ema20_1h > ema50_1h
        trend_bear = ema20_1h < ema50_1h

        # IMP-075: tier × style × regime 기반 동적 임계.
        try:
            _th = _resolve_th(snapshot.symbol, "scalp", getattr(snapshot, "regime", "neutral"), vol_state=getattr(snapshot, "vol_state", None))
            _vol_mult = float(_th.get("vol_mult", _DEFAULT_VOL_MULT))
            # ADX trend min: resolver adx_min 사용 (BTC 18, Major 20 등)
            # 기존 25는 너무 까다로워 진입 빈도 적음 → tier 별로 완화.
            # H1 검수: VWAP 추세장 판정은 ADX≥25 보수 유지 (resolver tier-aware
            # adx_min 18~25 은 일반 entry용. 추세 강도 판정엔 25 floor).
            _adx_min = max(
                float(_th.get("adx_min", _DEFAULT_ADX_TREND_MIN)),
                _DEFAULT_ADX_TREND_MIN,
            )
        except (ImportError, KeyError, ValueError, TypeError):
            _vol_mult = _DEFAULT_VOL_MULT
            _adx_min = _DEFAULT_ADX_TREND_MIN

        # 거래량
        vols = [c.volume for c in snapshot.candles_15m[-20:] if c.volume > 0]
        if vols:
            avg_vol = sum(vols) / len(vols)
            if avg_vol > 0 and last.volume < avg_vol * _vol_mult:
                return None

        adx_v = adx(highs_1h, lows_1h, closes_1h, period=14)
        if adx_v is None:
            return None

        atr_v = wilder_atr(snapshot.candles_15m, 14)
        if atr_v is None or atr_v <= 0:
            return None

        entry = last.close

        # ── 추세장 reclaim/rejection ─────────────────────────────────
        if adx_v.adx >= _adx_min:
            # LONG reclaim: 직전 close < VWAP, 현재 close > VWAP, 1h bull
            if (
                prev.close < vwap_prev.vwap
                and last.close > vwap_curr.vwap
                and trend_bull
                and not analysis.block_long
                and adx_v.plus_di > adx_v.minus_di
            ):
                sl = entry - 1.0 * atr_v
                risk = entry - sl
                if risk <= 0:
                    return None
                tp1 = entry + 1.5 * risk
                tp2 = max(vwap_curr.upper_2sigma, entry + 2.5 * risk)
                return TradeSignal(
                    symbol=snapshot.symbol,
                    side="long",
                    entry_price=entry,
                    stop_loss=sl,
                    take_profit_1=tp1,
                    take_profit_2=tp2,
                    reason=(
                        f"VWAP reclaim long; VWAP={vwap_curr.vwap:.2f}"
                        f"; ADX {adx_v.adx:.0f}; analysis={analysis.verdict}"
                    ),
                    analysis_score=analysis.score + 2,
                    analysis_verdict=analysis.verdict,
                    analysis_reasons=analysis.reasons,
                    trade_style="scalp",
                    engine_name="VWAPReclaim",
                    entry_factors=(
                        f"VWAP({vwap_curr.vwap:.2f}) 상향 돌파",
                        f"ADX {adx_v.adx:.0f} 추세장",
                        f"1h 상승추세 일치",
                    ),
                )
            # SHORT rejection
            if (
                prev.close > vwap_prev.vwap
                and last.close < vwap_curr.vwap
                and trend_bear
                and not analysis.block_short
                and adx_v.minus_di > adx_v.plus_di
            ):
                sl = entry + 1.0 * atr_v
                risk = sl - entry
                if risk <= 0:
                    return None
                tp1 = entry - 1.5 * risk
                tp2 = min(vwap_curr.lower_2sigma, entry - 2.5 * risk)
                return TradeSignal(
                    symbol=snapshot.symbol,
                    side="short",
                    entry_price=entry,
                    stop_loss=sl,
                    take_profit_1=tp1,
                    take_profit_2=tp2,
                    reason=(
                        f"VWAP rejection short; VWAP={vwap_curr.vwap:.2f}"
                        f"; ADX {adx_v.adx:.0f}; analysis={analysis.verdict}"
                    ),
                    analysis_score=analysis.score + 2,
                    analysis_verdict=analysis.verdict,
                    analysis_reasons=analysis.reasons,
                    trade_style="scalp",
                    engine_name="VWAPReclaim",
                    entry_factors=(
                        f"VWAP({vwap_curr.vwap:.2f}) 하향 이탈",
                        f"ADX {adx_v.adx:.0f} 추세장",
                        f"1h 하락추세 일치",
                    ),
                )

        # IMP-252: 평균회귀(2σ) 블록 제거 — `_ADX_MEAN_REVERT_MAX=0.0` 게이트(ADX≥0 이라 사실상
        # 항상 거짓)로 도달 불가했던 死코드(§0-C 위반). 백테 WR 28% 노이즈로 의도적 비활성이었으나
        # unreachable 상태로 방치되어 제거. 본 엔진은 추세장 reclaim/rejection 전용.
        return None
