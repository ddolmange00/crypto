"""Wyckoff Spring long signal engine.

Entry conditions (BTC/ETH/SOL/XRP long):
1. swing_low = min(low) over the last 20~50 prior 15m bars (excluding the
   current two-candle pattern window).
2. A "spring" candle within the last 2 bars wicks BELOW swing_low (low < swing_low)
   but closes AT OR ABOVE swing_low on the same bar OR the next bar reclaims it
   (close >= swing_low).
3. The spring (penetration) candle's volume >= avg_volume(prior 20) × 1.5.
4. The reclaim candle's volume < the spring candle's volume (effort-result drop).
5. Last candle close > swing_low (false breakdown confirmed).

Risk:
- SL  = swing_low - ATR(14) × 0.3
- TP1 = entry + 1.5R
- TP2 = entry + 3.0R   (R = entry - SL)

trade_style="swing". Higher-TF trend agnostic — confluence.block_long honoured.
"""

from __future__ import annotations

from typing import List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.technical import wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal



_SWING_LOOKBACK = 50          # 기본 최대 swing low 탐색 범위 (4h/1d)
_SWING_LOOKBACK_MIN = 20      # 최소 탐색 범위
_PATTERN_WINDOW = 2           # 스프링·리클레임 후보 윈도우 (마지막 2봉)
_VOL_AVG_PERIOD = 20
_ATR_PERIOD = 14
_MIN_CANDLES = _SWING_LOOKBACK + _PATTERN_WINDOW + _ATR_PERIOD + 5  # 71+

# IMP-075 (2026-05-24): 하드코딩 _SPRING_VOL_MULT / _SL_ATR_MULT 제거.
# resolver 채택 — tier × style × regime 동적 임계.
# Wyckoff Spring 특성: SL 매우 타이트(0.3×ATR) → resolver atr_sl_mult × 0.2 factor 사용.
_DEFAULT_VOL_MULT = 1.5            # 이전 _SPRING_VOL_MULT
_DEFAULT_SL_ATR_FACTOR = 0.30      # 이전 _SL_ATR_MULT (Wyckoff 고유 factor)

from engine.decide.signal.threshold_resolver import resolve as _resolve_th

# H-04: TF별 swing lookback 고정 (검수 §H-04)
# 15m=20봉(5h), 1h=30봉(30h), 4h/1d=50봉 그대로
_BAR_SECONDS_15M = 15 * 60
_BAR_SECONDS_1H = 60 * 60


def _infer_bar_seconds(candles: List[Candle]) -> int:
    if len(candles) >= 2:
        delta = candles[-1].timestamp - candles[-2].timestamp
        seconds = int(delta.total_seconds())
        if seconds > 0:
            return seconds
    return _BAR_SECONDS_15M


def _swing_lookback_for(candles: List[Candle]) -> int:
    secs = _infer_bar_seconds(candles)
    if secs <= _BAR_SECONDS_15M:
        return 20
    if secs <= _BAR_SECONDS_1H:
        return 30
    return _SWING_LOOKBACK


def _avg_volume(candles: List[Candle], end_exclusive: int, period: int) -> Optional[float]:
    start = end_exclusive - period
    if start < 0:
        return None
    window = candles[start:end_exclusive]
    if len(window) < period:
        return None
    total = sum(c.volume for c in window)
    return total / period if period > 0 else None


