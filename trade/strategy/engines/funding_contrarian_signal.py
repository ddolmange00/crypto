"""Funding Contrarian 시그널 엔진 (Refs: #27, #29 Funding mechanism).

극단적 펀딩 → 군중 과열 → contrarian 진입.

전략:
- funding_rate ≥ +0.0005 (롱 과열, 0.05% 이상) + 1h 추세 약화 → SHORT 후보
- funding_rate ≤ -0.0005 (숏 과열, -0.05% 이하) + 1h 추세 강화 → LONG 후보
- ADX < 25 (강한 추세장에선 차단, contrarian은 횡보/약한 추세에서만)

기존 funding_flow.py는 "중립 펀딩 + OI 확장" 시그널 (방향 일치).
본 엔진은 정반대 — "극단 펀딩 + 약한 추세" → 반대 진입 (mean reversion).

R:R:
- SL: 1.2 × ATR
- TP1: 1.5R
- TP2: 2.5R
- trade_style="scalp" (단기 반전)

10번째 → 11번째 시그널 엔진. memory/feedback_signal_diversity.md 정책 부합.
"""

from __future__ import annotations

import logging
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.indicators import adx
from engine.observe.analysis.technical import ema_series, rsi as calc_rsi, wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from engine.decide.signal.threshold_resolver import (
    resolve as _resolve_th,
    funding_extreme_dynamic_enabled as _funding_dyn_on,
)
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


_FUNDING_OVERHEATED = 0.0005       # AB-0027 D2: baseline fallback (resolve() funding_extreme 가 동적 override)
_ADX_TREND_LIMIT = 25.0            # 이 이상은 추세장 → contrarian 차단
_RSI_LONG_MAX = 75.0
_RSI_SHORT_MIN = 25.0
_MIN_BARS_15M = 50
_MIN_BARS_1H = 52


class FundingContrarianSignalEngine:
    """극단 funding rate → 군중 과열 반대 진입."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if snapshot.funding_rate is None:
            return None
        # AB-0027 D2: regime/tier/vol_state 동적 funding 극단 임계 (flag OFF면 static 0.0005=무변경).
        _overheated = _FUNDING_OVERHEATED
        if _funding_dyn_on():
            try:
                _overheated = float(_resolve_th(
                    snapshot.symbol, "scalp",
                    getattr(snapshot, "regime", "neutral"),
                    vol_state=getattr(snapshot, "vol_state", None),
                ).get("funding_extreme", _FUNDING_OVERHEATED))
            except Exception:  # noqa: BLE001
                _overheated = _FUNDING_OVERHEATED
        if abs(snapshot.funding_rate) < _overheated:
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
        if adx_v is None or adx_v.adx >= _ADX_TREND_LIMIT:
            return None

        closes_15m = [c.close for c in snapshot.candles_15m]
        last = snapshot.candles_15m[-1]
        rsi14 = calc_rsi(closes_15m, 14)
        atr_v = wilder_atr(snapshot.candles_15m, 14)
        if atr_v is None or atr_v <= 0:
            return None

        entry = last.close

        # ── 롱 과열(funding +) + 추세 약화 → SHORT 진입 ──
        if (
            snapshot.funding_rate >= _overheated
            and ema20_1h <= ema50_1h * 1.005   # 1h 추세 약화 (강하지 X)
            and not analysis.block_short
        ):
            if rsi14 is not None and rsi14 <= _RSI_SHORT_MIN:
                return None  # 이미 과매도 → 추가 숏 위험
            sl = entry + 1.2 * atr_v
            risk = sl - entry
            if risk <= 0:
                return None
            tp1 = entry - 1.5 * risk
            tp2 = entry - 2.5 * risk
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"Funding contrarian short; funding={snapshot.funding_rate:+.5f}"
                    f" (overheated long); ADX {adx_v.adx:.0f}"
                ),
                analysis_score=analysis.score + 3,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="FundingContrarian",
                entry_factors=(
                    f"롱 과열 펀딩({snapshot.funding_rate:+.5f})",
                    f"ADX {adx_v.adx:.0f} 약한 추세",
                    f"1h 추세 약화 확인",
                ),
            )

        # ── 숏 과열(funding -) + 추세 강화 → LONG 진입 ──
        if (
            snapshot.funding_rate <= -_overheated
            and ema20_1h >= ema50_1h * 0.995
            and not analysis.block_long
        ):
            if rsi14 is not None and rsi14 >= _RSI_LONG_MAX:
                return None
            sl = entry - 1.2 * atr_v
            risk = entry - sl
            if risk <= 0:
                return None
            tp1 = entry + 1.5 * risk
            tp2 = entry + 2.5 * risk
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"Funding contrarian long; funding={snapshot.funding_rate:+.5f}"
                    f" (overheated short); ADX {adx_v.adx:.0f}"
                ),
                analysis_score=analysis.score + 3,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="scalp",
                engine_name="FundingContrarian",
                entry_factors=(
                    f"숏 과열 펀딩({snapshot.funding_rate:+.5f})",
                    f"ADX {adx_v.adx:.0f} 약한 추세",
                    f"1h 추세 강화 확인",
                ),
            )

        return None
