"""Expiry max-pain fade evidence for R_gex_reversal_scalp — the SIGN-FREE half of the legacy GEX engine.

WHAT THIS TRADES. Near an option expiry, price that has run AWAY from the nearest expiry's max-pain
strike tends to be pulled back toward it: option writers' aggregate payout is minimised there and
the closer the expiry the more of the open interest is delta-hedged around it. Everything in that
sentence is open-interest arithmetic — no assumption about WHICH side of the book the dealer holds
enters it. That is the whole reason this weapon is buildable now: the dealer SIGN
(``gex_total`` / ``sign_convention``) is measured on US equity index options and is an open
empirical question on Deribit (``observe/option_gamma.py`` module docstring), so the pipeline
carries the sign-free reading in a type that has no signed field at all
(:class:`~auto_trade.market_data.gamma_fact.GammaPinFact`). This detector therefore CANNOT read the
unmeasured sign even by mistake — INN-1b stays untouched.

WHY MAX PAIN AND NOT THE GAMMA WALL. The fact publishes a wall coordinate too, but a wall is an
ALL-EXPIRY open-interest aggregate while max pain is NEAREST-EXPIRY only, and the producer states
outright that the two must not be compared as if measured on one horizon
(``observe/option_gamma.py``: "A consumer must not compare a wall ... against max pain ... as if
they were measured on the same horizon"). This thesis is expiry-LOCAL — its whole clock is
"how long until settlement" — so it fires only on the expiry-local coordinate and treats a
wall-only reading as no reading. The wall is kept as a SIZE screen (``gex_min_wall_notional``) and
as recorded evidence; promoting it to a pin coordinate would additionally need the dealer sign to
say which way the hedging flow points, which is exactly what we may not read yet.

THREE CONFIRMATIONS BEFORE A FADE (the fade family's standing discipline — RF1/RF3/RF6):

1. **Displacement** — the last closed 15m bar's close sits at least ``gex_min_displacement_frac``
   away from the pin. Without displacement there is nothing to revert.
2. **A directional reversal bar** — that same bar closes back TOWARD the pin with a body at least
   ``gex_reversal_body_frac`` of its range. Distance alone is a falling knife; the fade waits for
   the closed bar that turned.
3. **Non-panic** — that bar's range is at most ``gex_non_panic_range_atr_mult`` x ATR(15m). A bar
   several ATRs wide is a liquidation/news impulse, and a pin is a statistical magnet, not a
   circuit breaker. ⚠️ The 2.0 is the same NUMBER the liquidation-cascade classifier uses but NOT
   the same predicate: that one measures a 1-MINUTE bar's range against ATR(15m) (a cross-horizon
   ratio), this one measures the 15m bar against ITS OWN ATR(15m). The cascade calibration
   therefore says nothing about this threshold — it is an UNMEASURED PRIOR, seeded at a familiar
   value and expected to move once the funnel has a census.

Plus a **time-to-expiry floor** (``MIN_SECONDS_TO_EXPIRY``, derived from the trigger window — see
``constants.py``): a setup that cannot be confirmed before settlement is not a setup. It would arm,
expire unfilled, and — worse — could confirm AFTER settlement, entering on a pin that no longer
exists.

The judged bar is the LAST CLOSED 15m bar of the watermark-truncated window and the ATR is measured
on the PRIOR window (trigger excluded — the RF1/RF3/RF4/RF6 closed-bar discipline), so the trigger
can never move its own screen and nothing reads an open bar.

PRICE FRAMES ARE NOT NORMALISED (measurement first). The pin is a DERIBIT strike; the bars are a
BINANCE perp. The basis between the two frames is small but real, so every detection RECORDS it
(``gex_pin_spot_basis`` = pin/venue-spot − 1) and nothing corrects for it — applying an unmeasured
correction would repeat the inherited-assumption mistake the sign boundary exists to avoid.

GEOMETRY THIS DETECTOR SUPPLIES (04 owns the coordinates):
  * ``GEX`` — the pin band (``pin +/- gex_pin_band_frac``), the target. First producer of the
    reserved ``AnchorKind.GEX`` label; ``source`` records which horizon the coordinate came from.
  * ``REJECTION_BODY`` — the reversal bar's body, the entry reference.
  * ``PRIOR_STOP`` — the displacement extreme (recent 15m swing) plus an ATR buffer: the level that
    says the fade failed and price kept running away from the pin.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional, Sequence

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import (
    CandleBar,
    MarketOverlay,
    MarketRegime,
    Timeframe,
    gating_overlays,
)
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)
from auto_trade.strategies.pattern_primitives import warmed_wilder_atr, wilder_lookback
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    clamp01,
    detection,
    integer_parameter,
    parameter,
    usable,
)

from . import MIN_SECONDS_TO_EXPIRY


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 7.5h — 구 리터럴 30봉 @M15
GEX_LOOKBACK_15M_SECONDS = 450 * 60
GEX_LOOKBACK_15M_DEFAULT = bars_in(GEX_LOOKBACK_15M_SECONDS, Timeframe.M15)

_STRATEGY = "R_gex_reversal_scalp"
_ANCHOR_KINDS = frozenset(
    {
        AnchorKind.GEX.value,
        AnchorKind.REJECTION_BODY.value,
        AnchorKind.PRIOR_STOP.value,
    }
)
# A pin fade is a counter-trend rotation: it belongs in the non-trending regimes, and UNKNOWN is
# excluded fail-closed (the RF-family mapping).
_ALLOWED_REGIMES = frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION})
# Same veto set as the rest of the fade family (RF3): every overlay that says "this is not an
# orderly market" stands the fade down. The demoted (observe-only) overlays are filtered by
# ``gating_overlays`` itself, so listing the whole set here does not re-gate them.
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
_SECONDS_PER_HOUR = 3600.0


@dataclass(frozen=True)
class GexPinGeometry:
    """The pin reading a scenario was born on (replay-deterministic evidence, not a coordinate)."""

    currency: str
    pin: float
    pin_source: str
    hours_to_expiry: float
    displacement_frac: float
    fact_age_seconds: Optional[float]
    dominant_wall_notional: Optional[float]
    gamma_flip_level: Optional[float]
    #: pin / the OPTIONS VENUE's own spot − 1. Recorded for the frame-mismatch census; never applied.
    pin_spot_basis: Optional[float] = None


def _pin_spot_basis(pin: float, venue_spot: Optional[float]) -> Optional[float]:
    """Where the pin sits inside the OPTIONS venue's own price frame (measurement only)."""
    if venue_spot is None or venue_spot <= 0.0:
        return None
    return pin / venue_spot - 1.0


