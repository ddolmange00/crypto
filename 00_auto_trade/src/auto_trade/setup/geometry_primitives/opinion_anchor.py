"""Exact 03 opinion-anchor resolution shared by weapon blueprints."""

from __future__ import annotations

from auto_trade.structure.models import LevelBook, LevelRole
from auto_trade.setup.blueprint import BlueprintCannotMaterialize
from auto_trade.strategies.models import AnchorKind


def require_opinion_anchor(opinion, level_book: LevelBook, role: LevelRole):
    """03 이 지목한 앵커 id 를 책에서 **정확히 하나** 찾아 돌려준다.

    ``near_levels`` 를 같은 role 파티션에 **합쳐서** 찾는다(U12, 2026-09-13). 그 파티션은
    별도로 실리지만 같은 ``Level`` 타입·같은 role 의미이고, 무엇보다 **검출기가 그 레벨을
    지목했다면 도면은 그것을 찾을 수 있어야 한다** — 못 찾으면 무기는 자기가 방금 본 구조를
    ``opinion_anchor_missing`` 으로 잃는다. id 는 책 전체에서 유일하므로(``LevelBook``
    ``__post_init__`` 의 중복 금지 불변식) 합쳐도 모호해지지 않는다.
    """
    requested = frozenset(opinion.anchor_hints)
    near = tuple(level for level in level_book.near_levels if level.role is role)
    partition = {
        LevelRole.SUPPORT: level_book.supports,
        LevelRole.RESISTANCE: level_book.resistances,
        LevelRole.NODE: level_book.nodes,
    }[role] + near
    matched = tuple(level for level in partition if level.id in requested)
    if not matched:
        raise BlueprintCannotMaterialize("opinion_anchor_missing")
    if len(matched) != 1:
        raise BlueprintCannotMaterialize("opinion_anchor_ambiguous")
    return matched[0]


def require_micro_anchor(opinion, kind: AnchorKind):
    matched = tuple(anchor for anchor in opinion.micro_anchors if anchor.kind == kind)
    if not matched:
        raise BlueprintCannotMaterialize("opinion_micro_anchor_missing")
    if len(matched) != 1:
        raise BlueprintCannotMaterialize("opinion_micro_anchor_ambiguous")
    return matched[0]


__all__ = ["require_micro_anchor", "require_opinion_anchor"]
