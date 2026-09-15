"""Replay Lab 번들 seam (R1-6): 주입된 선언 매뉴얼이 **실제 08 레인에서** 집행된다.

여기서 잠그는 것은 순수 실행기(그건 ``tests/auto_trade/position/test_playbook.py``)가 아니라
**배선**이다: 프로덕션 매니지 파이프라인에 매뉴얼을 주입하면 열린 섀도우 포지션이 선언대로
축소되고, 주입하지 않으면 그 경로가 아예 존재하지 않는다(같은 틱, 같은 프레임, 같은 결과).

안전: 실거래 표면 0. 포지션·체결은 전부 기존 섀도우 fixture(공개 데이터 기반 시뮬)다.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.playbook import (
    PLAYBOOK_POLICY_VERSION,
    ManagementPlaybook,
    PlaybookAction,
    PlaybookStep,
)
from auto_trade.market_data.models import MarketRegime
from auto_trade.risk.models import RiskLimits

from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_execution import _WATERMARK, _mark_snapshot

# 선언 좌표를 **여유 있게** 넘겨서 관측한다: 스텝은 "닿았는가"(>=)로 발화하므로 정확히 경계에
# 세우면 부동소수 1 ULP 가 판정을 뒤집는다. 실제 리플레이도 봉 종가로 관측하니 경계에 정확히
# 서는 일은 없다 — 테스트가 재는 것은 경계값이 아니라 발화·수량이다.
_REACH_MARGIN = 0.1


def _mark_at(assembled, favorable_r: float) -> float:
    """Resolve R from the position's durable fill facts instead of a stale sizing fixture."""
    position = assembled.effect_store.read_open_protective_positions()[0]
    r_unit = position.initial_risk_cash / position.initial_quantity
    direction = 1.0 if position.position_side.value == "long" else -1.0
    return position.average_entry_price + direction * favorable_r * r_unit


def _pipeline(assembled, *, playbook=None):
    """프로덕션 매니지 파이프라인 — 매뉴얼 주입 여부만 다르다."""
    return ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        playbook=playbook,
    )


def _two_step_manual() -> ManagementPlaybook:
    return ManagementPlaybook(
        playbook_id="replay_two_step_v1",
        steps=(
            # Keep both declarations below the charter's 1R breakeven action: a playbook overlays a
            # quiet lattice tick; it does not displace a co-firing deterministic protection action.
            PlaybookStep(trigger_r=0.25, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),
            PlaybookStep(trigger_r=0.50, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),
        ),
    )


def test_an_injected_manual_banks_its_declared_step_on_a_real_position(tmp_path) -> None:
    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    # 격자가 조용한 틱(레짐은 birth 그대로 TREND)에 1R 좌표만 도달시킨다.
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _mark_at(assembled, 0.25 + _REACH_MARGIN), regime=MarketRegime.TREND)
    )

    report = _pipeline(assembled, playbook=_two_step_manual()).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 1
    open_after = assembled.effect_store.read_shadow_account().open_positions
    assert len(open_after) == 1
    # 선언은 원 수량의 30% — 잔량이 그 절대 목표에 정확히 닿는다(거래소 수량 격자 반올림 포함).
    assert open_after[0].quantity == pytest.approx(open_before * 0.7, abs=0.001)
    # 원장에 남은 결정의 생산자가 격자가 아니라 매뉴얼임이 보인다.
    records = assembled.effect_store.read_shadow_fills(
        as_of=_WATERMARK + timedelta(days=1)
    )
    assert any(fill.action.value == "reduce" for fill in records)


def test_without_the_manual_the_same_tick_does_nothing(tmp_path) -> None:
    """미주입 = 그 경로가 없다. 같은 프레임·같은 좌표에서 축소가 일어나지 않는다."""
    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _mark_at(assembled, 0.25 + _REACH_MARGIN), regime=MarketRegime.TREND)
    )

    report = _pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 0
    assert assembled.effect_store.read_shadow_account().open_positions[0].quantity == (
        open_before
    )


def test_the_second_declared_step_is_not_eaten_by_the_partial_episode_floor(tmp_path) -> None:
    """Zeno 에피소드 상한이 매뉴얼의 2번째 선언을 삼키지 않는다(``is_playbook_decision`` 우회).

    격자형 partial 은 '현재 잔량의 분수'라 한 에피소드로 묶어야 하지만, 매뉴얼은 원 수량 대비
    절대 누적 목표라 스텝마다 정확히 한 번씩 닿아야 한다. 이 테스트가 없으면 2번째 스텝이
    ``allowed == 0`` 으로 조용히 사라진다(무발화가 정상처럼 보이는 실패).
    """
    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    manual = _two_step_manual()

    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _mark_at(assembled, 0.25 + _REACH_MARGIN), regime=MarketRegime.TREND)
    )
    first = _pipeline(assembled, playbook=manual).run_once(_WATERMARK)
    assert first.reduced == 1
    # 같은 좌표를 다시 관측해도 1R 스텝은 재발화하지 않는다(1회 발화 = 잔량에서 재도출).
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            _mark_at(assembled, 0.4),
            regime=MarketRegime.TREND,
            captured_at=_WATERMARK + timedelta(seconds=30),
        )
    )
    again = _pipeline(assembled, playbook=manual).run_once(_WATERMARK + timedelta(seconds=30))
    assert again.reduced == 0

    # 0.5R 좌표에 닿으면 두 번째 선언이 집행된다 — 잔량은 원 수량의 40%.
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            _mark_at(assembled, 0.50 + _REACH_MARGIN),
            regime=MarketRegime.TREND,
            captured_at=_WATERMARK + timedelta(seconds=60),
        )
    )
    second = _pipeline(assembled, playbook=manual).run_once(_WATERMARK + timedelta(seconds=60))
    assert second.reduced == 1
    assert assembled.effect_store.read_shadow_account().open_positions[
        0
    ].quantity == pytest.approx(open_before * 0.4, abs=0.001)


def test_the_manual_decision_is_stamped_with_its_own_producer(tmp_path) -> None:
    """저널·원장이 '격자가 아니라 매뉴얼이 만든 결정'을 구분할 수 있어야 한다."""
    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _mark_at(assembled, 0.25 + _REACH_MARGIN), regime=MarketRegime.TREND)
    )
    captured = []
    pipeline = _pipeline(assembled, playbook=_two_step_manual())
    original = pipeline._execute_plan

    def _spy(plan, *args, **kwargs):
        captured.append(plan)
        return original(plan, *args, **kwargs)

    pipeline._execute_plan = _spy
    pipeline.run_once(_WATERMARK)

    assert captured
    plan = captured[0]
    assert plan.decision.policy_version == PLAYBOOK_POLICY_VERSION
    assert plan.journal_entries[-1].reason == "playbook_partial_exit"
