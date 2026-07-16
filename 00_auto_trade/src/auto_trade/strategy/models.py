"""Immutable strategy evidence and opinion contracts."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from auto_trade.levels.models import LevelRole
from auto_trade.observe.models import Timeframe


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


class OpinionGrade(str, Enum):
    S = "S"
    A = "A"
    B = "B"
    C = "C"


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
    IMPULSE_LEG = "impulse_leg"
    MEASURED_MOVE = "measured_move"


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
class TrendlineGeometry:
    timeframe: Timeframe
    slope_log_per_bar: float
    intercept_log: float
    fit_bars: int
    projected_bar_index: int
    touch_count: int
    tolerance_price: float
    atr_at_confirmation: float
    swing_width: int
    minimum_touches: int
    slope_steps: int
    fit_tolerance_atr: float

    def __post_init__(self) -> None:
        if not isinstance(self.timeframe, Timeframe):
            raise ValueError("trendline timeframe must be a Timeframe")
        for name in ("slope_log_per_bar", "intercept_log"):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"trendline {name} must be finite")
        for name in (
            "fit_bars",
            "projected_bar_index",
            "touch_count",
            "swing_width",
            "minimum_touches",
            "slope_steps",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"trendline {name} must be an integer")
        if self.fit_bars < 2:
            raise ValueError("trendline fit_bars must be at least two")
        if self.projected_bar_index < self.fit_bars:
            raise ValueError("trendline projection cannot precede the fitted window")
        if self.touch_count < 2:
            raise ValueError("trendline touch_count must be at least two")
        if self.swing_width < 1 or self.minimum_touches < 2:
            raise ValueError("trendline pivot and touch configuration is invalid")
        if self.slope_steps < 1 or self.slope_steps % 2 == 0:
            raise ValueError("trendline slope_steps must be positive and odd")
        for name in ("tolerance_price", "atr_at_confirmation"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"trendline {name} must be finite and positive")
        if not math.isfinite(self.fit_tolerance_atr) or self.fit_tolerance_atr <= 0:
            raise ValueError("trendline fit_tolerance_atr must be finite and positive")
        projected = self.value_at(self.projected_bar_index)
        if not math.isfinite(projected) or projected <= 0:
            raise ValueError("trendline projected value must be finite and positive")

    def value_at(self, bar_index: int) -> float:
        if isinstance(bar_index, bool) or not isinstance(bar_index, int) or bar_index < 0:
            raise ValueError("trendline bar_index must be a non-negative integer")
        try:
            return math.exp(self.slope_log_per_bar * bar_index + self.intercept_log)
        except OverflowError:
            return math.inf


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
    trendline_geometry: Optional[TrendlineGeometry] = None

    def __post_init__(self) -> None:
        for name in ("anchor_id", "owner_strategy_id", "frame_id", "source"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if not isinstance(self.kind, AnchorKind):
            raise ValueError("micro anchor kind must be AnchorKind")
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
        if self.kind is AnchorKind.TRENDLINE:
            geometry = self.trendline_geometry
            if not isinstance(geometry, TrendlineGeometry):
                raise ValueError("trendline anchor requires trendline geometry")
            projected = geometry.value_at(geometry.projected_bar_index)
            if not math.isclose(self.band.mid, projected, rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError("trendline anchor band midpoint differs from projected value")
            if self.band.low > projected or self.band.high < projected:
                raise ValueError("trendline anchor band excludes projected value")
        elif self.trendline_geometry is not None:
            raise ValueError("non-trendline anchor cannot carry trendline geometry")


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
    evidence_breadth_eff: float
    confluence_score: float
    grade: OpinionGrade
    anchor_hints: Tuple[str, ...]
    invalidation_intent: str
    reason: str
    disqualifiers: Tuple[str, ...]
    disposition: OpinionDisposition
    micro_anchors: Tuple[MicroAnchor, ...] = ()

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
        _unit(self.confluence_score, "confluence_score")
        if (
            not math.isfinite(self.evidence_breadth_eff)
            or not 0 <= self.evidence_breadth_eff <= len(EvidenceGroup)
        ):
            raise ValueError("evidence_breadth_eff is outside the evidence-group range")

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

        object.__setattr__(self, "detections", detections)
        object.__setattr__(self, "group_scores", MappingProxyType(scores))
        object.__setattr__(self, "anchor_hints", anchors)
        object.__setattr__(self, "disqualifiers", disqualifiers)
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "micro_anchors", micro_anchors)


__all__ = [
    "AnchorBand",
    "AnchorKind",
    "EvidenceGroup",
    "MicroAnchor",
    "OpinionDisposition",
    "OpinionGrade",
    "Side",
    "SignalDetection",
    "StrategyOpinion",
    "TrendlineGeometry",
]
