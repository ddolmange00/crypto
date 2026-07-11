"""Elliott Wave 3파 진입 시그널 엔진 (PDF §3.1).

전략:
1. 15m 캔들에서 1파-2파 패턴 검출 (engine/observe/analysis/elliott.py)
2. 2파 절대규칙 통과 (P2 > P0 for long)
3. 현재가가 2파 zone 안
4. 1h 추세 일치 (EMA20 vs EMA50)
5. ADX ≥ 25 (강한 추세장)
6. RSI 다이버전스 또는 거래량 회복 (반전 강도)

진입 시 R:R:
- SL: 1파 시작점 (P0) — 절대규칙 위배 시 관점 폐기
- TP1: P1 + 1파길이 × 0.618 (3파 0.618배, 안전한 부분 익절)
- TP2: P1 + 1파길이 × 1.618 (3파 표준 1.618배 목표)
- 평균 R:R 1:2~5 (등급 A/A+ swing 적합)

trade_style="swing" — A+ 등급 시 trailing
Refs: PDF §3.1 엘리어트, 자체 정책 (memory feedback_high_return.md)
"""

from __future__ import annotations

import logging
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.divergence import (
    DIV_BEARISH_REGULAR,
    DIV_BULLISH_REGULAR,
    find_divergence,
)
from engine.observe.analysis.elliott import detect_wave_pattern
from engine.observe.analysis.indicators import adx, rsi_series
from engine.observe.analysis.technical import ema_series, wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


_MIN_BARS_15M = 100
_MIN_BARS_1H = 60
_LOOKBACK = 80
# IMP-075: 하드코딩 → resolver SSOT
_DEFAULT_ADX_MIN = 25.0
_DEFAULT_VOL_MIN_MULT = 1.0   # 평균 이상이면 충분 (분출 X)

from engine.decide.signal.threshold_resolver import resolve as _resolve_th


