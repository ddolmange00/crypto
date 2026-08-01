"""ManagementPlaybook 계약 잠금 — 사전 선언 매뉴얼 (2026-08-01 대표님 확정 아키텍처)."""
from __future__ import annotations

import pytest

from auto_trade.manage.playbook import ManagementPlaybook, PlaybookAction, PlaybookStep


def _tp1_be_ladder() -> ManagementPlaybook:
    return ManagementPlaybook(
        playbook_id="tp1_then_breakeven_v1",
        steps=(
            PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.5),
            PlaybookStep(trigger_r=1.2, action=PlaybookAction.MOVE_STOP, stop_to_r=0.0),
        ),
    )


def test_declarative_playbook_builds_and_digest_is_stable() -> None:
    book = _tp1_be_ladder()
    assert book.digest == _tp1_be_ladder().digest
    assert ManagementPlaybook.hold_to_scenario().steps == ()


def test_steps_must_ascend_and_never_duplicate_a_trigger() -> None:
    with pytest.raises(ValueError, match="ascending"):
        ManagementPlaybook(
            playbook_id="x",
            steps=(
                PlaybookStep(trigger_r=1.2, action=PlaybookAction.MOVE_STOP, stop_to_r=0.0),
                PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.5),
            ),
        )
    with pytest.raises(ValueError, match="duplicate"):
        ManagementPlaybook(
            playbook_id="x",
            steps=(
                PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),
                PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),
            ),
        )


def test_partial_exits_cannot_consume_the_full_position() -> None:
    # 전량 청산은 시나리오의 최종 TP/SL 소유 — 매뉴얼이 잔량 0을 만들 수 없다.
    with pytest.raises(ValueError, match="sum below 1"):
        ManagementPlaybook(
            playbook_id="x",
            steps=(
                PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.6),
                PlaybookStep(trigger_r=2.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.4),
            ),
        )


def test_move_stop_is_no_retreat_even_inside_the_manual() -> None:
    with pytest.raises(ValueError, match="monotonic"):
        ManagementPlaybook(
            playbook_id="x",
            steps=(
                PlaybookStep(trigger_r=1.0, action=PlaybookAction.MOVE_STOP, stop_to_r=0.5),
                PlaybookStep(trigger_r=2.0, action=PlaybookAction.MOVE_STOP, stop_to_r=0.2),
            ),
        )


def test_step_field_discipline_rejects_ambiguous_declarations() -> None:
    with pytest.raises(ValueError, match="must not carry stop_to_r"):
        PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.5, stop_to_r=0.5)
    with pytest.raises(ValueError, match="must not carry fraction"):
        PlaybookStep(trigger_r=1.0, action=PlaybookAction.MOVE_STOP, fraction=0.5, stop_to_r=0.0)
    with pytest.raises(ValueError, match="below its trigger"):
        PlaybookStep(trigger_r=1.0, action=PlaybookAction.MOVE_STOP, stop_to_r=1.5)
    with pytest.raises(ValueError, match="positive"):
        PlaybookStep(trigger_r=-0.5, action=PlaybookAction.MOVE_STOP, stop_to_r=-1.0)