def _config_fingerprint(config: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _body_band(trigger: CandleBar) -> AnchorBand:
    """The reversal bar's body; ``mid`` carries its close (the RF3 entry-reference shape)."""
    return AnchorBand(
        min(trigger.open, trigger.close),
        trigger.close,
        max(trigger.open, trigger.close),
    )


def _pin_band(pin: float, band_frac: float) -> AnchorBand:
    """The pin's tolerance band — a pin is a magnet zone, not a tick."""
    return AnchorBand(pin * (1.0 - band_frac), pin, pin * (1.0 + band_frac))


def _swing_stop_band(
    context: DetectionContext,
    window: Sequence[CandleBar],
    trigger: CandleBar,
    buffer: float,
    side: Side,
) -> Optional[AnchorBand]:
    """Invalidation band: the recent swing extreme beyond the displacement, plus an ATR buffer.

    ``combined:swing+atr`` — the structure says WHERE the fade is wrong and the ATR buffer says how
    much noise that structure is allowed to absorb. Band ``mid`` carries the entry reference (the
    trigger close) and the far edge carries the boundary, matching the RF3/RF4/RF6 PRIOR_STOP shape
    the blueprints already read.
    """
    entry = trigger.close
    if side is Side.LONG:
        boundary = min(bar.low for bar in window) - buffer
        # one code for one absence: there is no invalidation band on the far side of the entry
        # (a nonpositive boundary, or a swing extreme the entry has already passed)
        if boundary <= 0 or boundary >= entry:
            return abstain(context, "stop_unavailable")
        return AnchorBand(boundary, entry, entry)
    boundary = max(bar.high for bar in window) + buffer
    if boundary <= entry:
        return abstain(context, "stop_unavailable")
    return AnchorBand(entry, entry, boundary)


@dataclass(frozen=True)
class GexExpiryPinFadeDetector:
    """A displaced, turning, non-panic 15m bar near expiry fades back toward max pain."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "r_gex_expiry_pin_fade"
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

        fact = context.gamma_pin
        # ``None`` = this symbol has no listed option chain; ``usable=False`` = the plane could not
        # be read (its reason travels on the fact and is journalled by the observation lane). Both
        # mean "no expiry pin to fade" for this weapon — never a fabricated neutral.
        if fact is None or not fact.usable:
            return abstain(
                context,
                "gamma_pin_fact_missing" if fact is None else "gamma_pin_fact_unusable",
            )
        # CURRENCY <-> SYMBOL binding. The fact is routed by a mapping the composition root owns; if
        # that mapping (or a future multi-currency reader) ever mis-routed, this weapon would fade a
        # BTC perp toward an ETH strike — a coordinate from another asset entirely. Verified here by
        # PREFIX rather than by importing the app-layer table, so 03 stays layer-clean.
        if not context.snapshot.symbol.upper().startswith(fact.currency):
            return abstain(context, "gamma_pin_currency_mismatch")
        pin = fact.max_pain
        expiry = fact.max_pain_expiry
        if pin is None or expiry is None:
            # wall-only reading: an all-expiry coordinate cannot carry an expiry thesis
            return abstain(context, "max_pain_unavailable")

        max_hours = parameter(context, "gex_expiry_max_hours", 24.0, lower=0.0, upper=336.0)
        seconds_to_expiry = (expiry - context.evaluated_at).total_seconds()
        hours_to_expiry = seconds_to_expiry / _SECONDS_PER_HOUR
        # Upper bound = the thesis window (a dial). Lower bound = DERIVED, not a dial: below the
        # trigger window + one confirmation bar the setup cannot be confirmed before settlement, so
        # admitting it would only produce arm-then-expire churn or a post-settlement entry.
        if seconds_to_expiry < MIN_SECONDS_TO_EXPIRY or hours_to_expiry > max_hours:
            return abstain(
                context,
                "time_to_expiry_below_min"
                if seconds_to_expiry < MIN_SECONDS_TO_EXPIRY
                else "time_to_expiry_above_max",
                margin=(
                    (
                        seconds_to_expiry / MIN_SECONDS_TO_EXPIRY
                        if MIN_SECONDS_TO_EXPIRY > 0
                        else None
                    )
                    if seconds_to_expiry < MIN_SECONDS_TO_EXPIRY
                    else (max_hours / hours_to_expiry if hours_to_expiry > 0 else None)
                ),
            )

        min_wall_notional = parameter(
            context,
            "gex_min_wall_notional",
            0.0,
            lower=0.0,
            upper=1e15,
            lower_inclusive=True,
        )
        if min_wall_notional > 0.0 and (
            fact.dominant_wall_notional is None
            or fact.dominant_wall_notional < min_wall_notional
        ):
            # an unread wall is an absence, not a distance — only a measured one carries a ratio
            return abstain(
                context,
                "wall_notional_below_min",
                margin=(
                    fact.dominant_wall_notional / min_wall_notional
                    if fact.dominant_wall_notional is not None
                    else None
                ),
            )

        lookback_15m = integer_parameter(context, "gex_lookback_15m", GEX_LOOKBACK_15M_DEFAULT, lower=1, upper=500)
        atr_period = integer_parameter(context, "gex_atr_period", 14, lower=5, upper=50)
        if lookback_15m < atr_period + 2:
            raise DetectorConfigurationError("gex 15m lookback is shorter than the ATR window")
        swing_bars = integer_parameter(context, "gex_swing_lookback_bars", 5, lower=1, upper=50)
        if lookback_15m < swing_bars:
            raise DetectorConfigurationError("gex 15m lookback is shorter than the swing window")

        min_displacement = parameter(
            context, "gex_min_displacement_frac", 0.005, lower=0.0, upper=0.5
        )
        band_frac = parameter(context, "gex_pin_band_frac", 0.002, lower=0.0, upper=0.5)
        if band_frac >= min_displacement:
            # A tolerance band as wide as the firing displacement would put the target band on top
            # of (or past) the entry — geometry that can never materialize. Fail loudly at the dial
            # rather than emitting impossible scenarios every tick.
            raise DetectorConfigurationError(
                "gex pin band is not narrower than the minimum displacement"
            )

        available_15m = candles(
            context,
            Timeframe.M15,
            max(lookback_15m, wilder_lookback(atr_period) + 1),
        )
        if available_15m is None:
            return None
        bars_15m = available_15m[-lookback_15m:]
        trigger = bars_15m[-1]
        atr = warmed_wilder_atr(
            available_15m[:-1], atr_period
        )  # prior window: the trigger cannot move its own screen
        if atr is None or atr <= 0:
            return abstain(context, "atr_unavailable")

        displacement = (trigger.close - pin) / pin
        if abs(displacement) < min_displacement:
            return abstain(
                context,
                "displacement_below_min",
                margin=(
                    abs(displacement) / min_displacement
                    if min_displacement > 0
                    else None
                ),
            )
        # Displaced ABOVE the pin -> the rotation back is DOWN (short), and mirrored below.
        side = Side.SHORT if displacement > 0 else Side.LONG

        bar_range = trigger.high - trigger.low
        if bar_range <= 0:
            return abstain(context, "trigger_range_zero")
        body = abs(trigger.close - trigger.open)
        body_frac = parameter(
            context, "gex_reversal_body_frac", 0.5, lower=0.0, upper=1.0, lower_inclusive=True
        )
        # A directional close TOWARD the pin, with real conviction in the body. A doji or a bar that
        # closed further away is not a turn.
        turned = trigger.close < trigger.open if side is Side.SHORT else trigger.close > trigger.open
        body_minimum = body_frac * bar_range
        if not turned or body < body_minimum:
            # the direction of the close is not a threshold — only the body dial carries a ratio
            return abstain(
                context,
                "no_reversal_candle",
                margin=(
                    body / body_minimum
                    if turned and body_minimum > 0
                    else None
                ),
            )

        panic_mult = parameter(
            context, "gex_non_panic_range_atr_mult", 2.0, lower=0.0, upper=10.0
        )
        panic_range_limit = panic_mult * atr
        if bar_range > panic_range_limit:
            return abstain(
                context,
                "trigger_range_above_max",
                margin=panic_range_limit / bar_range if bar_range > 0 else None,
            )

        stop_buffer_mult = parameter(
            context, "gex_stop_atr_mult", 0.25, lower=0.0, upper=5.0
        )
        stop = _swing_stop_band(
            context, bars_15m[-swing_bars:], trigger, atr * stop_buffer_mult, side
        )
        if stop is None:
            return None

        tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
        # 검출 수명(봉 수) 다이얼 — 모듈 상수 ``DETECTION_TTL_BARS`` 를 SPEC 로 승격(N9/N10).
        ttl_bars = integer_parameter(
            context, "gex_detection_ttl_bars", DETECTION_TTL_BARS, lower=1, upper=20
        )
        expires_at = trigger.close_time + timedelta(seconds=tf_seconds * ttl_bars)
        if expires_at <= context.evaluated_at:
            return abstain(context, "trigger_bar_expired")

        reliability = parameter(context, "gex_reliability", 0.55, lower=0.0, upper=1.0)
        # Conviction rises with how far price ran from the pin (more to revert), saturating at one
        # extra displacement unit — the RF1/RF3 excess-ratio shape, not a new curve.
        excess = (abs(displacement) - min_displacement) / min_displacement
        # RF1/RF3-inherited shape — 하드코드 0.50/0.15 승격(N9/N10). fingerprint 되는 config
        # 딕트에는 넣지 않는다(앵커 식별자 결정론 보존).
        strength = clamp01(
            parameter(context, "gex_strength_base", 0.50, lower=0.0, upper=1.0)
            + parameter(context, "gex_strength_span", 0.15, lower=0.0, upper=1.0)
            * min(max(excess, 0.0), 1.0)
        )
        config = {
            "timeframe": Timeframe.M15.value,
            "lookback_15m": lookback_15m,
            "atr_period": atr_period,
            "swing_lookback_bars": swing_bars,
            "expiry_max_hours": max_hours,
            "min_displacement_frac": min_displacement,
            "pin_band_frac": band_frac,
            "min_wall_notional": min_wall_notional,
            "reversal_body_frac": body_frac,
            "non_panic_range_atr_mult": panic_mult,
            "stop_atr_mult": stop_buffer_mult,
            "reliability": reliability,
            "max_frame_age_seconds": max_age,
        }
        fingerprint = _config_fingerprint(config)
        pin_spot_basis = _pin_spot_basis(pin, fact.deribit_spot)
        geometry = GexPinGeometry(
            currency=fact.currency,
            pin=pin,
            pin_source=str(fact.pin_source),
            hours_to_expiry=hours_to_expiry,
            displacement_frac=displacement,
            fact_age_seconds=fact.snapshot_age_seconds,
            dominant_wall_notional=fact.dominant_wall_notional,
            gamma_flip_level=fact.gamma_flip_level,
            pin_spot_basis=pin_spot_basis,
        )
        facts = {
            "event": "closed_bar_expiry_max_pain_fade",
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            "prior_window_excludes_trigger": True,
            "gex_currency": fact.currency,
            "gex_pin": pin,
            "gex_pin_source": str(fact.pin_source),
            "gex_pin_expiry": expiry.isoformat(),
            "gex_hours_to_expiry": hours_to_expiry,
            "gex_displacement_frac": displacement,
            "gex_fact_age_seconds": fact.snapshot_age_seconds,
            "gex_dominant_wall_notional": fact.dominant_wall_notional,
            "gex_gamma_flip_level": fact.gamma_flip_level,
            # Frame-mismatch census (Deribit strike vs Binance perp). Recorded, never applied.
            "gex_venue_spot": fact.deribit_spot,
            "gex_pin_spot_basis": pin_spot_basis,
            "atr_15m": atr,
            "trigger_close": trigger.close,
            "trigger_high": trigger.high,
            "trigger_low": trigger.low,
            "trigger_body_frac": body / bar_range,
            "trigger_range_atr_mult": bar_range / atr,
            "trigger_close_time": trigger.close_time.isoformat(),
        }
        base_id = (
            f"{context.snapshot.symbol}:{self.detector_id}:"
            f"{trigger.close_time.isoformat()}:{fingerprint[:16]}"
        )
        pin_anchor = MicroAnchor(
            anchor_id=f"{base_id}:pin",
            kind=AnchorKind.GEX,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,  # a magnet coordinate, not a directional S/R shelf
            band=_pin_band(pin, band_frac),
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source=f"{self.detector_id}:{fact.pin_source}",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
            geometry_payload=geometry,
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
            source=f"{self.detector_id}:swing_extreme_plus_atr_buffer",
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
                "price displaced from the nearest expiry's max-pain strike turned back toward it "
                "on a non-panic closed 15m bar"
            ),
            anchor_id=None,
            micro_anchors=(pin_anchor, body_anchor, stop_anchor),
            invalidation_hint="a closed bar runs further away from the pin past the swing extreme",
            ttl_seconds=max(1, tf_seconds * ttl_bars),
            expires_at=expires_at,
        )


__all__ = ["GexExpiryPinFadeDetector", "GexPinGeometry"]