class ElliottWaveSignalEngine:
    """1파-2파 완성 시 3파 진입 시그널."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if len(snapshot.candles_15m) < _MIN_BARS_15M:
            return None
        if len(snapshot.candles_1h) < _MIN_BARS_1H:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        # 파동 패턴 검출
        wave = detect_wave_pattern(
            snapshot.candles_15m,
            lookback=_LOOKBACK,
            swing_left=3,
            swing_right=3,
        )
        if wave is None or not wave.absolute_rules_passed or not wave.in_wave2_zone:
            return None

        # 1h 추세 일치
        closes_1h = [c.close for c in snapshot.candles_1h]
        highs_1h = [c.high for c in snapshot.candles_1h]
        lows_1h = [c.low for c in snapshot.candles_1h]
        ema20_1h = ema_series(closes_1h, 20)[-1]
        ema50_1h = ema_series(closes_1h, 50)[-1]
        trend_bull = ema20_1h > ema50_1h
        trend_bear = ema20_1h < ema50_1h

        # IMP-075: tier × style × regime 임계
        try:
            _th = _resolve_th(snapshot.symbol, "scalp", getattr(snapshot, "regime", "neutral"), vol_state=getattr(snapshot, "vol_state", None))
            _adx_min = float(_th.get("adx_min", _DEFAULT_ADX_MIN))
            # M3 검수: 폴백 1.0 과 정상경로 정합화 — floor 0.9 (BTC neutral 1.2×0.75)
            _vol_min_mult = max(
                float(_th.get("vol_mult", _DEFAULT_VOL_MIN_MULT)) * 0.75,
                0.9,
            )
            # Elliott 은 분출 X — vol_mult 의 75%만 적용 (BTC 0.9, Major 1.05)
        except (ImportError, KeyError, ValueError, TypeError):
            _adx_min = _DEFAULT_ADX_MIN
            _vol_min_mult = _DEFAULT_VOL_MIN_MULT

        # ADX
        adx_v = adx(highs_1h, lows_1h, closes_1h, period=14)
        if adx_v is None or adx_v.adx < _adx_min:
            return None

        # 거래량 회복
        last = snapshot.candles_15m[-1]
        vols = [c.volume for c in snapshot.candles_15m[-20:] if c.volume > 0]
        if vols:
            avg_vol = sum(vols) / len(vols)
            if avg_vol > 0 and last.volume < avg_vol * _vol_min_mult:
                return None

        # 다이버전스 가산 (필수 X, 가산점)
        closes_15m = [c.close for c in snapshot.candles_15m]
        rsi_vals = rsi_series(closes_15m, 14)
        div_bonus = 0
        div_note = ""
        if rsi_vals:
            div = find_divergence(closes_15m, rsi_vals, lookback=50, swing_left=2, swing_right=2)
            if div is not None:
                if div.kind == DIV_BULLISH_REGULAR and wave.direction == "uptrend":
                    div_bonus = 6
                    div_note = "; div=bull_reg"
                elif div.kind == DIV_BEARISH_REGULAR and wave.direction == "downtrend":
                    div_bonus = 6
                    div_note = "; div=bear_reg"

        atr_v = wilder_atr(snapshot.candles_15m, 14)
        if atr_v is None or atr_v <= 0:
            return None

        # ── LONG 3파 진입 ──
        # IMP-256: 재개 방향 봉(양봉) 확인 — wave-2 미완 상태(되돌림 진행 중) 조기진입 방지.
        if wave.direction == "uptrend" and trend_bull and not analysis.block_long and last.close > last.open:
            entry = last.close
            sl = wave.wave1_start_price - atr_v * 0.3   # P0 아래 buffer
            if sl >= entry:
                return None
            tp1 = wave.wave3_target_1618   # P1 + 0.618×1파 (안전 익절)
            tp2 = wave.wave3_target_2618   # P1 + 1.618×1파 (3파 표준)
            risk = entry - sl
            if (tp1 - entry) < risk * 1.0:   # 최소 R:R 1:1
                return None
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"Elliott 3파 long; P0={wave.wave1_start_price:.2f}"
                    f"; P1={wave.wave1_end_price:.2f}; P2={wave.wave2_end_price:.2f}"
                    f"; retrace={wave.retracement_pct:.2f}{div_note}"
                ),
                analysis_score=analysis.score + 5 + div_bonus,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",
                engine_name="ElliottWave",
                entry_factors=(
                    f"1·2파 완성→3파 진입존",
                    f"2파 되돌림 {wave.retracement_pct:.1f}%",
                    f"ADX {adx_v.adx:.0f} 추세장",
                ) + ((div_note.lstrip("; "),) if div_note else ()),
            )

        # ── SHORT 3파 진입 ──
        # IMP-256: 재개 방향 봉(음봉) 확인 — wave-2 미완 조기진입 방지.
        if wave.direction == "downtrend" and trend_bear and not analysis.block_short and last.close < last.open:
            entry = last.close
            sl = wave.wave1_start_price + atr_v * 0.3
            if sl <= entry:
                return None
            tp1 = wave.wave3_target_1618
            tp2 = wave.wave3_target_2618
            risk = sl - entry
            if (entry - tp1) < risk * 1.0:
                return None
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"Elliott 3파 short; P0={wave.wave1_start_price:.2f}"
                    f"; P1={wave.wave1_end_price:.2f}; P2={wave.wave2_end_price:.2f}"
                    f"; retrace={wave.retracement_pct:.2f}{div_note}"
                ),
                analysis_score=analysis.score + 5 + div_bonus,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",
                engine_name="ElliottWave",
                entry_factors=(
                    f"1·2파 완성→3파 하락진입존",
                    f"2파 되돌림 {wave.retracement_pct:.1f}%",
                    f"ADX {adx_v.adx:.0f} 추세장",
                ) + ((div_note.lstrip("; "),) if div_note else ()),
            )

        return None
