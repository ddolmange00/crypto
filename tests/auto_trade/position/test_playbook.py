"""ManagementPlaybook 계약 잠금 — 사전 선언 매뉴얼 + 그 실행기(플랜 오버레이).

앞부분 = 매뉴얼 자체의 생성 불변식(어휘 2개·오름차순·합<1·no-retreat).
뒷부분(R1-6) = ``overlay_playbook`` 계약: 도달 스텝이 08 틱 플랜 **위에** 액션을 추가하고,
격자가 이미 elect 한 틱·kill 청산 틱은 손대지 않으며, 지시는 프로덕션 조립기로만 만들어진다.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from auto_trade.position.intent import (
    ReduceDirective,
    TightenDirective,
    build_flatten_directive,
)
from auto_trade.position.models import (
    MANAGE_POLICY_VERSION,
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    Priority,
    Situation,
)
from auto_trade.position.playbook import (
    REASON_PLAYBOOK_MOVE_STOP,
    REASON_PLAYBOOK_PARTIAL,
    REASON_PLAYBOOK_STOP_UNASSEMBLABLE,
    REASON_PLAYBOOK_UNMEASURABLE_R,
    ManagementPlaybook,
    PlaybookAction,
    PlaybookStep,
    is_playbook_decision,
    overlay_playbook,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import ManageJournalEntry, ManageTickPlan
from auto_trade.strategies.models import Side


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


# ── 실행기: 선언 스텝이 08 틱 플랜을 오버레이한다 (R1-6) ──────────────────────────
NOW = datetime(2026, 8, 2, 12, 0, tzinfo=timezone.utc)
_TTL = 300.0
# 진입 100, 스톱 90 = 1R 이 10.0 인 LONG. 아래 favorable_r 은 전부 이 좌표계로 만든다.
_ENTRY = 100.0
_R_UNIT = 10.0


def _position(**overrides) -> PositionSnapshot:
    base = dict(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=_ENTRY,
        open_quantity=2.0,
        initial_quantity=2.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
        current_stop=90.0,
        liquidation_guard_price=80.0,
    )
    base.update(overrides)
    return PositionSnapshot(**base)


def _frame(position: PositionSnapshot, *, mark_price: float, **overrides) -> ManageFrame:
    base = dict(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark_price,
        kill_exit_required=False,
        protected_quantity=position.open_quantity,
        position=position,
    )
    base.update(overrides)
    return ManageFrame(**base)


def _hold_plan(position: PositionSnapshot, **decision_overrides) -> ManageTickPlan:
    """격자가 아무것도 하지 않은 틱(HOLD) — 오버레이가 액션을 '추가'할 수 있는 유일한 상태."""
    decision = ManageDecision(
        decision_id="manage-abc",
        position_id=position.position_id,
        frame_id="frame-1",
        position_version=position.position_version,
        situation=Situation.NO_MATERIAL_CHANGE,
        action=ManageAction.HOLD,
        priority=Priority.P4_HOLD,
        evidence_refs=("frame-1",),
        suppressed_situations=(),
        required_downstream_route=DownstreamRoute.NONE,
        # 격자 생산자의 실제 스탬프(리터럴 사본 금지 — 정책 개정 때마다 조용히 낡는다).
        policy_version=MANAGE_POLICY_VERSION,
        idempotency_key="mng-lattice",
    )
    for key, value in decision_overrides.items():
        decision = replace(decision, **{key: value})
    return ManageTickPlan(
        position_id=position.position_id,
        decision=decision,
        directive=None,
        reason="hold",
        add_lane_deferred=False,
        journal_entries=(
            ManageJournalEntry(
                position_id=position.position_id,
                decision_id=decision.decision_id,
                situation=decision.situation.value,
                action=decision.action.value,
                route=decision.required_downstream_route.value,
                reason="hold",
            ),
        ),
    )


def _mark_at(favorable_r: float) -> float:
    return _ENTRY + favorable_r * _R_UNIT


def _overlay(plan, frame, book, *, favorable_r, max_favorable_r=None):
    return overlay_playbook(
        plan,
        frame,
        book,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r if max_favorable_r is not None else favorable_r,
        now=NOW,
        directive_ttl_sec=_TTL,
    )


def test_a_reached_partial_step_banks_the_declared_absolute_fraction() -> None:
    position = _position()
    plan = _hold_plan(position)

    overlaid = _overlay(
        plan, _frame(position, mark_price=_mark_at(1.0)), _tp1_be_ladder(), favorable_r=1.0
    )

    assert isinstance(overlaid.directive, ReduceDirective)
    assert overlaid.decision.action is ManageAction.PARTIAL_EXIT
    assert overlaid.decision.required_downstream_route is DownstreamRoute.RISK_REDUCE
    # 선언은 "원 수량의 50%" — 조립된 지시의 수량이 그 절대량이다.
    assert overlaid.directive.approval.quantity == pytest.approx(1.0)
    assert overlaid.directive.supersede.residual_quantity == pytest.approx(1.0)
    # 생산자가 격자가 아님이 결정에 남고, 저널 한 줄이 그 사실을 말한다.
    assert is_playbook_decision(overlaid.decision)
    assert not is_playbook_decision(plan.decision)
    assert overlaid.decision.idempotency_key != plan.decision.idempotency_key
    assert overlaid.journal_entries[-1].reason == REASON_PLAYBOOK_PARTIAL
    # 격자가 이 틱을 무엇으로 읽었는지는 그대로 보존된다(좌표 도달을 지어내지 않는다).
    assert overlaid.decision.situation is Situation.NO_MATERIAL_CHANGE


def test_the_same_step_never_fires_twice_but_the_next_one_does() -> None:
    # 발화 여부는 원 수량 대비 누적 목표에서 재도출된다 — 별도 원장 없이 1회만 체결된다.
    book = ManagementPlaybook(
        playbook_id="two_partials_v1",
        steps=(
            PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),
            PlaybookStep(trigger_r=2.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),
        ),
    )
    banked = _position(open_quantity=1.4)  # 30% 이미 체결된 잔량

    held = _overlay(
        _hold_plan(banked), _frame(banked, mark_price=_mark_at(1.5)), book, favorable_r=1.5
    )
    assert held.directive is None  # 1R 스텝은 이미 집행됨 = 재발화 없음

    second = _overlay(
        _hold_plan(banked), _frame(banked, mark_price=_mark_at(2.0)), book, favorable_r=2.0
    )
    # 2R 스텝의 목표는 원 수량 대비 누적 60% — 잔량 1.4 에서 0.6(원 수량의 30%)을 더 줄여 0.8 을
    # 남긴다. 잔량에 다시 30% 를 곱하는(=0.42) 격자형이 아니라 **절대 누적 목표**임을 잠근다.
    assert second.directive.approval.quantity == pytest.approx(0.6)
    assert second.directive.supersede.residual_quantity == pytest.approx(0.8)


def test_a_gapped_tick_banks_every_passed_step_at_once() -> None:
    # 한 틱 사이에 두 좌표를 지나갔으면 목표는 누적이다(스텝마다 잔량에 분수를 거듭 곱하지 않는다).
    book = ManagementPlaybook(
        playbook_id="two_partials_v1",
        steps=(
            PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),
            PlaybookStep(trigger_r=2.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),
        ),
    )
    position = _position()

    overlaid = _overlay(
        _hold_plan(position), _frame(position, mark_price=_mark_at(2.4)), book, favorable_r=2.4
    )

    assert overlaid.directive.approval.quantity == pytest.approx(1.2)  # 2.0 의 60%
    assert overlaid.directive.supersede.residual_quantity == pytest.approx(0.8)


def test_a_reached_move_stop_step_tightens_through_the_production_builder() -> None:
    position = _position()
    frame = _frame(position, mark_price=_mark_at(1.3))
    book = ManagementPlaybook(
        playbook_id="be_only_v1",
        steps=(PlaybookStep(trigger_r=1.2, action=PlaybookAction.MOVE_STOP, stop_to_r=0.0),),
    )

    overlaid = _overlay(_hold_plan(position), frame, book, favorable_r=1.3)

    assert isinstance(overlaid.directive, TightenDirective)
    assert overlaid.decision.action is ManageAction.TIGHTEN_STOP
    # stop_to_r=0.0 = 본절 = 진입가. R 단위는 favorable_r 의 역산이라 별도 분모가 없다.
    assert overlaid.directive.approval.stop_price == pytest.approx(_ENTRY)
    assert overlaid.journal_entries[-1].reason == REASON_PLAYBOOK_MOVE_STOP


@pytest.mark.parametrize("stop_to_r", (0.0, 0.2))
def test_a_move_stop_can_never_retreat_an_already_tighter_stop(stop_to_r) -> None:
    """스톱이 이미 선언 좌표 너머면 그 스텝은 끝난 것이다 — 되돌리는 지시를 만들지 않는다.

    후퇴 불가는 세 겹이다: ①매뉴얼 생성 시 stop_to_r 단조 ②여기(이미 도달 = 발화 종료)
    ③그래도 지시를 만들면 ``build_tighten_directive`` 의 CAS(``stops.apply_stop_update``)가 거절.
    ②가 먼저 걸리므로 ③은 우회 불가능한 백스톱으로 남는다(실행기가 스톱 CAS 를 재구현하지 않는다).
    """
    position = _position(current_stop=105.0)  # 이미 본절(100) 위
    plan = _hold_plan(position)
    book = ManagementPlaybook(
        playbook_id="be_only_v1",
        steps=(
            PlaybookStep(
                trigger_r=1.2, action=PlaybookAction.MOVE_STOP, stop_to_r=stop_to_r
            ),
        ),
    )

    assert _overlay(plan, _frame(position, mark_price=_mark_at(1.3)), book, favorable_r=1.3) is plan


def test_both_steps_on_one_tick_bank_and_graft_the_stop() -> None:
    # 지시는 하나뿐이므로 이동 스톱은 잔량 재무장의 graft 로 실린다(프로덕션 TP1∩BE 경로 그대로).
    position = _position()
    book = ManagementPlaybook(
        playbook_id="tp1_then_be_same_tick_v1",
        steps=(
            PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.5),
            PlaybookStep(trigger_r=1.2, action=PlaybookAction.MOVE_STOP, stop_to_r=0.0),
        ),
    )

    overlaid = _overlay(
        _hold_plan(position), _frame(position, mark_price=_mark_at(1.5)), book, favorable_r=1.5
    )

    assert isinstance(overlaid.directive, ReduceDirective)
    assert overlaid.directive.residual_stop_price == pytest.approx(_ENTRY)


def test_the_overlay_never_touches_a_tick_the_lattice_already_elected() -> None:
    # 안전 단조성: 08 이 이미 지시를 낸 틱에는 얹지 않는다(대체·약화·중복 실행 금지).
    position = _position()
    elected = replace(
        _hold_plan(position),
        directive=build_flatten_directive(
            replace(
                _hold_plan(position).decision,
                action=ManageAction.FULL_EXIT,
                required_downstream_route=DownstreamRoute.RISK_REDUCE,
            ),
            _frame(position, mark_price=_mark_at(1.5)),
            issued_at=NOW,
            ttl_sec=_TTL,
        ),
    )

    overlaid = _overlay(
        elected, _frame(position, mark_price=_mark_at(1.5)), _tp1_be_ladder(), favorable_r=1.5
    )

    assert overlaid is elected


def test_a_kill_demanded_flatten_tick_is_untouched() -> None:
    position = _position()
    plan = _hold_plan(position)
    frame = _frame(
        position,
        mark_price=_mark_at(1.5),
        kill_exit_required=True,
        kill_exit_manual_origin=True,
    )

    assert _overlay(plan, frame, _tp1_be_ladder(), favorable_r=1.5) is plan


def test_a_stepless_manual_and_an_unreached_coordinate_change_nothing() -> None:
    position = _position()
    plan = _hold_plan(position)
    frame = _frame(position, mark_price=_mark_at(0.4))

    assert _overlay(plan, frame, ManagementPlaybook.hold_to_scenario(), favorable_r=0.4) is plan
    assert _overlay(plan, frame, _tp1_be_ladder(), favorable_r=0.4) is plan
    # 이익 좌표에 닿은 적이 없으면(첨두 R 없음/음수) 어떤 선언도 아직 유효하지 않다.
    losing = _frame(position, mark_price=_mark_at(-0.3))
    assert _overlay(plan, losing, _tp1_be_ladder(), favorable_r=-0.3) is plan
    assert _overlay(plan, losing, _tp1_be_ladder(), favorable_r=None, max_favorable_r=None) is plan


def test_a_retraced_coordinate_abstains_visibly_instead_of_raising() -> None:
    # 첨두로 발화하지만 마크는 되돌아왔다: 본절 스톱이 마크 위(= 이익 쪽)라 걸 수 없다.
    # 조립기는 이 경우 raise 하므로, 실행기가 먼저 판정해 저널 기권으로 낮춘다.
    position = _position()
    book = ManagementPlaybook(
        playbook_id="be_only_v1",
        steps=(PlaybookStep(trigger_r=1.2, action=PlaybookAction.MOVE_STOP, stop_to_r=0.5),),
    )
    frame = _frame(position, mark_price=_mark_at(0.2))

    overlaid = _overlay(_hold_plan(position), frame, book, favorable_r=0.2, max_favorable_r=1.5)

    assert overlaid.directive is None
    assert overlaid.journal_entries[-1].reason.startswith(REASON_PLAYBOOK_STOP_UNASSEMBLABLE)


def test_an_unmeasurable_r_unit_is_journalled_not_guessed() -> None:
    # 마크가 진입가면 R 단위를 역산할 수 없다 = 판정 불가. 침묵하지 않는다.
    position = _position()
    book = ManagementPlaybook(
        playbook_id="be_only_v1",
        steps=(PlaybookStep(trigger_r=1.2, action=PlaybookAction.MOVE_STOP, stop_to_r=0.0),),
    )

    overlaid = _overlay(
        _hold_plan(position), _frame(position, mark_price=_ENTRY), book, favorable_r=0.0,
        max_favorable_r=1.5,
    )

    assert overlaid.directive is None
    assert overlaid.journal_entries[-1].reason == REASON_PLAYBOOK_UNMEASURABLE_R


def test_a_filled_add_suspends_the_partial_lane() -> None:
    # ADD 가 채워지면 원 수량 대비 분수의 의미가 무너진다 — 발화하지 않는다(보수적).
    position = _position(open_quantity=3.0, has_filled_add=True, add_filled_quantity=1.0)

    overlaid = _overlay(
        _hold_plan(position), _frame(position, mark_price=_mark_at(1.5)), _tp1_be_ladder(),
        favorable_r=1.5,
    )

    # 축소 레인만 멈춘다 — 가격 좌표인 이동 스톱은 ADD 와 무관하므로 그대로 발화한다.
    assert isinstance(overlaid.directive, TightenDirective)
    assert overlaid.directive.approval.stop_price == pytest.approx(_ENTRY)


def test_a_short_position_mirrors_every_coordinate() -> None:
    position = _position(
        side=Side.SHORT, entry_price=_ENTRY, current_stop=110.0, liquidation_guard_price=130.0
    )
    frame = _frame(position, mark_price=_ENTRY - 1.5 * _R_UNIT)  # SHORT 1.5R 이익
    book = ManagementPlaybook(
        playbook_id="short_v1",
        steps=(
            PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.5),
            PlaybookStep(trigger_r=1.2, action=PlaybookAction.MOVE_STOP, stop_to_r=0.0),
        ),
    )

    overlaid = _overlay(_hold_plan(position), frame, book, favorable_r=1.5)

    assert overlaid.directive.approval.quantity == pytest.approx(1.0)
    assert overlaid.directive.residual_stop_price == pytest.approx(_ENTRY)
