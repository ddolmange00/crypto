"""Production assembly plus full-inventory fixtures for dormant-logic tests.

``assembly()`` preserves production behavior, while ``all_detectors()``,
``all_blueprints()``, and ``activated_spec()`` intentionally include DISABLED
weapons so their dormant logic remains covered until their recorded contract
conflicts are resolved.
"""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from types import MappingProxyType

from auto_trade.app.composition import assemble_weapons, discover_weapon_manifests
from auto_trade.scenario.registry import BlueprintRegistry
from auto_trade.strategy.spec import StrategyState


@lru_cache(maxsize=1)
def manifests():
    return discover_weapon_manifests()


@lru_cache(maxsize=1)
def assembly():
    return assemble_weapons()


@lru_cache(maxsize=1)
def all_detectors():
    return MappingProxyType(
        {
            detector.detector_id: detector
            for manifest in manifests()
            for detector in manifest.detectors
        }
    )


@lru_cache(maxsize=1)
def all_blueprints():
    return BlueprintRegistry(manifest.blueprint for manifest in manifests())


def activated_spec(strategy_id: str):
    spec = assembly().strategy_registry.require(strategy_id)
    if spec.state is StrategyState.ACTIVE:
        return spec
    return replace(spec, state=StrategyState.ACTIVE, disabled_reason="")


__all__ = [
    "activated_spec",
    "all_blueprints",
    "all_detectors",
    "assembly",
    "manifests",
]
