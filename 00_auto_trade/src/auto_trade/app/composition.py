"""Weapon discovery and fail-closed production registry assembly."""

from __future__ import annotations

import importlib
import pkgutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Collection, Mapping, Optional, Tuple

import auto_trade.weapons as weapons_package
from auto_trade.entry.invalidation import InvalidationEvaluatorRegistry
from auto_trade.entry.trigger import TriggerEvaluatorRegistry
from auto_trade.scenario.registry import BlueprintRegistry
from auto_trade.strategy.detector import Detector
from auto_trade.strategy.manifest import (
    WeaponInvariantError,
    WeaponManifest,
    WeaponViolation,
    validate_arsenal,
)
from auto_trade.strategy.registry import StrategyRegistry
from auto_trade.strategy.spec import StrategyState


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


def discover_weapon_manifests() -> Tuple[WeaponManifest, ...]:
    package_paths = tuple(
        dict.fromkeys(Path(package_path).resolve() for package_path in weapons_package.__path__)
    )
    physical_directory_names = tuple(
        child.name
        for package_path in package_paths
        for child in package_path.iterdir()
        if child.is_dir() and child.name != "__pycache__"
    )
    physical_directory_counts = Counter(physical_directory_names)
    package_names = tuple(
        sorted(
            item.name
            for item in pkgutil.iter_modules(weapons_package.__path__)
            if item.ispkg and item.name.isidentifier()
        )
    )
    manifests = []
    for package_name in package_names:
        module_name = f"{weapons_package.__name__}.{package_name}.manifest"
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


def assemble_weapons(
    strategy_ids: Optional[Collection[str]] = None
) -> WeaponAssembly:
    """Assemble the production weapon registries from the discovered arsenal.

    ``strategy_ids`` (default ``None`` = the whole discovered arsenal, the live composition) narrows
    the roster to the named weapons. It is the Replay Lab's per-bundle seam: a StrategyBundle names
    ONE strategy, and a backtest of that bundle must run the pipeline with only that weapon
    assembled — not with all 19 and a post-hoc filter, which would let another weapon's scenario
    consume the same symbol/position slots and score the bundle against a portfolio it never had.
    A narrowed run keeps every downstream invariant (arsenal validation, blueprint bijection,
    detector ownership) because the SAME assembly path runs on the subset.
    """
    copied = discover_weapon_manifests()
    if strategy_ids is not None:
        copied = _select_weapons(copied, strategy_ids)
    active = tuple(
        manifest
        for manifest in copied
        if manifest.spec.state is StrategyState.ACTIVE
    )
    try:
        validate_arsenal(active)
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
    "assemble_weapons",
    "discover_weapon_manifests",
]
