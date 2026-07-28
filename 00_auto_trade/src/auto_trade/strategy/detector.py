"""Pure detector protocol over immutable observation and level facts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import FrozenSet, Optional, Protocol

from auto_trade.levels.models import LevelBook
from auto_trade.observe.gamma_fact import GammaPinFact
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

    def __post_init__(self) -> None:
        if self.evaluated_at.tzinfo is None or self.evaluated_at.utcoffset() is None:
            raise ValueError("evaluated_at must be timezone-aware")
        if self.gamma_pin is not None and not isinstance(self.gamma_pin, GammaPinFact):
            raise ValueError("gamma_pin must be a GammaPinFact")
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
