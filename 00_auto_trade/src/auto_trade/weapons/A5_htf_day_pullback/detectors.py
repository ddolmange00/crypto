"""Closed-bar evidence for A5_htf_day_pullback (HTF-aligned 15m pullback break).

Parity port of the legacy ``multi_tf/day_15m_signal.py`` MTF pullback
continuation: a 1h EMA20/50 trend bias plus a 15m retrace to the EMA20 dynamic
mean plus a closed 15m break of the prior bar's extreme. Two detectors emit one
opinion — the STRUCTURE detector owns the closed-bar pullback/break geometry
(IMPULSE_LEG + PRIOR_STOP anchors) and the TREND_MOMENTUM detector owns the
1h EMA bias. Confluence requires both to agree on side, mirroring the legacy gate
that only checked the 15m break in the HTF-aligned direction (day_15m_signal.py
:123-134). All indicators are computed on the prior (trigger-excluded) window so
the trigger bar cannot move its own reference (RF1 closed-bar doctrine); the
legacy engine folded the trigger into its 15m EMA/ATR, a documented parity
difference (session_20260718 note 4).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional

from auto_trade.levels.models import LevelRole
from auto_trade.observe.models import MarketOverlay, MarketRegime, Timeframe, gating_overlays
from auto_trade.strategy.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategy.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)
from auto_trade.strategy.pattern_primitives import wilder_atr
from auto_trade.strategy.primitives import (
    candles,
    clamp01,
    detection,
    ema,
    integer_parameter,
    parameter,
    usable,
)


_STRATEGY = "A5_htf_day_pullback"
# Legacy day_15m_signal.py has no explicit regime gate; the lead maps its HTF
# trend-alignment premise to {TREND, TRANSITION} (session_20260718 slice21).
_ALLOWED_REGIMES = frozenset({MarketRegime.TREND, MarketRegime.TRANSITION})
# All overlays fail-closed (the materializer also defers on any overlay).
_BLOCKED_OVERLAYS = frozenset(MarketOverlay)
_ANCHOR_KINDS = frozenset(
    {AnchorKind.IMPULSE_LEG.value, AnchorKind.PRIOR_STOP.value}
)


def _max_age(context: DetectionContext) -> float:
    return parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)


def _config_fingerprint(config: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True)
class HtfDayPullbackStructureDetector:
    """15m retrace to EMA20 (bar[-2]) then a closed break of bar[-2]'s extreme."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "a5_pullback_breakout_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        if not usable(
            context, regimes=_ALLOWED_REGIMES, max_age_seconds=_max_age(context)
        ):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return None

        # Legacy dials: EMA20 15m (:49), Wilder ATR14 (:46), ±1.0% pullback (:44),
        # 0.5·ATR swing stop buffer (:47), 30 bar minimum (:52).
        ema_period = integer_parameter(context, "a5_ema_fast_15m", 20, lower=2, upper=100)
        atr_period = integer_parameter(context, "a5_atr_period", 14, lower=2, upper=100)
        tolerance = parameter(
            context, "a5_pullback_tolerance_fraction", 0.010, lower=0.0, upper=0.10
        )
        stop_buffer_atr = parameter(
            context, "a5_atr_stop_buffer", 0.5, lower=0.0, upper=5.0
        )
        ttl_bars = integer_parameter(context, "a5_detection_ttl_bars", 4, lower=1, upper=48)
        lookback = integer_parameter(context, "a5_lookback_bars_15m", 30, lower=1, upper=500)
        minimum = max(ema_period, atr_period + 1) + 2  # prior EMA/ATR + bar[-2] + trigger
        if lookback < minimum:
            raise DetectorConfigurationError("a5 lookback is shorter than configured indicators")

        available = candles(context, Timeframe.M15, lookback)
        if available is None:
            return None
        bars = available[-lookback:]
        if len(bars) < minimum:
            return None
        prior, trigger = bars[:-1], bars[-1]
        pullback_bar = prior[-1]  # legacy bar[-2]
        prior_closes = tuple(bar.close for bar in prior)
        ema20 = ema(prior_closes, ema_period)
        if not ema20 > 0:
            return None
        atr = wilder_atr(prior, atr_period)
        if atr is None or atr <= 0:
            return None

        proximity = abs(pullback_bar.close - ema20) / ema20
        if proximity > tolerance:  # 15m did not retrace to the dynamic mean
            return None

        if trigger.close > pullback_bar.high and trigger.close > ema20:
            side = Side.LONG
            broken_level = pullback_bar.high
            leg_band = AnchorBand(
                broken_level, (broken_level + trigger.close) / 2.0, trigger.close
            )
            swing = min(pullback_bar.low, trigger.low)
            boundary = swing - stop_buffer_atr * atr
            if boundary <= 0:
                return None
            stop_band = AnchorBand(boundary, swing, swing)
            breakout_atr = (trigger.close - pullback_bar.high) / atr
        elif trigger.close < pullback_bar.low and trigger.close < ema20:
            side = Side.SHORT
            broken_level = pullback_bar.low
            leg_band = AnchorBand(
                trigger.close, (trigger.close + broken_level) / 2.0, broken_level
            )
            swing = max(pullback_bar.high, trigger.high)
            boundary = swing + stop_buffer_atr * atr
            stop_band = AnchorBand(swing, swing, boundary)
            breakout_atr = (pullback_bar.low - trigger.close) / atr
        else:
            return None
        if breakout_atr <= 0:
            return None

        tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
        expires_at = trigger.close_time + timedelta(seconds=tf_seconds * ttl_bars)
        if expires_at <= context.evaluated_at:
            return None

        config = {
            "timeframe": Timeframe.M15.value,
            "lookback": lookback,
            "ema_period": ema_period,
            "atr_period": atr_period,
            "tolerance": tolerance,
            "stop_buffer_atr": stop_buffer_atr,
            "ttl_bars": ttl_bars,
        }
        fingerprint = _config_fingerprint(config)
        source_id = (
            f"{context.snapshot.symbol}:a5-pullback:"
            f"{trigger.close_time.isoformat()}:{fingerprint[:16]}"
        )
        role = LevelRole.SUPPORT if side is Side.LONG else LevelRole.RESISTANCE
        leg_anchor = MicroAnchor(
            anchor_id=f"{source_id}:leg",
            kind=AnchorKind.IMPULSE_LEG,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=leg_band,
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source="closed_15m_break_leg:broken_prior_extreme_to_trigger_close",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        stop_anchor = MicroAnchor(
            anchor_id=f"{source_id}:stop",
            kind=AnchorKind.PRIOR_STOP,
            symbol=context.snapshot.symbol,
            role=role,
            band=stop_band,
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source=f"closed_15m_pullback_swing:prior_atr_buffer={stop_buffer_atr:.12g}",
            observed_at=pullback_bar.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        facts = {
            "event": "closed_15m_pullback_then_break_of_prior_extreme",
            "band_window_excludes_trigger": True,
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            "ema20_15m": ema20,
            "pullback_proximity": proximity,
            "prior_bar_high": pullback_bar.high,
            "prior_bar_low": pullback_bar.low,
            "trigger_close": trigger.close,
            "atr": atr,
            "breakout_atr": breakout_atr,
            "trigger_close_time": trigger.close_time.isoformat(),
        }
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=clamp01(0.55 + 0.20 * min(breakout_atr, 1.0)),
            reliability=parameter(
                context, "a5_structure_reliability", 0.62, lower=0.0, upper=1.0
            ),
            facts=facts,
            reason="closed 15m retrace to the EMA20 mean then a break of the prior bar's extreme",
            anchor_id=None,
            micro_anchors=(leg_anchor, stop_anchor),
            invalidation_hint="a closed 15m bar breaks the pullback swing beyond its ATR buffer",
            expires_at=expires_at,
        )


@dataclass(frozen=True)
class HtfTrendAlignmentDetector:
    """1h EMA20 vs EMA50 trend bias (legacy htf_bull / htf_bear, :101-102)."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "a5_htf_trend_alignment"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.TREND_MOMENTUM

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        if not usable(
            context, regimes=_ALLOWED_REGIMES, max_age_seconds=_max_age(context)
        ):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return None

        fast = integer_parameter(context, "a5_ema_fast_1h", 20, lower=2, upper=100)
        slow = integer_parameter(context, "a5_ema_slow_1h", 50, lower=3, upper=250)
        if fast >= slow:
            raise DetectorConfigurationError("a5 1h EMA periods must be ordered")
        series = candles(context, Timeframe.H1, slow)
        if series is None:
            return None
        closes = [bar.close for bar in series]
        fast_value = ema(closes, fast)
        slow_value = ema(closes, slow)
        if not slow_value > 0:
            return None
        if fast_value > slow_value:
            side = Side.LONG
        elif fast_value < slow_value:
            side = Side.SHORT
        else:
            return None  # flat HTF — no clear alignment (legacy :104)
        separation = abs(fast_value - slow_value) / slow_value
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=clamp01(0.55 + 0.30 * min(separation / 0.04, 1.0)),
            reliability=parameter(
                context, "a5_trend_reliability", 0.72, lower=0.0, upper=1.0
            ),
            facts={
                "event": "closed_1h_ema_trend_alignment",
                "ema_fast_1h": fast_value,
                "ema_slow_1h": slow_value,
                "separation": separation,
            },
            reason=f"1h EMA{fast}/{slow} bias supports {side.value} continuation",
            anchor_id=None,
            invalidation_hint="the 1h fast/slow EMA bias flips against the pullback break",
        )


__all__ = ["HtfDayPullbackStructureDetector", "HtfTrendAlignmentDetector"]
