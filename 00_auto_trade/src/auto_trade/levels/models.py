"""Immutable contracts for structural price levels."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from auto_trade.levels.naked_poc import NakedPocFact
from auto_trade.levels.round_grid import RoundLevelFact


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _non_empty(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _finite(value: float, name: str) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


class LevelRole(str, Enum):
    SUPPORT = "support"
    RESISTANCE = "resistance"
    NODE = "node"


class LevelKind(str, Enum):
    VPVR_HVN = "vpvr_hvn"
    VPVR_POC = "vpvr_poc"
    VPVR_LVN = "vpvr_lvn"
    SWING = "swing"
    SESSION = "session"
    ROUND = "round"
    AVWAP = "avwap"
    PROJECTED_LIQUIDATION = "projected_liquidation"


class LevelBookQuality(str, Enum):
    VALID = "valid"
    DEGRADED = "degraded"
    UNUSABLE = "unusable"


@dataclass(frozen=True)
class LevelProvenance:
    source: str
    timeframe: str
    observed_at: datetime
    confirmed_at: datetime
    input_frame_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", _non_empty(self.source, "source"))
        object.__setattr__(self, "timeframe", _non_empty(self.timeframe, "timeframe"))
        object.__setattr__(
            self, "input_frame_id", _non_empty(self.input_frame_id, "input_frame_id")
        )
        _aware(self.observed_at, "observed_at")
        _aware(self.confirmed_at, "confirmed_at")
        if self.confirmed_at < self.observed_at:
            raise ValueError("confirmed_at cannot precede observed_at")


@dataclass(frozen=True)
class LevelEvidence:
    volume_share: Optional[float] = None
    touch_count: Optional[int] = None
    age_bars: Optional[int] = None
    prominence_atr: Optional[float] = None
    source_families: frozenset[str] = frozenset()
    liquidation_density: Optional[float] = None

    def __post_init__(self) -> None:
        for name in ("volume_share", "liquidation_density"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or not 0 <= value <= 1):
                raise ValueError(f"{name} must be in [0, 1]")
        if self.prominence_atr is not None:
            if not math.isfinite(self.prominence_atr) or self.prominence_atr < 0:
                raise ValueError("prominence_atr must be finite and non-negative")
        for name in ("touch_count", "age_bars"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"{name} must be non-negative")
        families = frozenset(_non_empty(value, "source family") for value in self.source_families)
        object.__setattr__(self, "source_families", families)


@dataclass(frozen=True)
class Level:
    id: str
    symbol: str
    role: LevelRole
    kind: LevelKind
    lo: float
    mid: float
    hi: float
    base_strength: float
    uncertainty: float
    evidence: LevelEvidence
    provenance: Tuple[LevelProvenance, ...]
    metadata: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _non_empty(self.id, "level id"))
        object.__setattr__(self, "symbol", _non_empty(self.symbol, "symbol").upper())
        for name in ("lo", "mid", "hi", "base_strength", "uncertainty"):
            _finite(getattr(self, name), name)
        if self.lo <= 0 or not self.lo <= self.mid <= self.hi:
            raise ValueError("level geometry must satisfy 0 < lo <= mid <= hi")
        if not 0 <= self.base_strength <= 1:
            raise ValueError("base_strength must be in [0, 1]")
        if self.uncertainty < 0:
            raise ValueError("uncertainty must be non-negative")
        if self.kind is LevelKind.VPVR_LVN and self.role is not LevelRole.NODE:
            raise ValueError("LVN must use node role")
        if not self.provenance:
            raise ValueError("level provenance must be non-empty")
        object.__setattr__(self, "provenance", tuple(self.provenance))
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


@dataclass(frozen=True)
class LevelBook:
    symbol: str
    frame_id: str
    as_of: datetime
    watermark: datetime
    config_fingerprint: str
    supports: Tuple[Level, ...]
    resistances: Tuple[Level, ...]
    nodes: Tuple[Level, ...]
    quality: LevelBookQuality
    errors: Tuple[str, ...] = ()
    naked_pocs: Tuple[NakedPocFact, ...] = ()
    #: Timeframes whose window was narrower than one round trip and therefore resolved NO structure
    #: (LV-1, 2026-07-26 — ``profile.structure_abstained``). This is NOT an error: the profile built
    #: fine and answered honestly that the question is unanswerable at that horizon, so it does NOT
    #: degrade ``quality`` (a DEGRADED book stops scenario materialization system-wide). It exists so
    #: a consumer can tell "no level on that side" (a real, informative read) apart from "that horizon
    #: was never judged" (an absence of information) — the two must not both read as clear runway.
    #: Covers EVERY lineage of that timeframe, not just VPVR: the SWING producer (``levels/swing.py``)
    #: applies the identical predicate, so an abstained timeframe publishes no level of any kind.
    structure_abstained_timeframes: Tuple[str, ...] = ()
    #: Round-number grid coordinates inside the observed domain (``levels/round_grid.py``), ascending.
    #: A SEPARATE partition on purpose (same stance as ``naked_pocs``): these are arithmetic
    #: coordinates, not structural levels, and the S/R partitions are consumed kind-blind by weapon
    #: blueprints and the scenario materializer. Publishing them there would put a TP anchor on a
    #: number nobody traded. Design contract = ``01_flow_V3/02_levels/CODEX_DESIGN.md`` §50
    #: (``D02_07_QUERY_CONTEXT_ONLY``): query-time context only, no persistent major promotion.
    round_levels: Tuple[RoundLevelFact, ...] = ()

    def __post_init__(self) -> None:
        symbol = _non_empty(self.symbol, "symbol").upper()
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "frame_id", _non_empty(self.frame_id, "frame_id"))
        object.__setattr__(
            self,
            "config_fingerprint",
            _non_empty(self.config_fingerprint, "config_fingerprint"),
        )
        _aware(self.as_of, "as_of")
        _aware(self.watermark, "watermark")
        if self.as_of < self.watermark:
            raise ValueError("as_of cannot precede watermark")

        partitions = (
            ("support", LevelRole.SUPPORT, tuple(self.supports)),
            ("resistance", LevelRole.RESISTANCE, tuple(self.resistances)),
            ("node", LevelRole.NODE, tuple(self.nodes)),
        )
        seen = set()
        for name, expected_role, levels in partitions:
            object.__setattr__(self, f"{name}s" if name != "resistance" else "resistances", levels)
            for level in levels:
                if level.role is not expected_role:
                    raise ValueError(f"{name} partition contains a non-{name} level")
                if level.symbol != symbol:
                    raise ValueError("level symbol differs from book symbol")
                if level.id in seen:
                    raise ValueError("duplicate level id across book partitions")
                seen.add(level.id)
                for provenance in level.provenance:
                    if (
                        provenance.observed_at > self.watermark
                        or provenance.confirmed_at > self.watermark
                    ):
                        raise ValueError("level provenance exceeds book watermark")
        object.__setattr__(self, "errors", tuple(self.errors))
        abstained = tuple(
            _non_empty(value, "abstained timeframe") for value in self.structure_abstained_timeframes
        )
        if len(set(abstained)) != len(abstained):
            raise ValueError("duplicate abstained timeframe")
        object.__setattr__(self, "structure_abstained_timeframes", abstained)
        naked_pocs = tuple(self.naked_pocs)
        if any(not isinstance(fact, NakedPocFact) for fact in naked_pocs):
            raise ValueError("naked_pocs must contain NakedPocFact")
        if len({fact.profile_id for fact in naked_pocs}) != len(naked_pocs):
            raise ValueError("duplicate naked POC profile identity")
        for fact in naked_pocs:
            if fact.symbol != symbol or fact.source_frame_id != self.frame_id:
                raise ValueError("naked POC context differs from level book")
            if fact.source_watermark > self.watermark:
                raise ValueError("naked POC fact exceeds book watermark")
        object.__setattr__(self, "naked_pocs", naked_pocs)
        round_levels = tuple(self.round_levels)
        if any(not isinstance(fact, RoundLevelFact) for fact in round_levels):
            raise ValueError("round_levels must contain RoundLevelFact")
        prices = [fact.price for fact in round_levels]
        if len(set(prices)) != len(prices):
            raise ValueError("duplicate round level coordinate")
        # Ascending order is part of the contract, not a courtesy: every consumer of this partition
        # reads it as a price ladder (nearest above / nearest below), and an unsorted producer would
        # make those reads silently wrong instead of loudly broken.
        if prices != sorted(prices):
            raise ValueError("round_levels must be ordered by ascending price")
        object.__setattr__(self, "round_levels", round_levels)


__all__ = [
    "Level",
    "LevelBook",
    "LevelBookQuality",
    "LevelEvidence",
    "LevelKind",
    "LevelProvenance",
    "LevelRole",
]
