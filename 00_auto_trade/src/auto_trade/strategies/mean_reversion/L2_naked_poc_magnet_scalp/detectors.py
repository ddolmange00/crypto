"""Pure closed-bar evidence for L2 untouched session-POC magnet setups."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional

from auto_trade.structure.models import LevelRole
from auto_trade.structure.naked_poc import NakedPocState
from auto_trade.market_data.models import CandleBar, MarketRegime, Timeframe
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.primitives import abstain, candles, clamp01, detection, integer_parameter, parameter, usable
from auto_trade.strategies.models import AnchorBand, AnchorKind, EvidenceGroup, MicroAnchor, Side, SignalDetection
from auto_trade.strategies.pattern_primitives import warmed_wilder_atr, wilder_lookback


_STRATEGY = "L2_naked_poc_magnet_scalp"


def _poc_pretouched_after_fact(series: tuple[CandleBar, ...], fact) -> bool:
    """True when a closed M15 bar strictly after the hourly fact's touch window
    already overlaps the POC band (the untouched thesis is consumed).

    Three-region touch-coverage invariant (no gap, no double count) — see the
    detector class docstring: the hourly ``NakedPocFact`` observes touches
    through ``untouched_through`` (inclusive; an hourly bar subsumes its four
    M15 bars, so it is sound at M15 resolution), this detector observes the
    ``(untouched_through, trigger]`` window at M15 resolution *before firing*,
    and the scenario invalidation evaluator observes ``(created_at, watermark]``.
    """
    band = fact.poc_band
    for bar in series:
        if bar.close_time <= fact.untouched_through:
            continue
        # Identical band-overlap regula to levels/naked_poc.py:182 and the L2
        # invalidation evaluator: bar.low <= band.high and bar.high >= band.low.
        if bar.low <= band.high and bar.high >= band.low:
            return True
    return False


def _reversal(
    bar: CandleBar,
    side: Side,
    minimum_wick_ratio: float,
    long_close_position: float,
    short_close_position: float,
) -> bool:
    """종가 위치 문턱은 manifest 다이얼이다 — 종전 하드코드 0.6/0.4 는 SPEC 밖이라 백테스트
    변주축이 만질 수 없었다(N9/N10). 레거시 기본값 그대로."""
    span = bar.high - bar.low
    if span <= 0:
        return False
    if side is Side.LONG:
        wick = min(bar.open, bar.close) - bar.low
        return (
            bar.close > bar.open
            and wick / span >= minimum_wick_ratio
            and bar.close >= bar.low + long_close_position * span
        )
    wick = bar.high - max(bar.open, bar.close)
    return (
        bar.close < bar.open
        and wick / span >= minimum_wick_ratio
        and bar.close <= bar.low + short_close_position * span
    )


@dataclass(frozen=True)
class NakedPocMagnetDetector:
    """Closed-reversal evidence pointing at an untouched UTC-session POC.

    Sub-hourly touch coverage is partitioned across three producers with no gap
    and no double count, tiling ``[session_close, +inf)``:

      * ``NakedPocFact`` (levels/naked_poc.py) observes touches at hourly
        resolution through ``fact.untouched_through`` (inclusive). An hourly bar
        subsumes its four M15 bars, so an untouched hourly fact is also untouched
        at M15 resolution through that instant.
      * this detector observes the ``(untouched_through, trigger]`` window at M15
        resolution — including the trigger bar's own wick — and refuses to fire
        when any closed M15 bar there already grazed the POC band.
      * the L2 invalidation evaluator (evaluators.py) observes
        ``(created_at, coherent_watermark]`` on every later frame.

    Without the middle region a wick that grazes the POC in ``(untouched_through,
    trigger]`` would be seen by neither the hourly fact nor the evaluator, letting
    a non-naked magnet fire and survive.
    """

    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {AnchorKind.NAKED_POC.value, AnchorKind.BAND.value, AnchorKind.PRIOR_STOP.value}
    )
    detector_id: str = "naked_poc_magnet_reversal"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        max_age = parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)
        if not usable(
            context,
            regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
            max_age_seconds=max_age,
        ):
            return None
        atr_period = integer_parameter(context, "npoc_atr_period", 14, lower=5, upper=50)
        series = candles(context, Timeframe.M15, wilder_lookback(atr_period))
        if series is None:
            return None
        atr = warmed_wilder_atr(series, atr_period)
        if atr is None:
            return abstain(context, "atr_unavailable")
        minimum = parameter(context, "npoc_min_distance_atr", 0.30, lower=0.0, upper=3.0)
        maximum = parameter(context, "npoc_max_distance_atr", 1.50, lower=0.0, upper=10.0)
        if minimum >= maximum:
            raise DetectorConfigurationError("npoc minimum distance must be below maximum distance")
        wick_ratio = parameter(context, "npoc_min_reversal_wick_ratio", 0.35, lower=0.0, upper=1.0)
        long_close_position = parameter(
            context, "npoc_long_close_min_position", 0.6, lower=0.0, upper=1.0
        )
        short_close_position = parameter(
            context, "npoc_short_close_max_position", 0.4, lower=0.0, upper=1.0
        )
        trigger = series[-1]
        current = trigger.close
        candidates = []
        for fact in context.level_book.naked_pocs:
            if fact.state is not NakedPocState.UNTOUCHED:
                continue
            if fact.profile_config_fingerprint != context.level_book.config_fingerprint:
                continue
            if _poc_pretouched_after_fact(series, fact):
                # Sub-hourly pre-touch in (untouched_through, trigger]: the POC is
                # no longer naked, so this fact cannot seed a magnet setup.
                continue
            if current < fact.poc_band.low:
                side = Side.LONG
                distance = fact.poc_band.low - current
            elif current > fact.poc_band.high:
                side = Side.SHORT
                distance = current - fact.poc_band.high
            else:
                continue
            distance_atr = distance / atr
            if not minimum <= distance_atr <= maximum or not _reversal(
                trigger, side, wick_ratio, long_close_position, short_close_position
            ):
                continue
            candidates.append((distance_atr, fact.profile_id, side, fact))
        if not candidates:
            # no untouched session POC sits at a tradable distance behind a closed reversal bar
            return abstain(context, "no_naked_poc_reversal")
        distance_atr, _, side, fact = min(candidates, key=lambda item: (item[0], item[1]))
        band = AnchorBand(fact.poc_band.low, fact.poc_band.mid, fact.poc_band.high)
        # 앵커 수명(1봉=900s) 다이얼 — 하드코드 timedelta(minutes=15) 승격(N9/N10).
        expires_at = context.evaluated_at + timedelta(
            seconds=parameter(
                context, "npoc_anchor_expiry_seconds", 900.0, lower=0.0, upper=86400.0
            )
        )
        target_anchor = MicroAnchor(
            anchor_id=fact.profile_id,
            kind=AnchorKind.NAKED_POC,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=band,
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source=(
                f"utc_daily_range_overlap:{fact.profile_config_fingerprint}:"
                f"untouched_through={fact.untouched_through.isoformat()}"
            ),
            observed_at=fact.session_open,
            confirmed_at=fact.session_close,
            expires_at=expires_at,
        )
        entry_anchor = MicroAnchor(
            anchor_id=f"{fact.profile_id}:reversal-entry:{trigger.close_time.isoformat()}",
            kind=AnchorKind.BAND,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=AnchorBand(min(trigger.open, trigger.close), trigger.close, max(trigger.open, trigger.close)),
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source="closed_m15_reversal_body:mid=confirmation_close",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        invalidation_price = trigger.low if side is Side.LONG else trigger.high
        invalidation_anchor = MicroAnchor(
            anchor_id=f"{fact.profile_id}:reversal-invalidation:{trigger.close_time.isoformat()}",
            kind=AnchorKind.PRIOR_STOP,
            symbol=context.snapshot.symbol,
            role=LevelRole.SUPPORT if side is Side.LONG else LevelRole.RESISTANCE,
            band=AnchorBand(invalidation_price, invalidation_price, invalidation_price),
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source="closed_m15_reversal_extreme",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        # strength 형상(바닥 − 거리 페널티 − 세션 노후 페널티) 다이얼 — 하드코드 0.75/0.20/0.03
        # 승격(N9/N10).
        strength = clamp01(
            parameter(context, "npoc_strength_base", 0.75, lower=0.0, upper=1.0)
            - parameter(context, "npoc_strength_distance_penalty", 0.20, lower=0.0, upper=1.0)
            * distance_atr
            / maximum
            - parameter(context, "npoc_strength_age_penalty", 0.03, lower=0.0, upper=1.0)
            * fact.age_sessions
        )
        reliability = parameter(context, "npoc_reliability", 0.55, lower=0.0, upper=1.0)
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=reliability,
            facts={
                "event": "closed_reversal_toward_untouched_session_poc",
                "profile_id": fact.profile_id,
                "session_close": fact.session_close.isoformat(),
                "untouched_through": fact.untouched_through.isoformat(),
                "distance_atr": distance_atr,
                "age_sessions": fact.age_sessions,
            },
            reason="closed reversal points toward an untouched completed UTC-session POC",
            anchor_id=None,
            micro_anchors=(target_anchor, entry_anchor, invalidation_anchor),
            invalidation_hint="closed reversal structure fails before the untouched POC is reached",
        )


__all__ = ["NakedPocMagnetDetector"]
