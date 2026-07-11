"""AB-0029 / IMP-377 E10 — VWAP 밴드 평균회귀 fade 엔진 (range-gated).

연구: VWAP=기관 집행 벤치마크, ±2σ는 ~95% 포함 = 평균회귀 압력 최대. **range/저변동 한정**
(추세장 fade=칼날받기 원천차단). 통계적 신장(2σ) + 오더플로 소진(climax volume) + 반전캔들.

진입(4중 게이트):
  1. range 게이트 — ADX < _ADX_RANGE_MAX(추세장 차단) + vol_state ≠ panic.
  2. VWAP ±2σ 도달 — below_2σ → 롱 fade / above_2σ → 숏 fade.
  3. climax volume — 마지막봉 ≥ _CLIMAX_MULT × 직전평균(소진).
  4. 반전캔들 — 방향성 패턴(도지/인사이드 제외).

Risk: SL = 밴드 너머 ± ATR×factor(vol_state 동적), TP1 = VWAP(평균회귀 타깃), TP2 = 반대 1σ or 2.5R.
trade_style="scalp"(역추세 타이트). default ON·가동중(`CRYPTO_VWAP_BAND_REVERSION_ENABLED`) → paper 관측.
"""
from __future__ import annotations

import os
from typing import Any, List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.indicators import adx
from engine.observe.analysis.reversal_candle import detect_reversal_candles
from engine.observe.analysis.technical import candle_values, wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.analysis.vwap import compute_vwap
from engine.observe.scanner.market_data import MarketSnapshot
from engine.decide.signal.threshold_resolver import resolve as _resolve_th
from trade.strategy.engines.trend_pullback import TradeSignal

_ATR_PERIOD = 14
_MIN_CANDLES = 30
_VOL_AVG_PERIOD = 20
# Codex S2: σ floor — 밴드 반폭이 가격의 이 % 미만이면 "통계적 2σ 신장" 전제 붕괴(평탄장) → skip.
_MIN_BAND_HALF_PCT = 0.0015  # 0.15%
# Codex S2(SupportDipLong) 교훈: 도지/인사이드는 양방향 → 방향성 없음 → evidence 제외.
_AMBIGUOUS_PATTERNS = ("도지 캔들", "인사이드바")


def _adx_range_max() -> float:
    try:
        return float(os.environ.get("CRYPTO_VWAP_BAND_ADX_MAX", "20"))
    except (TypeError, ValueError):
        return 20.0


def _climax_mult() -> float:
    try:
        return float(os.environ.get("CRYPTO_VWAP_BAND_CLIMAX_MULT", "2.0"))
    except (TypeError, ValueError):
        return 2.0


