"""Correlation-aware evidence grouping and explicit abstention."""

from __future__ import annotations

import hashlib
import json
import math
from enum import Enum
from collections.abc import Mapping
from datetime import datetime
from typing import Dict, Iterable, Tuple

from auto_trade.strategy.models import (
    EvidenceGroup,
    OpinionDisposition,
    OpinionGrade,
    Side,
    SignalDetection,
    StrategyOpinion,
)
from auto_trade.strategy.spec import StrategySpec


def _grade(score: float) -> OpinionGrade:
    if score >= 0.85:
        return OpinionGrade.S
    if score >= 0.70:
        return OpinionGrade.A
    if score >= 0.45:
        return OpinionGrade.B
    return OpinionGrade.C


def _group_scores(detections: Iterable[SignalDetection]) -> Dict[EvidenceGroup, float]:
    scores: Dict[EvidenceGroup, float] = {}
    for detection in detections:
        score = detection.strength * detection.reliability
        scores[detection.evidence_group] = max(scores.get(detection.evidence_group, 0.0), score)
    return scores


def _breadth(scores: Dict[EvidenceGroup, float]) -> float:
    values = [value for value in scores.values() if value > 0]
    if not values:
        return 0.0
    denominator = sum(value * value for value in values)
    return (sum(values) ** 2) / denominator if denominator > 0 else 0.0


def _confluence(scores: Dict[EvidenceGroup, float]) -> float:
    remaining = 1.0
    for group in sorted(scores, key=lambda item: item.value):
        remaining *= 1.0 - scores[group]
    return max(0.0, min(1.0, 1.0 - remaining))


