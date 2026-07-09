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
default ON (코드) — `CRYPTO_SUPPORT_DIP_LONG_ENABLED` (paper 관측). 하락추세 block_long 면제
(`CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK` default ON, *방향성 bear 차단만* — 비방향 안전블록은 유지).
capitulation(falling-knife) 진입은 별도 차단(Codex 2026-06-08, 5y 데이터).
"""
from __future__ import annotations

import os
from typing import Any, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.key_levels import analyze_key_levels
from engine.observe.analysis.reversal_candle import detect_reversal_candles
from engine.observe.analysis.technical import (
    candle_values,
    rsi,
    trend_direction_from_candles,
    wilder_atr,
)
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import MarketSnapshot
from engine.decide.signal.trend_pullback import TradeSignal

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


def _require_reversal_candle() -> bool:
    """SupportDip 반전캔들 확정 필수 여부. 기본 False(완화 2026-07-10 대표님).

    주요 지지선 '닿음'(근접)만으로 첫 진입 허용 — 대표님 "지지선 닿거나 닿고 반등이면 롱".
    반등 확인·포지션 보강은 2차진입 예산(max_total_margin_pct + ladder)이 담당하므로 첫 진입을
    반전캔들 확정까지 요구할 필요 없음. falling-knife 는 위 capitulation 가드가 별도 차단.
    반전캔들 확정 시 analysis_score 가점(품질 반영). =1 이면 기존(반전캔들 필수) 롤백."""
    return os.environ.get("CRYPTO_SUPPORT_DIP_REQUIRE_REVERSAL", "0").strip().lower() in (
        "1", "true", "yes", "on"
    )


def _reversal_quality_bonus() -> int:
    """반전캔들 확정 시 analysis_score 가점(2026-07-10). '닿음'(반전 없음) vs '닿고 반등'(반전 확정)
    품질 차등 — 반등 확인된 진입에 등급 우대 → 큰 사이즈, 단순 닿음은 낮은 등급 → scout 사이즈.
    confluence_bonus(at_support +8)와 동일 스케일 기본. 0 = 가점 없음."""
    try:
        return int(os.environ.get("CRYPTO_SUPPORT_DIP_REVERSAL_BONUS", "8"))
    except (TypeError, ValueError):
        return 8


def _sl_atr_factor() -> float:
    try:
        return float(os.environ.get("CRYPTO_SUPPORT_DIP_SL_ATR_FACTOR", "0.5"))
    except (TypeError, ValueError):
        return 0.5


_FALSE_SET = ("0", "false", "no", "off", "")


def is_enabled() -> bool:
    """default ON(코드) — 역추세 dip-buy. paper 관측 중. (docstring 과거 'OFF' = drift, 코드 기준 ON.)"""
    return os.environ.get("CRYPTO_SUPPORT_DIP_LONG_ENABLED", "1").strip().lower() not in _FALSE_SET


def _bypass_bear_block() -> bool:
    """regime block_long(하락추세 차단) 면제 여부. default ON.

    근본 버그(4-agent anatomy 2026-06-08 + 라이브 BTC/SOL 출혈): 이 엔진은 *하락추세+주요지지선
    dip-buy* 가 목적인데, 기존 첫 줄 `if analysis.block_long: return None` 이 바로 그 하락추세
    (confluence REGIME_BEAR high/med·MTF BEAR_ALIGNED/DEAD_CAT)에서 self-abort → 설계 목적 자체를
    무력화. 즉 "진짜 롱자리(지지반등)인데 하락추세라 차단"되어 그 자리에 숏만 치던 원인.

    안전: 이 엔진의 자체 4중 confluence(1h 하락추세 + 15m 과매도 + 주요지지 강도≥4 + 15m 반전캔들
    확정) + SL<지지선 이 block_long 보다 *엄격한* 게이트다. 5y 데이터(지지반등 롱 하락장서도 +EV,
    고품질셀 +0.5%/trade) 뒷받침. OFF=기존 동작(self-abort). gate_policy 변경 → Codex 검증·paper 관측."""
    return os.environ.get("CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK", "1").strip().lower() not in _FALSE_SET


def _capitulation_guard_enabled() -> bool:
    """과매도 dip-buy 가 1h capitulation(falling-knife)이면 진입 보류. default ON (Codex S2 2026-06-08)."""
    return os.environ.get("CRYPTO_SUPPORT_DIP_CAPIT_GUARD", "1").strip().lower() not in _FALSE_SET


def _bottoming_reactivation_enabled() -> bool:
    """S2-(c) 반창고 수술: capitulation guard 2-state — bottoming(소진 후 확정 bullish CHoCH)에서
    dip-buy 재활성(끝물 롱). default ON. OFF=기존 차단-only 거동(rollback)."""
    return os.environ.get("CRYPTO_SUPPORT_DIP_BOTTOMING_REACTIVATE", "1").strip().lower() not in _FALSE_SET


def _is_bottoming(snapshot: Any) -> bool:
    """snapshot.trend_phase 가 BOTTOMING(소진 후 확정 bullish CHoCH + RSI 회복)인가. 미산출/타 국면 → False.
    bottoming 은 classify_trend_phase cascade 상 *확정 bullish_flip 필수* → 낙하칼 안전."""
    tp = getattr(snapshot, "trend_phase", None)
    if tp is None:
        return False
    try:
        from engine.observe.regime.trend_phase import PHASE_BOTTOMING
        return str(getattr(tp, "phase", "")) == PHASE_BOTTOMING
    except Exception:  # noqa: BLE001 — import 드리프트 시 보수(재활성 안 함=기존 차단 유지)
        return False


# 안전블록 SSOT 는 engine/risk/risk/direction_block.py 로 이전(§16 B5 — 전 reversal 엔진 공유).
# 호환 alias 유지(behavior-identical, 호출부 무변경).
from engine.risk.risk.direction_block import has_safety_block as _has_safety_block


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
        # block_long 차단 처리: bypass OFF → 기존 self-abort. bypass ON → *방향성 bear 차단만* 면제
        # (REGIME_BEAR/MTF BEAR/DEAD_CAT — 이 엔진의 목적인 하락추세 dip-buy). 단 비방향 *안전*
        # 하드블록(event_risk/volatility/stand_down)은 bypass 여도 항상 유지(Codex S1).
        if analysis.block_long:
            if not _bypass_bear_block() or _has_safety_block(analysis):
                return None

        # 1. 하락추세 (1h EMA20<EMA50)  ← 이 엔진은 *하락추세에서만* 발화(역추세 dip-buy)
        if trend_direction_from_candles(candles_1h, 20, 50) != "bearish":
            return None

        # Codex S2 (5y 데이터): 과매도 dip-buy 가 *capitulation*(고거래량 급락=falling knife)이면
        # 반전캔들만으론 부족 — 76.9% 추가붕괴(net -0.23%). 1h capitulation(RSI<30+vol≥2x+급락)이면
        # 진입 보류(=SR 게이트가 그 자리 숏을 허용하는 셀과 동일). default ON, env 로 off.
        if _capitulation_guard_enabled():
            try:
                # decouple: 순수 탐지 함수 직접 호출(SR 게이트 예외 flag 와 분리, Codex S2).
                from engine.execute.execution.support_resistance_gate import detect_capitulation_breakdown
                if detect_capitulation_breakdown(snapshot):
                    # S2-(c) 반창고 수술 (2026-06-30, MARKET_PHASE_READING_REDESIGN §3-2): capitulation
                    # *2-state*. 진행중(falling-knife)엔 차단 유지하되, TrendPhase 가 **bottoming**(소진 후
                    # 확정 bullish CHoCH + RSI 회복)이면 **재활성**(대표님 "끝물 롱"). bottoming 은
                    # classify_trend_phase cascade 상 확정 bullish_flip 필수 → 낙하칼(76.9% 추가붕괴) 안전.
                    # 과거 차단-only 라 진짜 바닥에서도 못 들어갔다(끝물 롱 미진입 근본). env 롤백 가능.
                    if not (_bottoming_reactivation_enabled() and _is_bottoming(snapshot)):
                        return None
                    import logging
                    logging.getLogger(__name__).info(
                        "[support_dip] capitulation guard RE-ACTIVATED (bottoming) %s — 끝물 롱 허용",
                        getattr(snapshot, "symbol", "?"))
            except Exception as _capit_exc:  # noqa: BLE001 — 가드 실패는 fail-soft(엔진 4중 confluence
                # +반전캔들이 base 안전장치). 단 silent 아님 — 표면화(S3 관측).
                import logging
                logging.getLogger(__name__).debug(
                    "[support_dip] capitulation guard failed (ignored): %s", _capit_exc)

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

        # 4. 15m 반전캔들 — ⭐완화(2026-07-10 대표님): 필수→선택. 지지선 '닿음'만으로 첫 진입 허용
        # ("닿거나 닿고 반등" — 반등확인은 2차진입 예산이 보강). 방향성 패턴만(도지/인사이드 제외).
        # 반전캔들 확정 시 아래 analysis_score 가점(품질↑). 필수 복원 = CRYPTO_SUPPORT_DIP_REQUIRE_REVERSAL=1.
        rev_patterns = [
            p for p in detect_reversal_candles(list(candles_15m), "long")
            if p not in _AMBIGUOUS_PATTERNS
        ]
        if _require_reversal_candle() and not rev_patterns:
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
            # ⭐2026-07-10: 반전캔들 확정 시 품질 가점('닿고 반등' 우대). 단순 '닿음'은 가점 0(낮은 등급).
            analysis_score=(analysis.score + int(getattr(report, "confluence_bonus", 0))
                            + (_reversal_quality_bonus() if rev_patterns else 0)),
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="scalp",   # 역추세 = 타이트 관리
            engine_name="SupportDipLong",
            entry_factors=(
                "하락추세 역진입(1h EMA20<EMA50)",
                f"RSI {rsi_val:.0f} 과매도(과대낙폭)",
                f"주요 지지선 {support.level_type} {support.price:.2f}(강도{support.strength})",
                "15m 반전캔들 확정",
            ),
        )