def is_enabled() -> bool:
    return os.environ.get("CRYPTO_VWAP_BAND_REVERSION_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _avg_volume(candles: List[Any], period: int) -> Optional[float]:
    if len(candles) < period + 1:
        return None
    window = candles[-period - 1:-1]  # 마지막봉 제외 직전 period
    # Codex S3: zero-volume(데이터 공백) 제외 — 평균 낮아져 climax 오판 방지.
    vols = [v for v in (float(getattr(c, "volume", 0.0) or 0.0) for c in window) if v > 0]
    if not vols:
        return None
    return sum(vols) / len(vols)


def _directional_reversal(candles: List[Any], side: str) -> bool:
    pats = [p for p in detect_reversal_candles(candles, side) if p not in _AMBIGUOUS_PATTERNS]
    return bool(pats)


class VWAPBandReversionEngine:
    """range/저변동 한정 VWAP ±2σ 평균회귀 fade."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        candles = snapshot.candles_15m
        if len(candles) < _MIN_CANDLES:
            return None

        # 1. range 게이트 — 추세장/고변동 fade 차단
        adx_v = adx(
            candle_values(candles, "high"),
            candle_values(candles, "low"),
            candle_values(candles, "close"),
            period=14,
        )
        if adx_v is None or adx_v.adx >= _adx_range_max():
            return None
        adx_val = adx_v.adx
        vol_state = getattr(snapshot, "vol_state", "unknown")
        if vol_state == "panic":   # 극단 변동성에서 fade = 칼날
            return None

        analysis = analyze_snapshot(snapshot)

        vwap = compute_vwap(candles)
        if vwap is None or vwap.vwap <= 0:
            return None
        # Codex S2: σ floor — 평탄장/극저분산은 2σ 신장 전제 붕괴 → skip.
        band_half = vwap.upper_2sigma - vwap.vwap
        if band_half < _MIN_BAND_HALF_PCT * vwap.vwap:
            return None

        # 3. climax volume (소진)
        avg_vol = _avg_volume(candles, _VOL_AVG_PERIOD)
        last = candles[-1]
        last_vol = float(getattr(last, "volume", 0.0) or 0.0)
        if avg_vol is None or avg_vol <= 0 or last_vol < _climax_mult() * avg_vol:
            return None

        atr_value = wilder_atr(candles, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        # vol_state 동적 SL ATR factor (resolve)
        try:
            _th = _resolve_th(
                snapshot.symbol, "scalp",
                getattr(snapshot, "regime", "neutral"),
                vol_state=getattr(snapshot, "vol_state", None),
            )
            sl_atr_mult = float(_th.get("atr_sl_mult", 1.0)) * 0.5  # 밴드 너머 버퍼(타이트)
        except Exception:  # noqa: BLE001
            sl_atr_mult = 0.5

        entry = float(last.close)
        pos = vwap.position

        # 2. ±2σ 도달 + 4. 반전캔들
        if pos == "below_2σ" and not analysis.block_long:
            if not _directional_reversal(candles, "long"):
                return None
            side = "long"
            stop_loss = vwap.lower_2sigma - sl_atr_mult * atr_value
            risk = entry - stop_loss
            if risk <= 0:
                return None
            take_profit_1 = vwap.vwap                      # 평균회귀 타깃
            take_profit_2 = max(vwap.upper_1sigma, entry + 2.5 * risk)
        elif pos == "above_2σ" and not analysis.block_short:
            if not _directional_reversal(candles, "short"):
                return None
            side = "short"
            stop_loss = vwap.upper_2sigma + sl_atr_mult * atr_value
            risk = stop_loss - entry
            if risk <= 0:
                return None
            take_profit_1 = vwap.vwap
            take_profit_2 = min(vwap.lower_1sigma, entry - 2.5 * risk)
        else:
            return None

        # 논리 검증
        if side == "long":
            if not (stop_loss < entry < take_profit_1 <= take_profit_2):
                return None
        else:
            if not (take_profit_2 <= take_profit_1 < entry < stop_loss):
                return None

        adjusted = apply_sltp_multiplier(
            entry_price=entry, stop_loss=stop_loss,
            take_profit_1=take_profit_1, take_profit_2=take_profit_2,
            multiplier=analysis.volatility.sltp_multiplier, side=side,
        )

        reason = (
            f"VWAP band reversion {side}: {pos} (range ADX={adx_val:.0f}) + "
            f"climax vol {last_vol:.0f} (≥{_climax_mult():.1f}x) + 반전캔들; "
            f"VWAP={vwap.vwap:.4f}, analysis={analysis.verdict}"
        )

        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or take_profit_1,
            take_profit_2=adjusted["take_profit_2"] or take_profit_2,
            reason=reason,
            analysis_score=analysis.score,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="scalp",
            engine_name="VWAPBandReversion",
            entry_factors=(
                f"range장(ADX {adx_val:.0f}<{_adx_range_max():.0f}) 한정",
                f"VWAP {pos} 2σ 신장 도달",
                f"climax volume {last_vol:.0f} (≥{_climax_mult():.1f}x 소진)",
                f"방향성 반전캔들 확정",
            ),
        )
