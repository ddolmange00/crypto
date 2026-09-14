"""Closed-bar extreme-funding contrarian fade evidence for RF4.

First field-based detector: it consumes the ``funding_rate`` Observed field that
the manifest declares as a :class:`StrategyFieldRequirement`. Quality, freshness
and source enforcement is owned by ``strategy/requirements.py`` (the gate runs
before any detector — ``strategy/evaluator.py``); this detector only reads the
admitted value, so there is no duplicated field validation here.

All firing thresholds are legacy-inherited dials from
``trade/strategy/engines/funding_contrarian_signal.py``: |funding| >= 0.0005
(:40,:65), 1h ADX(14) < 25 (:41,:83-84), 1h EMA20/50 weak/strong multipliers
1.005/0.995 (:99,:136), 15m RSI guards 25/75 (:42-43,:102,:139), min bars 50/52
(:44-45), stop distance 1.2 x ATR(15m) (:104,:140). The 15m ATR is computed on
the prior (trigger-excluded) window per the RF1 closed-bar discipline so the
trigger bar cannot move its own stop distance; the 1h ADX gate runs on the legacy
``rf4_lookback_1h`` closed series.

The 1h EMA pair is the ONE exception to that narrow window: ``primitives.ema`` computes over
exactly ``ema_lookback(period)`` observations and raises below that, so the EMA input is a
separate WIDER slice (``ema_lookback(rf4_ema_slow_period)`` = 150 H1 bars at the default 50).
The ADX/RSI/ATR windows keep their legacy widths — only the EMA reads the wide series, and
``ema`` truncates it itself so the value never depends on how deep the fetch happened to be.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import CandleBar, MarketOverlay, MarketRegime, Timeframe, gating_overlays
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)
from auto_trade.strategies.pattern_primitives import (
    warmed_wilder_adx,
    warmed_wilder_atr,
    warmed_wilder_rsi,
    wilder_adx_lookback,
    wilder_lookback,
)
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    clamp01,
    close_referenced_stop_band,
    detection,
    ema_lookback,
    integer_parameter,
    parameter,
    trend_ema,
    usable,
)


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 12.5h — 구 리터럴 50봉 @M15
RF4_LOOKBACK_15M_SECONDS = 750 * 60
RF4_LOOKBACK_15M_DEFAULT = bars_in(RF4_LOOKBACK_15M_SECONDS, Timeframe.M15)
#: 52h — 구 리터럴 52봉 @H1
RF4_LOOKBACK_1H_SECONDS = 52 * 60 * 60
RF4_LOOKBACK_1H_DEFAULT = bars_in(RF4_LOOKBACK_1H_SECONDS, Timeframe.H1)

_STRATEGY = "RF4_funding_fade_scalp"
_ANCHOR_KINDS = frozenset(
    {AnchorKind.REJECTION_BODY.value, AnchorKind.PRIOR_STOP.value}
)
# Legacy had no primary-regime concept — its only trend gate was 1h ADX < 25.
# In the V3 regime vocabulary that gate maps to the non-trending regimes;
# UNKNOWN is excluded fail-closed (mirrors the requirement gate in the spec).
_ALLOWED_REGIMES = frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION})
# DERIVATIVE_DISLOCATION is deliberately ABSENT (대표님 2026-07-21): it is this weapon's own
# thesis, not an adverse regime. The overlay enters at |funding| >= 0.003
# (observe/conditions.py:106) — a strict SUBSET of RF4's own firing window
# |funding| >= ``rf4_funding_overheated`` (0.0005 default, :150-152) — so blocking it stood the
# fade down on precisely the most extreme funding bars it exists to fade, the same bars whose
# ``excess`` term drives its highest strength (:200). Every other overlay stays blocked: they
# are adverse conditions for a mean-reversion fade (a vol shock or a liquidation cascade is a
# reason NOT to fade), and the pairing is mirrored by the blueprint's ``allowed_overlays``
# declaration — 03 allowance and 04 declaration must name the same overlay or one of them is
# unreachable.
_BLOCKED_OVERLAYS = frozenset(
    {
        MarketOverlay.VOL_SHOCK,
        MarketOverlay.LIQUIDITY_DROUGHT,
        MarketOverlay.LIQUIDATION_CASCADE,
        MarketOverlay.CONTAGION,
        MarketOverlay.EVENT_WINDOW,
        MarketOverlay.DATA_DEGRADED,
        MarketOverlay.EXCHANGE_DEGRADED,
    }
)
# 검출 수명도 같은 규율이다(위 U9-c 블록). 소비 지점이 트리거 봉의 실제 TF 초를 곱하므로 이 값이
# 뜻한 것은 "N 개 트리거 봉"이었고, 봉 수만 적힌 선언은 그 N 이 어느 TF 에서 얼마의 시간인지
# 말하지 않았다. SPEC 이 요구하는 TF 의 시간으로 선언하고 봉 수를 파생한다(30분/15m = 2봉).
_TTL_TIMEFRAME = Timeframe.M15
DETECTION_TTL_SECONDS = 30 * 60
DETECTION_TTL_BARS = bars_in(DETECTION_TTL_SECONDS, _TTL_TIMEFRAME)


def _config_fingerprint(config: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _gated_field_value(context: DetectionContext, name: str) -> float:
    """Read a requirement-gated Observed field value.

    The StrategyFieldRequirement gate (strategy/requirements.py) has already
    proven presence, VALID quality, an allowed source, numeric type and
    freshness before this detector runs. A missing key or None value here is an
    upstream contract violation and fails loudly — no silent fallback.
    """
    return float(context.snapshot.fields[name].value)


def _body_band(trigger: CandleBar) -> AnchorBand:
    return AnchorBand(
        min(trigger.open, trigger.close),
        trigger.close,
        max(trigger.open, trigger.close),
    )


@dataclass(frozen=True)
class FundingContrarianFadeDetector:
    """Extreme funding + weak 1h trend fades the crowded side on the closed bar."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "rf4_funding_contrarian_fade"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.POSITIONING_SENTIMENT

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        max_age = parameter(context, "max_frame_age_seconds", 180.0, lower=0.0, upper=360.0)
        if not usable(context, regimes=_ALLOWED_REGIMES, max_age_seconds=max_age):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return abstain(context, "blocked_overlay")

        lookback_15m = integer_parameter(context, "rf4_lookback_15m", RF4_LOOKBACK_15M_DEFAULT, lower=1, upper=500)
        lookback_1h = integer_parameter(context, "rf4_lookback_1h", RF4_LOOKBACK_1H_DEFAULT, lower=1, upper=500)
        adx_period = integer_parameter(context, "rf4_adx_period", 14, lower=5, upper=50)
        ema_fast_period = integer_parameter(context, "rf4_ema_fast_period", 20, lower=2, upper=100)
        ema_slow_period = integer_parameter(context, "rf4_ema_slow_period", 50, lower=2, upper=200)
        rsi_period = integer_parameter(context, "rf4_rsi_period", 14, lower=5, upper=50)
        atr_period = integer_parameter(context, "rf4_atr_period", 14, lower=5, upper=50)
        if ema_fast_period >= ema_slow_period:
            raise DetectorConfigurationError("rf4 EMA periods must be ordered fast < slow")
        if lookback_15m < max(rsi_period + 1, atr_period + 2):
            raise DetectorConfigurationError("rf4 15m lookback is shorter than configured indicators")
        # The EMA warm-up is NOT folded into this gate: the EMA reads its own wider slice below,
        # so ``rf4_lookback_1h`` only has to cover the ADX window it still owns.
        if lookback_1h < 2 * adx_period + 1:
            raise DetectorConfigurationError("rf4 1h lookback is shorter than configured indicators")
        ema_window_1h = ema_lookback(ema_slow_period)  # covers the fast EMA too (fast < slow)

        indicator_window_15m = max(
            wilder_lookback(atr_period) + 1,
            wilder_lookback(rsi_period),
        )
        available_15m = candles(
            context, Timeframe.M15, max(lookback_15m, indicator_window_15m)
        )
        available_1h = candles(
            context,
            Timeframe.H1,
            max(lookback_1h, ema_window_1h, wilder_adx_lookback(adx_period)),
        )
        if available_15m is None or available_1h is None:
            return None
        bars_15m = available_15m[-lookback_15m:]

        funding = _gated_field_value(context, "funding_rate")
        overheated = parameter(context, "rf4_funding_overheated", 0.0005, lower=0.0, upper=0.05)
        if abs(funding) < overheated:  # legacy :65 — exactly the threshold fires
            return abstain(
                context,
                "funding_below_threshold",
                margin=abs(funding) / overheated if overheated > 0 else None,
            )

        adx_max = parameter(context, "rf4_adx_max", 25.0, lower=1.0, upper=100.0)
        adx_value = warmed_wilder_adx(available_1h, adx_period)
        if adx_value is None or adx_value >= adx_max:  # legacy :84 — strong trend blocked
            return abstain(
                context,
                "h1_adx_unavailable" if adx_value is None else "h1_adx_above_max",
                margin=(
                    adx_max / adx_value
                    if adx_value is not None and adx_value > 0
                    else None
                ),
            )

        ema_fast_1h = trend_ema(context, Timeframe.H1, ema_fast_period)
        ema_slow_1h = trend_ema(context, Timeframe.H1, ema_slow_period)
        if ema_fast_1h is None or ema_slow_1h is None:
            return abstain(context, "h1_ema_unavailable")

        trigger = bars_15m[-1]
        atr = warmed_wilder_atr(available_15m[:-1], atr_period)
        if atr is None or atr <= 0:
            return abstain(context, "atr_unavailable")
        rsi_value = warmed_wilder_rsi(
            tuple(bar.close for bar in available_15m), rsi_period
        )
        if rsi_value is None:
            return abstain(context, "rsi_unavailable")

        weak_mult = parameter(context, "rf4_ema_weak_mult", 1.005, lower=1.0, upper=1.1, lower_inclusive=True)
        strong_mult = parameter(context, "rf4_ema_strong_mult", 0.995, lower=0.5, upper=1.0)
        rsi_short_min = parameter(context, "rf4_rsi_short_min", 25.0, lower=0.0, upper=50.0)
        rsi_long_max = parameter(context, "rf4_rsi_long_max", 75.0, lower=50.0, upper=100.0)

        if funding >= overheated and ema_fast_1h <= ema_slow_1h * weak_mult:
            # Crowded longs + weak 1h trend -> fade short (legacy :96-105).
            if rsi_value <= rsi_short_min:  # already oversold — no chase (legacy :102)
                return abstain(
                    context,
                    "rsi_too_extended",
                    margin=rsi_value / rsi_short_min if rsi_short_min > 0 else None,
                )
            side = Side.SHORT
        elif funding <= -overheated and ema_fast_1h >= ema_slow_1h * strong_mult:
            # Crowded shorts + intact 1h trend -> fade long (legacy :133-141).
            if rsi_value >= rsi_long_max:  # already overbought (legacy :139)
                return abstain(
                    context,
                    "rsi_too_extended",
                    margin=rsi_long_max / rsi_value if rsi_value > 0 else None,
                )
            side = Side.LONG
        else:
            # funding is extreme, but the 1h EMA pair does not support fading that side
            # Margin toward the violated EMA bound: crowded longs need the fast EMA at/below
            # ``slow * weak_mult`` (max side), crowded shorts at/above ``slow * strong_mult``.
            ema_bound = ema_slow_1h * (weak_mult if funding > 0 else strong_mult)
            return abstain(
                context,
                "h1_ema_not_aligned_with_funding",
                margin=(
                    (ema_bound / ema_fast_1h if ema_fast_1h > 0 else None)
                    if funding > 0
                    else (ema_fast_1h / ema_bound if ema_bound > 0 else None)
                ),
            )

        buffer = atr * parameter(context, "rf4_stop_atr_mult", 1.2, lower=0.0, upper=5.0)
        stop = close_referenced_stop_band(trigger.close, buffer, side)
        if stop is None:
            return abstain(context, "stop_nonpositive")

        tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
        # 검출 수명(봉 수) 다이얼 — 모듈 상수 ``DETECTION_TTL_BARS`` 를 SPEC 로 승격(N9/N10).
        ttl_bars = integer_parameter(
            context, "rf4_detection_ttl_bars", DETECTION_TTL_BARS, lower=1, upper=20
        )
        expires_at = trigger.close_time + timedelta(seconds=tf_seconds * ttl_bars)
        if expires_at <= context.evaluated_at:
            return abstain(context, "trigger_bar_expired")

        excess = (abs(funding) - overheated) / overheated
        reliability = parameter(context, "rf4_reliability", 0.55, lower=0.0, upper=1.0)
        # RF1-inherited shape — 하드코드 0.50/0.15 승격(N9/N10). fingerprint 되는 config 딕트에는
        # 넣지 않는다(앵커 식별자 결정론 보존).
        strength = clamp01(
            parameter(context, "rf4_strength_base", 0.50, lower=0.0, upper=1.0)
            + parameter(context, "rf4_strength_span", 0.15, lower=0.0, upper=1.0)
            * min(excess, 1.0)
        )
        config = {
            "timeframe": Timeframe.M15.value,
            "lookback_15m": lookback_15m,
            "lookback_1h": lookback_1h,
            "funding_overheated": overheated,
            "adx_period": adx_period,
            "adx_max": adx_max,
            "ema_fast_period": ema_fast_period,
            "ema_slow_period": ema_slow_period,
            "ema_weak_mult": weak_mult,
            "ema_strong_mult": strong_mult,
            "rsi_period": rsi_period,
            "rsi_short_min": rsi_short_min,
            "rsi_long_max": rsi_long_max,
            "atr_period": atr_period,
            "stop_atr_mult": buffer / atr,
            "reliability": reliability,
            "max_frame_age_seconds": max_age,
        }
        fingerprint = _config_fingerprint(config)
        facts = {
            "event": "closed_bar_extreme_funding_contrarian_fade",
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            "prior_window_excludes_trigger": True,
            "funding_rate": funding,
            "funding_overheated": overheated,
            "adx_1h": adx_value,
            "ema_fast_1h": ema_fast_1h,
            "ema_slow_1h": ema_slow_1h,
            "rsi_15m": rsi_value,
            "atr_15m": atr,
            "funding_excess_ratio": excess,
            "trigger_close": trigger.close,
            "trigger_close_time": trigger.close_time.isoformat(),
        }
        base_id = (
            f"{context.snapshot.symbol}:{self.detector_id}:"
            f"{trigger.close_time.isoformat()}:{fingerprint[:16]}"
        )
        body_anchor = MicroAnchor(
            anchor_id=f"{base_id}:body",
            kind=AnchorKind.REJECTION_BODY,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=_body_band(trigger),
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source=f"{self.detector_id}:closed_bar_entry_reference",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        stop_anchor = MicroAnchor(
            anchor_id=f"{base_id}:stop",
            kind=AnchorKind.PRIOR_STOP,
            symbol=context.snapshot.symbol,
            role=LevelRole.SUPPORT if side is Side.LONG else LevelRole.RESISTANCE,
            band=stop,
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source=f"{self.detector_id}:legacy_atr_stop_distance",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=reliability,
            facts=facts,
            reason=(
                "extreme funding marks a crowded side while the 1h trend is weak — "
                "fade the crowd on the closed bar"
            ),
            anchor_id=None,
            micro_anchors=(body_anchor, stop_anchor),
            invalidation_hint="a closed bar moves the legacy ATR stop distance against the fade",
            ttl_seconds=max(1, tf_seconds * ttl_bars),
            expires_at=expires_at,
        )


__all__ = ["FundingContrarianFadeDetector"]
