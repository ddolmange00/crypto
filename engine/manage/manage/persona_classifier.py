"""IMP-087 — PositionPersona 분류기 & SL/TP 라우터 (Phase 6-C 첫 항목, 2026-05-24).

목적
====
시장 컨텍스트(ATR / ADX / 1h 추세정렬 / vol regime / tier)에서 **페르소나**를 분류하고,
페르소나별로 SL/TP 배수를 동적 산출. position_adopter(IMP-101) + 신규 진입 신호 모두 공유.

페르소나
--------
- SWING_TREND   : ADX≥25 & with-trend          → 2.0 / 1.5 / 4.0 (×ATR; SL 2.0×ATR → TP2 4.0×ATR ≈ 2R runner)
- COUNTER_SCALP : ADX≥25 & against-trend       → 매우 타이트 0.9 / 0.8 / 1.5
- SCALP_REVERT  : ADX<18 (횡보)                → 빠른 익절 1.0 / 0.7 / 1.4
- SCALP_BURST   : 기본 (중간 ADX, with-trend)  → 1.5 / 1.2 / 2.5

회귀 보정 (자동)
- vol_bp>100 (고변동) : SL ×1.20
- vol_bp<30  (squeeze): SL ×0.90
- Small-alt           : SL ×0.85, TP2 ×0.90
- BTC + SWING_TREND   : TP2 ×1.10

안전 bound (env)
- CRYPTO_PERSONA_SL_MULT_MIN/MAX  (default 0.5 / 4.0)
- CRYPTO_PERSONA_TP_MULT_MIN/MAX  (default 0.3 / 6.0)
- CRYPTO_PERSONA_MAX_SL_PCT       (default 0.05 = entry 대비 5%)

라우터
------
`apply_persona_to_signal(signal, snapshot)` — TradeSignal 의 SL/TP 를 페르소나 기반으로 재산출.
default ON (env `CRYPTO_PERSONA_ROUTER_ENABLED`로 OFF 가능 — rollback용). bot.py 가 명시적으로 호출.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Any, Optional, Tuple

from engine.observe.analysis.indicators import adx as compute_adx
from engine.observe.analysis.technical import ema, wilder_atr
from engine.decide.signal.tier_classifier import (
    TIER_BTC,
    TIER_SMALL_ALT,
    classify_symbol_tier,
)

logger = logging.getLogger("persona_classifier")

PERSONA_SWING_TREND = "SWING_TREND"
PERSONA_SCALP_BURST = "SCALP_BURST"
PERSONA_SCALP_REVERT = "SCALP_REVERT"
PERSONA_COUNTER_SCALP = "COUNTER_SCALP"


from engine.infra.common.env import env_float as _env_float  # R1: env commons SSOT (byte-identical)


from engine.infra.common.env import env_bool as _env_bool  # R1: env commons SSOT (byte-identical)


def _clip(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _preserve_swing_enabled() -> bool:
    """IMP-273 — high-conviction/swing 신호를 persona 스캘프 강등에서 보호할지.

    OFF(default): 기존 동작 — 모든 신호의 SL/TP 를 persona 가 재산출.
    ON: ``trade_style=="swing"`` 또는 ``analysis_score>=임계`` 신호는 엔진 원본
        geometry(넓은 SL / 큰 TP)를 유지 → 수수료 게이트를 통과할 절대 변동 보존.
        횡보/역추세 regime 에서 persona 가 좋은 스윙 셋업을 0.7~0.8×ATR 스캘프로
        깎아 fee_edge 게이트에 전량 차단되던 문제(2026-05-31 실측) 차단.
    """
    return _env_bool("CRYPTO_PERSONA_PRESERVE_SWING_ENABLED", True)


def _preserve_min_score() -> int:
    return int(_env_float("CRYPTO_PERSONA_PRESERVE_MIN_SCORE", 75.0))


def _classify_persona_core(
    *, adx_value: Optional[float], with_trend: Optional[bool]
) -> Tuple[str, float, float, float]:
    """페르소나 + base ATR multiple 반환. with_trend=None 이면 SWING_TREND 차단."""
    a = adx_value if adx_value is not None else 0.0
    if a >= 25 and with_trend is True:
        return PERSONA_SWING_TREND, 2.0, 1.5, 4.0
    if a >= 25 and with_trend is False:
        return PERSONA_COUNTER_SCALP, 0.9, 0.8, 1.5
    if a < 18:
        return PERSONA_SCALP_REVERT, 1.0, 0.7, 1.4
    return PERSONA_SCALP_BURST, 1.5, 1.2, 2.5


def _compute_with_trend(snap: Any, is_long: bool) -> Optional[bool]:
    candles_1h = getattr(snap, "candles_1h", ()) or ()
    if len(candles_1h) < 51:
        return None
    closes_1h = [float(getattr(c, "close", 0)) for c in candles_1h]
    ema50 = ema(closes_1h, 50)
    if ema50 is None:
        return None
    last_close = closes_1h[-1]
    is_uptrend = last_close > ema50
    return (is_long and is_uptrend) or ((not is_long) and (not is_uptrend))


def _compute_adx_15m(snap: Any, period: int = 14) -> Optional[float]:
    candles = getattr(snap, "candles_15m", ()) or ()
    if len(candles) < 2 * period + 1:
        return None
    highs = [float(getattr(c, "high", 0)) for c in candles]
    lows = [float(getattr(c, "low", 0)) for c in candles]
    closes = [float(getattr(c, "close", 0)) for c in candles]
    v = compute_adx(highs, lows, closes, period=period)
    return v.adx if v is not None else None


def _compute_atr_mtf_blend(snap: Any, atr_15m: float, atr_period: int) -> float:
    """IMP-123 (2026-05-26): multi-TF ATR blend — squeeze 구간 SL 노이즈 면역.

    Default ON (env `CRYPTO_PERSONA_MTF_BLEND_ENABLED`). 활성 시:
        atr_eff = max(atr_15m, blend_factor × atr_1h)

    근거: 단일 15m ATR 이 squeeze 상태(BB walking, 횡보 마지막 단계)일 때
    raw 로 SL 잡으면 마이크로 노이즈와 구분 불가. 1h ATR 의 N% 를 floor
    로 두면 자연 변동성 회복 시점 도래 전에는 SL 폭이 작아지지 않는다.

    Returns:
        활성·blend 가능 → max(atr_15m, factor × atr_1h)
        비활성·1h 데이터 부족 → atr_15m 원본 그대로
    """
    if not _env_bool("CRYPTO_PERSONA_MTF_BLEND_ENABLED", True):
        return atr_15m
    candles_1h = getattr(snap, "candles_1h", ()) or ()
    if len(candles_1h) < atr_period + 1:
        return atr_15m
    atr_1h = wilder_atr(candles_1h, period=atr_period)
    if atr_1h is None or atr_1h <= 0:
        return atr_15m
    factor = _env_float("CRYPTO_PERSONA_MTF_BLEND_FACTOR", 0.25)
    if factor <= 0:
        return atr_15m
    blended = max(float(atr_15m), factor * float(atr_1h))
    return blended


def classify_persona(
    snap: Any,
    *,
    symbol: str,
    is_long: bool,
    atr_period: int = 14,
) -> Optional[Tuple[str, float, float, float, float]]:
    """(persona, sl_mult, tp1_mult, tp2_mult, atr) 반환. context 부족 시 None.

    snap 필수 속성: candles_15m, candles_1h, mark_price

    IMP-123 (2026-05-26): default ON 토글 (env로 OFF 가능 — rollback용) `CRYPTO_PERSONA_MTF_BLEND_ENABLED`
    가 ON 이면 atr_15m 을 max(atr_15m, 0.25·atr_1h) 로 보강해서 squeeze
    구간의 비정상 좁은 SL 을 자연스럽게 확장.
    """
    candles_15m = getattr(snap, "candles_15m", ()) or ()
    if len(candles_15m) < atr_period + 1:
        return None
    atr_val_15m = wilder_atr(candles_15m, period=atr_period)
    if atr_val_15m is None or atr_val_15m <= 0:
        return None
    atr_val = _compute_atr_mtf_blend(snap, float(atr_val_15m), atr_period)
    mark = float(getattr(snap, "mark_price", 0) or 0)
    if mark <= 0:
        # mark 없으면 마지막 캔들 close 사용
        try:
            mark = float(getattr(candles_15m[-1], "close", 0))
        except (AttributeError, IndexError, TypeError, ValueError):
            return None
    vol_bp = (atr_val / mark) * 10000.0 if mark > 0 else 0.0

    adx_val = _compute_adx_15m(snap, period=atr_period)
    with_trend = _compute_with_trend(snap, is_long)

    persona, sl_m, tp1_m, tp2_m = _classify_persona_core(
        adx_value=adx_val, with_trend=with_trend
    )

    # 변동성 regime
    if vol_bp > 100.0:
        sl_m *= 1.20
    elif vol_bp < 30.0:
        sl_m *= 0.90

    # Tier
    tier = classify_symbol_tier(symbol)
    if tier == TIER_SMALL_ALT:
        sl_m *= 0.85
        tp2_m *= 0.90
    elif tier == TIER_BTC and persona == PERSONA_SWING_TREND:
        tp2_m *= 1.10

    # Env bounds
    sl_min = _env_float("CRYPTO_PERSONA_SL_MULT_MIN", 0.5)
    sl_max = _env_float("CRYPTO_PERSONA_SL_MULT_MAX", 4.0)
    tp_min = _env_float("CRYPTO_PERSONA_TP_MULT_MIN", 0.3)
    tp_max = _env_float("CRYPTO_PERSONA_TP_MULT_MAX", 6.0)
    sl_m = _clip(sl_m, sl_min, sl_max)
    tp1_m = _clip(tp1_m, tp_min, tp_max)
    tp2_m = _clip(tp2_m, tp_min, tp_max)
    if tp2_m <= tp1_m:
        tp2_m = tp1_m * 1.5

    return persona, sl_m, tp1_m, tp2_m, atr_val


def derive_levels(
    *,
    entry_price: float,
    is_long: bool,
    mark_price: float,
    atr_val: float,
    sl_mult: float,
    tp1_mult: float,
    tp2_mult: float,
    max_sl_pct: Optional[float] = None,
    min_tp1_r: Optional[float] = None,
) -> Tuple[float, float, float]:
    """entry 기준 SL/TP1/TP2 가격 계산. 안전망 (mark 보호, hard-cap) 포함."""
    if max_sl_pct is None:
        max_sl_pct = _env_float("CRYPTO_PERSONA_MAX_SL_PCT", 0.05)
    sl_dist = atr_val * sl_mult
    if is_long:
        sl = entry_price - sl_dist
        tp1 = entry_price + atr_val * tp1_mult
        tp2 = entry_price + atr_val * tp2_mult
        if mark_price > 0 and mark_price <= sl:
            sl = mark_price - 0.5 * atr_val
    else:
        sl = entry_price + sl_dist
        tp1 = entry_price - atr_val * tp1_mult
        tp2 = entry_price - atr_val * tp2_mult
        if mark_price > 0 and mark_price >= sl:
            sl = mark_price + 0.5 * atr_val
    if max_sl_pct > 0 and entry_price > 0:
        max_dist = entry_price * max_sl_pct
        if abs(sl - entry_price) > max_dist:
            sl = entry_price - max_dist if is_long else entry_price + max_dist
    min_tp1_r_f = float(min_tp1_r or 0.0)
    if min_tp1_r_f > 0:
        risk_dist = abs(entry_price - sl)
        if risk_dist > 0:
            min_tp1_dist = risk_dist * min_tp1_r_f
            min_tp2_dist = risk_dist * max(min_tp1_r_f * 1.5, min_tp1_r_f + 0.5)
            if is_long:
                tp1 = max(tp1, entry_price + min_tp1_dist)
                if tp2 <= tp1:
                    tp2 = max(tp2, entry_price + min_tp2_dist)
            else:
                tp1 = min(tp1, entry_price - min_tp1_dist)
                if tp2 >= tp1:
                    tp2 = min(tp2, entry_price - min_tp2_dist)
    return sl, tp1, tp2


def apply_persona_to_signal(signal: Any, snap: Any) -> Tuple[Any, Optional[str]]:
    """TradeSignal 에 페르소나 기반 SL/TP 재산출 적용. (new_signal, persona) 반환.

    env `CRYPTO_PERSONA_ROUTER_ENABLED` (default ON) — OFF 시 (signal, None) 반환.
    snap 부재 / context 부족 시도 (signal, None) — 원본 보존.
    """
    if not _env_bool("CRYPTO_PERSONA_ROUTER_ENABLED", True):
        return signal, None
    if snap is None:
        return signal, None

    # IMP-273 (B): preserve high-conviction / swing-intent signals from scalp
    # downgrade. Persona crush (TP 0.7~0.8×ATR in chop/counter-trend) makes good
    # swing setups fail the fee-edge gate; keep their native geometry instead.
    if _preserve_swing_enabled():
        style = str(getattr(signal, "trade_style", "") or "").lower()
        score = int(getattr(signal, "analysis_score", 0) or 0)
        if style == "swing" or score >= _preserve_min_score():
            logger.info(
                "IMP-273 persona PRESERVE %s side=%s score=%d style=%s — native geometry kept",
                getattr(signal, "symbol", "?"), getattr(signal, "side", "?"), score, style,
            )
            return signal, None

    is_long = (str(getattr(signal, "side", "")).lower() == "long")
    result = classify_persona(
        snap, symbol=signal.symbol, is_long=is_long,
        atr_period=int(_env_float("CRYPTO_PERSONA_ATR_PERIOD", 14.0)),
    )
    if result is None:
        return signal, None
    persona, sl_m, tp1_m, tp2_m, atr_val = result
    mark = float(getattr(snap, "mark_price", 0) or signal.entry_price)
    sl, tp1, tp2 = derive_levels(
        entry_price=float(signal.entry_price),
        is_long=is_long,
        mark_price=mark,
        atr_val=atr_val,
        sl_mult=sl_m,
        tp1_mult=tp1_m,
        tp2_mult=tp2_m,
        min_tp1_r=_env_float("CRYPTO_PERSONA_MIN_TP1_R", 1.0),
    )
    # SL 조임 금지 — 고정 거동(대표님 2026-07-08 방식 확정, env 토글 아님):
    # persona 는 구조 지지선 기반 넓은 스톱을 *좁히지 않는다*. persona 재산출 SL 이 원본 엔진 SL
    # 보다 좁으면(진입 쪽으로 당기면) persona 전체를 skip 하고 원본(넓은) SL+TP geometry 를 유지한다.
    # persona 가 SL 을 *넓히는* 통과 분기(SWING_TREND 2.0×ATR 등)는 정상 적용 — 이 게이트는 조임만
    # 차단한다(통과 분기의 TP 는 persona TP 로 재산출되며 이 게이트 범위 밖).
    # 근거 = 타이트 스톱 payoff 0.54 vs 넓은 스톱 1.27(2026-07-08 실측). 안전 가드: 원본이 sane
    # 범위(≤MAX_SL_PCT, 파라미터)로 넓을 때만 보존 — 원본이 cap 초과(degenerate/near-zero SL 포함)면
    # fall-through 시켜 persona 가 5% cap 을 적용하게 한다(over-wide 원본 방어).
    orig_sl = float(getattr(signal, "stop_loss", 0) or 0)
    _entry = float(getattr(signal, "entry_price", 0) or 0)
    if orig_sl > 0 and _entry > 0:
        _narrower = (sl > orig_sl) if is_long else (sl < orig_sl)
        _max_sl_pct = _env_float("CRYPTO_PERSONA_MAX_SL_PCT", 0.05)
        _orig_sane = abs(_entry - orig_sl) / _entry <= _max_sl_pct
        if _narrower and _orig_sane:
            logger.info(
                "PERSONA SL 조임거부 %s side=%s persona=%s SL %.6f→%.6f — 원본(넓은) 유지",
                getattr(signal, "symbol", "?"), getattr(signal, "side", "?"),
                persona, orig_sl, sl,
            )
            return signal, None
    # SL/TP 가 NaN / 무한 / inverted 면 원본 보존
    if not (sl > 0 and tp1 > 0 and tp2 > 0):
        return signal, None
    if is_long and not (sl < signal.entry_price < tp1 < tp2):
        return signal, None
    if (not is_long) and not (tp2 < tp1 < signal.entry_price < sl):
        return signal, None

    new_signal = dataclasses.replace(
        signal,
        stop_loss=sl,
        take_profit_1=tp1,
        take_profit_2=tp2,
        preset_name=f"{getattr(signal, 'preset_name', '') or ''}+PERSONA_{persona}".strip("+"),
    )
    logger.info(
        "IMP-087 PERSONA %s %s persona=%s SL %.6f→%.6f TP1 %.6f→%.6f TP2 %.6f→%.6f",
        signal.symbol, signal.side, persona,
        signal.stop_loss, sl,
        signal.take_profit_1, tp1,
        signal.take_profit_2, tp2,
    )
    return new_signal, persona


__all__ = [
    "PERSONA_SWING_TREND",
    "PERSONA_SCALP_BURST",
    "PERSONA_SCALP_REVERT",
    "PERSONA_COUNTER_SCALP",
    "classify_persona",
    "derive_levels",
    "apply_persona_to_signal",
    "_preserve_swing_enabled",
    "_preserve_min_score",
]
