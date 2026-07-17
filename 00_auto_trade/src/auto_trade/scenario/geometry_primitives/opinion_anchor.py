"""Exact 03 opinion-anchor resolution shared by weapon blueprints."""

from __future__ import annotations

from auto_trade.levels.models import LevelBook, LevelRole
from auto_trade.scenario.blueprint import BlueprintCannotMaterialize
from auto_trade.strategy.models import AnchorKind


def require_opinion_anchor(opinion, level_book: LevelBook, role: LevelRole):
    requested = frozenset(opinion.anchor_hints)
    partition = {
        LevelRole.SUPPORT: level_book.supports,
        LevelRole.RESISTANCE: level_book.resistances,
        LevelRole.NODE: level_book.nodes,
    }[role]
    matched = tuple(level for level in partition if level.id in requested)
    if not matched:
        raise BlueprintCannotMaterialize("opinion_anchor_missing")
    if len(matched) != 1:
        raise BlueprintCannotMaterialize("opinion_anchor_ambiguous")
    return matched[0]


def require_micro_anchor(opinion, kind: AnchorKind):
    matched = tuple(anchor for anchor in opinion.micro_anchors if anchor.kind is kind)
    if not matched:
        raise BlueprintCannotMaterialize("opinion_micro_anchor_missing")
    if len(matched) != 1:
        raise BlueprintCannotMaterialize("opinion_micro_anchor_ambiguous")
    return matched[0]


__all__ = ["require_micro_anchor", "require_opinion_anchor"]
