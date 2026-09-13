"""Strategy-owned scenario blueprint protocol."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import ClassVar, FrozenSet, Tuple

from auto_trade.scenario.models import LegRole
from auto_trade.strategy.models import Side


def _required(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


class BlueprintCannotMaterialize(ValueError):
    """Expected fail-closed blueprint outcome, not an implementation failure."""

    def __init__(self, code: str, *, defer: bool = False) -> None:
        self.code = _required(code, "blueprint rejection code")
        self.defer = defer
        super().__init__(self.code)


class BlueprintDeclarationError(ValueError):
    """A blueprint emitted runtime keys outside its static contract."""


class LocationRule(str, Enum):
    """무기가 선언하는 "내 진입을 받치는 구조는 **어디에** 있나" (U12, 2026-09-13).

    선언이 사는 곳이 도면 프로토콜인 이유는 ``declared_trigger_keys``/``thesis_kind`` 와
    같다 — 무기 자신만이 아는 사실이고, 04 경계는 그것을 읽기만 한다
    (판정 로직 = ``scenario/structure_location``).

    값이 둘뿐인 것이 의도다. 세 번째 값("해당 없음")을 두면 그것이 면제 서랍이 되고, 그러면
    이 선언은 §3-K 가 고치려는 형태 — 무기마다 다른 답을 갖는 판정 — 로 되돌아간다.
    """

    #: 진입이 **레벨북 레벨**에 붙어 있다(LONG 은 지지 위/안, SHORT 은 저항 아래/안).
    #: 감사 실측(19 무기)으로 이 서술이 참인 무기는 셋뿐이다 — A(SWING 지지 터치)·
    #: B(SWING 레벨 돌파)·S(SWING 레벨 스윕 후 리클레임). 셋 다 detector 가
    #: ``level_book.supports``/``resistances`` 를 방향에 맞춰 직접 순회한다.
    AT_STRUCTURE = "at_structure"
    #: 진입을 받치는 기하가 **레벨북 밖**에 있다 — 패턴 넥라인·추세선 적합·지표 밴드·EMA·
    #: 슈퍼트렌드·FVG·naked POC·GEX 핀·measured-move 원점·포지셔닝 극단. 면제가 아니라
    #: **표시**다: runway 검사와 held-counter 검사는 그대로 적용되고, "레벨북에 없는 것을
    #: 레벨북에서 찾지 않는다"만 달라진다.
    OWN_STRUCTURE = "own_structure"


@dataclass(frozen=True)
class AnchorContract:
    all_of: FrozenSet[str] = frozenset()
    one_of: FrozenSet[str] = frozenset()

    def __post_init__(self) -> None:
        all_of = frozenset(_required(value, "mandatory anchor kind") for value in self.all_of)
        one_of = frozenset(_required(value, "alternative anchor kind") for value in self.one_of)
        if not all_of and not one_of:
            raise ValueError("anchor contract must declare all_of or one_of")
        object.__setattr__(self, "all_of", all_of)
        object.__setattr__(self, "one_of", one_of)

    def is_satisfied_by(self, available_kinds: FrozenSet[str]) -> bool:
        return self.all_of.issubset(available_kinds) and (
            not self.one_of or bool(self.one_of & available_kinds)
        )


@dataclass(frozen=True)
class ScenarioBlueprint(ABC):
    declared_trigger_keys: ClassVar[FrozenSet[Tuple[str, str]]]
    declared_invalidation_rules: ClassVar[FrozenSet[str]]
    #: 진입 위치 × 구조 정합 게이트가 읽는 선언 (U12). 기본값이 ``OWN_STRUCTURE`` 인 것은
    #: **관대해서가 아니라 정직해서**다: 선언하지 않은 도면에 대해 "레벨북에 받침 구조가
    #: 있다"고 가정하면 없는 사실을 근거로 거절하게 된다(0-A). 기본값에서도 runway·
    #: held-counter 검사는 그대로 걸리므로 SOL 류 결함은 선언 여부와 무관하게 잡힌다.
    #: 배포되는 19 무기는 **각자 자기 클래스 본문에 명시**해야 한다 —
    #: ``tests/auto_trade/scenario/test_structure_location_gate.py`` 의 무기고 계약 테스트가
    #: ``vars(type(blueprint))`` 로 상속이 아닌 **자기 선언**을 요구한다.
    location_rule: ClassVar[LocationRule] = LocationRule.OWN_STRUCTURE

    blueprint_id: str
    version: int
    owner_strategy_id: str
    supported_sides: FrozenSet[Side]
    anchor_contract: AnchorContract

    def __post_init__(self) -> None:
        object.__setattr__(self, "blueprint_id", _required(self.blueprint_id, "blueprint_id"))
        object.__setattr__(
            self,
            "owner_strategy_id",
            _required(self.owner_strategy_id, "owner_strategy_id"),
        )
        if self.version <= 0:
            raise ValueError("blueprint version must be positive")
        if not self.supported_sides:
            raise ValueError("blueprint must support at least one side")
        if not isinstance(self.anchor_contract, AnchorContract):
            raise ValueError("blueprint requires a typed anchor contract")
        object.__setattr__(self, "supported_sides", frozenset(self.supported_sides))

    def assert_declared_emissions(self, candidate) -> None:
        declared_triggers = getattr(self, "declared_trigger_keys", None)
        declared_invalidations = getattr(self, "declared_invalidation_rules", None)
        if (
            not isinstance(declared_triggers, frozenset)
            or not declared_triggers
            or any(
                not isinstance(key, tuple)
                or len(key) != 2
                or any(not isinstance(value, str) or not value.strip() for value in key)
                for key in declared_triggers or ()
            )
        ):
            raise BlueprintDeclarationError("blueprint trigger declaration is missing or malformed")
        if (
            not isinstance(declared_invalidations, frozenset)
            or not declared_invalidations
            or any(
                not isinstance(value, str) or not value.strip()
                for value in declared_invalidations or ()
            )
        ):
            raise BlueprintDeclarationError(
                "blueprint invalidation declaration is missing or malformed"
            )

        emitted_triggers = frozenset(
            (leg.trigger.event, leg.trigger.confirmation) for leg in candidate.legs
        )
        emitted_invalidations = frozenset(
            {candidate.invalidation.observation_rule}
        )
        undeclared_triggers = emitted_triggers - declared_triggers
        undeclared_invalidations = emitted_invalidations - declared_invalidations
        if undeclared_triggers or undeclared_invalidations:
            raise BlueprintDeclarationError(
                "blueprint emitted undeclared keys: "
                f"triggers={sorted(undeclared_triggers)!r}, "
                f"invalidations={sorted(undeclared_invalidations)!r}"
            )

        policy = candidate.second_entry
        if candidate.charter_spec is not None:
            policy = candidate.charter_spec.second_entry
        if policy is None:
            policy = "NONE"
        declared_policy = getattr(self, "second_entry", None)
        if declared_policy is not None and candidate.second_entry != declared_policy:
            raise BlueprintDeclarationError("blueprint second_entry declaration mismatch")
        adds = tuple(leg for leg in candidate.legs if leg.role is LegRole.ADD)
        if policy == "NONE" and adds:
            raise BlueprintDeclarationError("second_entry NONE cannot emit ADD legs")
        if policy in {"PULLBACK_ADD", "BOTH"}:
            from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY

            if not adds and not candidate.allocation.reason.startswith("ladder_geometry_unavailable:"):
                raise BlueprintDeclarationError("pullback second_entry requires a ladder rung")
            if any((leg.trigger.event, leg.trigger.confirmation) != LADDER_ADD_TRIGGER_KEY
                   for leg in adds):
                raise BlueprintDeclarationError("pullback second_entry requires a ladder trigger")
        if policy == "PYRAMID_ADD" and adds:
            raise BlueprintDeclarationError("pyramid second_entry uses a permission-only plan")

    def resolve_external_deadline(self, opinion):
        """The instant an OUTSIDE event ends this thesis, or ``None`` (the default for every weapon).

        This is the declaration seam for a premise with a real external clock — an option expiry,
        a scheduled settlement — as distinct from the position's own age, which
        ``ScenarioCandidate.expires_at``/``max_holding_seconds`` describe and which the manage lane
        deliberately suppresses for signal-driven scenarios (the 2026-07-22 churn fix).

        It takes the OPINION rather than the candidate because the instant is an observation the
        detector measured, and the weapon that measured it is the only layer allowed to know which
        of its own facts carries it — the materialization boundary must stay weapon-agnostic. The
        default returns ``None`` so every existing blueprint is untouched, and a raise of
        :class:`BlueprintCannotMaterialize` from an override is handled like any other geometry
        refusal (the boundary calls this inside its materialization guard).
        """
        del opinion
        return None

    @abstractmethod
    def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
        raise NotImplementedError


__all__ = [
    "AnchorContract",
    "BlueprintCannotMaterialize",
    "BlueprintDeclarationError",
    "LocationRule",
    "ScenarioBlueprint",
]
