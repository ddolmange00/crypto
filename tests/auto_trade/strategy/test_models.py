from dataclasses import fields
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.strategy.models import (
    EvidenceGroup,
    OpinionDisposition,
    OpinionGrade,
    Side,
    SignalDetection,
    StrategyOpinion,
)


NOW = datetime(2026, 7, 16, tzinfo=timezone.utc)


def _detection(**overrides):
    values = {
        "detector_id": "pullback_structure",
        "strategy_id": "A_pullback_swing",
        "symbol": "BTCUSDT",
        "side": Side.LONG,
        "evidence_group": EvidenceGroup.STRUCTURE,
        "strength": 0.8,
        "reliability": 0.7,
        "observed_at": NOW,
        "expires_at": NOW + timedelta(minutes=5),
        "frame_id": "frame-1",
        "facts": {"level_id": "level-1"},
        "reason": "pullback accepted at structural support",
    }
    values.update(overrides)
    return SignalDetection(**values)


def _opinion(**overrides):
    values = {
        "opinion_id": "opinion-1",
        "strategy_id": "A_pullback_swing",
        "blueprint_id": "A_PULLBACK_SWING_V1",
        "frame_id": "frame-1",
        "symbol": "BTCUSDT",
        "side": Side.LONG,
        "style": "swing",
        "situation_hint": "trend_pullback",
        "detections": (_detection(),),
        "group_scores": {EvidenceGroup.STRUCTURE: 0.56},
        "evidence_breadth_eff": 1.0,
        "confluence_score": 0.56,
        "grade": OpinionGrade.B,
        "anchor_hints": ("level-1",),
        "invalidation_intent": "close below confirmed support",
        "reason": "candidate pullback",
        "disqualifiers": (),
        "disposition": OpinionDisposition.CANDIDATE,
    }
    values.update(overrides)
    return StrategyOpinion(**values)


def test_detection_is_immutable_and_normalizes_identity():
    facts = {"level_id": "level-1"}
    detection = _detection(symbol="btcusdt", facts=facts)
    facts["level_id"] = "mutated"
    assert detection.symbol == "BTCUSDT"
    assert detection.facts["level_id"] == "level-1"
    with pytest.raises(TypeError):
        detection.facts["new"] = 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"strength": -0.1},
        {"strength": 1.1},
        {"reliability": float("nan")},
        {"expires_at": NOW - timedelta(seconds=1)},
        {"detector_id": ""},
        {"reason": ""},
    ],
)
def test_detection_rejects_invalid_values(overrides):
    with pytest.raises(ValueError):
        _detection(**overrides)


def test_opinion_schema_has_no_execution_or_final_geometry_fields():
    names = {field.name for field in fields(StrategyOpinion)}
    forbidden = {
        "entry_price",
        "entry_seed",
        "stop_loss",
        "stop_seed",
        "take_profit",
        "tp_seed",
        "qty",
        "leverage",
        "order_type",
    }
    assert names.isdisjoint(forbidden)


def test_candidate_requires_detection_side_and_blueprint_consistency():
    with pytest.raises(ValueError, match="detection"):
        _opinion(detections=())
    with pytest.raises(ValueError, match="strategy"):
        _opinion(detections=(_detection(strategy_id="B_breakout_day"),))
    with pytest.raises(ValueError, match="side"):
        _opinion(detections=(_detection(side=Side.SHORT),))
    with pytest.raises(ValueError, match="blueprint"):
        _opinion(blueprint_id="")


def test_abstain_requires_reason_or_disqualifier_but_not_detection():
    opinion = _opinion(
        detections=(),
        disposition=OpinionDisposition.ABSTAIN,
        blueprint_id="A_PULLBACK_SWING_V1",
        reason="required volume-flow evidence missing",
        disqualifiers=("missing_volume_flow",),
    )
    assert opinion.disposition is OpinionDisposition.ABSTAIN

    with pytest.raises(ValueError, match="reason"):
        _opinion(
            detections=(),
            disposition=OpinionDisposition.ABSTAIN,
            reason="",
            disqualifiers=(),
        )