def _opinion_id(
    spec: StrategySpec,
    frame_id: str,
    side: Side,
    detections: Tuple[SignalDetection, ...],
    disposition: OpinionDisposition,
    disqualifiers: Tuple[str, ...],
) -> str:
    evidence_parts = []
    for item in detections:
        level_anchors = ",".join(sorted(item.anchor_hints))
        micro_anchors = ",".join(
            f"{anchor.anchor_id}:{anchor.kind.value}:{anchor.band.low:.12g}:"
            f"{anchor.band.mid:.12g}:{anchor.band.high:.12g}:"
            f"{anchor.role.value}:{anchor.owner_strategy_id}:{anchor.frame_id}:"
            f"{anchor.source}:{anchor.observed_at.isoformat()}:"
            f"{anchor.confirmed_at.isoformat()}:{anchor.expires_at.isoformat()}:"
            f"{_trendline_identity(anchor)}"
            for anchor in sorted(item.micro_anchors, key=lambda value: value.anchor_id)
        )
        evidence_parts.append(
            f"{item.detector_id}:{item.strength:.12g}:{item.reliability:.12g}:"
            f"{level_anchors}:{micro_anchors}:"
            f"{_canonical_json(item.facts)}:{item.invalidation_hint or ''}:"
            f"{item.observed_at.isoformat()}:{item.expires_at.isoformat()}"
        )
    evidence = "|".join(evidence_parts)
    exclusions = "|".join(sorted(disqualifiers))
    payload = (
        f"{spec.strategy_id}|{spec.blueprint_id}|{frame_id}|{side.value}|"
        f"{disposition.value}|{evidence}|{exclusions}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _trendline_identity(anchor) -> str:
    geometry = anchor.trendline_geometry
    if geometry is None:
        return ""
    return (
        f"{geometry.timeframe.value}:{geometry.slope_log_per_bar:.17g}:"
        f"{geometry.intercept_log:.17g}:{geometry.fit_bars}:"
        f"{geometry.projected_bar_index}:{geometry.touch_count}:"
        f"{geometry.tolerance_price:.17g}:{geometry.atr_at_confirmation:.17g}:"
        f"{geometry.swing_width}:{geometry.minimum_touches}:{geometry.slope_steps}:"
        f"{geometry.fit_tolerance_atr:.17g}"
    )


def _canonical_json(value) -> str:
    def normalize(item):
        if item is None or isinstance(item, (str, bool, int)):
            return item
        if isinstance(item, float):
            if not math.isfinite(item):
                raise ValueError("detection facts must contain finite numbers")
            return item
        if isinstance(item, Enum):
            return normalize(item.value)
        if isinstance(item, Mapping):
            normalized = {}
            for key, nested in item.items():
                if not isinstance(key, str) or not key.strip():
                    raise ValueError("detection fact keys must be non-empty strings")
                normalized[key] = normalize(nested)
            return normalized
        if isinstance(item, (tuple, list)):
            return [normalize(nested) for nested in item]
        raise ValueError("detection facts contain an unsupported value")

    return json.dumps(normalize(value), sort_keys=True, separators=(",", ":"))


def combine_detections(
    spec: StrategySpec,
    detections: Iterable[SignalDetection],
    *,
    side: Side,
    symbol: str,
    frame_id: str,
    evaluated_at: datetime,
    situation_hint: str,
    external_disqualifiers: Iterable[str] = (),
) -> StrategyOpinion:
    if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
        raise ValueError("evaluated_at must be timezone-aware")
    ordered = tuple(sorted(detections, key=lambda item: item.detector_id))
    allowed_detectors = frozenset(spec.detector_ids)
    for detection in ordered:
        if detection.detector_id not in allowed_detectors:
            raise ValueError(f"detector is not registered for strategy: {detection.detector_id}")
        if detection.strategy_id != spec.strategy_id:
            raise ValueError("detection strategy differs from StrategySpec")
        if detection.symbol != symbol.strip().upper() or detection.frame_id != frame_id:
            raise ValueError("detection context differs from requested opinion context")

    side_conflict = any(detection.side is not side for detection in ordered)
    stale = any(detection.expires_at < evaluated_at for detection in ordered)
    usable = tuple(
        detection
        for detection in ordered
        if detection.side is side and detection.expires_at >= evaluated_at
    )
    scores = _group_scores(usable)
    missing = spec.required_evidence - frozenset(scores)
    disqualifiers = list(external_disqualifiers)
    if side_conflict:
        disqualifiers.append("side_conflict")
    if stale:
        disqualifiers.append("stale_detection")
    if any(
        anchor.expires_at < evaluated_at
        for detection in usable
        for anchor in detection.micro_anchors
    ):
        disqualifiers.append("stale_micro_anchor")
    if missing:
        disqualifiers.append("missing_required_evidence")
    if not usable:
        disqualifiers.append("no_usable_detection")

    disposition = (
        OpinionDisposition.ABSTAIN if disqualifiers else OpinionDisposition.CANDIDATE
    )
    opinion_detections = () if side_conflict else usable
    anchors = tuple(sorted({anchor for item in usable for anchor in item.anchor_hints}))
    micro_by_id = {}
    for detection in usable:
        for anchor in detection.micro_anchors:
            existing = micro_by_id.get(anchor.anchor_id)
            if existing is not None and existing != anchor:
                raise ValueError("conflicting micro anchor identity")
            micro_by_id[anchor.anchor_id] = anchor
    micro_anchors = tuple(micro_by_id[key] for key in sorted(micro_by_id))
    invalidation_hints = tuple(
        sorted({item.invalidation_hint for item in usable if item.invalidation_hint})
    )
    invalidation_intent = (
        "; ".join(invalidation_hints)
        if invalidation_hints
        else "strategy evidence no longer holds"
    )
    score = _confluence(scores)
    reason = (
        "strategy evidence candidate"
        if disposition is OpinionDisposition.CANDIDATE
        else ",".join(disqualifiers)
    )
    return StrategyOpinion(
        opinion_id=_opinion_id(
            spec,
            frame_id,
            side,
            opinion_detections,
            disposition,
            tuple(disqualifiers),
        ),
        strategy_id=spec.strategy_id,
        blueprint_id=spec.blueprint_id,
        frame_id=frame_id,
        symbol=symbol,
        side=side,
        style=spec.style,
        situation_hint=situation_hint,
        detections=opinion_detections,
        group_scores=scores,
        evidence_breadth_eff=_breadth(scores),
        confluence_score=score,
        grade=_grade(score),
        anchor_hints=anchors,
        invalidation_intent=invalidation_intent,
        reason=reason,
        disqualifiers=tuple(disqualifiers),
        disposition=disposition,
        micro_anchors=micro_anchors,
    )


__all__ = ["combine_detections"]
