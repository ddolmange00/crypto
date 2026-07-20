"""Closed-bar evidence for A6_breakdown_short_swing (dead-cat breakdown short).

Parity port of the legacy short breakdown engine
(``trade/strategy/engines/breakdown_signal.py::BreakdownSignalEngine.evaluate``):
a 1h downtrend (last close <= EMA20), a 15m dead-cat rejection (bar[-2] within the
pullback tolerance of the 15m EMA20 from below) that closes back under the EMA20 on
the trigger bar, a non-oversold 15m RSI(14), no strong 4h uptrend, and a healthy
short setup (a low-volume dead-cat bounce or a bearish reversal candle). A single
STRUCTURE detector owns the whole chain (legacy `score`/1d/divergence/strong_buy
are excluded per the slice-23 design pass — they only fed a non-blocking score).

Thresholds are the live YAML cells (config/profiles/tier_thresholds.yaml), *not*
the engine fallback constants, which are a dead resolver-failure path: pullback
tolerance 1.00% (btc.scalp.neutral.ema_pullback_pct, :57 — legacy entry is a single
scalp-cell lookup), RSI short floor 30 (btc.scalp.neutral.rsi_short[0], :56). The
ATR is computed on the prior (trigger-excluded) window per the RF1 closed-bar
doctrine (the legacy folded the trigger into its ATR — a documented V3 parity
divergence); the 15m EMA20/RSI stay trigger-included (legacy parity, mirroring
RF4/BM2 which read the break bar itself).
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
from auto_trade.strategy.pattern_primitives import (
    classify_approach_character,
    directional_reversal_pattern,
    short_bounce_vol_state,
    wilder_atr,
    wilder_rsi,
)
from auto_trade.strategy.primitives import (
    candles,
    clamp01,
    detection,
    ema,
    integer_parameter,
    parameter,
    usable,
)


_STRATEGY = "A6_breakdown_short_swing"
# Legacy premise is a 1h downtrend (last close <= EMA20); the lead maps that to the
# directional V3 regimes {TREND, TRANSITION}, RANGE/UNKNOWN fail-closed (slice-23).
_ALLOWED_REGIMES = frozenset({MarketRegime.TREND, MarketRegime.TRANSITION})
# All overlays fail-closed (the materializer also defers on any overlay).
_BLOCKED_OVERLAYS = frozenset(MarketOverlay)
_ANCHOR_KINDS = frozenset(
    {AnchorKind.IMPULSE_LEG.value, AnchorKind.PRIOR_STOP.value}
)


def _config_fingerprint(config: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _gated_field_value(context: DetectionContext, name: str) -> float:
    """Read a requirement-gated Observed field value (no silent fallback).

    The StrategyFieldRequirement gate (strategy/requirements.py) has already proven
    presence, VALID quality, an allowed source, numeric type and freshness before
    this detector runs. A missing key or None value here is an upstream contract
    violation and fails loudly (mirrors RF4).
    """
    return float(context.snapshot.fields[name].value)


@dataclass(frozen=True)
class BreakdownShortStructureDetector:
    """1h downtrend + 15m dead-cat rejection + breakdown, filtered by RSI/4h/setup."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "a6_breakdown_short_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        max_age = parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)
        if not usable(context, regimes=_ALLOWED_REGIMES, max_age_seconds=max_age):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return None

        ema_period_15m = integer_parameter(context, "a6_ema_period_15m", 20, lower=2, upper=100)
        ema_period_1h = integer_parameter(context, "a6_ema_period_1h", 20, lower=2, upper=100)
        ema_fast_4h = integer_parameter(context, "a6_ema_fast_4h", 20, lower=2, upper=100)
        ema_slow_4h = integer_parameter(context, "a6_ema_slow_4h", 50, lower=3, upper=250)
        atr_period = integer_parameter(context, "a6_atr_period", 14, lower=2, upper=100)
        rsi_period = integer_parameter(context, "a6_rsi_period", 14, lower=2, upper=100)
        lookback_15m = integer_parameter(context, "a6_lookback_bars_15m", 50, lower=1, upper=500)
        lookback_1h = integer_parameter(context, "a6_lookback_bars_1h", 50, lower=1, upper=500)
        lookback_4h = integer_parameter(context, "a6_lookback_bars_4h", 50, lower=1, upper=500)
        ttl_bars = integer_parameter(context, "a6_detection_ttl_bars", 5, lower=1, upper=48)
        pullback_tol = parameter(
            context, "a6_pullback_tolerance_fraction", 0.0100, lower=0.0, upper=0.10
        )
        rsi_short_min = parameter(context, "a6_rsi_short_min", 30.0, lower=0.0, upper=100.0)
        sl_mult = parameter(context, "a6_atr_sl_mult", 1.50, lower=0.0, upper=10.0)
        if ema_fast_4h >= ema_slow_4h:
            raise DetectorConfigurationError("a6 4h EMA periods must be ordered fast < slow")
        minimum_15m = max(ema_period_15m, atr_period + 1, rsi_period + 1) + 2
        if lookback_15m < minimum_15m:
            raise DetectorConfigurationError("a6 15m lookback is shorter than configured indicators")
        if lookback_1h < ema_period_1h:
            raise DetectorConfigurationError("a6 1h lookback is shorter than the EMA period")
        if lookback_4h < ema_slow_4h:
            raise DetectorConfigurationError("a6 4h lookback is shorter than the slow EMA")

        # H4 is declared as a first-class CandleRequirement; if the producer has not
        # yet supplied it (Stage 3 wiring), this fails closed here — never silently.
        available_15m = candles(context, Timeframe.M15, lookback_15m)
        available_1h = candles(context, Timeframe.H1, lookback_1h)
        available_4h = candles(context, Timeframe.H4, lookback_4h)
        if available_15m is None or available_1h is None or available_4h is None:
            return None
        bars_15m = available_15m[-lookback_15m:]
        bars_1h = available_1h[-lookback_1h:]
        bars_4h = available_4h[-lookback_4h:]

        # Funding gate — legacy :102-105 "current" mode: block when funding is a
        # positive-overheated long crowd. This is *doctrine-reversed* (a crowded long
        # side is bearish fuel for a short), preserved byte-for-byte until a paper
        # backtest proves a flip (memory project_breakdown_funding_gate; no blanket
        # flip without evidence — feedback_short_edge_unproven).
        funding = _gated_field_value(context, "funding_rate")
        max_funding = parameter(context, "a6_max_funding_rate", 0.0005, lower=0.0, upper=0.05)
        if funding > max_funding:  # legacy :105 strict '>' — exactly the threshold passes
            return None

        # 1h downtrend (legacy :121-124): last 1h close must not be above the 1h EMA20.
        closes_1h = tuple(bar.close for bar in bars_1h)
        ema20_1h = ema(closes_1h, ema_period_1h)
        if not ema20_1h > 0:
            return None
        if closes_1h[-1] > ema20_1h:
            return None

        # 15m dead-cat rejection + breakdown (legacy :145-153). EMA20/RSI are
        # trigger-included (legacy parity); ATR is on the prior window (RF1).
        closes_15m = tuple(bar.close for bar in bars_15m)
        ema20_15m = ema(closes_15m, ema_period_15m)
        if not ema20_15m > 0:
            return None
        prior_15m, trigger = bars_15m[:-1], bars_15m[-1]
        previous = prior_15m[-1]  # legacy bar[-2]
        atr = wilder_atr(prior_15m, atr_period)
        if atr is None or atr <= 0:
            return None
        near_ema_from_below = abs(previous.close - ema20_15m) / ema20_15m <= pullback_tol
        breakdown = trigger.close < ema20_15m  # legacy :152 (prev.low break relaxed away)
        if not (near_ema_from_below and breakdown):
            return None

        # RSI oversold floor (legacy :158-160): a too-oversold 15m is a bounce risk.
        rsi_value = wilder_rsi(closes_15m, rsi_period)
        if rsi_value is None or rsi_value < rsi_short_min:
            return None

        # 4h clear-uptrend block (legacy :162-171): price above 4h EMA20 with EMA20
        # above EMA50. This is the gate that promotes H4 to a declared requirement.
        closes_4h = tuple(bar.close for bar in bars_4h)
        ema20_4h = ema(closes_4h, ema_fast_4h)
        ema50_4h = ema(closes_4h, ema_slow_4h)
        if trigger.close > ema20_4h and ema20_4h > ema50_4h:
            return None

        # Short setup quality (legacy :178-181): a healthy low-volume dead-cat bounce
        # OR a bearish reversal candle. Doji/inside-bar are excluded evidence (the V3
        # directional_reversal_pattern organ is narrower than the legacy detector).
        vol_state = short_bounce_vol_state(bars_15m, trigger.close)
        healthy = vol_state is not None and vol_state.healthy
        bearish_pattern = directional_reversal_pattern(bars_15m, Side.SHORT)
        if not healthy and not bearish_pattern:
            return None

        # Orderly-approach gate (legacy :187-193): block only a panic approach that
        # predicts *against* the short (breakout FOMO). This is a rarely-reachable
        # defensive belt, not a proven-dead path: a *support* panic is SHORT
        # thesis-aligned (thesis_aligned is True — never a block target here), and a
        # *resistance* panic (which needs RSI >= 70) coexists only empirically rarely
        # with this chain's dead-cat geometry (a trigger closing below the 15m EMA20).
        # The two are near-disjoint in practice, not provably impossible, so the gate
        # is kept as a live belt; the classification itself is proven at the organ level.
        approach = classify_approach_character(bars_15m, Side.SHORT)
        if (
            approach is not None
            and approach.character == "panic"
            and approach.thesis_aligned is False
        ):
            return None

        broken_level = ema20_15m  # the rejected dead-cat resistance
        leg_band = AnchorBand(
            trigger.close, (trigger.close + broken_level) / 2.0, broken_level
        )
        # Re-anchor the legacy 1.50*ATR stop buffer onto the broken level (EMA20),
        # not the trigger close. Legacy entry is the trigger close (a market fill,
        # breakdown_signal.py:250), so its stop sits 1.50*ATR above that fill; the V3
        # entry is the broken-level retest-limit, so the same 1.50*ATR buffer must be
        # measured from the entry reference line (EMA20) to preserve the legacy
        # "1.50*ATR from entry" invariant. Unlike BM2, this A6 stop is a pure
        # entry-relative ATR buffer (not a structural level), so re-anchoring keeps
        # the legacy meaning intact. It also guarantees stop > entry.high (the broken
        # level) whenever ATR > 0, so a deep breakdown (depth_atr >= 1.50) no longer
        # sits below entry.high and is no longer silently rejected by the blueprint's
        # a6_short_stop_invalid check.
        stop_price = broken_level + sl_mult * atr  # re-anchored legacy :250 short SL
        stop_band = AnchorBand(stop_price, stop_price, stop_price)
        breakdown_depth_atr = (broken_level - trigger.close) / atr

        tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
        expires_at = trigger.close_time + timedelta(seconds=tf_seconds * ttl_bars)
        if expires_at <= context.evaluated_at:
            return None

        config = {
            "timeframe": Timeframe.M15.value,
            "lookback_15m": lookback_15m,
            "lookback_1h": lookback_1h,
            "lookback_4h": lookback_4h,
            "ema_period_15m": ema_period_15m,
            "ema_period_1h": ema_period_1h,
            "ema_fast_4h": ema_fast_4h,
            "ema_slow_4h": ema_slow_4h,
            "atr_period": atr_period,
            "rsi_period": rsi_period,
            "pullback_tolerance_fraction": pullback_tol,
            "rsi_short_min": rsi_short_min,
            "max_funding_rate": max_funding,
            "atr_sl_mult": sl_mult,
            "ttl_bars": ttl_bars,
        }
        fingerprint = _config_fingerprint(config)
        source_id = (
            f"{context.snapshot.symbol}:a6-breakdown:"
            f"{trigger.close_time.isoformat()}:{fingerprint[:16]}"
        )
        leg_anchor = MicroAnchor(
            anchor_id=f"{source_id}:leg",
            kind=AnchorKind.IMPULSE_LEG,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=leg_band,
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source="closed_15m_deadcat_breakdown_leg:trigger_close_to_ema20",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        stop_anchor = MicroAnchor(
            anchor_id=f"{source_id}:stop",
            kind=AnchorKind.PRIOR_STOP,
            symbol=context.snapshot.symbol,
            role=LevelRole.RESISTANCE,
            band=stop_band,
            source=f"legacy_breakdown_swing_stop:broken_ema20_plus_atr_mult={sl_mult:.12g}",
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        facts = {
            "event": "closed_15m_1h_downtrend_deadcat_breakdown",
            "prior_window_excludes_trigger": True,
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            "funding_rate": funding,
            "ema20_1h": ema20_1h,
            "ema20_15m": ema20_15m,
            "prior_bar_close": previous.close,
            "pullback_proximity": abs(previous.close - ema20_15m) / ema20_15m,
            "trigger_close": trigger.close,
            "rsi_15m": rsi_value,
            "ema20_4h": ema20_4h,
            "ema50_4h": ema50_4h,
            "atr_15m": atr,
            "breakdown_depth_atr": breakdown_depth_atr,
            "setup_healthy": healthy,
            "setup_bearish_pattern": bearish_pattern,
            "approach_character": approach.character if approach is not None else "none",
            "trigger_close_time": trigger.close_time.isoformat(),
        }
        return detection(
            context,
            detector_id=self.detector_id,
            side=Side.SHORT,
            group=self.evidence_group,
            strength=clamp01(0.55 + 0.20 * min(breakdown_depth_atr, 1.0)),
            reliability=parameter(context, "a6_reliability", 0.60, lower=0.0, upper=1.0),
            facts=facts,
            reason=(
                "1h downtrend with a 15m dead-cat rejection of the EMA20 and a closed "
                "breakdown below it"
            ),
            anchor_id=None,
            micro_anchors=(leg_anchor, stop_anchor),
            invalidation_hint="a closed 15m bar recovers above the breakdown ATR stop",
            expires_at=expires_at,
        )


__all__ = ["BreakdownShortStructureDetector"]
