from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

import pytest

from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import (
    EvidenceGroup,
    OpinionDisposition,
    Side,
    SignalDetection,
)
from auto_trade.strategies.spec import StrategySpec, StrategyState
from tests.auto_trade.setup.test_materializer import NOW, _book, _snapshot


def _spec(state=StrategyState.ACTIVE):
    return StrategySpec(
        strategy_id="pilot",
        label="Pilot",
        family="pilot",
        variant="pilot_variant",
        mechanism="테스트 픽스처 — 실 무기가 아니다.",
        style="swing",
        detector_ids=("structure", "momentum"),
        blueprint_id="PILOT_V1",
        required_evidence=frozenset(
            {EvidenceGroup.STRUCTURE, EvidenceGroup.TREND_MOMENTUM}
        ),
        state=state,
        disabled_reason=(
            "fixture maintenance"
            if state is StrategyState.DISABLED_MAINTENANCE
            else ""
        ),
    )


@dataclass(frozen=True)
class FakeDetector:
    detector_id: str
    strategy_id: str
    evidence_group: EvidenceGroup
    side: Optional[Side]

    def evaluate(self, context: DetectionContext):
        if self.side is None:
            return None
        return SignalDetection(
            detector_id=self.detector_id,
            strategy_id=self.strategy_id,
            symbol=context.snapshot.symbol,
            side=self.side,
            evidence_group=self.evidence_group,
            strength=0.8,
            reliability=0.8,
            observed_at=context.evaluated_at,
            expires_at=context.evaluated_at + timedelta(minutes=5),
            frame_id=context.snapshot.frame_id,
            facts={"pilot": True},
            reason="pilot evidence",
            anchor_hints=("swing",),
            invalidation_hint="closed structure break",
        )


def test_evaluator_runs_exact_registered_detectors_and_emits_side_opinions() -> None:
    spec = _spec()
    evaluator = StrategyEvaluator(
        {
            "structure": FakeDetector(
                "structure", "pilot", EvidenceGroup.STRUCTURE, Side.LONG
            ),
            "momentum": FakeDetector(
                "momentum", "pilot", EvidenceGroup.TREND_MOMENTUM, Side.LONG
            ),
        }
    )

    opinions = evaluator.evaluate(
        DetectionContext(_snapshot(), _book(), spec, NOW),
        situation_hint="trend_pullback",
    )

    assert len(opinions) == 2
    by_side = {opinion.side: opinion for opinion in opinions}
    assert by_side[Side.LONG].disposition is OpinionDisposition.CANDIDATE
    assert by_side[Side.SHORT].disposition is OpinionDisposition.ABSTAIN
    assert tuple(item.detector_id for item in by_side[Side.LONG].detections) == (
        "momentum",
        "structure",
    )


def test_disabled_strategy_and_detector_owner_mismatch_fail_closed() -> None:
    disabled = _spec(StrategyState.DISABLED_MAINTENANCE)
    evaluator = StrategyEvaluator(
        {
            "structure": FakeDetector(
                "structure", "pilot", EvidenceGroup.STRUCTURE, Side.LONG
            ),
            "momentum": FakeDetector(
                "momentum", "pilot", EvidenceGroup.TREND_MOMENTUM, Side.LONG
            ),
        }
    )
    assert evaluator.evaluate(
        DetectionContext(_snapshot(), _book(), disabled, NOW),
        situation_hint="trend_pullback",
    ) == ()

    bad = StrategyEvaluator(
        {
            "structure": FakeDetector(
                "structure", "other", EvidenceGroup.STRUCTURE, Side.LONG
            ),
            "momentum": FakeDetector(
                "momentum", "pilot", EvidenceGroup.TREND_MOMENTUM, Side.LONG
            ),
        }
    )
    with pytest.raises(ValueError, match="owner"):
        bad.evaluate(
            DetectionContext(_snapshot(), _book(), _spec(), NOW),
            situation_hint="trend_pullback",
        )
