"""Closed-bar crowd<->smart-money divergence fade evidence for RF3.

Field-based detector: it consumes the derived ``crowd_top_divergence`` and
``crowd_top_divergence_z`` scalars declared as :class:`StrategyFieldRequirement` in the
manifest, plus the bar-aligned BAR_FLOW organ declared as an
:class:`OrganRequirement` there. Quality, freshness, source and organ-member presence
enforcement is owned by ``strategy/requirements.py`` (the gate runs before any detector
— ``strategy/evaluator.py``); this detector only reads the admitted values, so there is
no duplicated field validation here.

Legacy edge (trade/strategy/engines/crowd_fade_signal.py): a crowd of small
accounts (global LSR) piles onto one side while top traders (top-position LSR =
"smart money") do not follow; the log divergence ``ln(crowd/top)`` is scored by a
symbol-self robust z (observe producer) and, when |z| is extreme and the active
taker flow has flipped to the fade side with a directional reversal candle, the
crowd is getting trapped -> fade. All firing dials are legacy-inherited:
- |z| >= 2.0 z-extreme (crowd_fade_signal.py:48-56,98-99)
- direction from the div sign with div/z same-sign required (:102-112): div>0 &
  z>0 -> SHORT fade, div<0 & z<0 -> LONG fade (z sign alone is unsafe because a
  non-zero baseline median can flip it against div)
- taker aggressor flip to the fade side (:119-126). The QUESTION is legacy-inherited;
  the SOURCE is not (2026-09-05 게이트 감사, S1). The legacy predicate read the
  ``taker_buy_sell_ratio`` FIELD — a 5m bucket that publishes one full bucket late, so
  its freshest reading ages through [~596s, ~896s] and a "confirmation" of a closed 15m
  bar was routinely built on flow up to ~16 minutes old (the 960s freshness ceiling the
  previous slice had to grant it is the measure of that, not its repair). The same
  question is now asked of the BAR_FLOW organ, derived from the taker aggregates carried
  in the SAME kline response as the trigger bar: bar-aligned, zero extra requests, no
  publication lag. Predicate: SHORT needs ``delta_z < -rf3_flow_flip_z``, LONG needs
  ``delta_z > +rf3_flow_flip_z``; at the default 0.0 that is the same SIGN test the
  legacy "ratio ≷ 1" was, with the neutral point still failing to confirm either side.
  The 5m field is kept as a recorded fact only, so the two reads stay comparable.
- directional reversal candle, doji/inside-bar excluded (:73-75, full parity via
  ``directional_reversal_pattern``)
- panic maps to ``_BLOCKED_OVERLAYS`` (RF-family overlay veto; legacy non-panic
  vol_state gate :114-116)

Geometry dial: the stop distance is the legacy fade ATR multiplier 1.30 x ATR
(``fade_sl_tp`` sl_mult default — setup_primitives.py:468), floored by the trigger
wick extreme plus a 0.10 x ATR wick buffer (``fade_sl_tp`` wick term —
setup_primitives.py:482,491) whenever the rejection wick reaches past the ATR
stop; the blueprint owns the SL/TP coordinates. A reversal-candle fade is defined
by that long wick, so the wick is the real risk distance. The 15m ATR is the prior
(trigger-excluded) window per the RF1/RF4/RF6 closed-bar discipline so the trigger
cannot move its own stop.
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
    directional_reversal_pattern,
    warmed_wilder_atr,
    wilder_lookback,
)
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    clamp01,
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

#: 7.5h — 구 리터럴 30봉 @M15
RF3_LOOKBACK_15M_SECONDS = 450 * 60
RF3_LOOKBACK_15M_DEFAULT = bars_in(RF3_LOOKBACK_15M_SECONDS, Timeframe.M15)

_STRATEGY = "RF3_crowd_fade_scalp"
_ANCHOR_KINDS = frozenset(
    {AnchorKind.REJECTION_BODY.value, AnchorKind.PRIOR_STOP.value}
)
# Legacy had no primary-regime concept — it relied on a confluence directional
# block. In the V3 regime vocabulary a counter-trend crowd fade maps to the
# non-trending regimes; UNKNOWN is excluded fail-closed (mirrors the spec gate).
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
    proven presence, VALID quality, an allowed source, numeric type and freshness
    before this detector runs. A missing key or None value here is an upstream
    contract violation and fails loudly — no silent fallback.
    """
    return float(context.snapshot.fields[name].value)


