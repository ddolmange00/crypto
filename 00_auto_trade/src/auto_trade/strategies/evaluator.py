"""Roster-bound detector execution and explicit side-wise opinions."""

from __future__ import annotations

from dataclasses import replace
from types import MappingProxyType
from typing import Mapping, Tuple

from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import (
    UNINSTRUMENTED_ABSTENTION,
    DetectionContext,
    DetectionTrace,
    Detector,
    DetectorConfigurationError,
)
from auto_trade.strategies.models import Side, SignalDetection, StrategyOpinion
from auto_trade.strategies.requirements import requirement_disqualifiers


#: 무기 다이얼이 detector 의 런타임 도메인 밖일 때(예: 하한이 배타인데 그 값을 줬을 때) 이
#: 셀이 남기는 typed reason 의 접두사. 문자열 SSOT 는 **생산자인 이 모듈**이다 —
#: ``learn/scan_disposition`` 의 분류표와 리플레이 드라이버의 오설정 게이트가 이 이름을 읽는다
#: (세 곳이 각자 리터럴을 들면 하나만 고쳐도 조용히 어긋난다).
DETECTOR_CONFIGURATION_ERROR_PREFIX = "detector_configuration_error:"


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
        # PASSIVE_OBSERVE 는 여기서 ACTIVE 와 **구분되지 않는다**: 탐지·의견·원장 셀을 그대로
        # 생산한다(관측이 이 상태의 존재 이유다). 차단은 04 경계 한 곳에서만 일어난다
        # (``scenario/materializer.py`` — ``StrategyState.may_materialize``). 여기서 빈 튜플을
        # 돌려주면 그 무기의 셀이 분모에서 사라져 강등 = 표본 소실이 되어버린다(C8).
        if not spec.state.runs_detectors:
            return ()
        requirement_failures = requirement_disqualifiers(context)
        # A declared observation requirement failed -> the whole roster is skipped (fail-closed: a
        # detector's input dependency is not declared anywhere, so this module cannot know WHICH
        # detectors the failed requirement actually feeds, and running them on unvalidated inputs
        # would be a guess). The cell therefore gathered NO evidence, which
        # ``combine_detections(evidence_gathered=False)`` records honestly instead of inventing
        # "missing evidence" / "no usable detection" verdicts about detectors that never ran.
        evidence_gathered = not requirement_failures
        detections = []
        detector_failures = []
        # Near-miss trace (2026-09-06): one recorder for the frame, scoped per detector, so a
        # detector that returns ``None`` leaves the name of the guard that stopped it (or the honest
        # ``uninstrumented``). ``replace`` hands the detectors a context that carries the trace; the
        # caller's context is untouched (frozen, shared across weapons).
        trace = DetectionTrace()
        traced = replace(context, trace=trace)
        abstentions: dict[str, str] = {}
        # Threshold margin (2026-09-07): the same trace carries "how far from the dial" for the
        # guards that compare a measured value against one. A separate channel so the reason stays a
        # bare census code — and sparse by construction: only threshold guards state a margin.
        margins: dict[str, float] = {}
        for detector_id in (() if requirement_failures else spec.detector_ids):
            try:
                detector = self._detectors[detector_id]
            except KeyError:
                raise KeyError(f"registered strategy detector is unavailable: {detector_id}") from None
            if detector.strategy_id != spec.strategy_id:
                raise ValueError("detector owner differs from strategy owner")
            trace.begin(detector.detector_id)
            try:
                detection = detector.evaluate(traced)
            except DetectorConfigurationError:
                detector_failures.append(
                    f"{DETECTOR_CONFIGURATION_ERROR_PREFIX}{detector.detector_id}"
                )
                continue
            finally:
                trace.end()
            if detection is None:
                abstentions[detector.detector_id] = (
                    trace.reason_for(detector.detector_id) or UNINSTRUMENTED_ABSTENTION
                )
                margin = trace.margin_for(detector.detector_id)
                if margin is not None:
                    margins[detector.detector_id] = margin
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
                    evidence_gathered=evidence_gathered,
                    detector_abstentions=abstentions,
                    detector_abstention_margins=margins,
                )
            )
        return tuple(opinions)


__all__ = ["DETECTOR_CONFIGURATION_ERROR_PREFIX", "StrategyEvaluator"]
