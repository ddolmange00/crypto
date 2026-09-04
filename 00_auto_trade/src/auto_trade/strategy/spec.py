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
    """무기의 로스터 상태 — **관측 권한**과 **진입(materialize) 권한**을 분리해 가진다.

    * ``ACTIVE`` — detector 를 돌리고 04 시나리오까지 만든다(진입 후보 생산).
    * ``PASSIVE_OBSERVE`` — detector 실행 · 의견 생산 · scan disposition 원장 기록까지는 ACTIVE
      와 **동일하게** 하되 04 materialize 만 막는다. 이 상태가 필요한 이유는 하나다: 감사에서
      성적이 나쁜 무기를 ``DISABLED_MAINTENANCE`` 로 내리면 그 무기의 셀이 스캔 분모에서
      사라져 표본이 끊기고, 캘리브레이션 졸업(``learn/calibration.py``)이 **영구 불가**가 된다
      (C8). "끄는 것"과 "돈은 안 걸고 계속 재보는 것"은 다른 결정이므로 상태를 따로 둔다.
    * ``DISABLED_MAINTENANCE`` — 조립에서 완전히 빠진다(detector 도 돌지 않는다 = 표본 0).

    권한 질의는 항상 아래 두 프로퍼티로 한다. ``state is StrategyState.ACTIVE`` 를 직접 쓰면
    PASSIVE 가 조용히 DISABLED 쪽으로 떨어져(관측 소실) 이 상태의 존재 이유가 무너진다.
    """

    ACTIVE = "active"
    PASSIVE_OBSERVE = "passive_observe"
    DISABLED_MAINTENANCE = "disabled_maintenance"

    @property
    def runs_detectors(self) -> bool:
        """매 스캔에서 detector 를 돌리고 원장 셀을 남기는 상태인가 (ACTIVE + PASSIVE_OBSERVE)."""
        return self in (StrategyState.ACTIVE, StrategyState.PASSIVE_OBSERVE)

    @property
    def may_materialize(self) -> bool:
        """04 시나리오(=진입 후보)를 만들 수 있는 상태인가 (ACTIVE 만)."""
        return self is StrategyState.ACTIVE


class GapPolicy(str, Enum):
    REJECT = "reject"
    ALLOW = "allow"


class FieldValueKind(str, Enum):
    ANY = "any"
    NUMBER = "number"


class DerivedOrgan(str, Enum):
    TREND = "trend"
    BAR_FLOW = "bar_flow"
    RANGE_VOL = "range_vol"


class OrganCutoffPolicy(str, Enum):
    INCLUDE_LATEST_CLOSED = "include_latest_closed"
    PRIOR_PREFIX = "prior_prefix"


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
class MacroRequirement:
    """Session-aware declaration for a strategy that explicitly needs the N5 macro fact.

    Coverage is evaluated only over ``required_fields``.  A strategy may therefore declare the
    smallest relation vector its detector actually needs without making optional vendors a global
    prerequisite.  ``accept_session_closed`` is strategy philosophy, not an environment mode: a
    slow background relation may accept the last close, while an open-session lead/lag detector may
    intentionally abstain outside the US session.
    """

    name: str
    required_fields: frozenset[str]
    minimum_coverage: float
    accept_session_closed: bool
    max_context_age_seconds: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _required(self.name, "macro requirement name"))
        required_fields = frozenset(
            _required(value, "macro required field").upper()
            for value in self.required_fields
        )
        if not required_fields:
            raise ValueError("required_fields must be non-empty")
        if (
            isinstance(self.minimum_coverage, bool)
            or not isinstance(self.minimum_coverage, (int, float))
            or not math.isfinite(float(self.minimum_coverage))
            or not 0.0 < float(self.minimum_coverage) <= 1.0
        ):
            raise ValueError("minimum_coverage must be finite in (0, 1]")
        if not isinstance(self.accept_session_closed, bool):
            raise ValueError("accept_session_closed must be a bool")
        if (
            isinstance(self.max_context_age_seconds, bool)
            or not isinstance(self.max_context_age_seconds, (int, float))
            or not math.isfinite(float(self.max_context_age_seconds))
            or float(self.max_context_age_seconds) <= 0.0
        ):
            raise ValueError("max_context_age_seconds must be finite and positive")
        object.__setattr__(self, "required_fields", required_fields)
        object.__setattr__(self, "minimum_coverage", float(self.minimum_coverage))
        object.__setattr__(
            self, "max_context_age_seconds", float(self.max_context_age_seconds)
        )


