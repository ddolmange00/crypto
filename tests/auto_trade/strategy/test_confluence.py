from datetime import datetime, timedelta, timezone

from auto_trade.strategy.confluence import combine_detections
from auto_trade.strategy.models import (
    EvidenceGroup,
    OpinionDisposition,
    Side,
    SignalDetection,
)
from auto_trade.strategy.spec import StrategySpec, StrategyState


NOW = datetime(2026, 7, 16, tzinfo=timezone.utc)


def _spec(required=frozenset({EvidenceGroup.STRUCTURE}), detector_ids=("d1",)):
    return StrategySpec(
        strategy_id="A_pullback_swing",
        label="Trend pullback",
        family="A_trend",
        style="swing",
        detector_ids=detector_ids,
        blueprint_id="A_PULLBACK_SWING_V1",
        required_evidence=required,
        state=StrategyState.ACTIVE,
    )


def _detection(detector_id="d1", group=EvidenceGroup.STRUCTURE, side=Side.LONG, **overrides):
    values = {
        "detector_id": detector_id,
        "strategy_id": "A_pullback_swing",
        "symbol": "BTCUSDT",
        "side": side,
        "evidence_group": group,
        "strength": 0.9,
        "reliability": 0.8,
        "observed_at": NOW,
        "expires_at": NOW + timedelta(minutes=5),
        "frame_id": "frame-1",
        "facts": {},
        "reason": detector_id,
        "anchor_hints": ("level-1",),
        "invalidation_hint": "close below support",
    }
    values.update(overrides)
    return SignalDetection(**values)


def _combine(spec, detections):
    return combine_detections(
        spec,
        detections,
        side=Side.LONG,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="trend_pullback",
    )


def test_single_core_detection_can_be_candidate_without_universal_k_gate():
    opinion = _combine(_spec(), (_detection(),))
    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert opinion.evidence_breadth_eff == 1.0


def test_many_correlated_detections_in_one_group_do_not_stack_votes():
    detector_ids = tuple(f"d{i}" for i in range(5))
    spec = _spec(detector_ids=detector_ids)
    one = _combine(spec, (_detection("d0"),))
    many = _combine(
        spec,
        tuple(_detection(detector_id) for detector_id in detector_ids),
    )
    assert many.group_scores[EvidenceGroup.STRUCTURE] == one.group_scores[EvidenceGroup.STRUCTURE]
    assert many.confluence_score == one.confluence_score
    assert many.evidence_breadth_eff == 1.0


def test_distinct_groups_raise_effective_breadth_without_becoming_size_authority():
    spec = _spec(
        required=frozenset({EvidenceGroup.STRUCTURE}),
        detector_ids=("structure", "flow"),
    )
    one = _combine(spec, (_detection("structure"),))
    two = _combine(
        spec,
        (
            _detection("structure"),
            _detection("flow", EvidenceGroup.VOLUME_FLOW),
        ),
    )
    assert two.evidence_breadth_eff > one.evidence_breadth_eff
    assert two.confluence_score > one.confluence_score
    assert not hasattr(two, "risk_fraction")
    assert not hasattr(two, "leverage")


def test_missing_required_group_is_explicit_abstain():
    spec = _spec(
        required=frozenset({EvidenceGroup.STRUCTURE, EvidenceGroup.VOLUME_FLOW}),
        detector_ids=("structure", "flow"),
    )
    opinion = _combine(spec, (_detection("structure"),))
    assert opinion.disposition is OpinionDisposition.ABSTAIN
    assert "missing_required_evidence" in opinion.disqualifiers


def test_stale_or_opposing_detection_is_explicit_abstain():
    stale = _detection(expires_at=NOW - timedelta(microseconds=1), observed_at=NOW - timedelta(minutes=1))
    stale_opinion = _combine(_spec(), (stale,))
    assert stale_opinion.disposition is OpinionDisposition.ABSTAIN
    assert "stale_detection" in stale_opinion.disqualifiers

    spec = _spec(detector_ids=("long", "short"))
    conflict = _combine(
        spec,
        (_detection("long"), _detection("short", side=Side.SHORT)),
    )
    assert conflict.disposition is OpinionDisposition.ABSTAIN
    assert "side_conflict" in conflict.disqualifiers


def test_detection_order_does_not_change_opinion_identity_or_scores():
    spec = _spec(detector_ids=("structure", "flow"))
    detections = (
        _detection("structure"),
        _detection("flow", EvidenceGroup.VOLUME_FLOW),
    )
    first = _combine(spec, detections)
    second = _combine(spec, tuple(reversed(detections)))
    assert first.opinion_id == second.opinion_id
    assert first.group_scores == second.group_scores
    assert first.anchor_hints == second.anchor_hints


def test_opinion_identity_binds_canonical_detection_facts_and_invalidation() -> None:
    first = _combine(
        _spec(),
        (_detection(facts={"touches": 3, "nested": {"ratio": 1.2}}),),
    )
    reordered = _combine(
        _spec(),
        (_detection(facts={"nested": {"ratio": 1.2}, "touches": 3}),),
    )
    changed_fact = _combine(_spec(), (_detection(facts={"touches": 4}),))
    changed_invalidation = _combine(
        _spec(),
        (
            _detection(
                facts={"touches": 3, "nested": {"ratio": 1.2}},
                invalidation_hint="close below a different boundary",
            ),
        ),
    )

    assert first.opinion_id == reordered.opinion_id
    assert first.opinion_id != changed_fact.opinion_id
    assert first.opinion_id != changed_invalidation.opinion_id


def test_abstain_identity_binds_external_detector_failure_reason():
    values = dict(
        side=Side.LONG,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="trend_pullback",
    )
    first = combine_detections(
        _spec(),
        (),
        external_disqualifiers=("detector_configuration_error:d1",),
        **values,
    )
    second = combine_detections(
        _spec(),
        (),
        external_disqualifiers=("detector_configuration_error:d2",),
        **values,
    )

    assert first.opinion_id != second.opinion_id
