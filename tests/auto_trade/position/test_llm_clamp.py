from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.position.llm import (
    LLMManagementProposal,
    ProposalSource,
    clamp_management_proposal,
)
from auto_trade.position.models import (
    ManageAction,
    Priority,
    Situation,
    SituationFact,
)
from auto_trade.position.priority import resolve_manage_action
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)


def decision(situation: Situation):
    return resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (SituationFact(situation, NOW, ("evidence-1",)),),
    )


def proposal(**changes):
    values = {
        "proposal_id": "proposal-1",
        "position_id": "position-1",
        "frame_id": "frame-1",
        "position_version": 7,
        "action": ManageAction.TIGHTEN_STOP,
        "confidence": 0.90,
        "proposed_stop": 102.0,
        "partial_exit_fraction": None,
        "issued_at": NOW,
        "expires_at": NOW + timedelta(seconds=10),
        "model_version": "manager-v1",
        "rationale": "momentum decelerates while profit is protected",
    }
    values.update(changes)
    return LLMManagementProposal(**values)


def test_hard_invalidation_cannot_be_relaxed_by_llm_hold() -> None:
    result = clamp_management_proposal(
        decision(Situation.STRUCTURAL_INVALIDATION),
        proposal(action=ManageAction.HOLD, proposed_stop=None),
        side=Side.LONG,
        current_stop=98.0,
        mark_price=105.0,
        now=NOW + timedelta(seconds=1),
        confidence_floor=0.70,
        max_stop_distance_fraction=0.10,
    )
    assert result.action is ManageAction.FULL_EXIT
    assert result.source is ProposalSource.DETERMINISTIC_HARD


@pytest.mark.parametrize(
    "bad",
    (
        {"position_id": "other"},
        {"position_version": 8},
        {
            "issued_at": NOW - timedelta(seconds=10),
            "expires_at": NOW - timedelta(seconds=1),
        },
        {"confidence": 0.50},
    ),
)
def test_stale_mismatched_or_low_confidence_proposal_falls_back(bad) -> None:
    result = clamp_management_proposal(
        decision(Situation.NO_MATERIAL_CHANGE),
        proposal(**bad),
        side=Side.LONG,
        current_stop=98.0,
        mark_price=105.0,
        now=NOW,
        confidence_floor=0.70,
        max_stop_distance_fraction=0.10,
    )
    assert result.action is ManageAction.HOLD
    assert result.source is ProposalSource.DETERMINISTIC_FALLBACK


@pytest.mark.parametrize(
    ("side", "current", "proposed", "expected"),
    ((Side.LONG, 98.0, 97.0, 98.0), (Side.SHORT, 110.0, 111.0, 110.0)),
)
def test_llm_stop_can_never_retreat(side, current, proposed, expected) -> None:
    result = clamp_management_proposal(
        decision(Situation.NO_MATERIAL_CHANGE),
        proposal(proposed_stop=proposed),
        side=side,
        current_stop=current,
        mark_price=105.0,
        now=NOW,
        confidence_floor=0.70,
        max_stop_distance_fraction=0.10,
    )
    assert result.action is ManageAction.TIGHTEN_STOP
    assert result.stop_price == expected
    assert result.source is ProposalSource.LLM_CLAMPED


def test_llm_can_choose_bounded_partial_exit_but_never_unplanned_add() -> None:
    base = decision(Situation.NO_MATERIAL_CHANGE)
    reduced = clamp_management_proposal(
        base,
        proposal(
            action=ManageAction.PARTIAL_EXIT,
            proposed_stop=None,
            partial_exit_fraction=0.25,
        ),
        side=Side.LONG,
        current_stop=98.0,
        mark_price=105.0,
        now=NOW,
        confidence_floor=0.70,
        max_stop_distance_fraction=0.10,
    )
    assert reduced.action is ManageAction.PARTIAL_EXIT
    assert reduced.partial_exit_fraction == 0.25

    add = clamp_management_proposal(
        base,
        proposal(action=ManageAction.ADD_PARTIAL, proposed_stop=None),
        side=Side.LONG,
        current_stop=98.0,
        mark_price=105.0,
        now=NOW,
        confidence_floor=0.70,
        max_stop_distance_fraction=0.10,
    )
    assert add.action is ManageAction.HOLD
    assert add.source is ProposalSource.DETERMINISTIC_FALLBACK


def test_proposal_schema_rejects_direct_quantity_or_invalid_fraction_surface() -> None:
    assert "quantity" not in LLMManagementProposal.__dataclass_fields__
    assert "leverage" not in LLMManagementProposal.__dataclass_fields__
    with pytest.raises(ValueError, match="partial exit fraction"):
        proposal(
            action=ManageAction.PARTIAL_EXIT,
            proposed_stop=None,
            partial_exit_fraction=1.5,
        )