@dataclass(frozen=True)
class OrganRequirement:
    """Declarative contract for a detector consuming one shared derived-fact block."""

    organ: DerivedOrgan
    timeframe: Timeframe
    members: frozenset[str]
    formula_version: str
    cutoff_policy: OrganCutoffPolicy = OrganCutoffPolicy.INCLUDE_LATEST_CLOSED
    ema_period_parameters: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.organ, DerivedOrgan):
            raise ValueError("organ must be a DerivedOrgan")
        if not isinstance(self.timeframe, Timeframe):
            raise ValueError("organ timeframe must be a Timeframe")
        if not isinstance(self.cutoff_policy, OrganCutoffPolicy):
            raise ValueError("cutoff_policy must be an OrganCutoffPolicy")
        members = frozenset(_required(value, "organ member") for value in self.members)
        ema_parameters = tuple(
            _required(value, "organ EMA period parameter")
            for value in self.ema_period_parameters
        )
        if len(set(ema_parameters)) != len(ema_parameters):
            raise ValueError("duplicate organ EMA period parameter")
        if not members and not ema_parameters:
            raise ValueError("organ members or EMA period parameters must be non-empty")
        if ema_parameters and self.organ is not DerivedOrgan.TREND:
            raise ValueError("EMA period parameters are valid only for the trend organ")
        allowed = {
            DerivedOrgan.TREND: {"slope_atr_per_bar"},
            DerivedOrgan.BAR_FLOW: {
                "delta_ratio",
                "delta_z",
                "cvd_slope",
                "divergence",
            },
            DerivedOrgan.RANGE_VOL: {"gk_vol", "rs_vol", "gk_pct"},
        }[self.organ]
        unknown = {
            member
            for member in members
            if member not in allowed
            and not (
                self.organ is DerivedOrgan.TREND
                and member.startswith("ema:")
                and member.split(":", 1)[1].isdigit()
                and int(member.split(":", 1)[1]) >= 2
            )
        }
        if unknown:
            raise ValueError(f"unsupported {self.organ.value} organ members: {sorted(unknown)}")
        object.__setattr__(self, "members", members)
        object.__setattr__(self, "ema_period_parameters", ema_parameters)
        object.__setattr__(
            self, "formula_version", _required(self.formula_version, "organ formula version")
        )

    def resolved_members(self, parameters: Mapping[str, float]) -> frozenset[str]:
        resolved = set(self.members)
        for name in self.ema_period_parameters:
            value = parameters[name]
            if not float(value).is_integer() or int(value) < 2:
                raise ValueError("organ EMA period parameter must be an integer of at least two")
            resolved.add(f"ema:{int(value)}")
        return frozenset(resolved)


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
    # Kept after the pre-existing defaults so an older positional construction cannot silently
    # reinterpret its final ``disabled_reason`` argument as a macro declaration.
    macro_requirements: Tuple[MacroRequirement, ...] = ()
    organ_requirements: Tuple[OrganRequirement, ...] = ()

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
        macro_requirements = tuple(self.macro_requirements)
        if any(not isinstance(item, MacroRequirement) for item in macro_requirements):
            raise ValueError("macro_requirements must contain typed requirements")
        if len({item.name for item in macro_requirements}) != len(macro_requirements):
            raise ValueError("duplicate macro requirement")
        organ_requirements = tuple(self.organ_requirements)
        if any(not isinstance(item, OrganRequirement) for item in organ_requirements):
            raise ValueError("organ_requirements must contain typed requirements")
        organ_keys = {
            (item.organ, item.timeframe, item.cutoff_policy)
            for item in organ_requirements
        }
        if len(organ_keys) != len(organ_requirements):
            raise ValueError("duplicate organ requirement")
        candle_timeframes = {item.timeframe for item in candle_requirements}
        if any(item.timeframe not in candle_timeframes for item in organ_requirements):
            raise ValueError("organ requirement must share a declared candle timeframe")
        requires_macro_evidence = EvidenceGroup.CROSS_ASSET_MACRO in required_evidence
        if bool(macro_requirements) != requires_macro_evidence:
            raise ValueError(
                "macro_requirements and CROSS_ASSET_MACRO required_evidence must be declared together"
            )
        if not isinstance(self.disabled_reason, str):
            raise ValueError("disabled_reason must be a string")
        disabled_reason = self.disabled_reason.strip()
        # ``disabled_reason`` 은 DISABLED_MAINTENANCE 전용이다. PASSIVE_OBSERVE 는 "비활성"이
        # 아니라 관측 중이므로 이 칸을 쓰지 않는다 — 강등 근거는 각 manifest 의 ``state`` 선언
        # 옆 주석이 진다(사람이 읽는 감사 근거이지 런타임이 소비하는 값이 아니다).
        if self.state is not StrategyState.DISABLED_MAINTENANCE and disabled_reason:
            raise ValueError("only a disabled strategy can carry a disabled_reason")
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
        for requirement in organ_requirements:
            for name in requirement.ema_period_parameters:
                value = parameters.get(name)
                if value is None:
                    raise ValueError("organ EMA period parameter is not declared")
                if float(value) < 2 or not float(value).is_integer():
                    raise ValueError(
                        "organ EMA period parameter must be an integer of at least two"
                    )
        object.__setattr__(self, "detector_ids", detector_ids)
        object.__setattr__(self, "required_evidence", required_evidence)
        object.__setattr__(self, "parameters", MappingProxyType(parameters))
        object.__setattr__(self, "supported_sides", supported_sides)
        object.__setattr__(self, "allowed_regimes", allowed_regimes)
        object.__setattr__(self, "field_requirements", field_requirements)
        object.__setattr__(self, "candle_requirements", candle_requirements)
        object.__setattr__(self, "macro_requirements", macro_requirements)
        object.__setattr__(self, "organ_requirements", organ_requirements)
        object.__setattr__(self, "disabled_reason", disabled_reason)


__all__ = [
    "CandleRequirement",
    "DerivedOrgan",
    "FieldValueKind",
    "GapPolicy",
    "MacroRequirement",
    "OrganCutoffPolicy",
    "OrganRequirement",
    "StrategyFieldRequirement",
    "StrategySpec",
    "StrategyState",
]
