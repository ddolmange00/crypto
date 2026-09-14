"""Closed-bar LSR-extreme x funding-flat fade evidence for RF6.

Field-based detector: it consumes the ``long_short_ratio`` and ``funding_rate``
Observed fields declared as :class:`StrategyFieldRequirement` in the manifest.
Quality, freshness and source enforcement is owned by
``strategy/requirements.py`` (the gate runs before any detector —
``strategy/evaluator.py``); this detector only reads the admitted values.

The funding-flat gate is the weapon identity: the LSR crowd fade was -EV
overall and its only +EV pocket was ``LongShortRatioExtreme x funding_flat``
(legacy extraction — trade/strategy/engines/long_short_ratio_signal.py:156-186).
All thresholds are legacy-inherited dials: LSR >= 2.5 short / <= 0.4 long
(:36-37,:56), 1h ADX(14) < 28 (:38,:73), 15m RSI guards 28/72 (:39-40,:87,
:121), min bars 50/52 (:41-42), stop distance 1.0 x ATR(15m) (:89,:123).
Funding flat boundary = funding_sign's +/-0.00005 inclusive
(trade/observe/regime/regime_classifier.py:47-48,194-198). The 15m ATR uses the
prior (trigger-excluded) window per the RF1 closed-bar discipline.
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
    integer_parameter,
    parameter,
    usable,
)


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 12.5h — 구 리터럴 50봉 @M15
RF6_LOOKBACK_15M_SECONDS = 750 * 60
RF6_LOOKBACK_15M_DEFAULT = bars_in(RF6_LOOKBACK_15M_SECONDS, Timeframe.M15)
#: 52h — 구 리터럴 52봉 @H1
RF6_LOOKBACK_1H_SECONDS = 52 * 60 * 60
RF6_LOOKBACK_1H_DEFAULT = bars_in(RF6_LOOKBACK_1H_SECONDS, Timeframe.H1)

_STRATEGY = "RF6_lsr_flat_funding_scalp"
_ANCHOR_KINDS = frozenset(
    {AnchorKind.REJECTION_BODY.value, AnchorKind.PRIOR_STOP.value}
)
# Legacy had no primary-regime concept — its only trend gate was 1h ADX < 28.
# Mapped to the non-trending V3 regimes; UNKNOWN excluded fail-closed.
_ALLOWED_REGIMES = frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION})
_BLOCKED_OVERLAYS = frozenset(
    {
        MarketOverlay.VOL_SHOCK,
        MarketOverlay.LIQUIDITY_DROUGHT,
        MarketOverlay.LIQUIDATION_CASCADE,
        MarketOverlay.DERIVATIVE_DISLOCATION,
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
class LsrFlatFundingFadeDetector:
    """LSR crowd extreme with flat funding fades the crowd on the closed bar."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "rf6_lsr_flat_funding_fade"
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

        lookback_15m = integer_parameter(context, "rf6_lookback_15m", RF6_LOOKBACK_15M_DEFAULT, lower=1, upper=500)
        lookback_1h = integer_parameter(context, "rf6_lookback_1h", RF6_LOOKBACK_1H_DEFAULT, lower=1, upper=500)
        adx_period = integer_parameter(context, "rf6_adx_period", 14, lower=5, upper=50)
        rsi_period = integer_parameter(context, "rf6_rsi_period", 14, lower=5, upper=50)
        atr_period = integer_parameter(context, "rf6_atr_period", 14, lower=5, upper=50)
        if lookback_15m < max(rsi_period + 1, atr_period + 2):
            raise DetectorConfigurationError("rf6 15m lookback is shorter than configured indicators")
        if lookback_1h < 2 * adx_period + 1:
            raise DetectorConfigurationError("rf6 1h lookback is shorter than configured indicators")
        long_extreme = parameter(context, "rf6_lsr_long_extreme", 2.5, lower=1.0, upper=10.0)
        short_extreme = parameter(context, "rf6_lsr_short_extreme", 0.4, lower=0.0, upper=1.0)
        if short_extreme >= long_extreme:
            raise DetectorConfigurationError("rf6 LSR extremes must be ordered short < long")

        indicator_window_15m = max(
            wilder_lookback(atr_period) + 1,
            wilder_lookback(rsi_period),
        )
        available_15m = candles(
            context, Timeframe.M15, max(lookback_15m, indicator_window_15m)
        )
        available_1h = candles(
            context, Timeframe.H1, max(lookback_1h, wilder_adx_lookback(adx_period))
        )
        if available_15m is None or available_1h is None:
            return None
        bars_15m = available_15m[-lookback_15m:]

        funding = _gated_field_value(context, "funding_rate")
        lsr = _gated_field_value(context, "long_short_ratio")
        flat_bound = parameter(context, "rf6_funding_flat_bound", 0.00005, lower=0.0, upper=0.01)
        # funding_sign flat = -bound <= funding <= +bound inclusive
        # (regime_classifier.py:194-198) — the +EV pocket identity gate.
        if abs(funding) > flat_bound:
            return abstain(
                context,
                "funding_not_flat",
                margin=flat_bound / abs(funding) if funding != 0 else None,
            )
        # Legacy :56 — crowd extreme is inclusive on both boundaries.
        if not (lsr >= long_extreme or lsr <= short_extreme):
            # Two-sided band — the ratio toward the NEAREST edge the reading must cross.
            # Inside this branch ``short_extreme < lsr < long_extreme`` and both dials are
            # strictly positive by their parameter bounds, so neither divisor can be zero.
            return abstain(
                context,
                "lsr_not_extreme",
                margin=max(lsr / long_extreme, short_extreme / lsr) if lsr > 0 else None,
            )

        adx_max = parameter(context, "rf6_adx_max", 28.0, lower=1.0, upper=100.0)
        adx_value = warmed_wilder_adx(available_1h, adx_period)
        # a degenerate ADX (``candles`` already guarantees the Wilder lookback) is named apart
        # from the trend-strength dial so a flat tape is never counted as "trending"
        if adx_value is None or adx_value >= adx_max:  # legacy :73 — strong trend blocked
            return abstain(
                context,
                "h1_adx_unavailable" if adx_value is None else "h1_adx_above_max",
                margin=(
                    adx_max / adx_value
                    if adx_value is not None and adx_value > 0
                    else None
                ),
            )

        trigger = bars_15m[-1]
        atr = warmed_wilder_atr(available_15m[:-1], atr_period)
        if atr is None or atr <= 0:
            return abstain(context, "atr_unavailable")
        rsi_value = warmed_wilder_rsi(
            tuple(bar.close for bar in available_15m), rsi_period
        )
        if rsi_value is None:
            return abstain(context, "rsi_unavailable")

        rsi_short_min = parameter(context, "rf6_rsi_short_min", 28.0, lower=0.0, upper=50.0)
        rsi_long_max = parameter(context, "rf6_rsi_long_max", 72.0, lower=50.0, upper=100.0)

        if lsr >= long_extreme:
            # Crowded longs -> liquidation pressure -> fade short (legacy :85-96).
            if rsi_value <= rsi_short_min:  # already oversold (legacy :87)
                return abstain(
                    context,
                    "rsi_too_extended",
                    margin=rsi_value / rsi_short_min if rsi_short_min > 0 else None,
                )
            side = Side.SHORT
            excess = (lsr - long_extreme) / long_extreme
        else:
            # Crowded shorts -> squeeze potential -> fade long (legacy :119-130).
            if rsi_value >= rsi_long_max:  # already overbought (legacy :121)
                return abstain(
                    context,
                    "rsi_too_extended",
                    margin=rsi_long_max / rsi_value if rsi_value > 0 else None,
                )
            side = Side.LONG
            excess = (short_extreme - lsr) / short_extreme

        buffer = atr * parameter(context, "rf6_stop_atr_mult", 1.0, lower=0.0, upper=5.0)
        stop = close_referenced_stop_band(trigger.close, buffer, side)
        if stop is None:
            return abstain(context, "stop_nonpositive")

        tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
        # 검출 수명(봉 수) 다이얼 — 모듈 상수 ``DETECTION_TTL_BARS`` 를 SPEC 로 승격(N9/N10).
        ttl_bars = integer_parameter(
            context, "rf6_detection_ttl_bars", DETECTION_TTL_BARS, lower=1, upper=20
        )
        expires_at = trigger.close_time + timedelta(seconds=tf_seconds * ttl_bars)
        if expires_at <= context.evaluated_at:
            return abstain(context, "trigger_bar_expired")

        reliability = parameter(context, "rf6_reliability", 0.55, lower=0.0, upper=1.0)
        # RF1-inherited shape — 하드코드 0.50/0.15 승격(N9/N10). fingerprint 되는 config 딕트에는
        # 넣지 않는다(앵커 식별자 결정론 보존).
        strength = clamp01(
            parameter(context, "rf6_strength_base", 0.50, lower=0.0, upper=1.0)
            + parameter(context, "rf6_strength_span", 0.15, lower=0.0, upper=1.0)
            * min(excess, 1.0)
        )
        config = {
            "timeframe": Timeframe.M15.value,
            "lookback_15m": lookback_15m,
            "lookback_1h": lookback_1h,
            "lsr_long_extreme": long_extreme,
            "lsr_short_extreme": short_extreme,
            "funding_flat_bound": flat_bound,
            "adx_period": adx_period,
            "adx_max": adx_max,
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
            "event": "closed_bar_lsr_extreme_flat_funding_fade",
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            "prior_window_excludes_trigger": True,
            "long_short_ratio": lsr,
            "funding_rate": funding,
            "funding_flat_bound": flat_bound,
            "adx_1h": adx_value,
            "rsi_15m": rsi_value,
            "atr_15m": atr,
            "lsr_excess_ratio": excess,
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
                "an LSR crowd extreme with flat funding is the extracted +EV pocket — "
                "fade the crowd on the closed bar"
            ),
            anchor_id=None,
            micro_anchors=(body_anchor, stop_anchor),
            invalidation_hint="a closed bar moves the legacy ATR stop distance against the fade",
            ttl_seconds=max(1, tf_seconds * ttl_bars),
            expires_at=expires_at,
        )


__all__ = ["LsrFlatFundingFadeDetector"]
