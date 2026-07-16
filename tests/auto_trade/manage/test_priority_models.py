from datetime import datetime, timezone

import pytest

from auto_trade.manage.models import ManageAction, Priority, Situation, SituationFact
from auto_trade.manage.priority import resolve_manage_action
from auto_trade.manage.stops import enforce_no_retreat
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 16, 12, 4, tzinfo=timezone.utc)


def _fact(situation):
    return SituationFact(
        situation=situation,
        observed_at=NOW,
        evidence_refs=(f"evidence:{situation.value}",),
    )


def test_situation_contract_contains_exactly_21_unique_states():
    assert len(Situation) == 21
    assert len({item.value for item in Situation}) == 21


def test_hard_invalidation_beats_positive_runner_and_add_candidates():
    decision = resolve_manage_action(
        position_id="position-1",
        frame_id="frame-1",
        position_version=7,
        facts=(
            _fact(Situation.TREND_ALIVE),
            _fact(Situation.PYRAMID_PROOF_READY),
            _fact(Situation.STRUCTURAL_INVALIDATION),
        ),
    )
    assert decision.situation is Situation.STRUCTURAL_INVALIDATION
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.priority is Priority.P1_HARD_INVALIDATION
    assert set(decision.suppressed_situations) == {
        Situation.TREND_ALIVE,
        Situation.PYRAMID_PROOF_READY,
    }


def test_priority_resolution_is_deterministic_and_order_independent():
    facts = (
        _fact(Situation.TP1_REACHED),
        _fact(Situation.TIME_BUDGET_EXHAUSTED),
        _fact(Situation.NO_MATERIAL_CHANGE),
    )
    first = resolve_manage_action("position-1", "frame-1", 7, facts)
    second = resolve_manage_action("position-1", "frame-1", 7, tuple(reversed(facts)))
    assert first == second
    assert first.action is ManageAction.PARTIAL_EXIT


def test_same_priority_prefers_stronger_risk_reduction():
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (
            _fact(Situation.ADVERSE_LIQUIDITY_SHIFT),
            _fact(Situation.REVERSAL_EVIDENCE),
        ),
    )
    assert decision.action is ManageAction.EXIT_ONLY
    assert decision.situation is Situation.REVERSAL_EVIDENCE


@pytest.mark.parametrize(
    ("side", "current", "proposed", "expected"),
    (
        (Side.LONG, 95.0, 96.0, 96.0),
        (Side.LONG, 95.0, 94.0, 95.0),
        (Side.SHORT, 105.0, 104.0, 104.0),
        (Side.SHORT, 105.0, 106.0, 105.0),
    ),
)
def test_stop_no_retreat_is_symmetric(side, current, proposed, expected):
    assert enforce_no_retreat(side, current, proposed) == expected
