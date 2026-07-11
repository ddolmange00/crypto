"""AB-0029 / IMP-377 E4 — Naked POC Revisit 엔진 (미체결 POC 자석 회귀).

연구: nPOC(미터치 prior POC)는 ~80% 가 10세션 내 재방문 = 방향성 통계 우위. 미체결 거래량
공백(POC)이 자석처럼 가격을 끌어당김. 캔들 mid 버킷팅으로 충분(footprint 불요).

stateless: prior window(오래된 1h)에서 POC 산출 → recent window 가 그 POC 를 안 건드렸으면
naked. 현재가가 naked POC 1.x ATR 이내 접근 + POC 방향 반전캔들 → POC 채우러 진입(TP1=POC).

진입:
  1. naked POC 존재 — prior 1h POC 가 recent N봉에서 미터치(low≤POC≤high 없음).
  2. 접근 — |current − POC| ≤ _APPROACH_ATR × ATR(15m), 단 이미 도달(너무 가까움)은 제외.
  3. 방향 반전캔들 — POC 위면 bullish(롱)·아래면 bearish(숏) (도지/인사이드 제외).
SL = POC 반대편 ATR×factor, TP1 = POC(자석 타깃), TP2 = 2R or POC 오버슈트.
trade_style="scalp". default ON·가동중(`CRYPTO_NAKED_POC_ENABLED`).
"""
from __future__ import annotations

import os
from typing import Any, List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.reversal_candle import detect_reversal_candles
from engine.observe.analysis.technical import wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.analysis.volume_profile import compute_volume_profile
from engine.observe.scanner.market_data import MarketSnapshot
from engine.decide.signal.threshold_resolver import resolve as _resolve_th
from trade.strategy.engines.trend_pullback import TradeSignal

_ATR_PERIOD = 14
_RECENT_BARS_1H = 12          # naked 판정 recent window(미터치 확인)
_POC_LOOKBACK = 36            # Codex S2: prior POC window 고정 → live/backtest parity
_MIN_CANDLES_1H = _POC_LOOKBACK + _RECENT_BARS_1H   # 48
_MIN_CANDLES_15M = 20
_AMBIGUOUS_PATTERNS = ("도지 캔들", "인사이드바")


def _approach_atr() -> float:
    try:
        return float(os.environ.get("CRYPTO_NAKED_POC_APPROACH_ATR", "1.5"))
    except (TypeError, ValueError):
        return 1.5


def _min_dist_atr() -> float:
    """이미 POC 에 도달(너무 가까움)이면 자석 엣지 소진 → 최소 거리."""
    try:
        return float(os.environ.get("CRYPTO_NAKED_POC_MIN_ATR", "0.3"))
    except (TypeError, ValueError):
        return 0.3


def is_enabled() -> bool:
    return os.environ.get("CRYPTO_NAKED_POC_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _is_naked(poc: float, recent: List[Any]) -> bool:
    """recent 봉 중 어느 것도 POC 를 관통(low≤poc≤high)하지 않으면 naked."""
    for c in recent:
        lo = float(getattr(c, "low", 0.0) or 0.0)
        hi = float(getattr(c, "high", 0.0) or 0.0)
        if lo <= poc <= hi:
            return False
    return True


def _directional_reversal(candles: List[Any], side: str) -> bool:
    pats = [p for p in detect_reversal_candles(candles, side) if p not in _AMBIGUOUS_PATTERNS]
    return bool(pats)


class NakedPOCRevisitEngine:
    """미터치 prior POC 자석 회귀 — 접근 + 방향 반전캔들 시 POC 채우러 진입."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        candles_1h = snapshot.candles_1h
        candles_15m = snapshot.candles_15m
        if len(candles_1h) < _MIN_CANDLES_1H or len(candles_15m) < _MIN_CANDLES_15M:
            return None

        # 1. prior window POC + naked 판정 (고정 lookback = live/backtest parity)
        prior = list(candles_1h[-(_POC_LOOKBACK + _RECENT_BARS_1H):-_RECENT_BARS_1H])
        recent = list(candles_1h[-_RECENT_BARS_1H:])
        if len(prior) < 10:
            return None
        vp = compute_volume_profile(prior)
        if vp is None or vp.poc <= 0:
            return None
        poc = float(vp.poc)
        if not _is_naked(poc, recent):
            return None

        analysis = analyze_snapshot(snapshot)

        atr_value = wilder_atr(candles_15m, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        last = candles_15m[-1]
        current = float(last.close)
        if current <= 0:
            return None

        # 2. 접근 — 가까우나 도달은 아님
        dist = abs(current - poc)
        if dist > _approach_atr() * atr_value or dist < _min_dist_atr() * atr_value:
            return None

        # vol_state 동적 SL factor
        try:
            sl_atr_mult = float(_resolve_th(
                snapshot.symbol, "scalp", getattr(snapshot, "regime", "neutral"),
                vol_state=getattr(snapshot, "vol_state", None),
            ).get("atr_sl_mult", 1.0)) * 0.6
        except Exception:  # noqa: BLE001
            sl_atr_mult = 0.6

        # 3. POC 방향 + 방향 반전캔들
        if poc > current and not analysis.block_long:
            if not _directional_reversal(candles_15m, "long"):
                return None
            side = "long"
            entry = current
            stop_loss = entry - sl_atr_mult * atr_value
            risk = entry - stop_loss
            if risk <= 0:
                return None
            take_profit_1 = poc                                 # 자석 타깃
            take_profit_2 = max(poc, entry + 2.0 * risk)
        elif poc < current and not analysis.block_short:
            if not _directional_reversal(candles_15m, "short"):
                return None
            side = "short"
            entry = current
            stop_loss = entry + sl_atr_mult * atr_value
            risk = stop_loss - entry
            if risk <= 0:
                return None
            take_profit_1 = poc
            take_profit_2 = min(poc, entry - 2.0 * risk)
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
        # Codex S2: TP1 은 POC 자석 타깃이므로 multiplier 무관 고정. SL/TP2 만 multiplier 반영.
        final_sl = adjusted["stop_loss"] or stop_loss
        final_tp1 = poc
        final_tp2 = adjusted["take_profit_2"] or take_profit_2
        if side == "long":
            final_tp2 = max(final_tp2, final_tp1)
            if not (final_sl < entry < final_tp1 <= final_tp2):
                return None
        else:
            final_tp2 = min(final_tp2, final_tp1)
            if not (final_tp2 <= final_tp1 < entry < final_sl):
                return None

        reason = (
            f"Naked POC revisit {side}: nPOC={poc:.4f} (미터치 자석), "
            f"현재가 {current:.4f} 접근(dist={dist / atr_value:.1f}ATR) + 방향 반전캔들; "
            f"analysis={analysis.verdict}"
        )

        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=final_sl,
            take_profit_1=final_tp1,
            take_profit_2=final_tp2,
            reason=reason,
            analysis_score=analysis.score,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="scalp",
            engine_name="NakedPOCRevisit",
            entry_factors=(
                f"미터치 nPOC {poc:.2f} (자석)",
                f"현재가 접근 {dist / atr_value:.1f}ATR(미도달)",
                f"POC 방향 반전캔들 확정",
            ),
        )
