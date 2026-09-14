"""Production assembly plus full-inventory fixtures for dormant-logic tests.

``assembly()`` preserves production behavior, while ``all_detectors()``,
``all_blueprints()``, and ``activated_spec()`` intentionally include DISABLED
weapons so their dormant logic remains covered until their recorded contract
conflicts are resolved.

``repartition_by_mark()`` is here for the same reason: it is the one place that states the
production role rule, so a fixture book cannot describe a state the builder could not emit.
"""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from types import MappingProxyType

from auto_trade.app.composition import assemble_weapons, discover_weapon_manifests
from auto_trade.structure.models import LevelBook, LevelRole
from auto_trade.setup.registry import BlueprintRegistry
from auto_trade.strategies.spec import StrategyState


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


def repartition_by_mark(book: LevelBook, mark: float) -> LevelBook:
    """Re-file every level into the partition ``build_level_book`` would pick at ``mark``.

    The production rule is one line (``levels/book.py``): ``mid < mark`` -> SUPPORT, otherwise
    RESISTANCE. Role is therefore a FUNCTION OF THE MARK, not a property a fixture may pin.

    A fixture that pins roles independently of the mark describes a book the builder cannot emit,
    and that impossible state is what hid ``B_breakout_day``'s structural inability until
    2026-08-10: the weapon's thesis is "price ACCEPTED above a former resistance", so by the time
    acceptance is observable the level is BELOW the mark and the real book files it under
    ``supports``. A fixture that left it in ``resistances`` made an unsatisfiable role requirement
    look satisfiable, the regression suite went green, and the weapon materialised zero scenarios
    live. The level SET is preserved here — only the partition follows the rule — so a test whose
    mark already agreed with its fixture gets a byte-identical book.
    """
    levels = tuple(book.supports) + tuple(book.resistances)
    return replace(
        book,
        supports=tuple(
            replace(level, role=LevelRole.SUPPORT)
            for level in levels
            if level.mid < mark
        ),
        resistances=tuple(
            replace(level, role=LevelRole.RESISTANCE)
            for level in levels
            if level.mid >= mark
        ),
    )


__all__ = [
    "activated_spec",
    "all_blueprints",
    "all_detectors",
    "assembly",
    "manifests",
    "repartition_by_mark",
]
