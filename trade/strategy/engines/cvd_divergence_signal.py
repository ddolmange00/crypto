"""CVD-가격 다이버전스 시그널 엔진 (Step 13).

전략 (Order Flow Microstructure):
1. 15m 캔들 기반 CVD 시계열 계산
2. 최근 swing high/low에서 CVD-가격 다이버전스 검출:
   - 가격 LL + CVD HL → bullish regular (롱)
   - 가격 HH + CVD LH → bearish regular (숏)
3. 1h 추세 일치 확인 (역방향 진입 차단)
4. ADX ≥20 (방향성 있음)
5. 거래량 평균 1.0배 이상

R:R:
- SL: 1.2 × ATR
- TP1: 1.5R (CVD 반전 신호 빠른 청산)
- TP2: 3.0R (장기 추세 추종 확장)
- trade_style="swing" (CVD 다이버전스는 중장기 신호)

Refs: #95 CVD, #35 OFI 다이버전스 (분산/매집 감지)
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
from engine.observe.analysis.indicators import adx
from engine.observe.analysis.order_flow import cvd_values
from engine.observe.analysis.technical import ema_series, wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


_MIN_BARS_15M = 80
_MIN_BARS_1H = 50
# IMP-075: 하드코딩 → resolver SSOT
_DEFAULT_ADX_MIN = 20.0
_DEFAULT_VOL_MIN_MULT = 1.0

from engine.decide.signal.threshold_resolver import resolve as _resolve_th


class CVDDivergenceSignalEngine:
    """CVD-가격 다이버전스 진입 시그널."""

    # IMP-005: settings.use_websocket_cvd 캐시 (모듈 load 시 1회, 봇 재시작 가정)
    _use_ws_cvd_cache: Optional[bool] = None

    @classmethod
    def _should_use_websocket_cvd(cls) -> bool:
        """settings.use_websocket_cvd 캐시 조회 (default False)."""
        if cls._use_ws_cvd_cache is None:
            try:
                from config.settings import load_settings
                cls._use_ws_cvd_cache = bool(load_settings().use_websocket_cvd)
            except Exception:  # noqa: BLE001
                cls._use_ws_cvd_cache = False
        return cls._use_ws_cvd_cache

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if len(snapshot.candles_15m) < _MIN_BARS_15M:
            return None
        if len(snapshot.candles_1h) < _MIN_BARS_1H:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        # CVD 시계열 계산
        # IMP-005: settings.use_websocket_cvd=True 시 WS 정밀 CVD 우선 사용
        # WS 데이터 부족 시 OHLCV fallback 자동 적용 (cvd_values 내부 처리)
        use_ws = self._should_use_websocket_cvd()
        cvd_series = cvd_values(
            snapshot.candles_15m,
            use_ws=use_ws,
            symbol=snapshot.symbol if use_ws else None,
            bucket_size_ms=900_000,  # 15m
        )
        if len(cvd_series) < 60:
            return None
        closes_15m = [c.close for c in snapshot.candles_15m]

        # CVD-가격 다이버전스 검출 (기존 divergence 모듈 재활용)
        div = find_divergence(closes_15m, cvd_series, lookback=50, swing_left=3, swing_right=3)
        if div is None or div.kind not in (DIV_BULLISH_REGULAR, DIV_BEARISH_REGULAR):
            return None

        # 1h 추세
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
            _vol_min_mult = float(_th.get("vol_mult", _DEFAULT_VOL_MIN_MULT)) * 0.75
        except (ImportError, KeyError, ValueError, TypeError):
            _adx_min = _DEFAULT_ADX_MIN
            _vol_min_mult = _DEFAULT_VOL_MIN_MULT

        adx_v = adx(highs_1h, lows_1h, closes_1h, period=14)
        if adx_v is None or adx_v.adx < _adx_min:
            return None

        last = snapshot.candles_15m[-1]
        vols = [c.volume for c in snapshot.candles_15m[-20:] if c.volume > 0]
        if vols:
            avg_vol = sum(vols) / len(vols)
            if avg_vol > 0 and last.volume < avg_vol * _vol_min_mult:
                return None

        atr_v = wilder_atr(snapshot.candles_15m, 14)
        if atr_v is None or atr_v <= 0:
            return None

        entry = last.close

        # ── LONG: bullish regular CVD divergence + bull 추세 ──
        if (
            div.kind == DIV_BULLISH_REGULAR
            and trend_bull
            and not analysis.block_long
            and adx_v.plus_di > adx_v.minus_di
        ):
            sl = entry - 1.2 * atr_v
            risk = entry - sl
            if risk <= 0:
                return None
            tp1 = entry + 1.5 * risk
            tp2 = entry + 3.0 * risk
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"CVD bull divergence long; price LL→HL"
                    f"; CVD {div.indicator_1:.0f}→{div.indicator_2:.0f}"
                    f"; ADX {adx_v.adx:.0f}; analysis={analysis.verdict}"
                ),
                analysis_score=analysis.score + 2,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",
                engine_name="CVDDivergence",
                entry_factors=(
                    f"CVD강세다이버전스 확인",
                    f"가격 LL→CVD HL",
                    f"ADX {adx_v.adx:.0f} 추세장",
                ),
            )

        # ── SHORT: bearish regular CVD divergence + bear 추세 ──
        if (
            div.kind == DIV_BEARISH_REGULAR
            and trend_bear
            and not analysis.block_short
            and adx_v.minus_di > adx_v.plus_di
        ):
            sl = entry + 1.2 * atr_v
            risk = sl - entry
            if risk <= 0:
                return None
            tp1 = entry - 1.5 * risk
            tp2 = entry - 3.0 * risk
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"CVD bear divergence short; price HH→LH"
                    f"; CVD {div.indicator_1:.0f}→{div.indicator_2:.0f}"
                    f"; ADX {adx_v.adx:.0f}; analysis={analysis.verdict}"
                ),
                analysis_score=analysis.score + 2,
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",
                engine_name="CVDDivergence",
                entry_factors=(
                    f"CVD약세다이버전스 확인",
                    f"가격 HH→CVD LH",
                    f"ADX {adx_v.adx:.0f} 추세장",
                ),
            )

        return None