class WyckoffSpringEngine:
    """Detect false breakdown of a 20~50 bar swing low (Wyckoff Spring)."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:

        candles = snapshot.candles_15m
        if len(candles) < _MIN_CANDLES:
            return None

        analysis = analyze_snapshot(snapshot)
        # block_long 처리: 기존=즉시 self-abort. §16 B5 reversal-bear-bypass shadow: *방향성* bear block
        # (has_safety_block False)만 면제해 패턴 검출을 계속하되, 발화점에서 **shadow 기록 후 return None**
        # (실발화 X = 행동 무변경). 비방향 *안전* 하드블록(volatility/event/stand_down)은 항상 self-abort.
        _bypass_shadow = False
        if analysis.block_long:
            from engine.risk.risk.direction_block import has_safety_block
            from engine.learn.review.reversal_bypass_shadow import reversal_bypass_shadow_enabled
            if (not reversal_bypass_shadow_enabled()) or has_safety_block(analysis):
                return None
            _bypass_shadow = True   # 방향성 bear block_long — SHADOW would-fire 측정 위해 계속

        last = candles[-1]
        prev = candles[-2]

        # ---- 1. swing low over the prior TF별 고정 봉수 (exclude the pattern window) ----
        lookback = _swing_lookback_for(candles)
        swing_end = len(candles) - _PATTERN_WINDOW  # exclusive
        swing_start = max(0, swing_end - lookback)
        swing_window = candles[swing_start:swing_end]
        if len(swing_window) < min(lookback, _SWING_LOOKBACK_MIN):
            return None
        swing_low = min(c.low for c in swing_window)
        if swing_low <= 0:
            return None

        # ---- 2. Identify spring candle inside last 2 bars ----
        # Spring candle: low < swing_low. Reclaim: close >= swing_low.
        spring_idx: Optional[int] = None
        reclaim_idx: Optional[int] = None

        if prev.low < swing_low:
            spring_idx = len(candles) - 2
            if prev.close >= swing_low:
                reclaim_idx = spring_idx  # same bar reclaim
            elif last.close >= swing_low:
                reclaim_idx = len(candles) - 1
        elif last.low < swing_low and last.close >= swing_low:
            # Spring on the last bar with same-bar reclaim
            spring_idx = len(candles) - 1
            reclaim_idx = spring_idx

        if spring_idx is None or reclaim_idx is None:
            return None

        # 5. Final close must be back above swing low (false breakdown confirmed)
        if last.close <= swing_low:
            return None

        spring_candle = candles[spring_idx]
        reclaim_candle = candles[reclaim_idx]

        # IMP-075: tier × style × regime 기반 동적 임계 (config/profiles YAML).
        try:
            _th = _resolve_th(snapshot.symbol, "scalp", getattr(snapshot, "regime", "neutral"), vol_state=getattr(snapshot, "vol_state", None))
            _vol_mult = float(_th.get("vol_mult", _DEFAULT_VOL_MULT))
            # Wyckoff Spring 의 SL 은 ATR × 0.30 (고유 factor). resolver atr_sl_mult
            # 가 너무 크면 Wyckoff 의 타이트 SL 정신 깨짐 → factor 곱으로 비율 유지.
            _resolved_sl_mult = float(_th.get("atr_sl_mult", 1.50))
            _sl_atr_factor = _DEFAULT_SL_ATR_FACTOR * (_resolved_sl_mult / 1.50)
        except (ImportError, KeyError, ValueError, TypeError):
            _vol_mult = _DEFAULT_VOL_MULT
            _sl_atr_factor = _DEFAULT_SL_ATR_FACTOR

        # ---- 3. Volume on spring candle >= avg(prior 20) × vol_mult (tier별) ----
        avg_vol = _avg_volume(candles, spring_idx, _VOL_AVG_PERIOD)
        if avg_vol is None or avg_vol <= 0:
            return None
        if spring_candle.volume < _vol_mult * avg_vol:
            return None

        # ---- 4. Reclaim volume must be lower (effort-result divergence) ----
        # When spring and reclaim are the same bar, skip this check.
        if reclaim_idx != spring_idx:
            if reclaim_candle.volume >= spring_candle.volume:
                return None

        # ---- Risk / TP ----
        atr_value = wilder_atr(candles, _ATR_PERIOD)
        if atr_value is None or atr_value <= 0:
            return None

        entry = last.close
        stop_loss = swing_low - _sl_atr_factor * atr_value
        risk_per_unit = entry - stop_loss
        if risk_per_unit <= 0:
            return None
        take_profit_1 = entry + 1.5 * risk_per_unit
        take_profit_2 = entry + 3.0 * risk_per_unit

        adjusted = apply_sltp_multiplier(
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_2,
            multiplier=analysis.volatility.sltp_multiplier,
            side="long",
        )

        reason = (
            f"Wyckoff Spring: swing_low={swing_low:.4f} fake-break, "
            f"spring_vol={spring_candle.volume:.0f} (>={_vol_mult:.1f}x avg), "
            f"reclaim_vol={reclaim_candle.volume:.0f}; analysis={analysis.verdict}"
        )

        # 심화 배치5: spring 봉 기준 graded setup 조건 emit (측정봉 일치 — generic[-1] 불일치 해소).
        from trade.strategy.engines.setup_primitives import spring_bar_conditions
        _setup_cond = spring_bar_conditions(
            spring_volume=spring_candle.volume,
            avg_volume=avg_vol,
            reclaim_volume=reclaim_candle.volume,
            same_bar=(reclaim_idx == spring_idx),
            sweep_depth=swing_low - spring_candle.low,
            atr=atr_value,
            vol_mult=_vol_mult,
        )

        signal = TradeSignal(
            symbol=snapshot.symbol,
            side="long",
            entry_price=entry,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or take_profit_1,
            take_profit_2=adjusted["take_profit_2"] or take_profit_2,
            reason=reason,
            analysis_score=analysis.score + 5,  # 거짓 이탈 진입 보너스
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="swing",
            engine_name="WyckoffSpring",
            entry_factors=(
                f"스프링: 스윙로우({swing_low:.2f}) 침범 후 회복",
                f"스프링 거래량 {spring_candle.volume:.0f} ({_vol_mult:.1f}x↑)",
                f"리클레임 거래량 감소(에포트-리절트)",
            ),
            setup_conditions=_setup_cond,
        )
        if _bypass_shadow:
            # 방향성 bear block 으로 막혔을 would-fire — shadow 기록만 하고 실발화 X(observe).
            from engine.learn.review.reversal_bypass_shadow import record_reversal_bypass_would_fire
            record_reversal_bypass_would_fire(snapshot, signal, engine="WyckoffSpring", analysis=analysis)
            return None
        return signal
