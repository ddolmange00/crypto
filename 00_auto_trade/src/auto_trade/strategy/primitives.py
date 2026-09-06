"""Shared closed-bar math primitives for strategy-owned detectors."""

from __future__ import annotations

import math
import statistics
import hashlib
import json
from datetime import datetime, timedelta
from typing import Optional, Sequence

from auto_trade.levels.models import LevelBookQuality
from auto_trade.observe.health import DataHealthState
from auto_trade.observe.indicators import (
    EMA_WARMUP_FACTOR,
    ema_lookback,
    warmed_ema,
)
from auto_trade.observe.models import CandleBar, MarketRegime, Timeframe
from auto_trade.strategy.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategy.models import EvidenceGroup, MicroAnchor, Side, SignalDetection
from auto_trade.strategy.spec import OrganCutoffPolicy


def parameter(
    context: DetectionContext,
    name: str,
    default: float,
    *,
    lower: float,
    upper: float,
    lower_inclusive: bool = False,
) -> float:
    value = float(context.strategy.parameters.get(name, default))
    lower_ok = value >= lower if lower_inclusive else value > lower
    if not math.isfinite(value) or not lower_ok or value > upper:
        raise DetectorConfigurationError(
            f"strategy parameter {name} is outside detector bounds"
        )
    return value


def integer_parameter(
    context: DetectionContext,
    name: str,
    default: int,
    *,
    lower: int,
    upper: int,
) -> int:
    value = parameter(
        context,
        name,
        float(default),
        lower=float(lower),
        upper=float(upper),
        lower_inclusive=True,
    )
    if not value.is_integer():
        raise DetectorConfigurationError(f"strategy parameter {name} must be an integer")
    return int(value)


def usable(
    context: DetectionContext,
    *,
    regimes: frozenset[MarketRegime],
    max_age_seconds: float,
) -> bool:
    snapshot = context.snapshot
    age = (context.evaluated_at - snapshot.coherent_watermark).total_seconds()
    # The verdict is unchanged; the FIRST failing condition is stated on the near-miss trace
    # (``DetectionTrace``) so the census can tell "regime" from "stale frame" from "unhealthy feed"
    # — the same order as the conjunction below, so what is noted is what decided.
    if snapshot.data_health.state is not DataHealthState.HEALTHY:
        abstain(context, "data_health_unhealthy")
        return False
    if context.level_book.quality is not LevelBookQuality.VALID:
        abstain(context, "level_book_invalid")
        return False
    if snapshot.market_conditions.primary_regime not in regimes:
        abstain(context, f"regime_not_usable:{snapshot.market_conditions.primary_regime.value}")
        return False
    if age < 0:
        abstain(context, "frame_leads_decision_clock")
        return False
    if age > max_age_seconds:
        abstain(context, "frame_stale")
        return False
    return True


def candles(
    context: DetectionContext,
    timeframe: Timeframe,
    minimum: int,
) -> Optional[tuple[CandleBar, ...]]:
    series = tuple(context.snapshot.candles.get(timeframe, ()))
    if len(series) < minimum:
        return abstain(context, f"candles_insufficient:{timeframe.value}")
    return series


def abstain(
    context: DetectionContext, reason: str, *, margin: float | None = None
) -> None:
    """State why a detector is about to return ``None`` — and return ``None``.

    ``return abstain(context, "no_mean_break")`` keeps the one-line guard style while putting the
    guard's name on the frame's near-miss trace (:class:`~auto_trade.strategy.detector.DetectionTrace`).
    ``reason`` is a stable census CODE (a name, optionally ``:<enum value>``), never a number: the
    daily report counts these per weapon x detector, and a value would shatter the count. With no
    trace attached (a direct construction, a replay, a unit test) this is exactly ``None``.

    ``margin`` (threshold guards only, 2026-09-07) is the dimensionless "how far from the dial" of
    THIS guard, so the census can answer "how many frames would a relaxed dial admit" without the
    frame: ``measured / threshold`` for a ``*_below_min`` guard and ``threshold / measured`` for a
    ``*_above_max`` guard — 1.0 is the edge, 0.5 is half-way, always computed from the values the
    guard itself compared and only when the divisor is positive. It travels on a separate channel
    (the reason key stays a bare code) and is binned before it is stored.
    """
    trace = context.trace
    if trace is not None:
        trace.note(reason, margin=margin)
    return None


