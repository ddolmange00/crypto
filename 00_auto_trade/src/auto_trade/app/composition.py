"""Weapon discovery and fail-closed production registry assembly."""

from __future__ import annotations

import importlib
import math
import pkgutil
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType, ModuleType
from typing import Collection, Mapping, Optional, Tuple

import auto_trade.strategies as strategies_package
from auto_trade.entry.invalidation import InvalidationEvaluatorRegistry
from auto_trade.entry.trigger import TriggerEvaluatorRegistry
from auto_trade.setup.registry import BlueprintRegistry
from auto_trade.strategies.detector import Detector
from auto_trade.strategies.manifest import (
    WeaponInvariantError,
    WeaponManifest,
    WeaponViolation,
    validate_arsenal,
)
from auto_trade.strategies.promoted_parameters import parameter_bound_violations
from auto_trade.strategies.registry import StrategyRegistry
from auto_trade.strategies.spec import StrategyState


@dataclass(frozen=True)
class WeaponAssembly:
    strategy_registry: StrategyRegistry
    blueprint_registry: BlueprintRegistry
    detectors: Mapping[str, Detector]
    trigger_evaluator_registry: TriggerEvaluatorRegistry
    invalidation_evaluator_registry: InvalidationEvaluatorRegistry
    active_weapon_ids: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "detectors", MappingProxyType(dict(self.detectors)))
        object.__setattr__(
            self,
            "active_weapon_ids",
            frozenset(
                spec.strategy_id for spec in self.strategy_registry.active_specs
            ),
        )

    @property
    def weapon_ids(self) -> frozenset[str]:
        """Return the full roster inventory, including disabled weapons."""
        return frozenset(spec.strategy_id for spec in self.strategy_registry.specs)


class WeaponAssemblyError(RuntimeError):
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


class WeaponParameterOverrideError(WeaponAssemblyError):
    """번들이 얹은 ``parameter_overrides`` 가 무기 SPEC 과 어긋난다 (조립 fail-closed).

    조립 실패와 같은 타입 계보를 쓰되(같은 violations 렌더), **오버라이드 축의 거절만**
    구분할 수 있게 별도 타입이다: Replay 드라이버가 이 축의 거절만 사전 게이트에서
    ``ReplayRefused`` 로 승격하고, 무기 선택(오타난 strategy_id) 거절은 종전 그대로
    :class:`WeaponAssemblyError` 로 올라가야 하기 때문이다.
    """


class WeaponForcedStateError(WeaponAssemblyError):
    """번들이 얹은 ``force_state`` 를 조립이 거절한다 (fail-closed).

    ``parameter_overrides`` 축과 **같은 계보·다른 타입**이다(같은 이유): 축이 다르면 라벨도
    달라야 한다 — 상태 강제의 거절이 "parameter override" 라는 이름으로 올라오면 성적표·로그가
    어느 축이 틀렸는지 거짓말한다.
    """


def weapon_family_packages() -> Tuple[ModuleType, ...]:
    """무기 패키지를 **직접** 담는 계열 패키지들 (R1: ``strategies/<family>/``).

    인구조사의 유일한 이음매다 — 옛 배치에서 ``weapons_package.__path__`` 가 하던
    역할(테스트가 가짜 루트를 끼워 넣는 지점 포함)을 계열 단위로 그대로 옮겼다.
    """
    return tuple(
        importlib.import_module(f"{strategies_package.__name__}.{family}")
        for family in strategies_package.WEAPON_FAMILY_PACKAGES
    )


