"""매뉴얼-only 채점 모드 (11_replay A4-b): 격자의 **재량**만 억제되고 구조는 그대로 산다.

대표님 확정(``01_flow_V3/11_replay/Goal.md`` §1-B): "동적 관리 폐기 — 관리는 매뉴얼(사전 선언)이
전부, 정해진 시나리오 안에서만". 이 파일이 잠그는 것은 그 문장의 **경계**다:

* SUPPRESS = 트레일 tighten · 격자 partial(조기익절) · ADD(불타기) — 집행되지 않고 **기록된다**.
* KEEP = 구조 무효화 종결 · kill 청산 · 보호 재무장 · degraded protect-or-exit · 시나리오 만료 종결.
* 라이브 기본값(``ManageMode.LATTICE``)은 이 인자가 없던 때와 **바이트 동일**하다.

안전: 순수 08 계층만 부른다(주문·브로커·네트워크 표면 0).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.position.evaluations import evaluation_input_digest
from auto_trade.position.intent import FlattenDirective, RearmDirective
from auto_trade.position.models import (
    ACTION_ROUTE,
    DownstreamRoute,
    ManageAction,
    ManageMode,
    Situation,
    SituationFact,
)
from auto_trade.position.priority import (
    _MANUAL_ONLY_KEEP_SITUATIONS,
    _MANUAL_ONLY_SUPPRESS_SITUATIONS,
    _POLICY,
    is_manual_only_suppressed,
    resolve_manage_action,
    suppress_manual_only_decision,
)
from auto_trade.position.service import REASON_MANUAL_ONLY_SUPPRESSED
from auto_trade.market_data.models import MarketRegime

from tests.auto_trade.position.test_service import (
    _frame,
    _level_book,
    _management_charter,
    _position,
    _run as _run_hard,
)
from tests.auto_trade.position.test_service import NOW, _CONFIG, _NEUTRAL, _TTL
from auto_trade.position.service import run_manage_tick


def _run(frame, *, manage_mode=ManageMode.PLAYBOOK_ONLY, **kwargs):
    """하드-사실 픽스처를 임의 모드로 돌린다(test_service._run 과 같은 입력, 모드만 추가)."""
    return run_manage_tick(
        frame,
        candles=kwargs.pop("candles", ()),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        manage_mode=manage_mode,
        **kwargs,
    )


# ── 분류표 (KEEP / SUPPRESS — 상황 기준) ──────────────────────────────────────────
def test_every_situation_is_classified_exactly_once() -> None:
    """새 상황이 분류표 밖으로 태어나면 조용히 한쪽으로 흘러가지 않는다 — 총망라 잠금."""
    assert _MANUAL_ONLY_KEEP_SITUATIONS | _MANUAL_ONLY_SUPPRESS_SITUATIONS == set(Situation)
    assert not (_MANUAL_ONLY_KEEP_SITUATIONS & _MANUAL_ONLY_SUPPRESS_SITUATIONS)


def test_no_safety_or_declared_row_is_ever_suppressed() -> None:
    """P0/P1 안전 밴드·HOLD 관측·선언된 시계 좌표는 매뉴얼-only 에서도 억제 대상이 아니다."""
    for situation, entry in _POLICY.items():
        if int(entry.priority) <= 1:  # P0_SAFETY / P1_HARD_INVALIDATION
            assert situation in _MANUAL_ONLY_KEEP_SITUATIONS, situation.value
            assert not is_manual_only_suppressed(situation, entry.action)
        if entry.action is ManageAction.HOLD:
            assert situation in _MANUAL_ONLY_KEEP_SITUATIONS, situation.value
    # 선언된 시계 좌표(도면 만료·차터 시간예산)는 종결로 남는다.
    for situation in (Situation.SCENARIO_EXPIRED, Situation.TIME_BUDGET_EXHAUSTED):
        assert not is_manual_only_suppressed(situation, ManageAction.FULL_EXIT)


def test_runtime_judgment_situations_are_suppressed_including_reversal() -> None:
    """런타임 판정이 만든 개입은 모양(청산·축소·트레일·ADD) 무관하게 억제된다.

    REVERSAL_EVIDENCE 가 여기 있는 것이 액션-타입 분류와의 차이다: 흐름이 만든 **조기청산**은
    대표님이 폐기한 클래스이고(Goal.md:21), flatten 이라는 모양이 그것을 구조로 만들지 않는다.
    """
    assert is_manual_only_suppressed(Situation.REVERSAL_EVIDENCE, ManageAction.EXIT_ONLY)
    assert is_manual_only_suppressed(
        Situation.ADVERSE_LIQUIDITY_SHIFT, ManageAction.PARTIAL_EXIT
    )
    assert is_manual_only_suppressed(Situation.TREND_ALIVE, ManageAction.TIGHTEN_STOP)
    assert is_manual_only_suppressed(
        Situation.REGIME_TRANSITION, ManageAction.PARTIAL_EXIT
    )
    assert is_manual_only_suppressed(
        Situation.PLANNED_LADDER_READY, ManageAction.ADD_PARTIAL
    )
    # KEEP 쪽 대표 행.
    assert not is_manual_only_suppressed(
        Situation.STRUCTURAL_INVALIDATION, ManageAction.FULL_EXIT
    )
    assert not is_manual_only_suppressed(
        Situation.KILL_EXIT_REQUIRED, ManageAction.FULL_EXIT
    )
    assert not is_manual_only_suppressed(
        Situation.PROTECTION_DEBT, ManageAction.REARM_PROTECTION
    )


def test_a_keep_situation_can_never_execute_a_risk_increase() -> None:
    """안전벨트: KEEP 상황이라도 선출이 ADD(리스크 증가)면 억제한다(미래 편집 차단)."""
    assert is_manual_only_suppressed(
        Situation.SECONDARY_SIGNAL_SUPPORTS, ManageAction.ADD_PARTIAL
    )
    assert not is_manual_only_suppressed(
        Situation.SECONDARY_SIGNAL_SUPPORTS, ManageAction.HOLD
    )


def test_a_suppressed_decision_keeps_its_evidence_and_recomputes_its_identity() -> None:
    """강등은 삭제가 아니다: 상황·밴드·증거는 남고, id/키만 최종 액션 위에서 재계산된다."""
    facts = (
        SituationFact(
            situation=Situation.TREND_ALIVE,
            observed_at=NOW,
            evidence_refs=("trend:1",),
        ),
        SituationFact(
            situation=Situation.MACRO_FAVORABLE_HOLD,
            observed_at=NOW - timedelta(seconds=1),
            evidence_refs=("macro:1",),
        ),
    )
    elected = resolve_manage_action("pos-9", "frame-9", 2, facts)
    assert elected.action is ManageAction.TIGHTEN_STOP

    suppressed = suppress_manual_only_decision(elected)

    assert suppressed.action is ManageAction.HOLD
    assert suppressed.required_downstream_route is ACTION_ROUTE[ManageAction.HOLD]
    assert suppressed.proposed_geometry is None
    assert suppressed.situation is elected.situation           # 무엇을 보고 있었는지
    assert suppressed.priority is elected.priority             # 어느 밴드였는지
    assert suppressed.evidence_refs == elected.evidence_refs   # 무슨 증거였는지
    assert suppressed.suppressed_situations == elected.suppressed_situations
    # 정체성은 재계산된다 — id 가 tighten 을, 내용이 hold 를 가리키는 결정은 만들지 않는다.
    assert suppressed.decision_id != elected.decision_id
    assert suppressed.idempotency_key != elected.idempotency_key
    # 그 재계산은 격자가 스스로 HOLD 를 뽑았을 때와 **같은 공식**이다(공식 이원화 0).
    assert suppressed.decision_id.startswith("manage-")


# ── 선언 좌표는 보존 ──────────────────────────────────────────────────────────────
def test_a_declared_target_partial_executes_in_playbook_only_mode() -> None:
    """사전 선언된 목표 partial은 재량 개입이 아니므로 두 모드 모두 집행한다."""
    frame = _frame(
        _position(
            open_quantity=1.0,
            charter=_management_charter(target_price=105.0),
        ),
        mark_price=106.0,
    )
    regimes = dict(current_regime=MarketRegime.RANGE, birth_regime=MarketRegime.TREND)

    lattice = _run(frame, manage_mode=ManageMode.LATTICE, **regimes)
    manual = _run(frame, **regimes)

    assert lattice.decision.action is ManageAction.PARTIAL_EXIT
    assert lattice.directive is not None

    assert manual.decision.situation is Situation.TARGET_ZONE_REACHED
    assert manual.decision.action is ManageAction.PARTIAL_EXIT
    assert manual.suppressed_action is None
    assert manual.decision.required_downstream_route is DownstreamRoute.RISK_REDUCE
    assert manual.directive is not None
    assert manual.reason == "accepted"
    (entry,) = manual.journal_entries
    assert entry.reason == manual.reason
    assert entry.situation == Situation.TARGET_ZONE_REACHED.value
    assert manual.decision.proposed_geometry == lattice.decision.proposed_geometry


def test_a_lattice_trail_is_not_executed_but_is_recorded() -> None:
    """트레일 tighten(동적 스톱 상향)도 같은 계약 — 실물 트레일 픽스처로 A/B."""
    from tests.auto_trade.position.test_service_soft import (
        _TRAIL_CFG,
        _book,
        _flat_rising_candles,
        _hvn_support,
    )
    from tests.auto_trade.position.test_service_soft import _frame as _soft_frame
    from tests.auto_trade.position.test_service_soft import _position as _soft_position
    from tests.auto_trade.position.test_service_soft import _run as _soft_run
    from auto_trade.position.conviction import Conviction

    def _tick(mode):
        return _soft_run(
            _soft_frame(_soft_position(current_stop=70.0), mark_price=110.0),
            candles=_flat_rising_candles(),
            level_book=_book(supports=(_hvn_support(100.0, 102.0, 104.0),)),
            config=_TRAIL_CFG,
            conviction=Conviction(delta=0.3, n_groups=2),
            favorable_r=0.7,
            max_favorable_r=0.8,
            momentum_value=0.3,
            manage_mode=mode,
        )

    lattice = _tick(ManageMode.LATTICE)
    manual = _tick(ManageMode.PLAYBOOK_ONLY)

    assert lattice.decision.situation is Situation.TREND_ALIVE
    assert lattice.decision.action is ManageAction.TIGHTEN_STOP
    assert lattice.directive is not None  # 격자는 스톱을 옮긴다

    assert manual.decision.situation is Situation.TREND_ALIVE
    assert manual.decision.action is ManageAction.HOLD
    assert manual.directive is None
    assert manual.suppressed_action is ManageAction.TIGHTEN_STOP
    assert manual.reason == f"{REASON_MANUAL_ONLY_SUPPRESSED}:tighten_stop"


def test_the_conviction_alternate_never_converts_a_declared_expiry_into_a_trail() -> None:
    """시나리오 만료는 선언된 종결이다 — 매뉴얼-only 에서 conviction 이 그것을 트레일로 바꾸지 못한다."""
    position = _position(current_stop=95.0, scenario_expiry=NOW - timedelta(minutes=1))
    frame = _frame(position, mark_price=110.0)

    lattice = _run(frame, manage_mode=ManageMode.LATTICE, favorable_r=0.7, max_favorable_r=0.9)
    manual = _run(frame, favorable_r=0.7, max_favorable_r=0.9)

    assert lattice.decision.situation is Situation.SCENARIO_EXPIRED
    assert lattice.decision.action is ManageAction.TIGHTEN_STOP  # trail-and-hold(동적 판단)
    assert manual.decision.situation is Situation.SCENARIO_EXPIRED
    assert manual.decision.action is ManageAction.FULL_EXIT      # 선언대로 종결
    assert isinstance(manual.directive, FlattenDirective)


def test_the_augmentation_add_lane_is_closed_and_says_so() -> None:
    """불타기(증강 ADD)는 선출 액션을 거치지 않는 레인이라 별도로 닫힌다 — 그리고 기록된다.

    사유 어휘는 억제(``manual_only_suppressed:*``)와 **다르다**: 레인을 닫아 조립을 시도조차 하지
    않았다는 사실만 말하고, "격자였다면 ADD 가 나왔을 것"이라 주장하지 않는다(과대계상 금지).
    """
    from auto_trade.position.service import REASON_MANUAL_ONLY_ADD_LANE_CLOSED
    from tests.auto_trade.position.test_ladder_fires_end_to_end import _position as _rung_position
    from tests.auto_trade.position.test_ladder_fires_end_to_end import _tick as _rung_tick

    lattice = _rung_tick(
        _rung_position(), mark_price=98.4, favorable_r=0.1, max_favorable_r=0.6
    )
    manual = _rung_tick(
        _rung_position(),
        mark_price=98.4,
        favorable_r=0.1,
        max_favorable_r=0.6,
        manage_mode=ManageMode.PLAYBOOK_ONLY,
    )

    assert lattice.add_intent is not None            # 격자는 2차 진입을 조립한다
    assert manual.add_intent is None                 # 매뉴얼-only 는 리스크를 키우지 않는다
    reasons = [entry.reason for entry in manual.journal_entries]
    assert REASON_MANUAL_ONLY_ADD_LANE_CLOSED in reasons
    assert not any(
        reason.startswith(f"{REASON_MANUAL_ONLY_SUPPRESSED}:add") for reason in reasons
    )


def test_the_spent_partial_release_path_still_suppresses() -> None:
    """spent-partial 해제 경로(다른 선출을 낳는 재시도)로 들어와도 억제가 성립한다.

    해제 루프는 결정을 **다시** 뽑으므로, 억제가 첫 선출에만 걸려 있으면 이 경로로 재량이 샌다.
    """
    from dataclasses import replace as _replace

    frame = _frame(
        _replace(_position(open_quantity=1.0), partial_budget_exhausted=True),
        mark_price=106.0,
    )
    regimes = dict(current_regime=MarketRegime.RANGE, birth_regime=MarketRegime.TREND)

    lattice = _run(frame, manage_mode=ManageMode.LATTICE, **regimes)
    manual = _run(frame, **regimes)

    assert lattice.decision.action in (
        ManageAction.PARTIAL_EXIT,
        ManageAction.TIGHTEN_STOP,
        ManageAction.HOLD,
    )
    assert manual.decision.action is ManageAction.HOLD
    assert manual.directive is None
    if lattice.decision.action is not ManageAction.HOLD:
        assert manual.reason == (
            f"{REASON_MANUAL_ONLY_SUPPRESSED}:{lattice.decision.action.value}"
        )


# ── 억제되지 않는 것 (안전·구조 불변식) ────────────────────────────────────────────
def test_structural_invalidation_still_flattens_in_manual_only() -> None:
    plan = _run(_frame(_position(invalidation_price=98.0), mark_price=97.0))

    assert plan.decision.situation is Situation.STRUCTURAL_INVALIDATION
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert isinstance(plan.directive, FlattenDirective)
    assert plan.reason == "accepted"


def test_the_kill_exit_lane_still_flattens_in_manual_only() -> None:
    plan = _run(_frame(_position(), kill_exit_required=True))

    assert plan.decision.situation is Situation.KILL_EXIT_REQUIRED
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert isinstance(plan.directive, FlattenDirective)


def test_protection_debt_still_rearms_in_manual_only() -> None:
    plan = _run(_frame(_position(current_stop=95.0), protected_quantity=0.5))

    assert plan.decision.situation is Situation.PROTECTION_DEBT
    assert plan.decision.action is ManageAction.REARM_PROTECTION
    assert isinstance(plan.directive, RearmDirective)
    assert plan.directive.approval.stop_price == pytest.approx(95.0)


def test_exchange_degraded_still_protects_or_exits_in_manual_only() -> None:
    plan = _run(_frame(_position(current_stop=95.0, liquidation_guard_price=None)))

    assert plan.decision.situation is Situation.EXCHANGE_DEGRADED_WITH_POSITION
    assert plan.decision.action is ManageAction.PROTECT_OR_EXIT
    assert plan.directive is not None


# ── 라이브 기본값 ────────────────────────────────────────────────────────────────
def test_a_raw_string_mode_fails_loudly_instead_of_scoring_the_lattice() -> None:
    """``"playbook_only"`` 문자열은 ``is`` 비교에서 조용히 격자로 떨어진다 — 그 경로를 막는다."""
    with pytest.raises(ValueError, match="manage_mode"):
        _run(_frame(_position()), manage_mode="playbook_only")


def test_the_default_mode_is_byte_identical_to_an_explicit_lattice() -> None:
    """인자를 주지 않은 틱 == ``LATTICE`` 틱. 플랜 전체를 정규 digest 로 비교한다."""
    cases = (
        dict(fr=dict(mark_price=106.0), extra=dict(
            current_regime=MarketRegime.RANGE, birth_regime=MarketRegime.TREND
        )),
        dict(fr=dict(mark_price=97.0), pos=dict(invalidation_price=98.0), extra={}),
        dict(fr=dict(kill_exit_required=True), extra={}),
        dict(fr=dict(protected_quantity=0.5), extra={}),
    )
    for case in cases:
        frame = _frame(_position(**case.get("pos", {})), **case["fr"])
        default = _run_hard(frame, **case["extra"])
        explicit = _run(frame, manage_mode=ManageMode.LATTICE, **case["extra"])
        assert evaluation_input_digest(default) == evaluation_input_digest(explicit)
