"""Fibonacci Pullback Signal Engine.

전략:
1. 1h 추세 방향 확인 (EMA20 > EMA50 → uptrend, < → downtrend)
2. 15m 캔들에서 최근 60봉 swing high/low 자동 검출
3. 추세와 일치 + 현재가가 0.5~0.618 골든 포켓 안 (±0.5% tolerance)
4. 거래량 1.0배 이상 (분출 X, 그러나 사그라들지 않을 것)
5. Confluence 차단 통과 (block_long/block_short)

Risk/Reward:
- Long: SL = 0.786 fib 레벨 (좁은 SL), TP1 = 1.0 (직전 HH), TP2 = 1.618 확장
- Short: SL = 0.786 fib (역방향), TP1 = 1.0 (직전 LL), TP2 = 1.618 확장
- 평균 R:R 1:2~3 (등급 A 진입에 적합)

Refs: PDF §3.3 피보나치, 자체 정책 (memory feedback_high_return.md)
"""

from __future__ import annotations

import logging
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.fibonacci import detect_fib_levels
from engine.observe.analysis.indicators import adx
from engine.observe.analysis.technical import ema_series, wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from engine.decide.signal.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


_MIN_BARS_15M = 80    # swing 검출용
_MIN_BARS_1H = 50
_LOOKBACK = 60
_VOL_MIN_MULT = 1.2     # 평균 120% 이상 (반전 강도 확인)
_ADX_MIN = 25.0         # 추세장에서만 피보 진입 (횡보 진입 차단)
_REVERSAL_REQUIRED = True   # 진입봉이 추세 방향 캔들이어야 함 (롱=양봉)


class FibonacciPullbackSignalEngine:
    """0.5~0.618 골든 포켓 진입 시그널."""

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

        # 피보 레벨
        fib = detect_fib_levels(
            snapshot.candles_15m,
            lookback=_LOOKBACK,
            swing_left=3,
            swing_right=3,
        )
        if fib is None or not fib.in_golden_pocket:
            return None

        last = snapshot.candles_15m[-1]
        # 거래량 평균 1.2배 이상 — 반전 강도 확인
        vols = [c.volume for c in snapshot.candles_15m[-20:] if c.volume > 0]
        # IMP-256: avg_vol 1회 안전 계산(전부-0 거래량 시 0.0) — reason f-string 중복 재계산이
        # vols 빈 리스트일 때 ÷0 ZeroDivisionError 던지던 버그 제거(라이브 스캔 사이클 중단 위험).
        avg_vol = (sum(vols) / len(vols)) if vols else 0.0
        if avg_vol > 0 and last.volume < avg_vol * _VOL_MIN_MULT:
            return None

        # ADX ≥25 — 추세장에서만 (횡보장 피보 진입은 노이즈)
        highs_1h = [c.high for c in snapshot.candles_1h]
        lows_1h = [c.low for c in snapshot.candles_1h]
        adx_v = adx(highs_1h, lows_1h, closes_1h, period=14)
        if adx_v is None or adx_v.adx < _ADX_MIN:
            return None

        atr_v = wilder_atr(snapshot.candles_15m, 14)
        if atr_v is None or atr_v <= 0:
            return None

        # 진입봉이 추세 방향 캔들 (롱=양봉, 숏=음봉)
        is_bullish = last.close > last.open
        is_bearish = last.close < last.open

        # ── LONG (uptrend + 되돌림 + 반등 양봉) ──
        if (
            fib.direction == "uptrend"
            and trend_bull
            and not analysis.block_long
            and (not _REVERSAL_REQUIRED or is_bullish)
            and adx_v.plus_di > adx_v.minus_di
        ):
            entry = last.close
            # SL: 0.786 fib 또는 swing low 중 가까운 것 위 (보수)
            sl_fib = fib.levels[0.786]
            sl = min(sl_fib, fib.swing_low) - atr_v * 0.3  # ATR buffer
            if sl >= entry:
                return None
            risk = entry - sl
            tp1 = fib.swing_high                # 1.0 (직전 HH)
            tp2 = fib.extensions[1.618]         # 1.618 확장
            # R:R 검증
            if (tp1 - entry) < risk * 0.5:      # TP1이 너무 가깝다 (이미 거의 도달)
                return None

            _factors_long = [
                f"0.618 골든포켓 지지 확인",
                f"ADX {adx_v.adx:.0f} 추세장",
                f"거래량 평균 {(last.volume / avg_vol) if avg_vol > 0 else 0.0:.1f}x",
            ]
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"Fib pullback long; pocket=[{fib.golden_pocket_low:.2f},"
                    f"{fib.golden_pocket_high:.2f}]; HH={fib.swing_high:.2f}"
                    f"; ext1.618={tp2:.2f}; analysis={analysis.verdict}"
                ),
                analysis_score=analysis.score + 3,  # 피보 진입 신뢰도 보너스
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",   # 추세 추격 스타일 — A+ 등급 시 trailing
                engine_name="FibonacciPullback",
                entry_factors=tuple(_factors_long),
            )

        # ── SHORT (downtrend + 되돌림 + 거부 음봉) ──
        if (
            fib.direction == "downtrend"
            and trend_bear
            and not analysis.block_short
            and (not _REVERSAL_REQUIRED or is_bearish)
            and adx_v.minus_di > adx_v.plus_di
        ):
            entry = last.close
            sl_fib = fib.levels[0.786]
            sl = max(sl_fib, fib.swing_high) + atr_v * 0.3
            if sl <= entry:
                return None
            risk = sl - entry
            tp1 = fib.swing_low
            tp2 = fib.extensions[1.618]
            if (entry - tp1) < risk * 0.5:
                return None

            _factors_short = [
                f"0.618 골든포켓 저항 확인",
                f"ADX {adx_v.adx:.0f} 추세장",
                f"거래량 평균 {(last.volume / avg_vol) if avg_vol > 0 else 0.0:.1f}x",
            ]
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"Fib pullback short; pocket=[{fib.golden_pocket_low:.2f},"
                    f"{fib.golden_pocket_high:.2f}]; LL={fib.swing_low:.2f}"
                    f"; ext1.618={tp2:.2f}; analysis={analysis.verdict}"
                ),
                analysis_score=analysis.score + 3,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",
                engine_name="FibonacciPullback",
                entry_factors=tuple(_factors_short),
            )

        return None
