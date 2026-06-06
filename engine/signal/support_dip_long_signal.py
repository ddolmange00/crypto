"""AB-0023 / IMP-375 — Support dip-buy long signal engine (G-DIPBUY).

주인님 /goal: "하락추세여도 너무 떨어져서 주요 지지선 닿으면 롱도 좀 진입."

역추세(counter-trend) dip-buy 롱 — 고위험이라 보수적 다중확인 4개:
  1. 1h 하락추세 (EMA20 < EMA50)            ← "하락추세여도"
  2. 과대낙폭 — 15m RSI 과매도              ← "너무 떨어져서"
  3. 주요 지지선(강도≥4: PDL/PWL) 근접      ← "주요 지지선 닿으면"
  4. 15m 반전캔들 확정 (hammer/engulfing 등) ← 바닥 확인

Risk:
  - SL  = support_level − ATR(14) × factor   (지지선 하단)
  - TP1 = entry + 1.5R
  - TP2 = min(entry + 2.5R, nearest_resistance)   (R = entry − SL)

trade_style="scalp" (역추세 = 타이트 관리). engine_name="SupportDipLong".
default OFF (신규·미검증) — `CRYPTO_SUPPORT_DIP_LONG_ENABLED=1` 로 활성(paper 관측).
"""
from __future__ import annotations

import os
from typing import Any, List, Optional

from engine.analysis.confluence import analyze_snapshot
from engine.analysis.key_levels import analyze_key_levels
from engine.analysis.reversal_candle import detect_reversal_candles
from engine.analysis.technical import (
    candle_values,
    rsi,
    trend_direction_from_candles,
    wilder_atr,
)
from engine.analysis.volatility import apply_sltp_multiplier
from engine.scanner.market_data import MarketSnapshot
from engine.signal.trend_pullback import TradeSignal

_RSI_PERIOD = 14
_ATR_PERIOD = 14
_MIN_CANDLES_15M = 60          # RSI(14)+ATR(14)+여유
_MIN_CANDLES_1H = 50           # EMA50
_MIN_SUPPORT_STRENGTH = 4      # PDL(4)/PWL(5) 같은 주요 지지선만 (intraday swing=2 제외)
# Codex S2-2: reversal_candle 가 long/short 양쪽 반환하는 비방향 패턴 — 제외(falling-knife 방어).
_AMBIGUOUS_PATTERNS = ("도지 캔들", "인사이드바")


def _rsi_oversold() -> float:
    try:
        return float(os.environ.get("CRYPTO_SUPPORT_DIP_RSI_OVERSOLD", "35"))
    except (TypeError, ValueError):
        return 35.0


def _proximity_pct() -> float:
    try:
        return float(os.environ.get("CRYPTO_SUPPORT_DIP_PROXIMITY_PCT", "0.005"))
    except (TypeError, ValueError):
        return 0.005


def _sl_atr_factor() -> float:
    try:
        return float(os.environ.get("CRYPTO_SUPPORT_DIP_SL_ATR_FACTOR", "0.5"))
    except (TypeError, ValueError):
        return 0.5


def is_enabled() -> bool:
    """default OFF — 신규 역추세 엔진. paper 관측 후 활성."""
    return os.environ.get("CRYPTO_SUPPORT_DIP_LONG_ENABLED", "0").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _nearest_strong_support(report: Any, current_price: float, proximity: float) -> Optional[Any]:
    """강도≥4 지지선 중 현재가 proximity 내·**현재가 이하**(지지 유지)인 가장 가까운 것.

    Codex S2-1: 지지선이 현재가보다 위면 = 가격이 그 아래로 이탈(breakdown) → 역추세
    롱 부적합. 지지선이 현재가 이하(가격이 지지선 위에서 반등)일 때만 인정.
    """
    best = None
    best_dist = None
    for lvl in getattr(report, "levels", ()):  # KeyLevel
        if not lvl.is_support() or lvl.strength < _MIN_SUPPORT_STRENGTH or lvl.price <= 0:
            continue
        if lvl.price > current_price:  # 지지선 위 = 이미 이탈 → 제외
            continue
        dist = abs(lvl.price - current_price) / current_price
        if dist > proximity:
            continue
        if best_dist is None or dist < best_dist:
            best, best_dist = lvl, dist
    return best


