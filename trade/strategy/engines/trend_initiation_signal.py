"""trade/strategy/engines/trend_initiation_signal.py — S2-(b): 추세 초입 진입 생성 (대칭; W2-S4 이주).

설계 SSOT = flow/01_observe_market/structure.md §3-2 (반창고 수술 B-1). 대표님 교정(2026-06-30):
"초입 숏" 편중이 아니라 **추세 초입의 *맞는 방향*** — 하락 초입→숏 / 상승 초입(바닥)→롱 *대칭*.

문제(대표님 3대 중 ②): 봇이 "추세 시작을 감지 못한다". `trend_reversal`(CHoCH/BOS)이 풍부히 감지하나
*차단/무효화로만* 소비될 뿐 **진입을 생성하지 않았다**(reversal_entry_gate=block, position_thesis=invalidate).
본 엔진이 그 갭을 메운다: 확정된 추세전환(국면 초입)에서 *그 방향으로* 진입을 생성한다.

트리거(S1 TrendPhase 합성층 소비 — snapshot.trend_phase):
  · 하락 초입(숏): reversal **confirmed bearish** flip + phase∈{markdown_early, markdown_mid} + bias<0.
  · 상승 초입(롱): reversal **confirmed bullish** flip + phase∈{bottoming, markup} + bias>0.
  ⚠️ 둘 다 **KIND_CONFIRMED 만**(생성=공격적 진입이라 보수 트리거 — 2-lens 검수 정합, dead-cat/whipsaw
     회피). bias 부호로 국면-방향 정렬 이중확인(confirmed flip 이 phase 와 어긋나면 미발화).

도리#1 정합: 이건 *setup 이 방향을 생성*하는 것(phase 가 방향을 *강제*하는 게 아님) — phase 는 어느
초입인지 알려주고, 진입/방향/좌표는 이 setup 엔진이 만든다. SL/TP=ATR R-multiple(zone-scenario·thesis 가
fire 시 구조좌표로 정밀화). 순수 read-only evaluate(주문 X). default ON, env 롤백.
"""
from __future__ import annotations

import os
from typing import Optional

from engine.observe.analysis.technical import wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from engine.observe.regime.trend_phase import (
    PHASE_BOTTOMING,
    PHASE_MARKDOWN_EARLY,
    PHASE_MARKUP,
)
from engine.observe.analysis.trend_reversal import BEARISH, BULLISH, KIND_CONFIRMED
from trade.strategy.engines.trend_pullback import TradeSignal

_FALSE_SET = {"0", "false", "no", "off", ""}
_ATR_PERIOD = 14
_SL_ATR_FACTOR_DEFAULT = 1.5
_TP1_R = 1.5
_TP2_R = 2.5
# 숏 = markdown_early 만. markdown_mid 는 cascade 상 confirmed bearish flip 과 공존 불가(확정 flip 은 항상
# markdown_early 로 분류)라 dead 였음 → 제거(2026-06-30 2-lens Q1/S3, via-negativa). 초입(initiation)이 의도.
_SHORT_PHASES = (PHASE_MARKDOWN_EARLY,)
_LONG_PHASES = (PHASE_BOTTOMING, PHASE_MARKUP)


def is_enabled() -> bool:
    """추세 초입 진입 생성 활성. default ON(B-1 수술). OFF=미발화(rollback)."""
    return os.environ.get("CRYPTO_TREND_INITIATION_ENABLED", "1").strip().lower() not in _FALSE_SET


def _sl_atr_factor() -> float:
    raw = os.environ.get("CRYPTO_TREND_INITIATION_SL_ATR")
    if not raw:
        return _SL_ATR_FACTOR_DEFAULT
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return _SL_ATR_FACTOR_DEFAULT
    return v if (v == v and v > 0) else _SL_ATR_FACTOR_DEFAULT


class TrendInitiationSignalEngine:
    """확정 추세전환(국면 초입) → *그 방향* 진입 생성. 하락초입=숏 / 상승초입=롱 대칭."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not is_enabled():
            return None
        tp = getattr(snapshot, "trend_phase", None)
        if tp is None:
            return None
        rev_kind = str(getattr(tp, "reversal_kind", "none"))
        if rev_kind != KIND_CONFIRMED:
            return None   # 생성=공격적 → 확정 flip 만(보수 트리거)
        rev_dir = str(getattr(tp, "reversal_direction", "none"))
        phase = str(getattr(tp, "phase", ""))
        try:
            bias = float(getattr(tp, "phase_bias", 0.0) or 0.0)
        except (TypeError, ValueError):
            return None
        if bias != bias:  # NaN
            return None

        # 방향 결정 — 확정 flip × phase × bias 부호 삼중 정렬(어긋나면 미발화).
        if rev_dir == BEARISH and phase in _SHORT_PHASES and bias < 0:
            side = "short"
        elif rev_dir == BULLISH and phase in _LONG_PHASES and bias > 0:
            side = "long"
        else:
            return None

        candles_1h = getattr(snapshot, "candles_1h", None) or ()
        if len(candles_1h) < _ATR_PERIOD + 1:
            return None
        entry = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
        if entry <= 0:
            entry = float(candles_1h[-1].close)
        if entry <= 0:
            return None
        atr_value = wilder_atr(candles_1h, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        risk = _sl_atr_factor() * atr_value
        if risk <= 0:
            return None
        if side == "short":
            stop_loss = entry + risk
            take_profit_1 = entry - _TP1_R * risk
            take_profit_2 = entry - _TP2_R * risk
            if not (stop_loss > entry > take_profit_1 > take_profit_2 > 0):
                return None
        else:
            stop_loss = entry - risk
            take_profit_1 = entry + _TP1_R * risk
            take_profit_2 = entry + _TP2_R * risk
            if not (0 < stop_loss < entry < take_profit_1 < take_profit_2):
                return None

        # confidence → score (55~85). 확정 flip 의 rev confidence 를 TrendPhase 가 conf 로 보유.
        try:
            conf = float(getattr(tp, "confidence", 0.5) or 0.5)
        except (TypeError, ValueError):
            conf = 0.5
        score = int(round(55 + 30 * max(0.0, min(1.0, conf))))

        direction_ko = "하락 초입(숏)" if side == "short" else "상승 초입(롱)"
        reason = (
            f"추세 초입 진입: {direction_ko} — 확정 {rev_dir} (phase={phase}, "
            f"bias={bias:+.2f}, conf={conf:.2f}); ATR SL"
        )
        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_2,
            reason=reason,
            analysis_score=score,
            analysis_verdict=f"TREND_INITIATION_{side.upper()}",
            analysis_reasons=tuple(getattr(tp, "reasons", ()) or ()),
            trade_style="swing",   # 추세 초입 = 추세추종 라이드
            engine_name="TrendInitiation",
            entry_factors=(
                f"확정 {rev_dir} (CHoCH/BOS 추세전환)",
                f"국면 {phase} (bias {bias:+.2f})",
                "ATR 기반 SL + R-multiple TP",
            ),
        )


__all__ = ["TrendInitiationSignalEngine", "is_enabled"]