def discover_weapon_manifests() -> Tuple[WeaponManifest, ...]:
    family_packages = weapon_family_packages()
    package_paths = tuple(
        dict.fromkeys(
            Path(package_path).resolve()
            for family_package in family_packages
            for package_path in family_package.__path__
        )
    )
    physical_directory_names = tuple(
        child.name
        for package_path in package_paths
        for child in package_path.iterdir()
        if child.is_dir() and child.name != "__pycache__"
    )
    physical_directory_counts = Counter(physical_directory_names)
    owning_package = tuple(
        sorted(
            (item.name, family_package.__name__)
            for family_package in family_packages
            for item in pkgutil.iter_modules(family_package.__path__)
            if item.ispkg and item.name.isidentifier()
        )
    )
    manifests = []
    for package_name, family_name in owning_package:
        module_name = f"{family_name}.{package_name}.manifest"
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            if exc.name != module_name:
                raise
            continue
        manifest = getattr(module, "WEAPON", None)
        if not isinstance(manifest, WeaponManifest):
            raise WeaponAssemblyError(
                (
                    WeaponViolation(
                        package_name,
                        1,
                        f"{module_name} must export typed WEAPON",
                    ),
                )
            )
        if manifest.strategy_id != package_name:
            raise WeaponAssemblyError(
                (
                    WeaponViolation(
                        manifest.strategy_id,
                        1,
                        f"weapon package {package_name!r} differs from strategy id",
                    ),
                )
            )
        manifests.append(manifest)
    discovered_manifest_ids = frozenset(
        manifest.strategy_id for manifest in manifests
    )
    undiscovered = tuple(
        sorted(
            directory_name
            for directory_name, count in physical_directory_counts.items()
            if count != 1 or directory_name not in discovered_manifest_ids
        )
    )
    if undiscovered:
        raise WeaponAssemblyError(
            tuple(
                WeaponViolation(
                    directory_name,
                    1,
                    "weapon directory was duplicated or not discovered as a typed manifest",
                )
                for directory_name in undiscovered
            )
        )
    if not manifests:
        raise WeaponAssemblyError(
            (WeaponViolation("<arsenal>", 2, "no weapon manifests discovered"),)
        )
    return tuple(manifests)


def _merge_mapping(manifests, attribute: str):
    merged = {}
    for manifest in manifests:
        for key, value in getattr(manifest, attribute).items():
            existing = merged.get(key)
            if existing is not None and existing is not value:
                raise WeaponAssemblyError(
                    (
                        WeaponViolation(
                            manifest.strategy_id,
                            2,
                            f"conflicting {attribute} key: {key!r}",
                        ),
                    )
                )
            merged[key] = value
    return merged


def _select_weapons(
    manifests: Tuple[WeaponManifest, ...], strategy_ids: Collection[str]
) -> Tuple[WeaponManifest, ...]:
    """Narrow the discovered arsenal to ``strategy_ids`` — fail-closed on an unknown id.

    The roster is a DISCOVERY result, so a typo'd / retired id must not silently narrow the run to
    "whatever else matched": a backtest scored on a smaller arsenal than it asked for is a false
    grade. Every requested id must resolve to a discovered manifest, and the selection must be
    non-empty; anything else raises the same :class:`WeaponAssemblyError` the discovery invariants use.
    """
    requested = tuple(dict.fromkeys(value.strip() for value in strategy_ids))
    if not requested or any(not value for value in requested):
        raise WeaponAssemblyError(
            (WeaponViolation("<arsenal>", 2, "strategy_ids must be non-empty ids"),)
        )
    discovered = {manifest.strategy_id: manifest for manifest in manifests}
    unknown = tuple(value for value in requested if value not in discovered)
    if unknown:
        raise WeaponAssemblyError(
            tuple(
                WeaponViolation(value, 1, "requested weapon was not discovered")
                for value in unknown
            )
        )
    return tuple(discovered[value] for value in requested)


