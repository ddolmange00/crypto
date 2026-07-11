"""Fear & Greed Extreme 시그널 엔진.

전략:
- 지수 ≤ 20 (Extreme Fear) → 공황 과매도 → LONG (contrarian)
- 지수 ≥ 80 (Extreme Greed) → 탐욕 과매수 → SHORT (contrarian)

추가 조건:
- 1h ADX < 30 (강한 추세장 차단 — 극한 공포 중 추세 하락 지속 가능)
- 1h EMA 방향성 확인 (롱: EMA20 > EMA50 × 0.98, 숏: EMA20 < EMA50 × 1.02) — 너무 엄격하지 않게
- Confluence 블록 통과

R:R:
- SL = 1.5 × ATR15m (공포/탐욕 극단 = 변동성 높음 → 넓은 SL)
- TP1 = 2.0R
- TP2 = 3.5R (큰 반전 기대)
- trade_style = "swing" (심리 반전은 시간이 걸림)

engine_name = "FearGreedExtreme"
"""

from __future__ import annotations

import logging
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.indicators import adx
from engine.observe.analysis.technical import ema_series, wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)

_EXTREME_FEAR_THRESHOLD = 20    # 이하: 극단 공포 → LONG
_EXTREME_GREED_THRESHOLD = 80   # 이상: 극단 탐욕 → SHORT
_ADX_LIMIT = 30.0               # 이 이상은 강한 추세 → contrarian 차단
_MIN_BARS_15M = 50
_MIN_BARS_1H = 52


class FearGreedExtremeEngine:
    """Fear & Greed Index 극단값 역행 진입 엔진."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        # fear_greed_index 없으면 평가 불가
        fear_greed = snapshot.fear_greed_index
        if fear_greed is None:
            return None

        # 극단값이 아니면 신호 없음
        is_extreme_fear = fear_greed <= _EXTREME_FEAR_THRESHOLD
        is_extreme_greed = fear_greed >= _EXTREME_GREED_THRESHOLD
        if not is_extreme_fear and not is_extreme_greed:
            return None


        if len(snapshot.candles_15m) < _MIN_BARS_15M:
            return None
        if len(snapshot.candles_1h) < _MIN_BARS_1H:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        closes_1h = [c.close for c in snapshot.candles_1h]
        highs_1h = [c.high for c in snapshot.candles_1h]
        lows_1h = [c.low for c in snapshot.candles_1h]

        ema20_1h = ema_series(closes_1h, 20)[-1]
        ema50_1h = ema_series(closes_1h, 50)[-1]

        # ADX — 강한 추세장은 contrarian 차단
        adx_v = adx(highs_1h, lows_1h, closes_1h, period=14)
        # IMP-256: ADX 미산출(None) 시 LSR 엔진과 동일하게 보수 차단 (정합성 — contrarian fade 는
        # 추세 미확인 상태에서 진입 위험). 이전엔 FearGreed 만 None 통과해 불일치였음.
        if adx_v is None or adx_v.adx >= _ADX_LIMIT:
            return None

        last = snapshot.candles_15m[-1]
        entry = last.close

        atr_v = wilder_atr(snapshot.candles_15m, 14)
        if atr_v is None or atr_v <= 0:
            return None

        # ── 극단 공포 → LONG ──
        if (
            is_extreme_fear
            and not analysis.block_long
            and ema20_1h > ema50_1h * 0.98  # EMA 방향성 확인 (너무 엄격하지 않게)
        ):
            sl = entry - 1.5 * atr_v
            risk = entry - sl
            if risk <= 0:
                return None
            tp1 = entry + 2.0 * risk
            tp2 = entry + 3.5 * risk
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"FearGreed contrarian long; index={fear_greed} (극단 공포 ≤ 20)"
                    f"; ADX {adx_v.adx:.0f}" if adx_v else
                    f"FearGreed contrarian long; index={fear_greed} (극단 공포 ≤ 20); ADX 미산출"
                ),
                analysis_score=analysis.score + 5,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",
                engine_name="FearGreedExtreme",
                entry_factors=(
                    f"공포·탐욕 지수={fear_greed} (극단 공포 ≤ 20)",
                    f"ADX {adx_v.adx:.0f} 약한 추세" if adx_v else "ADX 미산출",
                ),
            )

        # ── 극단 탐욕 → SHORT ──
        if (
            is_extreme_greed
            and not analysis.block_short
            and ema20_1h < ema50_1h * 1.02  # EMA 방향성 확인 (너무 엄격하지 않게)
        ):
            sl = entry + 1.5 * atr_v
            risk = sl - entry
            if risk <= 0:
                return None
            tp1 = entry - 2.0 * risk
            tp2 = entry - 3.5 * risk
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"FearGreed contrarian short; index={fear_greed} (극단 탐욕 ≥ 80)"
                    f"; ADX {adx_v.adx:.0f}" if adx_v else
                    f"FearGreed contrarian short; index={fear_greed} (극단 탐욕 ≥ 80); ADX 미산출"
                ),
                analysis_score=analysis.score + 5,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",
                engine_name="FearGreedExtreme",
                entry_factors=(
                    f"공포·탐욕 지수={fear_greed} (극단 탐욕 ≥ 80)",
                    f"ADX {adx_v.adx:.0f} 약한 추세" if adx_v else "ADX 미산출",
                ),
            )

        return None
