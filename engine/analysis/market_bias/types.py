"""Shared market-bias dataclasses."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Optional, Tuple


@dataclass(frozen=True)
class BiasComponentResult:
    name: str
    score: int = 0
    confidence: str = "low"
    stand_down: bool = False
    reasons: Tuple[str, ...] = ()
    components: Optional[Mapping[str, int]] = None

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["components"] = dict(self.components or {})
        return payload


@dataclass(frozen=True)
class MarketBiasReport:
    preferred_side: str
    posture: str
    score: int
    confidence: str
    block_long: bool
    block_short: bool
    reasons: Tuple[str, ...]
    components: Mapping[str, int]
    component_reports: Tuple[BiasComponentResult, ...] = ()

    def to_dict(self) -> dict:
        return {
            "preferred_side": self.preferred_side,
            "posture": self.posture,
            "score": self.score,
            "confidence": self.confidence,
            "block_long": self.block_long,
            "block_short": self.block_short,
            "reasons": list(self.reasons),
            "components": dict(self.components),
            "component_reports": [
                component.to_dict() for component in self.component_reports
            ],
        }