class SupportDipLongEngine:
    """하락추세 + 과대낙폭 + 주요 지지선 + 반전캔들 → 역추세 dip-buy 롱."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        candles_15m = snapshot.candles_15m
        candles_1h = snapshot.candles_1h
        candles_1d = getattr(snapshot, "candles_1d", None) or ()
        if len(candles_15m) < _MIN_CANDLES_15M or len(candles_1h) < _MIN_CANDLES_1H:
            return None

        analysis = analyze_snapshot(snapshot)
        if analysis.block_long:
            return None

        # 1. 하락추세 (1h EMA20<EMA50)
        if trend_direction_from_candles(candles_1h, 20, 50) != "bearish":
            return None

        last = candles_15m[-1]
        current_price = float(last.close)
        if current_price <= 0:
            return None

        # 2. 과대낙폭 — 15m RSI 과매도
        closes_15m = candle_values(candles_15m, "close")
        rsi_val = rsi(closes_15m, _RSI_PERIOD)
        if rsi_val is None or rsi_val >= _rsi_oversold():  # Codex S3: 경계(==35) 제외
            return None

        # 3. 주요 지지선(강도≥4) 근접
        report = analyze_key_levels(
            current_price, candles_1d, candles_1h, proximity_pct=_proximity_pct(),
        )
        support = _nearest_strong_support(report, current_price, _proximity_pct())
        if support is None:
            return None

        # 4. 15m 반전캔들 확정 (long) — 방향성 패턴만(도지/인사이드 제외, Codex S2-2)
        rev_patterns = [
            p for p in detect_reversal_candles(list(candles_15m), "long")
            if p not in _AMBIGUOUS_PATTERNS
        ]
        if not rev_patterns:
            return None

        # ── Risk / TP ──
        atr_value = wilder_atr(candles_15m, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        entry = current_price
        stop_loss = support.price - _sl_atr_factor() * atr_value
        risk = entry - stop_loss
        if risk <= 0:  # SL 이 entry 이상이면 무효(논리 검증)
            return None
        take_profit_1 = entry + 1.5 * risk
        take_profit_2 = entry + 2.5 * risk

        adjusted = apply_sltp_multiplier(
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_2,
            multiplier=analysis.volatility.sltp_multiplier,
            side="long",
        )
        final_sl = adjusted["stop_loss"] or stop_loss
        final_tp1 = adjusted["take_profit_1"] or take_profit_1
        final_tp2 = adjusted["take_profit_2"] or take_profit_2
        # Codex S2-4: resistance cap 을 multiplier 적용 *후*에 (multiplier 상향확장 재돌파 방지)
        nearest_res = getattr(report, "nearest_resistance", None)
        if nearest_res and final_tp1 < nearest_res < final_tp2:
            final_tp2 = float(nearest_res)
        if not (final_tp1 > entry and final_tp2 >= final_tp1):
            return None

        reason = (
            f"Support dip-buy: 하락추세 + RSI {rsi_val:.0f} 과매도 + 주요지지 "
            f"{support.level_type}({support.price:.4f}, str{support.strength}) 반등; "
            f"analysis={analysis.verdict}"
        )

        return TradeSignal(
            symbol=snapshot.symbol,
            side="long",
            entry_price=entry,
            stop_loss=final_sl,
            take_profit_1=final_tp1,
            take_profit_2=final_tp2,
            reason=reason,
            # Codex S3: key_level confluence_bonus(at_support +8) 반영(AB 설계 정합).
            analysis_score=analysis.score + int(getattr(report, "confluence_bonus", 0)),
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="scalp",   # 역추세 = 타이트 관리
            engine_name="SupportDipLong",
            entry_factors=(
                f"하락추세 역진입(1h EMA20<EMA50)",
                f"RSI {rsi_val:.0f} 과매도(과대낙폭)",
                f"주요 지지선 {support.level_type} {support.price:.2f}(강도{support.strength})",
                f"15m 반전캔들 확정",
            ),
        )