def _apply_forced_state(
    manifests: tuple[WeaponManifest, ...], force_state: StrategyState
) -> tuple[WeaponManifest, ...]:
    """무기 하나의 SPEC ``state`` 를 이 조립에서만 덮어쓴다 (Replay Lab 의 로스터 가정축).

    존재 이유: PASSIVE_OBSERVE 무기는 04 에서 ``REJECT:passive_observe`` 로 멈추므로
    (``scenario/materializer``) 리플레이에서 시나리오 0 · 트레이드 0 = **성적표가 없다**. 그
    무기를 "돈을 걸었다면 어땠나"로 채점하는 것이 백테스트의 일이므로, 이 축은 그 가정을
    선언적으로 표현한다. 라이브는 이 축을 쓰지 않는다(``force_state=None`` = 무기 선언 그대로).

    ``_apply_parameter_overrides`` 와 **같은 세 규칙**을 공유한다:

    * **좁힘 필수** — 상태 강제는 "이 무기의 가정"이다. 무기고 전체에 얹으면 어느 무기의
      성적인지 말할 수 없고, 관측 전용으로 내려둔 무기 전부가 한꺼번에 진입한다.
    * **SPEC 을 통해서만** — ``dataclasses.replace`` 로 spec 을 다시 만들어
      ``__post_init__`` 재검증을 그대로 통과시킨다. 그 하나의 spec 이 registry·04
      ``strategy_state`` (``app/scan``) 를 함께 먹으므로 이원화가 생기지 않는다.
    * **거절은 크게** — spec 이 거절하면(예: ``disabled_reason`` 을 든 무기를 ACTIVE 로
      올리려는 조립) 조용히 무시하지 않고 :class:`WeaponForcedStateError` 로 실패한다.
    """
    if not isinstance(force_state, StrategyState):
        raise WeaponForcedStateError(
            (WeaponViolation("<arsenal>", 2, "force_state must be a StrategyState"),)
        )
    if len(manifests) != 1:
        raise WeaponForcedStateError(
            (
                WeaponViolation(
                    "<arsenal>",
                    2,
                    "force_state requires narrowing to exactly one strategy "
                    f"(strategy_ids selected {len(manifests)})",
                ),
            )
        )
    manifest = manifests[0]
    try:
        spec = replace(manifest.spec, state=force_state)
    except ValueError as exc:  # spec __post_init__ 재검증(disabled_reason 배타 등)
        raise WeaponForcedStateError(
            (
                WeaponViolation(
                    manifest.strategy_id,
                    2,
                    f"forced state {force_state.value!r} rejected by the weapon spec: {exc}",
                ),
            )
        ) from exc
    return (replace(manifest, spec=spec),)


