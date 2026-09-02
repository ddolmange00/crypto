"""Pure detector protocol over immutable observation and level facts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import FrozenSet, Optional, Protocol

from auto_trade.levels.models import LevelBook
from auto_trade.observe.gamma_fact import GammaPinFact
from auto_trade.observe.macro_alignment import MacroAlignmentFact
from auto_trade.observe.macro_relation import MacroRelationFact
from auto_trade.observe.models import SymbolSnapshot
from auto_trade.strategy.models import EvidenceGroup, SignalDetection
from auto_trade.strategy.spec import StrategySpec


class DetectorConfigurationError(ValueError):
    """A typed, fail-closed detector parameter contract violation."""


@dataclass(frozen=True)
class DetectionContext:
    snapshot: SymbolSnapshot
    level_book: LevelBook
    strategy: StrategySpec
    evaluated_at: datetime
    #: Sign-free options-pin reading for this symbol's underlying, when it has an option chain.
    #: ``None`` means "this symbol has no options market" (a perp with no listed chain) — it is NOT
    #: "no pin": an unreadable or absent feed arrives as a fact with ``usable=False`` and a reason,
    #: so a consumer can always tell blindness from a measured absence. Optional with a ``None``
    #: default so every existing construction site and detector is untouched (additive contract).
    gamma_pin: Optional[GammaPinFact] = None
    #: One symbol-agnostic raw US cross-asset frame, shared across every symbol in this scan tick.
    #: The type carries no side/risk-on verdict; a macro-aware detector owns that judgment. ``None``
    #: remains accepted for direct unit constructions, while production scan supplies a reasoned
    #: fact even when the collector is absent.
    macro_alignment: Optional[MacroAlignmentFact] = None
    #: Symbol-specific rolling relation measured from the durable macro + crypto mark planes at a
    #: single pre-capture decision ceiling.  It is sign-free observation evidence; ``None`` is kept
    #: only for direct legacy unit construction while production scan supplies a reasoned fact.
    macro_relation: Optional[MacroRelationFact] = None

    def __post_init__(self) -> None:
        if self.evaluated_at.tzinfo is None or self.evaluated_at.utcoffset() is None:
            raise ValueError("evaluated_at must be timezone-aware")
        if self.gamma_pin is not None and not isinstance(self.gamma_pin, GammaPinFact):
            raise ValueError("gamma_pin must be a GammaPinFact")
        if self.macro_alignment is not None and not isinstance(
            self.macro_alignment, MacroAlignmentFact
        ):
            raise ValueError("macro_alignment must be a MacroAlignmentFact")
        if self.macro_relation is not None and not isinstance(
            self.macro_relation, MacroRelationFact
        ):
            raise ValueError("macro_relation must be a MacroRelationFact")
        if self.macro_relation is not None and self.macro_relation.symbol != self.snapshot.symbol:
            raise ValueError("macro_relation symbol differs from snapshot")
        if self.macro_relation is not None and self.macro_relation.as_of > self.evaluated_at:
            raise ValueError("macro_relation is future-dated")
        if self.snapshot.frame_id != self.level_book.frame_id:
            raise ValueError("snapshot and LevelBook frame_id differ")
        if self.snapshot.symbol != self.level_book.symbol:
            raise ValueError("snapshot and LevelBook symbol differ")


class Detector(Protocol):
    detector_id: str
    strategy_id: str
    evidence_group: EvidenceGroup
    produced_anchor_kinds: FrozenSet[str]

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        ...


__all__ = ["DetectionContext", "Detector", "DetectorConfigurationError"]
