"""Validated strategy roster specifications."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Tuple

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.models import EvidenceGroup, Side


class StrategyState(str, Enum):
    ACTIVE = "active"
    DISABLED_MAINTENANCE = "disabled_maintenance"


class GapPolicy(str, Enum):
    REJECT = "reject"
    ALLOW = "allow"


class FieldValueKind(str, Enum):
    ANY = "any"
    NUMBER = "number"


@dataclass(frozen=True)
class StrategyFieldRequirement:
    name: str
    allowed_sources: frozenset[str]
    max_event_age_seconds: float
    max_receive_age_seconds: float
    value_kind: FieldValueKind = FieldValueKind.ANY

    def __post_init__(self) -> None:
        if not isinstance(self.value_kind, FieldValueKind):
            raise ValueError("value_kind must be a FieldValueKind")
        object.__setattr__(self, "name", _required(self.name, "field requirement name"))
        sources = frozenset(_required(value, "allowed source") for value in self.allowed_sources)
        if not sources:
            raise ValueError("allowed_sources must be non-empty")
        ages = (self.max_event_age_seconds, self.max_receive_age_seconds)
        if any(not math.isfinite(value) or value < 0 for value in ages):
            raise ValueError("field requirement freshness must be finite and non-negative")
        object.__setattr__(self, "allowed_sources", sources)


@dataclass(frozen=True)
class CandleRequirement:
    timeframe: Timeframe
    minimum_bars: int
    max_close_age_seconds: float
    gap_policy: GapPolicy = GapPolicy.REJECT
    lookback_parameter: str | None = None
    lookback_offset: int = 0
    indicator_period_parameters: Tuple[str, ...] = ()
    trigger_excluded_indicator_parameters: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.timeframe, Timeframe):
            raise ValueError("timeframe must be a Timeframe")
        if not isinstance(self.gap_policy, GapPolicy):
            raise ValueError("gap_policy must be a GapPolicy")
        if isinstance(self.minimum_bars, bool) or not isinstance(self.minimum_bars, int):
            raise ValueError("minimum_bars must be an integer")
        if self.minimum_bars <= 0:
            raise ValueError("minimum_bars must be positive")
        if isinstance(self.lookback_offset, bool) or not isinstance(self.lookback_offset, int):
            raise ValueError("lookback_offset must be an integer")
        if self.lookback_offset < 0:
            raise ValueError("lookback_offset must be non-negative")
        if self.lookback_parameter is not None:
            object.__setattr__(
                self,
                "lookback_parameter",
                _required(self.lookback_parameter, "lookback parameter"),
            )
        indicator_parameters = tuple(
            _required(name, "indicator period parameter")
            for name in self.indicator_period_parameters
        )
        if len(set(indicator_parameters)) != len(indicator_parameters):
            raise ValueError("duplicate indicator period parameter")
        supported_tokens = ("_rsi_period", "_atr_period", "_adx_period", "_st_period")
        if any(not any(token in name for token in supported_tokens) for name in indicator_parameters):
            raise ValueError("unsupported recursive indicator period parameter")
        trigger_excluded = tuple(
            _required(name, "trigger-excluded indicator parameter")
            for name in self.trigger_excluded_indicator_parameters
        )
        if len(set(trigger_excluded)) != len(trigger_excluded):
            raise ValueError("duplicate trigger-excluded indicator parameter")
        if not set(trigger_excluded).issubset(indicator_parameters):
            raise ValueError("trigger-excluded indicator must be a declared indicator parameter")
        object.__setattr__(self, "indicator_period_parameters", indicator_parameters)
        object.__setattr__(self, "trigger_excluded_indicator_parameters", trigger_excluded)
        if not math.isfinite(self.max_close_age_seconds) or self.max_close_age_seconds < 0:
            raise ValueError("candle freshness must be finite and non-negative")


def _required(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    label: str
    family: str
    style: str
    detector_ids: Tuple[str, ...]
    blueprint_id: str
    required_evidence: frozenset[EvidenceGroup]
    state: StrategyState
    parameters: Mapping[str, float] = field(default_factory=dict)
    supported_sides: frozenset[Side] = field(
        default_factory=lambda: frozenset({Side.LONG, Side.SHORT})
    )
    allowed_regimes: frozenset[MarketRegime] = field(
        default_factory=lambda: frozenset(MarketRegime)
    )
    field_requirements: Tuple[StrategyFieldRequirement, ...] = ()
    candle_requirements: Tuple[CandleRequirement, ...] = ()
    disabled_reason: str = ""

    def __post_init__(self) -> None:
        for name in ("strategy_id", "label", "family", "style", "blueprint_id"):
            object.__setattr__(self, name, _required(getattr(self, name), name))
        detector_ids = tuple(_required(value, "detector_id") for value in self.detector_ids)
        if not detector_ids:
            raise ValueError("detector_ids must be non-empty")
        if len(set(detector_ids)) != len(detector_ids):
            raise ValueError("duplicate detector_ids are forbidden")
        required_evidence = frozenset(self.required_evidence)
        if not required_evidence:
            raise ValueError("required_evidence must be non-empty")
        supported_sides = frozenset(self.supported_sides)
        if not supported_sides or any(not isinstance(item, Side) for item in supported_sides):
            raise ValueError("supported_sides must be non-empty")
        allowed_regimes = frozenset(self.allowed_regimes)
        if not allowed_regimes or any(
            not isinstance(item, MarketRegime) for item in allowed_regimes
        ):
            raise ValueError("allowed_regimes must be non-empty")
        field_requirements = tuple(self.field_requirements)
        if any(not isinstance(item, StrategyFieldRequirement) for item in field_requirements):
            raise ValueError("field_requirements must contain typed requirements")
        if len({item.name for item in field_requirements}) != len(field_requirements):
            raise ValueError("duplicate field requirement")
        candle_requirements = tuple(self.candle_requirements)
        if any(not isinstance(item, CandleRequirement) for item in candle_requirements):
            raise ValueError("candle_requirements must contain typed requirements")
        if len({item.timeframe for item in candle_requirements}) != len(candle_requirements):
            raise ValueError("duplicate candle requirement")
        if not isinstance(self.disabled_reason, str):
            raise ValueError("disabled_reason must be a string")
        disabled_reason = self.disabled_reason.strip()
        if self.state is StrategyState.ACTIVE and disabled_reason:
            raise ValueError("active strategy cannot carry a disabled_reason")
        if self.state is StrategyState.DISABLED_MAINTENANCE and not disabled_reason:
            raise ValueError("disabled strategy requires a disabled_reason")

        parameters = dict(self.parameters)
        for name, value in parameters.items():
            _required(name, "parameter name")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("strategy parameter values must be numeric")
            if not math.isfinite(float(value)):
                raise ValueError("strategy parameter values must be finite")
        for requirement in candle_requirements:
            names = tuple(requirement.indicator_period_parameters)
            if requirement.lookback_parameter is not None:
                names = (requirement.lookback_parameter, *names)
            for name in names:
                value = parameters.get(name)
                if value is None:
                    raise ValueError("candle window parameter is not declared")
                if float(value) <= 0 or not float(value).is_integer():
                    raise ValueError("candle window parameter must be a positive integer")
        object.__setattr__(self, "detector_ids", detector_ids)
        object.__setattr__(self, "required_evidence", required_evidence)
        object.__setattr__(self, "parameters", MappingProxyType(parameters))
        object.__setattr__(self, "supported_sides", supported_sides)
        object.__setattr__(self, "allowed_regimes", allowed_regimes)
        object.__setattr__(self, "field_requirements", field_requirements)
        object.__setattr__(self, "candle_requirements", candle_requirements)
        object.__setattr__(self, "disabled_reason", disabled_reason)


__all__ = [
    "CandleRequirement",
    "FieldValueKind",
    "GapPolicy",
    "StrategyFieldRequirement",
    "StrategySpec",
    "StrategyState",
]
