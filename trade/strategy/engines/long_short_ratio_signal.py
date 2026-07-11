"""Long/Short Ratio Extreme 시그널 엔진.

전략:
- Binance global Long/Short Ratio가 극단일 때 군중 역행 진입.
- LSR > 2.5 (롱 과열): 군중이 롱으로 몰림 → 곧 청산 압력 → SHORT
- LSR < 0.4 (숏 과열): 군중이 숏으로 몰림 → 숏 스퀴즈 가능성 → LONG

추가 조건:
- 1h ADX < 28 (강한 추세장은 포지셔닝이 올바를 수 있으므로 차단)
- 1h RSI 확인 (롱: RSI < 72, 숏: RSI > 28)
- Confluence 블록 통과

R:R:
- SL = 1.0 × ATR15m
- TP1 = 1.5R
- TP2 = 2.5R
- trade_style = "scalp" (군중 청산 후 반등은 단기)

engine_name = "LongShortRatioExtreme"
"""

from __future__ import annotations

import logging
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.indicators import adx
from engine.observe.analysis.technical import rsi as calc_rsi, wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


_LSR_LONG_EXTREME = 2.5     # 이 이상이면 롱 과열
_LSR_SHORT_EXTREME = 0.4    # 이 이하이면 숏 과열
_ADX_TREND_LIMIT = 28.0
_RSI_LONG_MAX = 72.0
_RSI_SHORT_MIN = 28.0
_MIN_BARS_15M = 50
_MIN_BARS_1H = 52


class LongShortRatioExtremeEngine:
    """롱/숏 비율 극단 → 군중 과열 반대 진입."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:

        # LSR 없으면 스킵
        lsr = snapshot.long_short_ratio
        if lsr is None:
            return None

        # 극단치 확인
        if not (lsr >= _LSR_LONG_EXTREME or lsr <= _LSR_SHORT_EXTREME):
            return None

        if len(snapshot.candles_15m) < _MIN_BARS_15M:
            return None
        if len(snapshot.candles_1h) < _MIN_BARS_1H:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        # ADX — 강한 추세장은 contrarian 차단
        highs_1h = [c.high for c in snapshot.candles_1h]
        lows_1h = [c.low for c in snapshot.candles_1h]
        closes_1h = [c.close for c in snapshot.candles_1h]
        adx_v = adx(highs_1h, lows_1h, closes_1h, period=14)
        if adx_v is None or adx_v.adx >= _ADX_TREND_LIMIT:
            return None

        # 15m 기반 RSI + ATR (단기 반전이므로)
        closes_15m = [c.close for c in snapshot.candles_15m]
        rsi14 = calc_rsi(closes_15m, 14)
        atr_v = wilder_atr(snapshot.candles_15m, 14)
        if atr_v is None or atr_v <= 0:
            return None

        entry = snapshot.candles_15m[-1].close

        # ── LSR 극단 숏 (롱 과열) → SHORT 진입 ──
        if lsr >= _LSR_LONG_EXTREME and not analysis.block_short:
            if rsi14 is not None and rsi14 <= _RSI_SHORT_MIN:
                return None  # 이미 과매도 → 추가 숏 위험
            sl = entry + 1.0 * atr_v
            risk = sl - entry
            if risk <= 0:
                return None
            tp1 = entry - 1.5 * risk
            tp2 = entry - 2.5 * risk
            rsi_note = f"15m RSI={rsi14:.0f}" if rsi14 is not None else "RSI 미산출"
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"LSR={lsr:.2f} (극단 롱 과열 > {_LSR_LONG_EXTREME})"
                    f"; ADX {adx_v.adx:.0f}"
                ),
                analysis_score=analysis.score + 3,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="LongShortRatioExtreme",
                entry_factors=(
                    f"LSR={lsr:.2f} (극단 롱 과열 > {_LSR_LONG_EXTREME})",
                    f"ADX {adx_v.adx:.0f} 약한 추세",
                    rsi_note,
                ),
            )

        # ── LSR 극단 롱 (숏 과열) → LONG 진입 ──
        if lsr <= _LSR_SHORT_EXTREME and not analysis.block_long:
            if rsi14 is not None and rsi14 >= _RSI_LONG_MAX:
                return None  # 이미 과매수 → 추가 롱 위험
            sl = entry - 1.0 * atr_v
            risk = entry - sl
            if risk <= 0:
                return None
            tp1 = entry + 1.5 * risk
            tp2 = entry + 2.5 * risk
            rsi_note = f"15m RSI={rsi14:.0f}" if rsi14 is not None else "RSI 미산출"
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"LSR={lsr:.2f} (극단 숏 과열 < {_LSR_SHORT_EXTREME})"
                    f"; ADX {adx_v.adx:.0f}"
                ),
                analysis_score=analysis.score + 3,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="LongShortRatioExtreme",
                entry_factors=(
                    f"LSR={lsr:.2f} (극단 숏 과열 < {_LSR_SHORT_EXTREME})",
                    f"ADX {adx_v.adx:.0f} 약한 추세",
                    rsi_note,
                ),
            )

        return None


class LongShortRatioFlatFundingEngine:
    """LSR 극단 × **funding_flat** = LSR 의 유일 +EV 포켓만 발화 (Phase 4, 2026-06-13 재설계).

    근거(engine_eligibility §2-2): LSR 전체는 −EV(−5.28R/n20)지만 유일한 +EV 셀 =
    ``LongShortRatioExtreme × funding_flat`` (+0.010R, n=11, win 54.5%). 원본 LSR 을 정비OFF
    하면 이 포켓까지 죽으므로(대표님 D2), 포켓만 별도 엔진으로 *추출·보존*한다.

    구현: 기존 LongShortRatioExtremeEngine 로직을 *그대로 재사용*(중복 아님) + funding_flat
    게이트 추가 + 별도 논리명 'LongShortRatioFlatFunding'(독립 lifecycle/attribution).
    funding_flat 경계 = regime_classifier.funding_sign 정본(±0.00005, eligibility 버킷과 동일).
    funding 미가용(None)→'?'→미발화(가짜 포켓 차단).
    """

    engine_name = "LongShortRatioFlatFunding"

    def __init__(self) -> None:
        self._base = LongShortRatioExtremeEngine()

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        from engine.observe.regime.regime_classifier import funding_sign
        if funding_sign(getattr(snapshot, "funding_rate", None)) != "flat":
            return None  # +EV 포켓(funding_flat) 아님 → 미발화
        sig = self._base.evaluate(snapshot)
        if sig is None:
            return None
        import dataclasses
        return dataclasses.replace(
            sig,
            engine_name="LongShortRatioFlatFunding",
            reason=sig.reason + "; funding_flat pocket(+EV)",
        )
