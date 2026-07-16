"""Roster-bound detector execution and explicit side-wise opinions."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping, Tuple

from auto_trade.strategy.confluence import combine_detections
from auto_trade.strategy.detector import (
    DetectionContext,
    Detector,
    DetectorConfigurationError,
)
from auto_trade.strategy.models import Side, SignalDetection, StrategyOpinion
from auto_trade.strategy.requirements import requirement_disqualifiers
from auto_trade.strategy.spec import StrategyState


class StrategyEvaluator:
    def __init__(self, detectors: Mapping[str, Detector]) -> None:
        copied = dict(detectors)
        if any(not detector_id.strip() for detector_id in copied):
            raise ValueError("detector registry ids must be non-empty")
        for detector_id, detector in copied.items():
            if detector.detector_id != detector_id:
                raise ValueError("detector registry key differs from detector id")
        self._detectors = MappingProxyType(copied)

    def evaluate(
        self,
        context: DetectionContext,
        *,
        situation_hint: str,
    ) -> Tuple[StrategyOpinion, ...]:
        spec = context.strategy
        if spec.state is not StrategyState.ACTIVE:
            return ()
        requirement_failures = requirement_disqualifiers(context)
        detections = []
        detector_failures = []
        for detector_id in (() if requirement_failures else spec.detector_ids):
            try:
                detector = self._detectors[detector_id]
            except KeyError:
                raise KeyError(f"registered strategy detector is unavailable: {detector_id}") from None
            if detector.strategy_id != spec.strategy_id:
                raise ValueError("detector owner differs from strategy owner")
            try:
                detection = detector.evaluate(context)
            except DetectorConfigurationError:
                detector_failures.append(
                    f"detector_configuration_error:{detector.detector_id}"
                )
                continue
            if detection is None:
                continue
            if not isinstance(detection, SignalDetection):
                raise TypeError("detector must return SignalDetection or None")
            detections.append(detection)

        opinions = []
        for side in (Side.LONG, Side.SHORT):
            side_failures = list(requirement_failures) + detector_failures
            if side not in spec.supported_sides:
                side_failures.append("unsupported_side")
            opinions.append(
                combine_detections(
                    spec,
                    (item for item in detections if item.side is side),
                    side=side,
                    symbol=context.snapshot.symbol,
                    frame_id=context.snapshot.frame_id,
                    evaluated_at=context.evaluated_at,
                    situation_hint=situation_hint,
                    external_disqualifiers=tuple(side_failures),
                )
            )
        return tuple(opinions)


__all__ = ["StrategyEvaluator"]