def _apply_parameter_overrides(
    manifests: Tuple[WeaponManifest, ...], parameter_overrides: Mapping[str, float]
) -> Tuple[WeaponManifest, ...]:
    """무기 하나의 SPEC ``parameters`` 위에 번들 오버라이드를 얹는다 (백테스트 변주축).

    오버라이드는 **SPEC 을 통해서만** 흐른다: 새 분기나 detector 전용 주입 경로를 만들지 않고
    ``dataclasses.replace`` 로 spec 을 다시 만들어 ``__post_init__`` 재검증(유한 수치·창 파라미터
    양의 정수)을 그대로 통과시킨다. 그 하나의 spec 이 registry·detector context·
    ``effective_candle_bars`` 의 요구 창까지 전부 먹이므로, 바꾼 값이 어느 소비자에게는
    닿고 어느 소비자에게는 안 닿는 이원화가 생기지 않는다.

    네 fail-closed 규칙:

    * **좁힘 필수** — 오버라이드는 "이 전략의 다이얼"이다. 무기고 전체(또는 2개 이상)에 같은 키를
      얹으면 어느 무기의 성적인지 말할 수 없고, 같은 이름의 다른 무기 다이얼을 조용히 함께
      바꾼다. ``strategy_ids`` 로 정확히 하나로 좁힌 조립에서만 허용한다.
    * **선언된 키만** — SPEC 에 없는 키는 조용히 무시되면(=detector 기본값 그대로) "오버라이드된
      digest 아래의 오버라이드 안 된 런"이 된다. 오타 하나가 성적표를 거짓말로 만들므로 선언 키
      전량을 인용하며 거절한다.
    * **선언된 범위 안** — 키가 SPEC 에 있고 유한해도 detector 접근자
      (``parameter(..., lower=, upper=)``)의 도메인 밖이면 그 런은 **매 틱 전 셀이**
      ``DetectorConfigurationError`` 로 죽는다 — 종전에는 그 사실이 몇 시간짜리 런이 끝난 뒤
      드라이버의 사후 게이트(``replay/driver._refuse_misconfigured_run``)에서만 보였다. 같은
      선언을 소스에서 정적으로 읽어(``strategy/promoted_parameters``) 여기서 거절한다.
    * **생성자 다이얼 재조립** — ``construction_bound_parameters`` 중 하나가 바뀌면 manifest의
      deterministic ``blueprint_factory``로 도면을 새 spec에서 다시 만든다. factory가 없거나 새
      도면이 계약을 어기면 조립 전체가 fail-closed 된다.
    """
    if len(manifests) != 1:
        raise WeaponParameterOverrideError(
            (
                WeaponViolation(
                    "<arsenal>",
                    2,
                    "parameter_overrides require narrowing to exactly one strategy "
                    f"(strategy_ids selected {len(manifests)})",
                ),
            )
        )
    manifest = manifests[0]
    declared = dict(manifest.spec.parameters)
    unknown = tuple(sorted(key for key in parameter_overrides if key not in declared))
    if unknown:
        raise WeaponParameterOverrideError(
            (
                WeaponViolation(
                    manifest.strategy_id,
                    2,
                    f"undeclared parameter override(s) {list(unknown)} — "
                    f"declared parameters are {sorted(declared)}",
                ),
            )
        )
    for key, value in parameter_overrides.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise WeaponParameterOverrideError(
                (
                    WeaponViolation(
                        manifest.strategy_id,
                        2,
                        f"parameter override {key!r} must be a finite number: {value!r}",
                    ),
                )
            )
        declared[key] = float(value)
    try:
        spec = replace(manifest.spec, parameters=declared)
    except ValueError as exc:  # spec __post_init__ 재검증(창 파라미터 등)
        raise WeaponParameterOverrideError(
            (
                WeaponViolation(
                    manifest.strategy_id,
                    2,
                    f"parameter override rejected by the weapon spec: {exc}",
                ),
            )
        ) from exc
    bound_violations = parameter_bound_violations(
        manifest.strategy_id, {key: declared[key] for key in parameter_overrides}
    )
    if bound_violations:
        raise WeaponParameterOverrideError(
            tuple(
                WeaponViolation(
                    manifest.strategy_id,
                    2,
                    f"parameter override outside the detector bound: {message}",
                )
                for message in bound_violations
            )
        )
    blueprint = manifest.blueprint
    if set(parameter_overrides) & set(manifest.construction_bound_parameters):
        try:
            blueprint = manifest.rebuild_blueprint(spec)
        except (TypeError, ValueError) as exc:
            raise WeaponParameterOverrideError(
                (
                    WeaponViolation(
                        manifest.strategy_id,
                        2,
                        f"blueprint rebuild rejected the parameter override: {exc}",
                    ),
                )
            ) from exc
    return (replace(manifest, spec=spec, blueprint=blueprint),)


def validate_parameter_overrides(
    strategy_ids: Optional[Collection[str]],
    parameter_overrides: Mapping[str, float],
) -> None:
    """조립을 **하기 전에** 오버라이드 축만 같은 규칙으로 검증한다 (사전 게이트용).

    :func:`assemble_weapons` 와 규칙을 공유한다(이원화 금지 — 같은 ``_apply_parameter_overrides``).
    빈 매핑은 축이 없는 것이므로 아무것도 하지 않는다 = 라이브 경로 불변.

    비대칭 1개(의도): 조립과 달리 무기의 ACTIVE 상태는 보지 않는다 — 비활성 무기의 조립 거절은
    ``assemble_weapons`` 의 ``validate_arsenal`` 이 소유한다(현재 19 무기 전부 ACTIVE).
    """
    if not parameter_overrides:
        return
    manifests = discover_weapon_manifests()
    if strategy_ids is not None:
        manifests = _select_weapons(manifests, strategy_ids)
    _apply_parameter_overrides(manifests, parameter_overrides)


