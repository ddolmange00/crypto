"""Validated strategy roster specifications."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Optional, Mapping, Tuple

from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import MarketRegime, Timeframe, kinetics_member_error
from auto_trade.strategies.models import EvidenceGroup, Side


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


class FamilyId(str, Enum):
    TREND_RESUME = "trend_resume"
    BREAKOUT_ACCEPTANCE = "breakout_acceptance"
    FAILED_AUCTION_RECLAIM = "failed_auction_reclaim"
    VALUE_REVERSION = "value_reversion"
    CROWDING_FADE = "crowding_fade"
    # 합성/테스트 무기용 기본값 — 실제 로스터 무기는 절대 이 값이면 안 된다(로스터 계약 테스트가 잠근다).
    UNCLASSIFIED = "unclassified"


class EvidenceRole(str, Enum):
    EXECUTABLE = "executable"
    CONTEXT = "context"
    LOCATION = "location"
    TARGET = "target"
    UNCLASSIFIED = "unclassified"


class ExecutionProfile(str, Enum):
    SCALP = "scalp"
    DAY = "day"
    SWING = "swing"


class GapPolicy(str, Enum):
    REJECT = "reject"
    ALLOW = "allow"


class FieldValueKind(str, Enum):
    ANY = "any"
    NUMBER = "number"


class StrategyFamily(str, Enum):
    """무기가 노리는 **엣지 패밀리** — DESIGN_V2_REBUILD §6 의 4 패밀리 + 연구 가설 1.

    이 값은 "무엇을 노리는 무기인가"를 말하는 **분류 라벨**이지 식별자가 아니다. 성과 계보를
    지는 durable key 는 ``strategy_id``·``blueprint_id``·``detector_id``·``style`` 이고
    (calibration 셀 키 = ``(strategy_id, regime, side, style)``, ``learn/calibration.py``),
    ``family`` 는 그 어느 키에도 들어가지 않는다 — 그래서 재분류가 과거 성적표를 끊지 않는다.

    구 문자열 10 종(breakout/momentum/momentum_burst/trend_pullback/trend_breakdown/
    chart_pattern/level/positioning_fade/options_positioning/liquidity_reversal)은 이 도메인으로
    폐기·흡수됐다: 그 10 종은 "무기 이름을 한 번 더 쓴 것"에 가까워 패밀리 단위 가설·실험을
    지지하지 못했다(같은 메커니즘이 3~4 개 라벨로 흩어짐).

    ``EXECUTION_RESEARCH`` 는 현재 무기 0 개다(§6 "연구 가설" 행 — 호가 불균형 마이크로).
    도메인에 미리 두는 이유는 S12 집행 개선 근거가 무기로 승격될 때 라벨을 새로 만들지 않기
    위해서다.
    """

    #: ① 추세 지속·변동성 확장 — 방향 지속·확장 구간에서 비용보다 큰 이동.
    TREND_CONTINUATION_EXPANSION = "trend_continuation_expansion"
    #: ② 구조 회복·실패한 돌파의 회귀 — 이탈 후 회복 = 지속 실패.
    STRUCTURE_RECLAIM_FAILED_BREAK = "structure_reclaim_failed_break"
    #: ③ 심볼 간 상대 움직임 — BTC/동종 대비 상대 움직임의 후속 정보. (현재 무기 0)
    CROSS_SYMBOL_RELATIVE = "cross_symbol_relative"
    #: ④ 포지셔닝·펀딩 불균형 — 과밀 포지션·비용·청산 압력의 조건부 기회.
    POSITIONING_FUNDING_IMBALANCE = "positioning_funding_imbalance"
    #: (연구 가설) 호가 불균형 마이크로 — 집행 개선 근거로만 제한. (현재 무기 0)
    EXECUTION_RESEARCH = "execution_research"


class EvidenceStatus(str, Enum):
    """무기 선언이 **어디까지 증명된 것인지** — DESIGN_V2_REBUILD §6 의 3 구분.

    올려 적는 것이 곧 거짓 보고이므로 상향은 증거 파일(``evidence_ref``)을 요구한다
    (boot invariant 9). 소표본은 INCONCLUSIVE 이지 승격도 삭제 사유도 아니다(§12-3).
    """

    #: 동작 검증 — 계약·배선·단위 테스트가 통과했다. 성과 주장 없음.
    OPERATIONAL = "operational"
    #: 연구 채택 — 문헌·리플레이 실험이 가설을 지지해 채택했다. 라이브 성과 주장 아님.
    RESEARCH_ADOPTED = "research_adopted"
    #: 성과 승격 — 보존된 평가 구간의 실측 성적으로 승격됐다.
    PERFORMANCE_PROMOTED = "performance_promoted"


class DerivedOrgan(str, Enum):
    TREND = "trend"
    BAR_FLOW = "bar_flow"
    RANGE_VOL = "range_vol"
    #: U4 change-rate organ. Its members are addressed by the horizon's TIME meaning
    #: (``"open_interest.velocity@3600"``), never a bar count — see
    #: ``observe.models.kinetics_member_error`` for the grammar and
    #: ``observe.kinetics.KINETICS_HORIZON_SECONDS`` for which durations each timeframe measures.
    KINETICS = "kinetics"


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
            # The kinetics member space is a GRAMMAR (series x reading x horizon seconds), not a
            # fixed set, so validation is delegated to its one parser rather than duplicated here
            # as a list that would drift the moment a series is added.
            DerivedOrgan.KINETICS: set(),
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
            and not (
                self.organ is DerivedOrgan.KINETICS
                and kinetics_member_error(member) is None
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
    #: 이 요구의 분석 창을 **시간**으로 선언한 값(초). U9-c: 무기 창은 봉 개수가 아니라 시간이
    #: SSOT 다 — ``lookback_parameter`` 가 가리키는 다이얼 값은 manifest 에서
    #: ``horizons.bars_in(lookback_seconds, timeframe)`` 로 **파생**되고, 이 필드는 그 파생의
    #: 출처를 계약에 남긴다(주석이 아니라 필드여야 게이트가 읽는다).
    #:
    #: 여기서 등식을 강제하지 **않는** 이유: 백테스트 오버라이드
    #: (``app/composition._apply_parameter_overrides``)가 ``replace(spec, parameters=…)`` 로
    #: 이 생성자를 다시 통과하므로, 등식을 생성자에 박으면 다이얼을 흔드는 변주축이 통째로
    #: 죽는다. 선언 시점의 등식은 무기 층 게이트
    #: (``tests/auto_trade/market_data/test_horizon_gate.py``)가 ACTIVE spec 전수로 잠근다.
    lookback_seconds: int | None = None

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
        if self.lookback_seconds is not None:
            if self.lookback_parameter is None:
                raise ValueError("lookback_seconds requires a lookback_parameter to derive")
            if (
                isinstance(self.lookback_seconds, bool)
                or not isinstance(self.lookback_seconds, int)
                or self.lookback_seconds <= 0
            ):
                raise ValueError("lookback_seconds must be a positive integer")
            if bars_in(self.lookback_seconds, self.timeframe) < 1:
                raise ValueError(
                    "lookback_seconds must cover at least one bar of its timeframe"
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


#: 도메인 안의 값 → 멤버. 여기 없는 값은 문자열로 남고 부팅 invariant 9 가 잡는다
#: (``StrategySpec`` 은 무기 아닌 픽스처에도 쓰이므로 생성자가 죽이지 않는다).
_FAMILY_BY_VALUE = {item.value: item for item in StrategyFamily}

#: 변주명 표기 계약 — 패밀리 안 비교 축의 이름이라 표기가 흔들리면 같은 변주가 둘로 세진다.
_VARIANT_TOKEN = re.compile(r"[a-z][a-z0-9_]*")


def _required(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    label: str
    family: StrategyFamily
    style: str
    detector_ids: Tuple[str, ...]
    blueprint_id: str
    required_evidence: frozenset[EvidenceGroup]
    state: StrategyState
    # F1 (2026-09-14) 패밀리 메타데이터. 기본값은 **합성/테스트 무기**만을 위한 것이다 — 배포
    # 로스터 19 무기는 전부 명시해야 하고 ``test_passive_observe_roster`` 가 UNCLASSIFIED 를 거부한다.
    # ``execution_profile`` 은 생략 시 ``style`` 에서 파생, ``legacy_strategy_id`` 는 ``strategy_id``.
    family_id: FamilyId = FamilyId.UNCLASSIFIED
    variant_id: str = "UNCLASSIFIED"
    evidence_role: EvidenceRole = EvidenceRole.UNCLASSIFIED
    execution_profile: Optional[ExecutionProfile] = None
    location_type: str = "UNCLASSIFIED"
    trigger_type: str = "UNCLASSIFIED"
    legacy_strategy_id: str = ""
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
    #: 패밀리 안에서 이 무기가 무엇을 달리 하는가 (S08). 같은 패밀리 안에서 유일해야 하고
    #: (boot invariant 9) 소문자 snake_case 토큰이다 — 두 무기가 같은 변주명을 달거나 표기가
    #: 흔들리면 "무엇을 비교 중인지"가 사라진다. 무기마다 고유값이라 Enum 이 아니다.
    variant: str = ""
    #: 엣지 메커니즘 1 문장. 사람이 읽는 가설 선언이지 런타임이 분기하는 값이 아니다.
    mechanism: str = ""
    #: 이 선언이 어디까지 증명된 것인가. 기본값은 가장 약한 주장(동작 검증)이다.
    evidence_status: EvidenceStatus = EvidenceStatus.OPERATIONAL
    #: ``OPERATIONAL`` 을 넘는 주장의 근거 경로(세션 결과 파일). 상향 시 필수(invariant 9).
    evidence_ref: str = ""

    def __post_init__(self) -> None:
        if self.execution_profile is None:
            object.__setattr__(self, "execution_profile", ExecutionProfile(self.style))
        if not self.legacy_strategy_id:
            object.__setattr__(self, "legacy_strategy_id", self.strategy_id)
        for name, enum_type in (
            ("family_id", FamilyId),
            ("evidence_role", EvidenceRole),
            ("execution_profile", ExecutionProfile),
        ):
            if not isinstance(getattr(self, name), enum_type):
                raise ValueError(f"{name} must be a {enum_type.__name__}")
        for name in (
            "strategy_id",
            "label",
            "family",
            "style",
            "blueprint_id",
            "variant_id",
            "location_type",
            "trigger_type",
            "legacy_strategy_id",
            "variant",
            "mechanism",
        ):
            object.__setattr__(self, name, _required(getattr(self, name), name))
        # 패밀리는 타입이다 (S09 §2-5): 도메인 안의 값은 여기서 ``StrategyFamily`` 로 승격돼
        # 소비자가 항상 멤버를 본다. ``str, Enum`` 이라 값 비교·직렬화·dict 키는 그대로다.
        # 도메인 **밖** 문자열은 여기서 죽이지 않고 정규화된 문자열로 남긴다 — 무기고 계약은
        # 부팅 invariant 9 가 지고(``strategy/manifest``), ``StrategySpec`` 자체는 무기가 아닌
        # 픽스처에도 쓰이기 때문이다(그 경계는 기존 테스트가 잠근 설계다).
        promoted = _FAMILY_BY_VALUE.get(self.family)
        if promoted is not None:
            object.__setattr__(self, "family", promoted)
        if not _VARIANT_TOKEN.fullmatch(self.variant):
            raise ValueError(
                "variant must be a lowercase snake_case token: " f"{self.variant!r}"
            )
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
        if not isinstance(self.evidence_status, EvidenceStatus):
            raise ValueError("evidence_status must be an EvidenceStatus")
        if not isinstance(self.evidence_ref, str):
            raise ValueError("evidence_ref must be a string")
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
        object.__setattr__(self, "evidence_ref", self.evidence_ref.strip())


__all__ = [
    "CandleRequirement",
    "DerivedOrgan",
    "EvidenceRole",
    "EvidenceStatus",
    "ExecutionProfile",
    "FamilyId",
    "FieldValueKind",
    "GapPolicy",
    "MacroRequirement",
    "OrganCutoffPolicy",
    "OrganRequirement",
    "StrategyFamily",
    "StrategyFieldRequirement",
    "StrategySpec",
    "StrategyState",
]
