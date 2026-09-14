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

WPN-1 (2026-07-27) restores the two premises the legacy port declared but never
enforced: the 15m retrace zone is measured in ATR instead of a fixed 1% of price,
and the 1h EMA20/50 gap must clear one 1h ATR before it counts as a trend. Both
thresholds are probed dials, not intuitions — see the inline evidence notes.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import MarketOverlay, MarketRegime, Timeframe, gating_overlays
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
    ema_lookback,
    integer_parameter,
    parameter,
    trend_ema,
    usable,
)
from auto_trade.strategies.spec import OrganCutoffPolicy


_STRATEGY = "A5_htf_day_pullback"

# ── U9-c 시간 선언 (값 불변) ────────────────────────────────────────────────────────────
# 이 무기의 분석 창과 검출 수명은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다
# (``horizons.bars_in``, 정수 나눗셈). 봉 수로 선언하면 같은 숫자가 TF 마다 다른 시간을 뜻하는데
# 같은 뜻인 척한다 — U9 가 없애는 문제 클래스다. 선언은 판독(accessor)이 사는 이 파일이 소유하고
# manifest 는 그 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례 — 두 파일이 각자 숫자를
# 적으면 그것이 이원화다).
TRIGGER_TIMEFRAME = Timeframe.M15
LOOKBACK_15M_SECONDS = 450 * 60      # 7.5h — 구 리터럴 30봉 @M15
DETECTION_TTL_SECONDS = 60 * 60      # 1h   — 구 리터럴 4봉 @M15
LOOKBACK_15M_BARS = bars_in(LOOKBACK_15M_SECONDS, TRIGGER_TIMEFRAME)      # 30
DETECTION_TTL_BARS = bars_in(DETECTION_TTL_SECONDS, TRIGGER_TIMEFRAME)    # 4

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
            return abstain(context, "blocked_overlay")

        # Legacy dials: EMA20 15m (:49), Wilder ATR14 (:46), ±1.0% pullback (:44),
        # 0.5·ATR swing stop buffer (:47), 30 bar minimum (:52).
        ema_period = integer_parameter(context, "a5_ema_fast_15m", 20, lower=2, upper=100)
        atr_period = integer_parameter(context, "a5_atr_period", 14, lower=2, upper=100)
        # WPN-1: the retrace zone is measured in ATR, not in a fixed price fraction.
        # The legacy 1.00% band was not a filter: replayed on 1500 closed 15m bars x the
        # six core symbols (2026-07-27 public-kline probe), 98.1% of all pullback-break
        # bars cleared it, because 1% of price is ~2-4x a 15m ATR14. The same probe puts
        # the median |bar[-2].close - EMA20| at 0.53 ATR, so a 0.5-ATR band is literally
        # "closer to the mean than the typical break bar" — the Raschke/Brooks "retrace
        # touches the average" premise restored (48.4% of break bars clear it).
        tolerance_atr = parameter(
            context, "a5_pullback_tolerance_atr", 0.5, lower=0.0, upper=5.0
        )
        stop_buffer_atr = parameter(
            context, "a5_atr_stop_buffer", 0.5, lower=0.0, upper=5.0
        )
        ttl_bars = integer_parameter(
            context, "a5_detection_ttl_bars", DETECTION_TTL_BARS, lower=1, upper=48
        )
        lookback = integer_parameter(
            context, "a5_lookback_bars_15m", LOOKBACK_15M_BARS, lower=1, upper=500
        )
        # The lookback slice sizes the ATR/geometry window only. The EMA is warmed on the full
        # fetched prior region (below) because the organ computes it on exactly
        # ``ema_lookback(period)`` observations, so ``ema_period`` no longer constrains this dial.
        minimum = (atr_period + 1) + 1  # prior ATR window (bar[-2] is its last bar) + trigger
        if lookback < minimum:
            raise DetectorConfigurationError("a5 lookback is shorter than configured indicators")
        # EMA warm-up contract (primitives.py:94): declare the warmed window, never the bare
        # period; +1 for the trigger bar the prior region excludes (RF1 closed-bar doctrine).
        ema_bars = ema_lookback(ema_period) + 1

        atr_bars = wilder_lookback(atr_period) + 1
        available = candles(context, Timeframe.M15, max(lookback, ema_bars, atr_bars))
        if available is None:
            return None
        bars = available[-lookback:]
        if len(bars) < minimum:
            return abstain(context, "window_below_minimum")
        prior, trigger = bars[:-1], bars[-1]
        pullback_bar = prior[-1]  # legacy bar[-2]
        # Trigger-excluded closes of the FULL fetched window: the organ truncates them to the
        # warm-up window, so the EMA20 no longer depends on how deep the lookback dial is.
        ema20 = trend_ema(
            context,
            Timeframe.M15,
            ema_period,
            cutoff_policy=OrganCutoffPolicy.PRIOR_PREFIX,
        )
        if ema20 is None or not ema20 > 0:
            return abstain(context, "m15_ema_unavailable")
        atr = warmed_wilder_atr(available[:-1], atr_period)
        if atr is None or atr <= 0:
            return abstain(context, "atr_unavailable")

        proximity = abs(pullback_bar.close - ema20)
        if proximity > tolerance_atr * atr:  # 15m did not retrace to the dynamic mean
            # margin = threshold / measured (max-side guard): 1.0 = exactly at the tolerance
            # band's edge, 0.5 = the retrace stalled twice as far from the mean as allowed.
            return abstain(
                context,
                "no_pullback_to_mean",
                margin=(tolerance_atr * atr) / proximity if proximity > 0 else None,
            )

        if trigger.close > pullback_bar.high and trigger.close > ema20:
            side = Side.LONG
            broken_level = pullback_bar.high
            leg_band = AnchorBand(
                broken_level, (broken_level + trigger.close) / 2.0, trigger.close
            )
            swing = min(pullback_bar.low, trigger.low)
            boundary = swing - stop_buffer_atr * atr
            if boundary <= 0:
                return abstain(context, "stop_nonpositive")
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
            # the trigger bar did not close beyond the pullback bar on the mean's side
            return abstain(context, "no_breakout_past_pullback_bar")
        if breakout_atr <= 0:
            return abstain(context, "breakout_not_positive")

        tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
        expires_at = trigger.close_time + timedelta(seconds=tf_seconds * ttl_bars)
        if expires_at <= context.evaluated_at:
            # margin = TTL window / the trigger bar's age (max-side guard): 1.0 = the frame sits
            # exactly on the expiry, so it says how much ``a5_detection_ttl_bars`` would need.
            age_seconds = (context.evaluated_at - trigger.close_time).total_seconds()
            return abstain(
                context,
                "trigger_bar_expired",
                margin=(tf_seconds * ttl_bars) / age_seconds if age_seconds > 0 else None,
            )

        config = {
            "timeframe": Timeframe.M15.value,
            "lookback": lookback,
            "ema_period": ema_period,
            "atr_period": atr_period,
            "tolerance_atr": tolerance_atr,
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
            "pullback_proximity": proximity / ema20,
            "pullback_proximity_atr": proximity / atr,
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
            # strength 형상(바닥 + 돌파 폭) 다이얼 — 종전 하드코드 0.55/0.20 승격(N9/N10).
            strength=clamp01(
                parameter(context, "a5_structure_strength_base", 0.55, lower=0.0, upper=1.0)
                + parameter(context, "a5_structure_strength_span", 0.20, lower=0.0, upper=1.0)
                * min(breakout_atr, 1.0)
            ),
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
    """1h EMA20 vs EMA50 trend bias, gated on an ATR-normalised trend strength.

    WPN-1: the fast/slow gap used to be *scored* but never *gated* — any non-zero
    ordering counted as "HTF trend", so a 0.0017%-wide EMA20/50 gap fired the weapon.
    Measured on this weapon's own live firings (``scan_dispositions``, 1372 A5
    candidates, separation recovered from the trend_momentum group score): median gap
    0.173% of price, i.e. ~0.35x a 1h ATR14 — the bottom quartile of trend strength.
    The gap is now a blocking predicate expressed in 1h ATR units: the EMA20/50
    displacement must exceed one average 1h bar's true range, otherwise a single bar
    can flip the alignment sign and the "trend" is indistinguishable from noise.
    """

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
            return abstain(context, "blocked_overlay")

        fast = integer_parameter(context, "a5_ema_fast_1h", 20, lower=2, upper=100)
        slow = integer_parameter(context, "a5_ema_slow_1h", 50, lower=3, upper=250)
        atr_period_1h = integer_parameter(context, "a5_atr_period_1h", 14, lower=2, upper=100)
        # Cross-symbol probe (2026-07-27, 500 closed 1h bars x six core symbols): the
        # unconditional |EMA20-EMA50| / ATR14(1h) median is 0.57~0.90 and p75 is
        # 0.88~1.29, so a 1.0 floor keeps roughly the upper third of 1h bars. Replayed
        # against A5's own 1372 live firings the retained share is a 12.0% PLATEAU for
        # every floor in [0.75, 1.5] (the surviving firings cluster at 1.2~1.36% of
        # price), so the value sits in the interior of a flat region rather than on a
        # cliff — and it is not a zero-fire gate.
        min_separation_atr = parameter(
            context, "a5_htf_min_separation_atr", 1.0, lower=0.0, upper=5.0
        )
        if fast >= slow:
            raise DetectorConfigurationError("a5 1h EMA periods must be ordered")
        indicator_bars = max(ema_lookback(slow), wilder_lookback(atr_period_1h))
        # EMA warm-up contract (primitives.py:94): ``ema_lookback(slow)`` bars, not ``slow`` —
        # a period-length window makes the "EMA" an SMA whose value moves with the fetch depth.
        series = candles(context, Timeframe.H1, indicator_bars)
        if series is None:
            return None
        fast_value = trend_ema(context, Timeframe.H1, fast)
        slow_value = trend_ema(context, Timeframe.H1, slow)
        if fast_value is None or slow_value is None or not slow_value > 0:
            return abstain(context, "h1_ema_unavailable")
        if fast_value > slow_value:
            side = Side.LONG
        elif fast_value < slow_value:
            side = Side.SHORT
        else:
            return abstain(context, "htf_flat")  # no clear alignment (legacy :104)
        atr_1h = warmed_wilder_atr(series, atr_period_1h)
        if atr_1h is None or atr_1h <= 0:
            return abstain(context, "h1_atr_unavailable")
        gap = abs(fast_value - slow_value)
        separation_atr = gap / atr_1h
        if separation_atr < min_separation_atr:
            # the EMA ordering is inside one bar's noise — not a trend
            # margin = measured / threshold (min-side guard): 1.0 = exactly at the floor.
            return abstain(
                context,
                "htf_separation_below_min",
                margin=(
                    separation_atr / min_separation_atr if min_separation_atr > 0 else None
                ),
            )
        separation = gap / slow_value
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            # strength 형상(바닥 + separation 정규화) 다이얼 — 하드코드 0.55/0.30/0.04 승격.
            strength=clamp01(
                parameter(context, "a5_trend_strength_base", 0.55, lower=0.0, upper=1.0)
                + parameter(context, "a5_trend_strength_span", 0.30, lower=0.0, upper=1.0)
                * min(
                    separation
                    / parameter(
                        context, "a5_trend_separation_full_scale", 0.04, lower=0.0, upper=1.0
                    ),
                    1.0,
                )
            ),
            reliability=parameter(
                context, "a5_trend_reliability", 0.72, lower=0.0, upper=1.0
            ),
            facts={
                "event": "closed_1h_ema_trend_alignment",
                "ema_fast_1h": fast_value,
                "ema_slow_1h": slow_value,
                "atr_1h": atr_1h,
                "separation": separation,
                "separation_atr": separation_atr,
            },
            reason=f"1h EMA{fast}/{slow} bias supports {side.value} continuation",
            anchor_id=None,
            invalidation_hint="the 1h fast/slow EMA bias flips against the pullback break",
        )


__all__ = ["HtfDayPullbackStructureDetector", "HtfTrendAlignmentDetector"]
