"""Evidence grouping and explicit abstention without sizing authority."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import fields, is_dataclass
from enum import Enum
from collections.abc import Mapping
from datetime import datetime
from typing import Dict, Iterable, Tuple

from auto_trade.strategies.models import (
    EvidenceGroup,
    OpinionDisposition,
    Side,
    SignalDetection,
    StrategyOpinion,
)
from auto_trade.strategies.spec import StrategySpec


def _group_scores(detections: Iterable[SignalDetection]) -> Dict[EvidenceGroup, float]:
    scores: Dict[EvidenceGroup, float] = {}
    for detection in detections:
        score = detection.strength * detection.reliability
        scores[detection.evidence_group] = max(scores.get(detection.evidence_group, 0.0), score)
    return scores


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
            f"{_geometry_identity(anchor)}"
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
    organ_contract = _canonical_json(
        tuple(
            {
                "organ": requirement.organ.value,
                "timeframe": requirement.timeframe.value,
                "members": sorted(requirement.resolved_members(spec.parameters)),
                "formula_version": requirement.formula_version,
                "cutoff_policy": requirement.cutoff_policy.value,
            }
            for requirement in sorted(
                spec.organ_requirements,
                key=lambda item: (
                    item.organ.value,
                    item.timeframe.value,
                    item.cutoff_policy.value,
                ),
            )
        )
    )
    payload = (
        f"{spec.strategy_id}|{spec.blueprint_id}|{frame_id}|{side.value}|"
        f"{disposition.value}|{evidence}|{exclusions}|{organ_contract}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _geometry_identity(anchor) -> str:
    payload = anchor.geometry_payload
    return "" if payload is None else _canonical_json(payload)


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
        if isinstance(item, datetime):
            if item.tzinfo is None or item.utcoffset() is None:
                raise ValueError("geometry payload datetime must be timezone-aware")
            return item.isoformat()
        if is_dataclass(item) and not isinstance(item, type):
            return {
                "__type__": f"{type(item).__module__}.{type(item).__qualname__}",
                **{field.name: normalize(getattr(item, field.name)) for field in fields(item)},
            }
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
    evidence_gathered: bool = True,
    detector_abstentions: Mapping[str, str] | None = None,
    detector_abstention_margins: Mapping[str, float] | None = None,
) -> StrategyOpinion:
    """Group this side's detections into one opinion, or say exactly why it abstains.

    ``evidence_gathered=False`` means the caller SKIPPED the detector roster for this frame
    (``strategy/evaluator.py`` does that when a declared observation requirement failed), so no
    evidence verdict may be pronounced: ``missing_required_evidence`` and ``no_usable_detection``
    are findings about detections that were looked for and not found, and appending them to a cell
    whose detectors never ran states a measurement the bot never made. The live denominator shows
    what that costs — 91,574 of 349,638 cell-observations over 24h carried ``regime_not_allowed``
    and were nevertheless filed under ``missing_required_evidence`` (2026-09-03 read of
    ``scan_dispositions.sqlite3``), because the fabricated code sorts first. The requirement codes
    the caller passes in stay the whole reason set, so nothing is lost and the primary reason is the
    real cause. Fail-loud rather than fail-open: a skipped roster with no external disqualifier
    would leave the opinion disqualifier-free and therefore a CANDIDATE with zero detections, so it
    is refused here instead of reaching :class:`StrategyOpinion`'s own guard.
    """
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
    if not evidence_gathered and not disqualifiers:
        raise ValueError(
            "a skipped detector roster must carry the disqualifier that skipped it"
        )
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
    if evidence_gathered and missing:
        disqualifiers.append("missing_required_evidence")
    if evidence_gathered and not usable:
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
        anchor_hints=anchors,
        invalidation_intent=invalidation_intent,
        reason=reason,
        disqualifiers=tuple(disqualifiers),
        disposition=disposition,
        micro_anchors=micro_anchors,
        # Near-miss census evidence (2026-09-06): the roster's non-firing detectors and the first
        # guard that stopped each, plus (2026-09-07) that guard's distance from its dial when it had
        # one. Not identity inputs (``_opinion_id`` above is unchanged).
        detector_abstentions=dict(detector_abstentions or {}),
        detector_abstention_margins=dict(detector_abstention_margins or {}),
    )


__all__ = ["combine_detections"]
