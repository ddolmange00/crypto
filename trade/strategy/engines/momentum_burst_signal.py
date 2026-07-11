"""MACD + Stochastic 모멘텀 폭발 시그널 엔진.

전략 (PDF §2.4 + §2.6 결합):
1. 1h 추세 방향 일치 (EMA20 vs EMA50)
2. MACD 히스토그램 0선 상향(롱)/하향(숏) 돌파
3. Stochastic %K가 %D 상향(롱)/하향(숏) 교차, 둘 다 중립영역(20~80)
4. 거래량 평균 1.3배 이상 (모멘텀 분출)
5. ADX ≥20 (방향성 확인)
6. Confluence 차단 통과

R:R 1:2 — 짧고 강한 모멘텀 캐치. trade_style=scalp.
Refs: PDF §2.4 MACD, §2.6 Stochastic, #43~51 intraday momentum
"""

from __future__ import annotations

import logging
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.indicators import adx, macd_series, stochastic_series
from engine.observe.analysis.technical import ema_series, wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


_MIN_BARS_15M = 100
_MIN_BARS_1H = 60
# IMP-075: 하드코딩 → resolver SSOT
_DEFAULT_VOL_MULT = 1.3
_DEFAULT_ADX_MIN = 20.0
_STOCH_OVERBOUGHT = 80.0
_STOCH_OVERSOLD = 20.0
# L2 (진단 2026-07-06): scalp fee floor + resolver TP SSOT (TrendPullback 동일 값).
_MIN_SCALP_TP_FACTOR = 0.003          # 왕복 수수료(0.04%×2)×3 + 여유 ≈ 0.3%
_DEFAULT_SL_MULT = 1.20               # resolver 실패 시 scalp 폴백(btc.scalp SSOT)
_DEFAULT_TP1_MULT = 1.30
_DEFAULT_TP2_MULT = 2.50

from engine.decide.signal.threshold_resolver import resolve as _resolve_th