# EMA warm-up contract (quant S2-7 봉합, 2026-08-01). An SMA-seeded EMA computed over exactly
# ``period`` bars IS the SMA — and worse, ``candles()`` returns ALL available bars, so the same
# market produced different EMA values depending on the fetched window depth (live 264-bar H1 vs
# a 50-bar fixture → backtest↔live skew). 3x period truncation makes the seed's residual weight
# (1-alpha)^(2*period) ≈ e^-4 < 2% — warmed — while keeping the window small enough for every
# fetchable timeframe. The FIXED window is the point: the value no longer depends on how many
# bars happened to be supplied.
def ema(values: Sequence[float], period: int) -> float:
    """Deterministic warmed EMA: SMA-seeded, computed over EXACTLY the last ``ema_lookback(period)``
    observations regardless of how many are supplied.

    Delegates to the observation layer's fixed-suffix organ, so a strategy read and
    ``SymbolSnapshot.trend_facts`` now share one EMA definition and one warm-up window.
    The fixed-window truncation is the reproducibility contract: supplying 264 bars or 150 bars
    yields the SAME number, so live/replay/backtest can never diverge on window depth. The strict
    raise (rather than the organ's ``()`` abstention) stays: a detector asking for an EMA it has
    no warmed window for is a configuration error — its manifest must declare
    ``ema_lookback(period)`` bars so the fetch layer supplies them.
    """
    if period < 2:
        raise ValueError("EMA period must be >= 2")
    value = warmed_ema(values, period)
    if value is None:
        window = ema_lookback(period)
        raise ValueError(
            f"EMA({period}) requires at least {window} observations (3x warm-up truncation)"
        )
    return value


def trend_ema(
    context: DetectionContext,
    timeframe: Timeframe,
    period: int,
    *,
    cutoff_policy: OrganCutoffPolicy = OrganCutoffPolicy.INCLUDE_LATEST_CLOSED,
) -> Optional[float]:
    """Read a declared EMA from the snapshot's shared trend fact, fail-closed on drift."""
    fact = context.snapshot.trend_facts.get(timeframe)
    if fact is None:
        return None
    try:
        return fact.ema(period, cutoff_policy=cutoff_policy.value)
    except ValueError:
        return None


def median_volume(series: Sequence[CandleBar]) -> float:
    values = [bar.volume for bar in series if bar.volume > 0]
    return statistics.median(values) if values else 0.0


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def detection(
    context: DetectionContext,
    *,
    detector_id: str,
    side: Side,
    group: EvidenceGroup,
    strength: float,
    reliability: float,
    facts: dict[str, object],
    reason: str,
    anchor_id: str | None,
    invalidation_hint: str,
    micro_anchors: tuple[MicroAnchor, ...] = (),
    ttl_seconds: int = 900,
    expires_at: Optional[datetime] = None,
) -> SignalDetection:
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds <= 0:
        raise ValueError("detection ttl_seconds must be a positive integer")
    expiry = expires_at or context.evaluated_at + timedelta(seconds=ttl_seconds)
    behavior_payload = {
        "strategy_id": context.strategy.strategy_id,
        "parameters": {
            key: context.strategy.parameters[key]
            for key in sorted(context.strategy.parameters)
        },
    }
    behavior_fingerprint = hashlib.sha256(
        json.dumps(
            behavior_payload,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    copied_facts = dict(facts)
    # Existing detector-local config fingerprints intentionally omit score/TTL-only dials so
    # anchor/source identity remains stable across attribution tuning. They are the structural
    # slot; a detector without such a subset falls back to the full resolved behavior contract.
    identity_fingerprint = copied_facts.get("config_fingerprint")
    if not isinstance(identity_fingerprint, str) or not identity_fingerprint:
        identity_fingerprint = behavior_fingerprint
        copied_facts["config_fingerprint"] = identity_fingerprint
    copied_facts["identity_fingerprint"] = identity_fingerprint
    copied_facts["behavior_fingerprint"] = behavior_fingerprint
    return SignalDetection(
        detector_id=detector_id,
        strategy_id=context.strategy.strategy_id,
        symbol=context.snapshot.symbol,
        side=side,
        evidence_group=group,
        strength=clamp01(strength),
        reliability=clamp01(reliability),
        observed_at=context.snapshot.coherent_watermark,
        expires_at=expiry,
        frame_id=context.snapshot.frame_id,
        facts=copied_facts,
        reason=reason,
        anchor_hints=(anchor_id,) if anchor_id is not None else (),
        micro_anchors=micro_anchors,
        invalidation_hint=invalidation_hint,
    )


__all__ = [
    "EMA_WARMUP_FACTOR",
    "candles",
    "clamp01",
    "detection",
    "ema",
    "ema_lookback",
    "integer_parameter",
    "median_volume",
    "parameter",
    "trend_ema",
    "usable",
]