def assemble_weapons(
    strategy_ids: Optional[Collection[str]] = None,
    *,
    parameter_overrides: Optional[Mapping[str, float]] = None,
    force_state: StrategyState | None = None,
) -> WeaponAssembly:
    """Assemble the production weapon registries from the discovered arsenal.

    ``strategy_ids`` (default ``None`` = the whole discovered arsenal, the live composition) narrows
    the roster to the named weapons. It is the Replay Lab's per-bundle seam: a StrategyBundle names
    ONE strategy, and a backtest of that bundle must run the pipeline with only that weapon
    assembled — not with all 19 and a post-hoc filter, which would let another weapon's scenario
    consume the same symbol/position slots and score the bundle against a portfolio it never had.
    A narrowed run keeps every downstream invariant (arsenal validation, blueprint bijection,
    detector ownership) because the SAME assembly path runs on the subset.

    ``parameter_overrides`` (default ``None``/빈 매핑 = 무기 선언값 그대로, 라이브 조립) 는 그
    좁혀진 무기의 SPEC ``parameters`` 에 얹는 백테스트 변주축이다 —
    :func:`_apply_parameter_overrides` 가 규칙(좁힘 필수·선언 키만·유한 수치)을 소유한다.

    ``force_state`` (기본 ``None`` = 무기 선언 상태 그대로, 라이브 조립) 는 그 좁혀진 무기의 SPEC
    ``state`` 를 이 조립에서만 덮어쓰는 로스터 가정축이다 — :func:`_apply_forced_state` 가 규칙을
    소유한다. **오버라이드보다 먼저** 얹는다: 두 축이 같은 spec 을 다시 만드는데, 상태를 나중에
    얹으면 오버라이드가 재조립한 도면(``construction_bound_parameters``)이 상태 교체에 덮여 사라질
    수 있다. 상태 → 파라미터 순서면 파라미터 축이 언제나 마지막 spec/도면을 소유한다.
    """
    copied = discover_weapon_manifests()
    if strategy_ids is not None:
        copied = _select_weapons(copied, strategy_ids)
    if force_state is not None:
        copied = _apply_forced_state(copied, force_state)
    if parameter_overrides:
        copied = _apply_parameter_overrides(copied, parameter_overrides)
    active = tuple(
        manifest
        for manifest in copied
        # R-1 (2026-09-05): PASSIVE_OBSERVE weapons run their detectors (opinions + scan-disposition
        # census keep flowing) and only stop at 04 materialization — so they MUST be assembled here
        # like ACTIVE ones, or the evaluator raises "registered strategy detector is unavailable".
        if manifest.spec.state.runs_detectors
    )
    try:
        # 검증 범위 = **발견 전량**(비활성 무기의 선언 결함도 부팅에서 보이게 · S09 인계 #4).
        # 중복 검사도 같은 범위여야 한다: 아래 ``StrategyRegistry`` 가 전량을 담으므로, 진입분만
        # 보면 무기고는 통과시키고 레지스트리가 타입 없는 ``ValueError`` 로 죽는다.
        validate_arsenal(copied)
    except WeaponInvariantError as exc:
        raise WeaponAssemblyError(exc.violations) from exc

    specs = tuple(manifest.spec for manifest in copied)
    strategy_registry = StrategyRegistry(
        specs=specs,
        blueprint_ids=frozenset(spec.blueprint_id for spec in specs),
        revision=1,
    )
    blueprint_registry = BlueprintRegistry(manifest.blueprint for manifest in active)
    detectors = {
        detector.detector_id: detector
        for manifest in active
        for detector in manifest.detectors
    }
    trigger_evaluators = _merge_mapping(active, "trigger_evaluators")
    invalidation_evaluators = _merge_mapping(active, "invalidation_evaluators")
    return WeaponAssembly(
        strategy_registry=strategy_registry,
        blueprint_registry=blueprint_registry,
        detectors=detectors,
        trigger_evaluator_registry=TriggerEvaluatorRegistry(trigger_evaluators),
        invalidation_evaluator_registry=InvalidationEvaluatorRegistry(
            invalidation_evaluators
        ),
    )


__all__ = [
    "WeaponAssembly",
    "WeaponAssemblyError",
    "WeaponForcedStateError",
    "WeaponParameterOverrideError",
    "assemble_weapons",
    "discover_weapon_manifests",
    "validate_parameter_overrides",
]