class MomentumBurstSignalEngine:
    """MACD 0선 돌파 + Stoch 교차 + 거래량 폭발 단기 시그널."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if len(snapshot.candles_15m) < _MIN_BARS_15M:
            return None
        if len(snapshot.candles_1h) < _MIN_BARS_1H:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        # 1h 추세
        closes_1h = [c.close for c in snapshot.candles_1h]
        ema20_1h = ema_series(closes_1h, 20)[-1]
        ema50_1h = ema_series(closes_1h, 50)[-1]
        trend_bull = ema20_1h > ema50_1h
        trend_bear = ema20_1h < ema50_1h

        # 15m MACD/Stoch
        closes_15m = [c.close for c in snapshot.candles_15m]
        highs_15m = [c.high for c in snapshot.candles_15m]
        lows_15m = [c.low for c in snapshot.candles_15m]

        macd_vals = macd_series(closes_15m, 12, 26, 9)
        if len(macd_vals) < 2:
            return None
        macd_prev, macd_curr = macd_vals[-2], macd_vals[-1]
        # 히스토그램 0선 상향 돌파: prev<0, curr>0
        macd_bull_cross = macd_prev.hist < 0 < macd_curr.hist
        macd_bear_cross = macd_prev.hist > 0 > macd_curr.hist

        stoch_vals = stochastic_series(highs_15m, lows_15m, closes_15m, 14, 3, 3)
        if len(stoch_vals) < 2:
            return None
        stoch_prev, stoch_curr = stoch_vals[-2], stoch_vals[-1]
        # %K가 %D 상향 돌파: prev k<d, curr k>d
        stoch_bull_cross = stoch_prev.k_fast < stoch_prev.d_fast and stoch_curr.k_fast > stoch_curr.d_fast
        stoch_bear_cross = stoch_prev.k_fast > stoch_prev.d_fast and stoch_curr.k_fast < stoch_curr.d_fast
        # 과매수/과매도 영역 회피 (이미 너무 갔으면 X)
        stoch_in_neutral = _STOCH_OVERSOLD <= stoch_curr.k_fast <= _STOCH_OVERBOUGHT  # IMP-256: long/short 동일식 → 단일화

        # IMP-075: tier × style × regime 임계
        try:
            _th = _resolve_th(snapshot.symbol, "scalp", getattr(snapshot, "regime", "neutral"), vol_state=getattr(snapshot, "vol_state", None))
            _vol_mult = float(_th.get("vol_mult", _DEFAULT_VOL_MULT))
            # H1 검수: MomentumBurst 의 ADX 는 분출 강도 판정 → 20 floor.
            _adx_min = max(
                float(_th.get("adx_min", _DEFAULT_ADX_MIN)),
                _DEFAULT_ADX_MIN,
            )
            # L2 (진단 2026-07-06): TP 도 resolver SSOT (기존 하드코딩 RR 1:1 → config-governed RR).
            _sl_mult = float(_th.get("atr_sl_mult", _DEFAULT_SL_MULT))
            _tp1_mult = float(_th.get("atr_tp1_mult", _DEFAULT_TP1_MULT))
            _tp2_mult = float(_th.get("atr_tp2_mult", _DEFAULT_TP2_MULT))
        except (ImportError, KeyError, ValueError, TypeError):
            _vol_mult = _DEFAULT_VOL_MULT
            _adx_min = _DEFAULT_ADX_MIN
            _sl_mult, _tp1_mult, _tp2_mult = _DEFAULT_SL_MULT, _DEFAULT_TP1_MULT, _DEFAULT_TP2_MULT
        # RR 비율 (reward:risk) = tp_mult/sl_mult — **무차원**이라 엔진 자체 risk 에 곱하면 그 비율의
        # reward:risk 를 준다. MomentumBurst 는 SL=1.5×ATR(분출 생존 위해 의도적으로 resolver
        # sl_mult 보다 넓음) → TP=1.5ATR×rr 로 reward:실risk=rr 유지(rr1≥1=breakeven≤50%, RR 1:1 탈피).
        # ⚠️ latent(§3-J, 2-lens T5): 비율 분모(_sl_mult)≠실 SL(1.5ATR) — YAML tp_mult 재튜닝 시
        # MomentumBurst 의 실 RR 도 함께 이동함을 인지(Stage-2 실측 확정 대상). rr1≥1=YAML 감사 보장.
        _rr1 = _tp1_mult / max(_sl_mult, 0.01)
        _rr2 = _tp2_mult / max(_sl_mult, 0.01)

        # 거래량 확인
        last = snapshot.candles_15m[-1]
        vols = [c.volume for c in snapshot.candles_15m[-20:] if c.volume > 0]
        if vols:
            avg_vol = sum(vols) / len(vols)
            if avg_vol > 0 and last.volume < avg_vol * _vol_mult:
                return None

        # ADX 방향성 확인
        adx_v = adx(highs_15m, lows_15m, closes_15m, period=14)
        if adx_v is None or adx_v.adx < _adx_min:
            return None

        atr_v = wilder_atr(snapshot.candles_15m, 14)
        if atr_v is None or atr_v <= 0:
            return None

        # ── LONG ──
        if (
            trend_bull
            and macd_bull_cross
            and stoch_bull_cross
            and stoch_in_neutral
            and adx_v.plus_di > adx_v.minus_di
            and not analysis.block_long
        ):
            entry = last.close
            sl = entry - 1.5 * atr_v
            if sl >= entry:
                return None
            risk = entry - sl
            # L2 (진단 2026-07-06): config-governed RR(resolver) + fee floor
            # (기존 RR 1:1 breakeven 50%·fee floor 부재 → 저-WR 추세 -EV 봉합).
            min_tp = entry * _MIN_SCALP_TP_FACTOR
            tp1 = max(entry + risk * _rr1, entry + min_tp)
            tp2 = max(entry + risk * _rr2, entry + min_tp * 2)
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"Momentum burst long; MACD hist {macd_prev.hist:.2f}→{macd_curr.hist:.2f}"
                    f"; Stoch %K {stoch_curr.k_fast:.0f}; ADX {adx_v.adx:.0f}"
                    f"; analysis={analysis.verdict}"
                ),
                analysis_score=analysis.score + 4,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",   # 짧은 모멘텀 → B 등급이면 TP1 단일 청산
                engine_name="MomentumBurst",
                entry_factors=(
                    f"MACD 0선 상향 돌파",
                    f"Stoch %K {stoch_curr.k_fast:.0f} 상향교차",
                    f"ADX {adx_v.adx:.0f} 방향성",
                ),
            )

        # ── SHORT ──
        if (
            trend_bear
            and macd_bear_cross
            and stoch_bear_cross
            and stoch_in_neutral
            and adx_v.minus_di > adx_v.plus_di
            and not analysis.block_short
        ):
            entry = last.close
            sl = entry + 1.5 * atr_v
            if sl <= entry:
                return None
            risk = sl - entry
            # L2 (진단 2026-07-06): config-governed RR + fee floor (long 대칭).
            min_tp = entry * _MIN_SCALP_TP_FACTOR
            tp1 = min(entry - risk * _rr1, entry - min_tp)
            tp2 = min(entry - risk * _rr2, entry - min_tp * 2)
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"Momentum burst short; MACD hist {macd_prev.hist:.2f}→{macd_curr.hist:.2f}"
                    f"; Stoch %K {stoch_curr.k_fast:.0f}; ADX {adx_v.adx:.0f}"
                    f"; analysis={analysis.verdict}"
                ),
                analysis_score=analysis.score + 4,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="MomentumBurst",
                entry_factors=(
                    f"MACD 0선 하향 이탈",
                    f"Stoch %K {stoch_curr.k_fast:.0f} 하향교차",
                    f"ADX {adx_v.adx:.0f} 방향성",
                ),
            )

        return None
