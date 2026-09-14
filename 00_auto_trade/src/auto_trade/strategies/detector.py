"""Pure detector protocol over immutable observation and level facts."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import FrozenSet, Optional, Protocol

from auto_trade.structure.models import LevelBook
from auto_trade.market_data.gamma_fact import GammaPinFact
from auto_trade.market_data.macro_alignment import MacroAlignmentFact
from auto_trade.market_data.macro_relation import MacroRelationFact
from auto_trade.market_data.models import SymbolSnapshot
from auto_trade.strategies.models import EvidenceGroup, SignalDetection
from auto_trade.strategies.spec import StrategySpec


class DetectorConfigurationError(ValueError):
    """A typed, fail-closed detector parameter contract violation."""


#: The abstention reason the evaluator records for a detector that returned ``None`` without
#: stating why — an honest "미계측", never a guess about what the detector was waiting for.
UNINSTRUMENTED_ABSTENTION = "uninstrumented"


class DetectionTrace:
    """Per-frame near-miss recorder: the FIRST abstention reason each detector states.

    Why (2026-09-06 live read of ``scan_dispositions.sqlite3``, 24h): 14 of 19 weapons produced
    zero candidates and their cells carried ``missing_required_evidence`` /
    ``no_usable_detection`` on 63–100% of observations — codes that say a detector looked and found
    nothing, not WHICH guard stopped it (regime? bar count? no mean break? bounce leg too small?).
    Without that, no threshold can be tuned from the census and the arsenal's silence is
    indistinguishable from a market that offers no setups. Detectors state the reason at the guard
    that returns ``None`` (``primitives.abstain``), the shared primitives state theirs
    (``usable`` / ``candles``), and :class:`~auto_trade.strategies.evaluator.StrategyEvaluator` reads
    one reason per detector off this trace.

    FIRST reason wins: a detector's guards are sequential and the first failing guard IS the
    near-miss cause; a later note for the same detector is ignored, so a helper called after the
    decisive guard cannot overwrite it. Reasons are stable CODES (no numbers) — they are census keys.
    """

    __slots__ = ("_current", "_margins", "_reasons")

    def __init__(self) -> None:
        self._current: Optional[str] = None
        self._reasons: dict[str, str] = {}
        #: detector_id -> the FIRST reason's threshold margin (only when that guard stated one).
        self._margins: dict[str, float] = {}

    def begin(self, detector_id: str) -> None:
        if not isinstance(detector_id, str) or not detector_id.strip():
            raise ValueError("detector_id must be a non-empty string")
        self._current = detector_id

    def end(self) -> None:
        self._current = None

    def note(self, reason: str, *, margin: float | None = None) -> None:
        """Record ``reason`` for the detector currently being evaluated (no-op outside a scope).

        ``margin`` rides with the FIRST reason only (a later guard's margin belongs to a guard that
        did not decide the frame) and must be a finite number — a guard that cannot compute its
        ratio passes ``None``, never NaN/inf (a contract error, raised, not stored).
        """
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("abstention reason must be a non-empty string")
        if margin is not None and (
            isinstance(margin, bool) or not isinstance(margin, (int, float)) or not math.isfinite(margin)
        ):
            raise ValueError("abstention margin must be a finite number or None")
        if self._current is None or self._current in self._reasons:
            return
        self._reasons[self._current] = reason.strip()
        if margin is not None:
            self._margins[self._current] = float(margin)

    def reason_for(self, detector_id: str) -> Optional[str]:
        return self._reasons.get(detector_id)

    def margin_for(self, detector_id: str) -> float | None:
        return self._margins.get(detector_id)

    def reasons(self) -> dict[str, str]:
        return dict(self._reasons)

    def margins(self) -> dict[str, float]:
        return dict(self._margins)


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
    #: Near-miss recorder the evaluator attaches for one frame (``dataclasses.replace``); ``None``
    #: for every direct construction — the primitives then record nothing (additive contract).
    trace: Optional[DetectionTrace] = None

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


__all__ = [
    "UNINSTRUMENTED_ABSTENTION",
    "DetectionContext",
    "DetectionTrace",
    "Detector",
    "DetectorConfigurationError",
]