def _recorded_field_value(context: DetectionContext, name: str) -> Optional[float]:
    """Read a NON-required Observed field for the record, or ``None``.

    Only for facts that inform nothing and gate nothing. The absence is reported as
    ``None`` in the detection facts (never a fabricated 0.0 or 1.0), so a reader can tell
    "the series was not carried this frame" from a real reading. Used for the demoted
    ``taker_buy_sell_ratio`` bucket: ``observe/capture.py`` fetches it every frame
    regardless of any weapon requirement, so it is normally present, and when it is not
    that is itself the fact worth recording.
    """
    observed = context.snapshot.fields.get(name)
    if observed is None or observed.value is None:
        return None
    value = observed.value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _bar_flow(context: DetectionContext, timeframe: Timeframe):
    """The declared BAR_FLOW organ fact for ``timeframe``, or ``None`` (fail-closed).

    The OrganRequirement gate has already proven the fact's presence, its formula version,
    its cutoff policy and the non-``None``-ness of every declared member before this
    detector runs. The abstaining read is kept for the same reason ``trend_ema`` keeps
    one (strategy/primitives.py): a detector invoked outside the gate must abstain, never
    fabricate a flow reading.
    """
    return context.snapshot.bar_flow_facts.get(timeframe)


def _body_band(trigger: CandleBar) -> AnchorBand:
    return AnchorBand(
        min(trigger.open, trigger.close),
        trigger.close,
        max(trigger.open, trigger.close),
    )


def _stop_band(
    trigger: CandleBar, buffer: float, wick_buffer: float, side: Side
) -> Optional[AnchorBand]:
    # Legacy fade stop anchor is the entry close +/- k x ATR *or* the trigger wick
    # extreme +/- a small wick buffer, whichever sits farther from the entry
    # (crowd_fade_signal.py:143 -> fade_sl_tp, setup_primitives.py:481-491). A
    # reversal-candle fade is defined by its long rejection wick, so the wick floor
    # is the real risk distance whenever the wick reaches past the ATR stop. Band
    # mid carries the entry reference, the far edge carries the boundary (RF4/RF6
    # PRIOR_STOP shape).
    entry = trigger.close
    if side is Side.LONG:
        boundary = min(entry - buffer, trigger.low - wick_buffer)
        if boundary <= 0:
            return None
        return AnchorBand(boundary, entry, entry)
    boundary = max(entry + buffer, trigger.high + wick_buffer)
    return AnchorBand(entry, entry, boundary)


