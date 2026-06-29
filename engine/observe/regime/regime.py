"""장세 판별 모듈 — 상승장 / 횡보장 / 하락장 자동 분류.

판별 신호 (4가지 결합):
1. 1d EMA(50) 기울기 — 최근 N봉의 EMA50 변화율 (+ → bull bias, - → bear)
2. 1d 종가 vs EMA(50) — 위면 bull bias, 아래면 bear
3. ADX (1d, period=14) — >25면 명확 추세, <20면 횡보
4. ADX의 +DI vs -DI — 어느 쪽이 우세

장세 결정:
- bull: EMA50 상향 + close > EMA50 + ADX>20 + +DI > -DI
- bear: EMA50 하향 + close < EMA50 + ADX>20 + -DI > +DI
- range: ADX < 20 또는 위 조건 모순

⚠️ regime = **소프트 prior** (DIRECTION_LOGIC_REDESIGN·feedback_redesign_doctrine 2026-06-15):
방향은 setup 주도(지지롱/저항숏). regime 은 방향을 *hard-veto 하지 않는다*.
⚠️ regime.score 는 confluence 숫자 score 에 **가중되지 않는다** — confluence.py 에서 score 확정(:373)
*이후* classify_regime(:376) 이 호출되므로 reasons/표시 전용(reasons_long/reasons_short 에만 append).
방향영향은 MTF(multi_timeframe.weighted_score)·market_bias 채널로만 흐른다(도리#1).
(구 "bull 숏차단 / bear 롱차단" 방향-veto 정책은 폐기됨 — allow_long/allow_short/short_tp_mode dead 프로퍼티
2026-06-22 제거, 도리#1 회귀 방지.)

Refs: #71 Adaptive Strategies, #80 RSI Regime, #81 ADX, #100 Regime-aware Weighting
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

# R3 (2026-06-13): engine.observe.analysis.indicators/technical 는 *함수레벨 lazy import*. engine.observe.analysis
# 패키지 __init__ 이 confluence(→regime 의존)를 eager import 하므로, regime 이 engine.observe.regime/ 로
# 물리이동돼도 module-load 시 analysis.__init__ 을 트리거하지 않게 디커플(순환 차단). 동작 byte-identical.


# 장세 상수
REGIME_BULL = "bull"
REGIME_RANGE = "range"
REGIME_BEAR = "bear"

# ADX 임계값
_ADX_TREND_MIN = 20.0     # 이하 → 횡보 (no trend)
_ADX_STRONG = 25.0        # 이상 → 명확 추세
# EMA 기울기 임계 (5봉 변화율 %)
_EMA_SLOPE_MIN_PCT = 0.5  # ±0.5% 이상이면 명확한 기울기


@dataclass(frozen=True)
class RegimeReport:
    regime: str               # REGIME_BULL / RANGE / BEAR
    confidence: str           # "high" / "medium" / "low"
    score: int                # -100 (강한 bear) ~ +100 (강한 bull)
    adx_value: Optional[float]
    plus_di: Optional[float]
    minus_di: Optional[float]
    ema50: Optional[float]
    ema_slope_pct: Optional[float]
    close: Optional[float]
    reasons: tuple
    # NOTE: allow_long/allow_short/short_tp_mode 방향-veto 프로퍼티 제거됨(2026-06-22). regime=소프트 prior,
    # 방향차단 안 함(도리#1). 소비처는 .regime/.score/.reasons 만 사용. TP 모드는 trade_style/persona 가 결정.


def _ema_slope_pct(closes: Sequence[float], period: int = 50, lookback: int = 5) -> Optional[float]:
    """EMA(period)의 최근 lookback봉 동안의 변화율 (%).

    + → 상향 기울기, - → 하향 기울기
    """
    if len(closes) < period + lookback:
        return None
    from engine.observe.analysis.technical import ema_series   # R3 lazy(순환 차단)
    series = ema_series(list(closes), period)
    if len(series) < lookback + 1:
        return None
    prev = series[-lookback - 1]
    curr = series[-1]
    if prev <= 0:
        return None
    return (curr - prev) / prev * 100.0


def classify_regime(snapshot: object) -> RegimeReport:
    """1d 캔들 기반 장세 판별.

    1d 캔들이 부족하면 4h 캔들로 fallback.
    """
    from engine.observe.analysis.indicators import adx          # R3 lazy(순환 차단)
    from engine.observe.analysis.technical import ema_series     # R3 lazy(순환 차단)
    candles = list(getattr(snapshot, "candles_1d", ()) or ())
    if len(candles) < 65:
        # 1d 부족 → 4h로 fallback (4h 6개 ≈ 1d 1개)
        candles = list(getattr(snapshot, "candles_4h", ()) or ())

    if len(candles) < 30:
        # 데이터 부족 → range 보수
        return RegimeReport(
            regime=REGIME_RANGE,
            confidence="low",
            score=0,
            adx_value=None,
            plus_di=None,
            minus_di=None,
            ema50=None,
            ema_slope_pct=None,
            close=None,
            reasons=("insufficient_candles",),
        )

    closes = [c.close for c in candles]
    highs = [c.high for c in candles]
    lows = [c.low for c in candles]
    last_close = closes[-1]

    # EMA(50) + 기울기 — 봉 부족 시 EMA(20)로 fallback
    ema_period = 50 if len(closes) >= 50 else 20
    ema_series_vals = ema_series(closes, ema_period)
    ema_last = ema_series_vals[-1] if ema_series_vals else None
    slope_pct = _ema_slope_pct(closes, period=ema_period, lookback=5)

    # ADX
    adx_v = adx(highs, lows, closes, period=14)

    score = 0
    reasons = []

    # 1. close vs EMA
    if ema_last is not None:
        if last_close > ema_last:
            score += 25
            reasons.append(f"close>{ema_period}ma(+25)")
        else:
            score -= 25
            reasons.append(f"close<{ema_period}ma(-25)")

    # 2. EMA 기울기
    if slope_pct is not None:
        if slope_pct > _EMA_SLOPE_MIN_PCT:
            score += 25
            reasons.append(f"slope+{slope_pct:.2f}%(+25)")
        elif slope_pct < -_EMA_SLOPE_MIN_PCT:
            score -= 25
            reasons.append(f"slope{slope_pct:.2f}%(-25)")
        else:
            reasons.append(f"slope flat {slope_pct:+.2f}%(0)")

    # 3. ADX
    if adx_v is not None:
        if adx_v.adx >= _ADX_STRONG:
            # 강한 추세 — DI 방향이 score 부호 결정
            if adx_v.plus_di > adx_v.minus_di:
                score += 30
                reasons.append(f"ADX{adx_v.adx:.0f} +DI>−DI(+30)")
            else:
                score -= 30
                reasons.append(f"ADX{adx_v.adx:.0f} −DI>+DI(-30)")
        elif adx_v.adx >= _ADX_TREND_MIN:
            # 약한 추세 — 약한 가산
            if adx_v.plus_di > adx_v.minus_di:
                score += 15
            else:
                score -= 15
            reasons.append(f"ADX{adx_v.adx:.0f}(±15)")
        else:
            # 횡보 — 추세 점수 없음
            reasons.append(f"ADX{adx_v.adx:.0f} chop")

    # 장세 결정
    abs_score = abs(score)
    if score >= 50:
        regime = REGIME_BULL
        confidence = "high" if abs_score >= 70 else "medium"
    elif score <= -50:
        regime = REGIME_BEAR
        confidence = "high" if abs_score >= 70 else "medium"
    else:
        regime = REGIME_RANGE
        confidence = "medium" if abs_score >= 25 else "low"

    return RegimeReport(
        regime=regime,
        confidence=confidence,
        score=int(max(-100, min(100, score))),
        adx_value=adx_v.adx if adx_v else None,
        plus_di=adx_v.plus_di if adx_v else None,
        minus_di=adx_v.minus_di if adx_v else None,
        ema50=ema_last,
        ema_slope_pct=slope_pct,
        close=last_close,
        reasons=tuple(reasons),
    )
