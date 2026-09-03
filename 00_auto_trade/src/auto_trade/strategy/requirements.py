"""Fail-closed validation of strategy-declared observation requirements."""

from __future__ import annotations

import math
from typing import Tuple

from auto_trade.observe.quality import FieldQuality
from auto_trade.observe.models import candle_cadence_errors
from auto_trade.observe.indicators import wilder_adx_lookback, wilder_lookback
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.pattern_primitives import supertrend_lookback
from auto_trade.strategy.spec import (
    CandleRequirement,
    DerivedOrgan,
    FieldValueKind,
    GapPolicy,
    OrganRequirement,
    StrategySpec,
)


def effective_candle_bars(spec: StrategySpec, requirement: CandleRequirement) -> int:
    """One SSOT for declared analysis windows and recursive-indicator warm-up.

    The extra bar is deliberately conservative: it covers organs calculated on the
    trigger-excluded prefix while costing only one row for trigger-included consumers.
    """
    required = requirement.minimum_bars
    if requirement.lookback_parameter is not None:
        required = max(
            required,
            int(spec.parameters[requirement.lookback_parameter]) + requirement.lookback_offset,
        )
    for name in requirement.indicator_period_parameters:
        period = int(spec.parameters[name])
        if "_adx_period" in name:
            warmup = wilder_adx_lookback(period)
        elif "_st_period" in name:
            warmup = supertrend_lookback(period)
        else:
            warmup = wilder_lookback(period)
        offset = 1 if name in requirement.trigger_excluded_indicator_parameters else 0
        required = max(required, warmup + offset)
    return required


def _age_reason(prefix: str, name: str, age: float, maximum: float) -> str | None:
    if not math.isfinite(age) or age < 0:
        return f"{prefix}_time_invalid:{name}"
    if age > maximum:
        return f"{prefix}_stale:{name}"
    return None


def _organ_fact(context: DetectionContext, requirement: OrganRequirement):
    snapshot = context.snapshot
    mapping = {
        DerivedOrgan.TREND: snapshot.trend_facts,
        DerivedOrgan.BAR_FLOW: snapshot.bar_flow_facts,
        DerivedOrgan.RANGE_VOL: snapshot.range_vol_facts,
    }[requirement.organ]
    return mapping.get(requirement.timeframe)


def _organ_member(fact, member: str, *, cutoff_policy):
    if member.startswith("ema:"):
        try:
            return fact.ema(
                int(member.split(":", 1)[1]),
                cutoff_policy=cutoff_policy.value,
            )
        except ValueError:
            return None
    return getattr(fact, member)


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
        minimum_bars = effective_candle_bars(spec, requirement)
        if len(series) < minimum_bars:
            reasons.append(f"required_candles_insufficient:{label}")
            continue
        # PIT reference = the instant this window was OBSERVABLE, not the capture clock.
        # ``observe/capture.py`` fetches the kline windows FIRST and reads the single capture clock
        # LAST (after ~12 further public GETs), and the builder admits a bar only up to
        # ``min(coherent_watermark, klines_received[tf])``. Measuring the newest closed bar's age
        # against ``captured_at`` therefore charged the frame's own assembly latency to the market
        # data: for every tick landing in [bar boundary, boundary + assembly duration) the just-
        # closed bar is (correctly) not yet admissible, so the previous bar's age is
        # ``cadence + offset`` and a bound declared as exactly one cadence (900.0s for 15m in every
        # manifest) is mathematically unsatisfiable. Live 2026-09-03 evidence: ALL 1,312
        # ``required_candles_stale`` cells in scan_dispositions.sqlite3 landed 0.03–24.0s after a
        # bar boundary (15m: 952 cells, max 11.9s) — i.e. every one of them fell inside that
        # structural window, and none outside it.
        # The bound itself is untouched: a genuinely dead feed still ages past it, because the
        # reference keeps advancing with each window receipt while ``close_time`` does not.
        reason = _age_reason(
            "required_candles",
            label,
            (
                snapshot.candle_observed_at(requirement.timeframe)
                - series[-1].close_time
            ).total_seconds(),
            requirement.max_close_age_seconds,
        )
        if reason:
            reasons.append(reason)
        cadence_errors = candle_cadence_errors(series, requirement.timeframe)
        for error in cadence_errors:
            if error != "gapped" or requirement.gap_policy is GapPolicy.REJECT:
                reasons.append(f"required_candles_{error}:{label}")

    for requirement in spec.organ_requirements:
        label = f"{requirement.organ.value}:{requirement.timeframe.value}"
        fact = _organ_fact(context, requirement)
        if fact is None:
            reasons.append(f"required_organ_missing:{label}")
            continue
        if fact.formula_version != requirement.formula_version:
            reasons.append(f"required_organ_version:{label}")
            continue
        if (
            requirement.organ is not DerivedOrgan.TREND
            and fact.cutoff_policy != requirement.cutoff_policy.value
        ):
            reasons.append(f"required_organ_cutoff:{label}")
            continue
        for member in sorted(requirement.resolved_members(spec.parameters)):
            if _organ_member(
                fact, member, cutoff_policy=requirement.cutoff_policy
            ) is None:
                reasons.append(f"required_organ_member_missing:{label}:{member}")

    for requirement in spec.macro_requirements:
        fact = context.macro_alignment
        if fact is None:
            reasons.append(f"macro_context_missing:{requirement.name}")
            continue
        if not fact.usable or fact.resolved_at is None:
            reasons.append(f"macro_context_unusable:{requirement.name}")
            continue
        reason = _age_reason(
            "macro_context",
            requirement.name,
            (context.evaluated_at - fact.resolved_at).total_seconds(),
            requirement.max_context_age_seconds,
        )
        if reason:
            reasons.append(reason)
            continue
        coverage = fact.coverage_for(
            requirement.required_fields,
            accept_session_closed=requirement.accept_session_closed,
        )
        if coverage >= requirement.minimum_coverage:
            continue
        # Say "session closed" only when accepting held closes would ACTUALLY satisfy the declared
        # coverage.  If another required field is DEAD/missing and coverage would still fail, the
        # root cause is a feed gap, not the normal US-session closure.
        coverage_with_closed = fact.coverage_for(
            requirement.required_fields,
            accept_session_closed=True,
        )
        if (
            not requirement.accept_session_closed
            and coverage_with_closed >= requirement.minimum_coverage
        ):
            reasons.append(f"macro_session_closed:{requirement.name}")
        else:
            reasons.append(f"macro_feed_unavailable:{requirement.name}")

    return tuple(sorted(set(reasons)))


__all__ = ["requirement_disqualifiers"]
