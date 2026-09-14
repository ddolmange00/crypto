"""Weapon assembly contracts and nine boot invariants.

Invariant 7 (weapon-to-weapon import isolation) is intentionally deferred to
the R1b import-lint slice because it cannot be proven from manifest values.

Invariant 9 (S08) is the family declaration: the ``family`` value must be inside
:class:`~auto_trade.strategies.spec.StrategyFamily`, ``variant`` must be unique
*within* its family across the whole arsenal, and any ``evidence_status`` above
``OPERATIONAL`` must carry an ``evidence_ref``. It is a boot check rather than a
constructor check on purpose: a weapon may be constructed standalone in a unit
test, but the assembled arsenal is where "two weapons claim the same variant"
and "this weapon claims research adoption with no reference" become visible.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable, Iterable, Mapping, Tuple

from auto_trade.structure.models import LevelKind
from auto_trade.setup.blueprint import ScenarioBlueprint
from auto_trade.strategies.detector import Detector
from auto_trade.strategies.models import AnchorKind, EvidenceGroup
from auto_trade.strategies.spec import EvidenceStatus, StrategyFamily, StrategySpec


EvaluatorKey = Tuple[str, str]
Evaluator = Callable[..., object]
_LEVEL_SOURCED_ANCHOR_KINDS = frozenset(
    kind.value for kind in LevelKind
) - frozenset(kind.value for kind in AnchorKind)


@dataclass(frozen=True)
class WeaponManifest:
    strategy_id: str
    spec: StrategySpec
    detectors: Tuple[Detector, ...]
    blueprint: ScenarioBlueprint
    trigger_evaluators: Mapping[EvaluatorKey, Evaluator]
    invalidation_evaluators: Mapping[str, Evaluator]
    #: SPEC 파라미터 중 **모듈 임포트 시점에 생성자로 주입돼 인스턴스에 굳는** 키들.
    #:
    #: 런타임에 ``context.strategy.parameters`` 로 읽히는 다이얼과 달리, 이 값들은 도면
    #: 인스턴스가 만들어질 때 한 번 복사된다(예: ``FVGReclaimDayBlueprint(
    #: entry_trigger_wait_seconds=int(SPEC.parameters[...]))``). 그래서 백테스트 조립이
    #: spec 을 갈아끼워도(``dataclasses.replace``) 도면 인스턴스는 옛 값을 그대로 들고 있어
    #: **오버라이드가 조용히 무시된다** — 오버라이드된 digest 아래 오버라이드 안 된 거동.
    #: 각 무기가 자기 생성자-바인딩 키를 여기에 선언하면 조립이 ``blueprint_factory``로 새
    #: spec에 맞는 도면을 다시 만든다. 선언/factory 누락은 invariant 2와 무기고 AST census가 잡는다.
    construction_bound_parameters: frozenset[str] = frozenset()
    #: Deterministic spec -> blueprint constructor for parameters copied into a blueprint
    #: instance. Runtime-read-only weapons do not need one.
    blueprint_factory: Callable[[StrategySpec], ScenarioBlueprint] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "detectors", tuple(self.detectors))
        object.__setattr__(
            self,
            "construction_bound_parameters",
            frozenset(self.construction_bound_parameters),
        )
        object.__setattr__(
            self,
            "trigger_evaluators",
            MappingProxyType(dict(self.trigger_evaluators)),
        )
        object.__setattr__(
            self,
            "invalidation_evaluators",
            MappingProxyType(dict(self.invalidation_evaluators)),
        )

    def rebuild_blueprint(self, spec: StrategySpec) -> ScenarioBlueprint:
        """Build the blueprint belonging to ``spec`` or preserve the immutable default."""
        if not isinstance(spec, StrategySpec):
            raise TypeError("blueprint rebuild spec must be StrategySpec")
        if self.blueprint_factory is None:
            if self.construction_bound_parameters:
                raise ValueError("construction-bound manifest has no blueprint factory")
            return self.blueprint
        blueprint = self.blueprint_factory(spec)
        if not isinstance(blueprint, ScenarioBlueprint):
            raise TypeError("blueprint factory must return ScenarioBlueprint")
        return blueprint


@dataclass(frozen=True)
class WeaponViolation:
    strategy_id: str
    invariant: int
    item: str


class WeaponInvariantError(ValueError):
    def __init__(self, violations: Tuple[WeaponViolation, ...]) -> None:
        self.violations = tuple(violations)
        rendered = "; ".join(
            f"{item.strategy_id}:invariant_{item.invariant}:{item.item}"
            for item in self.violations
        )
        super().__init__(rendered)

    @property
    def strategy_ids(self) -> frozenset[str]:
        return frozenset(item.strategy_id for item in self.violations)


def _violation(
    manifest: WeaponManifest,
    invariant: int,
    item: str,
) -> WeaponViolation:
    strategy_id = manifest.strategy_id.strip() if isinstance(manifest.strategy_id, str) else ""
    return WeaponViolation(strategy_id or "<invalid-strategy-id>", invariant, item)


def _valid_trigger_key(value: object) -> bool:
    return (
        isinstance(value, tuple)
        and len(value) == 2
        and all(isinstance(item, str) and bool(item.strip()) for item in value)
    )


def _collect_weapon_violations(manifest: WeaponManifest) -> Tuple[WeaponViolation, ...]:
    violations = []
    spec = manifest.spec
    blueprint = manifest.blueprint

    manifest_id = manifest.strategy_id.strip() if isinstance(manifest.strategy_id, str) else ""
    if not isinstance(spec, StrategySpec):
        violations.append(_violation(manifest, 1, "spec must be StrategySpec"))
    if not isinstance(blueprint, ScenarioBlueprint):
        violations.append(_violation(manifest, 1, "blueprint must be ScenarioBlueprint"))
    if not manifest_id:
        violations.append(_violation(manifest, 1, "strategy_id must be non-empty"))
    elif manifest.strategy_id != manifest_id:
        violations.append(_violation(manifest, 1, "strategy_id must be normalized"))
    if isinstance(spec, StrategySpec) and isinstance(blueprint, ScenarioBlueprint):
        identities = (manifest_id, spec.strategy_id, blueprint.owner_strategy_id)
        if not manifest_id or len(set(identities)) != 1:
            violations.append(
                _violation(
                    manifest,
                    1,
                    "manifest, spec, and blueprint strategy owners differ",
                )
            )
        if spec.blueprint_id != blueprint.blueprint_id:
            violations.append(
                _violation(
                    manifest,
                    2,
                    f"spec blueprint {spec.blueprint_id!r} differs from "
                    f"manifest blueprint {blueprint.blueprint_id!r}",
                )
            )
    if isinstance(spec, StrategySpec):
        bound = manifest.construction_bound_parameters
        if any(not isinstance(item, str) or not item.strip() for item in bound):
            violations.append(
                _violation(manifest, 2, "construction-bound parameter names must be non-empty")
            )
        else:
            undeclared = sorted(set(bound) - set(spec.parameters))
            if undeclared:
                violations.append(
                    _violation(
                        manifest,
                        2,
                        "construction-bound parameters are not declared in the spec: "
                        f"{undeclared!r}",
                    )
                )
        if bound and not callable(manifest.blueprint_factory):
            violations.append(
                _violation(
                    manifest,
                    2,
                    "construction-bound parameters require a blueprint factory",
                )
            )
        elif manifest.blueprint_factory is not None and not callable(
            manifest.blueprint_factory
        ):
            violations.append(_violation(manifest, 2, "blueprint factory must be callable"))

    detector_ids = []
    detector_anchors = set()
    for detector in manifest.detectors:
        detector_id = getattr(detector, "detector_id", None)
        detector_owner = getattr(detector, "strategy_id", None)
        if not callable(getattr(detector, "evaluate", None)):
            violations.append(
                _violation(manifest, 3, f"detector {detector_id!r} has no evaluator")
            )
        if not isinstance(getattr(detector, "evidence_group", None), EvidenceGroup):
            violations.append(
                _violation(
                    manifest,
                    3,
                    f"detector {detector_id!r} has no typed evidence group",
                )
            )
        if not isinstance(detector_id, str) or not detector_id.strip():
            violations.append(_violation(manifest, 3, "detector has no valid detector_id"))
        else:
            normalized_detector_id = detector_id.strip()
            if detector_id != normalized_detector_id:
                violations.append(
                    _violation(
                        manifest,
                        3,
                        f"detector id is not normalized: {detector_id!r}",
                    )
                )
            detector_ids.append(normalized_detector_id)
        if detector_owner != manifest_id:
            violations.append(
                _violation(
                    manifest,
                    3,
                    f"detector {detector_id!r} owner differs from manifest",
                )
            )
        produced = getattr(detector, "produced_anchor_kinds", None)
        if not isinstance(produced, frozenset) or any(
            not isinstance(item, str) or not item.strip() or item != item.strip()
            for item in produced or ()
        ):
            violations.append(
                _violation(
                    manifest,
                    6,
                    f"detector {detector_id!r} lacks a factual frozen anchor declaration",
                )
            )
        else:
            detector_anchors.update(produced)

    if len(detector_ids) != len(set(detector_ids)):
        violations.append(_violation(manifest, 3, "manifest contains duplicate detector ids"))
    if isinstance(spec, StrategySpec):
        expected = frozenset(spec.detector_ids)
        actual = frozenset(detector_ids)
        if expected != actual or len(spec.detector_ids) != len(detector_ids):
            violations.append(
                _violation(
                    manifest,
                    3,
                    f"detector bijection differs: missing={sorted(expected - actual)!r}, "
                    f"extra={sorted(actual - expected)!r}",
                )
            )
        if isinstance(blueprint, ScenarioBlueprint) and not spec.supported_sides.issubset(
            blueprint.supported_sides
        ):
            missing = sorted(
                (item.value for item in spec.supported_sides - blueprint.supported_sides)
            )
            violations.append(
                _violation(manifest, 4, f"blueprint omits declared sides: {missing!r}")
            )

    declared_trigger_keys = getattr(blueprint, "declared_trigger_keys", None)
    if (
        not isinstance(declared_trigger_keys, frozenset)
        or not declared_trigger_keys
        or any(not _valid_trigger_key(item) for item in declared_trigger_keys or ())
    ):
        violations.append(
            _violation(manifest, 5, "blueprint trigger declaration is missing or malformed")
        )
        declared_trigger_keys = frozenset()
    valid_trigger_keys = set()
    for key, evaluator in manifest.trigger_evaluators.items():
        if not _valid_trigger_key(key):
            violations.append(_violation(manifest, 5, f"malformed trigger evaluator key: {key!r}"))
            continue
        normalized_key = (key[0].strip(), key[1].strip())
        if key != normalized_key:
            violations.append(
                _violation(manifest, 5, f"trigger evaluator key is not normalized: {key!r}")
            )
            continue
        valid_trigger_keys.add(normalized_key)
        if not callable(evaluator):
            violations.append(
                _violation(manifest, 5, f"trigger evaluator is not callable: {key!r}")
            )
    missing_triggers = declared_trigger_keys - valid_trigger_keys
    if missing_triggers:
        violations.append(
            _violation(
                manifest,
                5,
                f"missing trigger evaluators: {sorted(missing_triggers)!r}",
            )
        )

    if (
        isinstance(blueprint, ScenarioBlueprint)
        and not blueprint.anchor_contract.is_satisfied_by(
            frozenset(detector_anchors) | _LEVEL_SOURCED_ANCHOR_KINDS
        )
    ):
        violations.append(
            _violation(
                manifest,
                6,
                "detector anchors do not satisfy blueprint contract: "
                f"available={sorted(detector_anchors)!r}",
            )
        )

    declared_invalidation_rules = getattr(
        blueprint,
        "declared_invalidation_rules",
        None,
    )
    if (
        not isinstance(declared_invalidation_rules, frozenset)
        or not declared_invalidation_rules
        or any(
            not isinstance(item, str) or not item.strip()
            for item in declared_invalidation_rules or ()
        )
    ):
        violations.append(
            _violation(
                manifest,
                8,
                "blueprint invalidation declaration is missing or malformed",
            )
        )
        declared_invalidation_rules = frozenset()
    valid_invalidation_rules = set()
    for key, evaluator in manifest.invalidation_evaluators.items():
        if not isinstance(key, str) or not key.strip():
            violations.append(
                _violation(manifest, 8, f"malformed invalidation evaluator key: {key!r}")
            )
            continue
        normalized_key = key.strip()
        if key != normalized_key:
            violations.append(
                _violation(
                    manifest,
                    8,
                    f"invalidation evaluator key is not normalized: {key!r}",
                )
            )
            continue
        valid_invalidation_rules.add(normalized_key)
        if not callable(evaluator):
            violations.append(
                _violation(
                    manifest,
                    8,
                    f"invalidation evaluator is not callable: {key!r}",
                )
            )
    missing_invalidations = declared_invalidation_rules - valid_invalidation_rules
    if missing_invalidations:
        violations.append(
            _violation(
                manifest,
                8,
                f"missing invalidation evaluators: {sorted(missing_invalidations)!r}",
            )
        )

    if isinstance(spec, StrategySpec):
        # ``StrategySpec.__post_init__`` 이 도메인 안의 값을 ``StrategyFamily`` 로 승격하므로,
        # 멤버가 아니라는 것은 곧 도메인 밖이라는 뜻이다(S09 §2-5 타입 승격).
        if not isinstance(spec.family, StrategyFamily):
            violations.append(
                _violation(
                    manifest,
                    9,
                    f"family is outside the declared domain: {spec.family!r}",
                )
            )
        if not isinstance(spec.evidence_status, EvidenceStatus):
            violations.append(
                _violation(manifest, 9, "evidence_status must be an EvidenceStatus")
            )
        elif spec.evidence_status is not EvidenceStatus.OPERATIONAL and not spec.evidence_ref:
            violations.append(
                _violation(
                    manifest,
                    9,
                    f"evidence status {spec.evidence_status.value!r} requires an evidence_ref",
                )
            )

    return tuple(violations)


def validate_weapon(manifest: WeaponManifest) -> None:
    if not isinstance(manifest, WeaponManifest):
        raise TypeError("manifest must be WeaponManifest")
    violations = _collect_weapon_violations(manifest)
    if violations:
        raise WeaponInvariantError(violations)


def validate_arsenal(manifests: Iterable[WeaponManifest]) -> None:
    """무기 단위 불변식(1~9)과 무기고 단위 유일성을 **발견된 무기고 전량**에 건다.

    범위가 하나인 이유(2026-09-09 검수 S2): 조립은 ``StrategyRegistry(specs=발견 전량)`` 을
    세우고(``app/composition.assemble_weapons``), 그 생성자는 ``strategy_id``/``blueprint_id``/
    ``detector_id`` 유일성을 **전량에** 요구한다. 중복 검사를 "이번에 진입하는 무기"로 좁히면
    무기고 검증은 통과하는데 네 줄 뒤 레지스트리가 ``ValueError`` 로 죽어 부팅 실패가 무기고
    어휘(``WeaponInvariantError``) 밖으로 샌다. 계약은 하나다: **중복 id 는 꺼져 있어도 금지**.

    상태와 무관한 것도 같은 이유다 — 무기 단위 불변식은 **선언**에 대한 검사이므로
    ``DISABLED_MAINTENANCE`` 무기의 도메인 밖 family·근거 없는 evidence 상향·깨진 trigger
    선언도 그 무기를 다시 켜는 날이 아니라 **부팅에서** 보여야 한다(S09 인계 #4).
    """
    copied = tuple(manifests)
    if any(not isinstance(item, WeaponManifest) for item in copied):
        raise TypeError("arsenal must contain WeaponManifest values")
    if not copied:
        raise WeaponInvariantError(
            (WeaponViolation("<arsenal>", 2, "arsenal must be non-empty"),)
        )

    violations = [
        violation
        for manifest in copied
        for violation in _collect_weapon_violations(manifest)
    ]
    strategy_owners = {}
    blueprint_owners = {}
    detector_owners = {}
    family_variant_owners = {}
    for manifest in copied:
        spec = manifest.spec
        if isinstance(spec, StrategySpec):
            family_variant_owners.setdefault(
                (spec.family, spec.variant), []
            ).append(manifest)
        strategy_id = (
            manifest.strategy_id.strip()
            if isinstance(manifest.strategy_id, str)
            else None
        )
        if strategy_id:
            strategy_owners.setdefault(strategy_id, []).append(manifest)
        blueprint_id = getattr(manifest.blueprint, "blueprint_id", None)
        if isinstance(blueprint_id, str) and blueprint_id.strip():
            blueprint_owners.setdefault(blueprint_id.strip(), []).append(manifest)
        for detector in manifest.detectors:
            detector_id = getattr(detector, "detector_id", None)
            if isinstance(detector_id, str) and detector_id.strip():
                detector_owners.setdefault(detector_id.strip(), []).append(manifest)

    for value, owners in strategy_owners.items():
        if len(owners) > 1:
            violations.extend(
                _violation(owner, 2, f"duplicate arsenal strategy id: {value!r}")
                for owner in owners
            )
    for value, owners in blueprint_owners.items():
        if len(owners) > 1:
            violations.extend(
                _violation(owner, 2, f"duplicate arsenal blueprint id: {value!r}")
                for owner in owners
            )
    for value, owners in detector_owners.items():
        if len(owners) > 1:
            violations.extend(
                _violation(owner, 3, f"duplicate arsenal detector id: {value!r}")
                for owner in owners
            )
    for (family, variant), owners in family_variant_owners.items():
        if len(owners) > 1:
            violations.extend(
                _violation(
                    owner,
                    9,
                    f"duplicate family variant: {family!r}/{variant!r}",
                )
                for owner in owners
            )

    if violations:
        raise WeaponInvariantError(tuple(violations))


__all__ = [
    "WeaponInvariantError",
    "WeaponManifest",
    "WeaponViolation",
    "validate_arsenal",
    "validate_weapon",
]
