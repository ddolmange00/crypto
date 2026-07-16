"""Fail-closed validation of strategy-declared observation requirements."""

from __future__ import annotations

import math
from typing import Tuple

from auto_trade.observe.quality import FieldQuality
from auto_trade.observe.models import candle_cadence_errors
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.spec import FieldValueKind, GapPolicy


def _age_reason(prefix: str, name: str, age: float, maximum: float) -> str | None:
    if not math.isfinite(age) or age < 0:
        return f"{prefix}_time_invalid:{name}"
    if age > maximum:
        return f"{prefix}_stale:{name}"
    return None


def requirement_disqualifiers(context: DetectionContext) -> Tuple[str, ...]:
    spec = context.strategy
    snapshot = context.snapshot
    reasons = []

    if snapshot.market_conditions.primary_regime not in spec.allowed_regimes:
        reasons.append("regime_not_allowed")

    for requirement in spec.field_requirements:
        observed = snapshot.fields.get(requirement.name)
        if observed is None or observed.value is None:
            reasons.append(f"required_field_missing:{requirement.name}")
            continue
        if observed.meta.quality is not FieldQuality.VALID:
            reasons.append(
                f"required_field_quality:{requirement.name}:{observed.meta.quality.value}"
            )
            continue
        if observed.meta.source not in requirement.allowed_sources:
            reasons.append(f"required_field_source:{requirement.name}")
        if requirement.value_kind is FieldValueKind.NUMBER and (
            isinstance(observed.value, bool)
            or not isinstance(observed.value, (int, float))
            or not math.isfinite(float(observed.value))
        ):
            reasons.append(f"required_field_type:{requirement.name}")
        if observed.meta.event_time is None:
            reasons.append(f"required_field_event_time_missing:{requirement.name}")
        else:
            reason = _age_reason(
                "required_field_event",
                requirement.name,
                (context.evaluated_at - observed.meta.event_time).total_seconds(),
                requirement.max_event_age_seconds,
            )
            if reason:
                reasons.append(reason)
        reason = _age_reason(
            "required_field_receive",
            requirement.name,
            (context.evaluated_at - observed.meta.received_time).total_seconds(),
            requirement.max_receive_age_seconds,
        )
        if reason:
            reasons.append(reason)

    for requirement in spec.candle_requirements:
        series = tuple(snapshot.candles.get(requirement.timeframe, ()))
        label = requirement.timeframe.value
        minimum_bars = requirement.minimum_bars
        if requirement.lookback_parameter is not None:
            minimum_bars = max(
                minimum_bars,
                int(spec.parameters[requirement.lookback_parameter])
                + requirement.lookback_offset,
            )
        if len(series) < minimum_bars:
            reasons.append(f"required_candles_insufficient:{label}")
            continue
        reason = _age_reason(
            "required_candles",
            label,
            (context.evaluated_at - series[-1].close_time).total_seconds(),
            requirement.max_close_age_seconds,
        )
        if reason:
            reasons.append(reason)
        cadence_errors = candle_cadence_errors(series, requirement.timeframe)
        for error in cadence_errors:
            if error != "gapped" or requirement.gap_policy is GapPolicy.REJECT:
                reasons.append(f"required_candles_{error}:{label}")

    return tuple(sorted(set(reasons)))


__all__ = ["requirement_disqualifiers"]
