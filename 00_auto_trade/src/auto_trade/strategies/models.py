"""Immutable strategy evidence and opinion contracts."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, is_dataclass
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from auto_trade.structure.models import LevelRole


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _unit(value: float, name: str) -> None:
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{name} must be in [0, 1]")


class Side(str, Enum):
    LONG = "long"
    SHORT = "short"


class EvidenceGroup(str, Enum):
    STRUCTURE = "structure"
    VOLUME_FLOW = "volume_flow"
    TREND_MOMENTUM = "trend_momentum"
    POSITIONING_SENTIMENT = "positioning_sentiment"
    CROSS_ASSET_MACRO = "cross_asset_macro"
    EXECUTION_LIQUIDITY = "execution_liquidity"


class OpinionDisposition(str, Enum):
    CANDIDATE = "candidate"
    ABSTAIN = "abstain"


class AnchorKind(str, Enum):
    FVG = "fvg"
    TRENDLINE = "trendline"
    PATTERN_NECKLINE = "pattern_neckline"
    BAND = "band"
    BOOK_GAP = "book_gap"
    WAVE = "wave"
    SESSION_RANGE = "session_range"
    CHANNEL = "channel"
    PRIOR_STOP = "prior_stop"
    EVENT_REFERENCE = "event_reference"
    GEX = "gex"
    MAX_PAIN = "max_pain"
    NAKED_POC = "naked_poc"
    BOLLINGER_ENVELOPE = "bollinger_envelope"
    REJECTION_BODY = "rejection_body"
    IMPULSE_ORIGIN = "impulse_origin"
    # Band span is weapon-owned, not fixed by the kind: BM1/BM2/A5 anchor the full
    # impulse leg (origin/break edge -> trigger close), BM3 anchors only the upper half
    # of the flip leg. The producing anchor's ``source`` field is the SSOT for the
    # truncation rule — shared downstream consumers must not infer a leg length from the
    # kind alone.
    IMPULSE_LEG = "impulse_leg"
    MEASURED_MOVE = "measured_move"

    @classmethod
    def _missing_(cls, value):
        if not isinstance(value, str):
            return None
        if value != value.strip() or not re.fullmatch(r"[a-z][a-z0-9_]*", value):
            raise ValueError("anchor kind must be a normalized lower snake-case value")
        member = str.__new__(cls, value)
        member._name_ = None
        member._value_ = value
        cls._value2member_map_[value] = member
        return member


@dataclass(frozen=True)
class AnchorBand:
    low: float
    mid: float
    high: float

    def __post_init__(self) -> None:
        values = (self.low, self.mid, self.high)
        if any(not math.isfinite(value) or value <= 0 for value in values):
            raise ValueError("anchor band prices must be finite and positive")
        if not self.low <= self.mid <= self.high:
            raise ValueError("anchor band must satisfy low <= mid <= high")


@dataclass(frozen=True)
class MicroAnchor:
    anchor_id: str
    kind: AnchorKind
    symbol: str
    role: LevelRole
    band: AnchorBand
    owner_strategy_id: str
    frame_id: str
    source: str
    observed_at: datetime
    confirmed_at: datetime
    expires_at: datetime
    geometry_payload: Optional[object] = None

    def __post_init__(self) -> None:
        for name in ("anchor_id", "owner_strategy_id", "frame_id", "source"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if not isinstance(self.kind, AnchorKind):
            try:
                object.__setattr__(self, "kind", AnchorKind(self.kind))
            except (TypeError, ValueError):
                raise ValueError("micro anchor kind must be a normalized AnchorKind") from None
        if not isinstance(self.role, LevelRole):
            raise ValueError("micro anchor role must be LevelRole")
        if not isinstance(self.band, AnchorBand):
            raise ValueError("micro anchor band must be AnchorBand")
        for name in ("observed_at", "confirmed_at", "expires_at"):
            _aware(getattr(self, name), name)
        if self.confirmed_at < self.observed_at:
            raise ValueError("confirmed_at cannot precede observed_at")
        if self.expires_at < self.confirmed_at:
            raise ValueError("expires_at cannot precede confirmed_at")
        payload = self.geometry_payload
        if payload is not None:
            params = getattr(payload, "__dataclass_params__", None)
            if not is_dataclass(payload) or isinstance(payload, type) or not getattr(
                params, "frozen", False
            ):
                raise ValueError("geometry payload must be a frozen typed dataclass")


@dataclass(frozen=True)
class SignalDetection:
    detector_id: str
    strategy_id: str
    symbol: str
    side: Side
    evidence_group: EvidenceGroup
    strength: float
    reliability: float
    observed_at: datetime
    expires_at: datetime
    frame_id: str
    facts: Mapping[str, object]
    reason: str
    disqualifiers: Tuple[str, ...] = ()
    anchor_hints: Tuple[str, ...] = ()
    micro_anchors: Tuple[MicroAnchor, ...] = ()
    invalidation_hint: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "detector_id", _text(self.detector_id, "detector_id"))
        object.__setattr__(self, "strategy_id", _text(self.strategy_id, "strategy_id"))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(self, "frame_id", _text(self.frame_id, "frame_id"))
        object.__setattr__(self, "reason", _text(self.reason, "reason"))
        _unit(self.strength, "strength")
        _unit(self.reliability, "reliability")
        _aware(self.observed_at, "observed_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at < self.observed_at:
            raise ValueError("expires_at cannot precede observed_at")
        disqualifiers = tuple(_text(value, "disqualifier") for value in self.disqualifiers)
        anchors = tuple(_text(value, "anchor_hint") for value in self.anchor_hints)
        if len(set(anchors)) != len(anchors):
            raise ValueError("anchor_hints must be unique")
        micro_anchors = tuple(self.micro_anchors)
        if len({item.anchor_id for item in micro_anchors}) != len(micro_anchors):
            raise ValueError("micro anchor ids must be unique")
        for anchor in micro_anchors:
            if not isinstance(anchor, MicroAnchor):
                raise ValueError("micro_anchors must contain MicroAnchor")
            if anchor.owner_strategy_id != self.strategy_id:
                raise ValueError("micro anchor owner differs from detection strategy")
            if anchor.symbol != self.symbol or anchor.frame_id != self.frame_id:
                raise ValueError("micro anchor context differs from detection")
            if anchor.confirmed_at > self.observed_at:
                raise ValueError("micro anchor confirmation is later than detection")
        if self.invalidation_hint is not None:
            object.__setattr__(
                self,
                "invalidation_hint",
                _text(self.invalidation_hint, "invalidation_hint"),
            )
        object.__setattr__(self, "facts", MappingProxyType(dict(self.facts)))
        object.__setattr__(self, "disqualifiers", disqualifiers)
        object.__setattr__(self, "anchor_hints", anchors)
        object.__setattr__(self, "micro_anchors", micro_anchors)


@dataclass(frozen=True)
class StrategyOpinion:
    opinion_id: str
    strategy_id: str
    blueprint_id: str
    frame_id: str
    symbol: str
    side: Side
    style: str
    situation_hint: str
    detections: Tuple[SignalDetection, ...]
    group_scores: Mapping[EvidenceGroup, float]
    anchor_hints: Tuple[str, ...]
    invalidation_intent: str
    reason: str
    disqualifiers: Tuple[str, ...]
    disposition: OpinionDisposition
    micro_anchors: Tuple[MicroAnchor, ...] = ()
    #: detector_id -> the FIRST guard that stopped it this frame (``DetectionTrace``), for every
    #: registered detector that returned no detection; ``uninstrumented`` when it stated none.
    #: Census evidence only — not part of the opinion identity or of any decision.
    detector_abstentions: Mapping[str, str] = field(default_factory=dict)
    #: detector_id -> that guard's dimensionless distance from its dial (``measured / threshold``,
    #: inverted for a max-side guard; 1.0 = the edge), for the subset of abstaining detectors whose
    #: FIRST guard compared a value against a threshold. Sparse by construction — a pattern-premise
    #: guard ("no gap in lookback") has no dial and states none. Census evidence on a channel of its
    #: own, outside the opinion identity, exactly like ``detector_abstentions``.
    detector_abstention_margins: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in (
            "opinion_id",
            "strategy_id",
            "blueprint_id",
            "frame_id",
            "style",
            "situation_hint",
            "invalidation_intent",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        detections = tuple(self.detections)
        if self.disposition is OpinionDisposition.CANDIDATE and not detections:
            raise ValueError("candidate opinion requires at least one detection")
        for detection in detections:
            if detection.strategy_id != self.strategy_id:
                raise ValueError("detection strategy differs from opinion strategy")
            if detection.symbol != self.symbol:
                raise ValueError("detection symbol differs from opinion symbol")
            if detection.side is not self.side:
                raise ValueError("detection side differs from opinion side")
            if detection.frame_id != self.frame_id:
                raise ValueError("detection frame differs from opinion frame")

        scores = dict(self.group_scores)
        for group, score in scores.items():
            if not isinstance(group, EvidenceGroup):
                raise ValueError("group_scores keys must be EvidenceGroup")
            _unit(score, f"group score {group.value}")
        anchors = tuple(_text(value, "anchor_hint") for value in self.anchor_hints)
        if len(set(anchors)) != len(anchors):
            raise ValueError("anchor_hints must be unique")
        disqualifiers = tuple(_text(value, "disqualifier") for value in self.disqualifiers)
        micro_anchors = tuple(self.micro_anchors)
        if len({anchor.anchor_id for anchor in micro_anchors}) != len(micro_anchors):
            raise ValueError("opinion micro anchor ids must be unique")
        detected_micro = {}
        for detection in detections:
            for anchor in detection.micro_anchors:
                existing = detected_micro.get(anchor.anchor_id)
                if existing is not None and existing != anchor:
                    raise ValueError("detections contain conflicting micro anchor ids")
                detected_micro[anchor.anchor_id] = anchor
        if {anchor.anchor_id: anchor for anchor in micro_anchors} != detected_micro:
            raise ValueError("opinion micro anchors differ from detection evidence")
        reason = self.reason.strip()
        if self.disposition is OpinionDisposition.ABSTAIN and not (reason or disqualifiers):
            raise ValueError("abstain opinion requires a reason or disqualifier")
        if self.disposition is OpinionDisposition.CANDIDATE:
            reason = _text(reason, "reason")

        abstentions = {
            _text(detector_id, "detector_abstention detector_id"): _text(
                abstention, "detector_abstention reason"
            )
            for detector_id, abstention in dict(self.detector_abstentions).items()
        }
        detected = {detection.detector_id for detection in detections}
        if detected & set(abstentions):
            raise ValueError("a detector cannot both detect and abstain on one frame")

        margins = {}
        for detector_id, margin in dict(self.detector_abstention_margins).items():
            key = _text(detector_id, "detector_abstention_margin detector_id")
            # A margin describes the guard that STOPPED a detector, so it is meaningless without the
            # reason it belongs to — a margin for a detector that did not abstain (or that is not on
            # this opinion's roster reading at all) is a producer fault, not a silent extra.
            if key not in abstentions:
                raise ValueError(
                    "detector_abstention_margins may only cover abstaining detectors"
                )
            numeric = (
                float(margin)
                if isinstance(margin, (int, float)) and not isinstance(margin, bool)
                else None
            )
            if numeric is None or not math.isfinite(numeric):
                raise ValueError(
                    "detector_abstention_margins values must be a finite number"
                )
            margins[key] = numeric

        object.__setattr__(self, "detections", detections)
        object.__setattr__(self, "group_scores", MappingProxyType(scores))
        object.__setattr__(self, "anchor_hints", anchors)
        object.__setattr__(self, "disqualifiers", disqualifiers)
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "micro_anchors", micro_anchors)
        object.__setattr__(self, "detector_abstentions", MappingProxyType(abstentions))
        object.__setattr__(
            self, "detector_abstention_margins", MappingProxyType(margins)
        )


__all__ = [
    "AnchorBand",
    "AnchorKind",
    "EvidenceGroup",
    "MicroAnchor",
    "OpinionDisposition",
    "Side",
    "SignalDetection",
    "StrategyOpinion",
]