@dataclass(frozen=True)
class CrowdTopDivergenceFadeDetector:
    """Crowd<->smart-money divergence extreme with taker flip fades the crowd."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "rf3_crowd_top_divergence_fade"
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

        lookback_15m = integer_parameter(context, "rf3_lookback_15m", RF3_LOOKBACK_15M_DEFAULT, lower=1, upper=500)
        atr_period = integer_parameter(context, "rf3_atr_period", 14, lower=5, upper=50)
        if lookback_15m < atr_period + 2:
            raise DetectorConfigurationError("rf3 15m lookback is shorter than the ATR window")

        available_15m = candles(
            context, Timeframe.M15, max(lookback_15m, wilder_lookback(atr_period) + 1)
        )
        if available_15m is None:
            return None
        bars_15m = available_15m[-lookback_15m:]

        divergence = _gated_field_value(context, "crowd_top_divergence")
        z_score = _gated_field_value(context, "crowd_top_divergence_z")
        flow = _bar_flow(context, Timeframe.M15)
        if flow is None or flow.delta_z is None or flow.delta_ratio is None:
            return abstain(context, "bar_flow_unavailable")
        # Recorded, never gated (2026-09-05): the stale 5m bucket the flip used to be read
        # from, kept alongside the bar-aligned reading that replaced it.
        taker_bucket = _recorded_field_value(context, "taker_buy_sell_ratio")

        threshold = parameter(context, "rf3_z_threshold", 2.0, lower=0.0, upper=10.0)
        if abs(z_score) < threshold:  # legacy :99 — inclusive z-extreme gate
            # margin = measured / threshold (min-side guard): 1.0 = exactly at the z-extreme
            # edge, 0.8 = |z| 1.6 against the shipped 2.0 dial.
            return abstain(
                context,
                "crowd_z_below_threshold",
                margin=abs(z_score) / threshold if threshold > 0 else None,
            )

        # Direction = div (economic signal) sign; z is the extremity gate and must
        # share the div sign (legacy :102-112 — z sign alone can flip against div
        # when the baseline median is non-zero, which would chase the crowd).
        if divergence > 0 and z_score > 0:
            side = Side.SHORT  # crowd over-long vs smart money -> fade short
        elif divergence < 0 and z_score < 0:
            side = Side.LONG  # crowd over-short -> fade long
        else:
            return abstain(context, "crowd_divergence_sign_mismatch")

        # Aggressor flip to the fade side, read BAR-ALIGNED (legacy :119-126 question, new
        # source — see the module docstring). ``delta_z`` is the trigger bar's taker
        # imbalance standardised against the strictly-earlier bars of the same window, so a
        # negative z is "sellers hit harder on THIS bar than they have been" — the flip the
        # fade needs, measured on the bar the fade is triggered by. At the default
        # ``rf3_flow_flip_z`` = 0.0 this is a sign test with the neutral point excluded on
        # both sides, exactly as the legacy ``taker == 1`` neutral did not confirm.
        # ``lower_inclusive`` because 0.0 IS the shipped value (a pure sign test); the
        # bound is exclusive by default (strategy/primitives.py::parameter).
        flip_z = parameter(
            context, "rf3_flow_flip_z", 0.0, lower=0.0, upper=10.0, lower_inclusive=True
        )
        # margin = measured / threshold (min-side) toward the side's own bound. At the shipped
        # ``rf3_flow_flip_z`` = 0.0 the guard is a pure sign test with no magnitude to relax, so
        # no ratio is stated (the divisor is not positive) — 미계측, never a fabricated 0.
        if side is Side.SHORT and flow.delta_z >= -flip_z:
            return abstain(
                context,
                "flow_not_flipped",
                margin=-flow.delta_z / flip_z if flip_z > 0 else None,
            )
        if side is Side.LONG and flow.delta_z <= flip_z:
            return abstain(
                context,
                "flow_not_flipped",
                margin=flow.delta_z / flip_z if flip_z > 0 else None,
            )

        # Directional reversal candle (crowd getting trapped); doji/inside-bar are
        # direction-ambiguous and excluded (legacy :73-75, full parity).
        if not directional_reversal_pattern(bars_15m, side):
            return abstain(context, "no_reversal_candle")

        trigger = bars_15m[-1]
        atr = warmed_wilder_atr(available_15m[:-1], atr_period)
        if atr is None or atr <= 0:
            return abstain(context, "atr_unavailable")

        buffer = atr * parameter(context, "rf3_stop_atr_mult", 1.30, lower=0.0, upper=5.0)
        wick_buffer = atr * parameter(
            context, "rf3_wick_buffer_mult", 0.10, lower=0.0, upper=5.0
        )
        stop = _stop_band(trigger, buffer, wick_buffer, side)
        if stop is None:
            return abstain(context, "stop_nonpositive")

        tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
        # 검출 수명(봉 수) 다이얼 — 모듈 상수 ``DETECTION_TTL_BARS`` 를 SPEC 로 승격(N9/N10).
        ttl_bars = integer_parameter(
            context, "rf3_detection_ttl_bars", DETECTION_TTL_BARS, lower=1, upper=20
        )
        expires_at = trigger.close_time + timedelta(seconds=tf_seconds * ttl_bars)
        if expires_at <= context.evaluated_at:
            # margin = TTL window / the trigger bar's age (max-side guard): 1.0 = the frame sits
            # exactly on the expiry, so it says how much ``rf3_detection_ttl_bars`` would need.
            age_seconds = (context.evaluated_at - trigger.close_time).total_seconds()
            return abstain(
                context,
                "trigger_bar_expired",
                margin=(tf_seconds * ttl_bars) / age_seconds if age_seconds > 0 else None,
            )

        reliability = parameter(context, "rf3_reliability", 0.55, lower=0.0, upper=1.0)
        excess = (abs(z_score) - threshold) / threshold if threshold > 0 else 0.0
        # RF1-inherited shape — 하드코드 0.50/0.15 승격(N9/N10). fingerprint 되는 config 딕트에는
        # 넣지 않는다(앵커 식별자 결정론 보존).
        strength = clamp01(
            parameter(context, "rf3_strength_base", 0.50, lower=0.0, upper=1.0)
            + parameter(context, "rf3_strength_span", 0.15, lower=0.0, upper=1.0)
            * min(max(excess, 0.0), 1.0)
        )
        config = {
            "timeframe": Timeframe.M15.value,
            "lookback_15m": lookback_15m,
            "z_threshold": threshold,
            # Part of the anchor-identity fingerprint on purpose: detections confirmed by
            # the stale 5m bucket must not share an identity with detections confirmed by
            # the bar-aligned organ.
            "flow_flip_z": flip_z,
            "atr_period": atr_period,
            "stop_atr_mult": buffer / atr,
            "wick_buffer_mult": wick_buffer / atr,
            "reliability": reliability,
            "max_frame_age_seconds": max_age,
        }
        fingerprint = _config_fingerprint(config)
        facts = {
            "event": "closed_bar_crowd_top_divergence_fade",
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            "prior_window_excludes_trigger": True,
            "crowd_top_divergence": divergence,
            "crowd_top_divergence_z": z_score,
            # The confirmation actually used: bar-aligned flow of the trigger bar, plus the
            # z's baseline size (an unrecorded sample size is unrecoverable, and z values
            # measured against different baselines are differently-scaled statistics).
            "bar_flow_delta_z": flow.delta_z,
            "bar_flow_delta_ratio": flow.delta_ratio,
            "bar_flow_delta_z_baseline_bars": flow.delta_z_baseline_bars,
            "flow_flip_z": flip_z,
            # The demoted 5m bucket, recorded only (``None`` = not carried this frame).
            "taker_buy_sell_ratio": taker_bucket,
            "z_threshold": threshold,
            "z_excess_ratio": excess,
            "atr_15m": atr,
            "trigger_close": trigger.close,
            "trigger_high": trigger.high,
            "trigger_low": trigger.low,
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
            source=f"{self.detector_id}:legacy_fade_atr_stop_distance",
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
                "a crowd<->smart-money divergence z-extreme with a bar-aligned taker "
                "aggressor flip and a directional reversal candle fades the trapped crowd"
            ),
            anchor_id=None,
            micro_anchors=(body_anchor, stop_anchor),
            invalidation_hint="a closed bar moves the legacy fade ATR stop distance against the fade",
            ttl_seconds=max(1, tf_seconds * ttl_bars),
            expires_at=expires_at,
        )


__all__ = ["CrowdTopDivergenceFadeDetector"]
