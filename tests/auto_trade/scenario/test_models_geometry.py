from dataclasses import fields
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.scenario.geometry import validate_scenario_geometry
from auto_trade.scenario.blueprint import BlueprintCannotMaterialize
from auto_trade.scenario.models import (
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 16, tzinfo=timezone.utc)


def _leg(role, low, high, fraction, anchor):
    return LegSpec(
        leg_id=role.value,
        role=role,
        anchor_id=anchor,
        band=PriceBand(low, high, (low + high) / 2),
        trigger=TriggerSpec("touch_zone", "reclaim_close", 300),
        allocation_frac=fraction,
        on_fail="cancel_leg",
    )


def _candidate(side=Side.LONG, **overrides):
    if side is Side.LONG:
        legs = (
            _leg(LegRole.LEG1, 100.0, 101.0, 0.55, "support-shallow"),
            _leg(LegRole.LEG2, 97.0, 98.0, 0.35, "support-deep"),
        )
        invalidation = InvalidationSpec("support-deep", 95.0, "close_beyond", 0.5)
        targets = (TargetSpec("tp1", "resistance-1", PriceBand(106, 107, 106.5), 0.5),)
    else:
        legs = (
            _leg(LegRole.LEG1, 100.0, 101.0, 0.55, "resistance-shallow"),
            _leg(LegRole.LEG2, 103.0, 104.0, 0.35, "resistance-deep"),
        )
        invalidation = InvalidationSpec("resistance-deep", 106.0, "close_beyond", 0.5)
        targets = (TargetSpec("tp1", "support-1", PriceBand(94, 95, 94.5), 0.5),)
    values = {
        "scenario_id": "scenario-1",
        "input_digest": "digest-1",
        "strategy_id": "A_pullback_swing",
        "blueprint_id": "A_PULLBACK_SWING_V1",
        "blueprint_version": 1,
        "opinion_id": "opinion-1",
        "frame_id": "frame-1",
        "symbol": "BTCUSDT",
        "side": side,
        "style": "swing",
        "created_at": NOW,
        "expires_at": NOW + timedelta(hours=4),
        "legs": legs,
        "invalidation": invalidation,
        "payoff": PayoffPlan(targets, "structure_trail", 14400),
        "allocation": AllocationPlan(
            {LegRole.LEG1: 0.55, LegRole.LEG2: 0.35}, 0.10, "two structural entries"
        ),
        "thesis_plan": ThesisPlan(
            "thesis-1",
            "trend pullback holds support",
            ("opinion-1", "support-shallow"),
            ("close_below_support",),
            ("data_healthy",),
            ("support-shallow", "support-deep", "resistance-1"),
            "pullback then continuation",
            "support-deep",
        ),
    }
    values.update(overrides)
    return ScenarioCandidate(**values)


def test_price_band_and_allocation_invariants():
    with pytest.raises(ValueError):
        PriceBand(101.0, 100.0, 100.5)
    with pytest.raises(ValueError):
        PriceBand(100.0, 101.0, 99.0)
    with pytest.raises(ValueError):
        AllocationPlan({LegRole.LEG1: 0.8, LegRole.LEG2: 0.4}, 0.0, "too much")


def test_long_and_short_geometry_are_validated_separately():
    long = _candidate(Side.LONG)
    short = _candidate(Side.SHORT)
    validate_scenario_geometry(long)
    validate_scenario_geometry(short)

    bad_long = _candidate(
        Side.LONG,
        invalidation=InvalidationSpec("support-deep", 102.0, "close_beyond", 0.5),
    )
    with pytest.raises(ValueError, match="long"):
        validate_scenario_geometry(bad_long)

    bad_short = _candidate(
        Side.SHORT,
        invalidation=InvalidationSpec("resistance-deep", 99.0, "close_beyond", 0.5),
    )
    with pytest.raises(ValueError, match="short"):
        validate_scenario_geometry(bad_short)


def test_targetless_signal_exit_policy_does_not_crash_geometry_validation():
    from auto_trade.scenario.models import ExitPolicy, ExitStyle, ThesisKind

    base = _candidate(Side.LONG)
    targetless = _candidate(
        Side.LONG,
        payoff=PayoffPlan(
            (),
            "signal_decay",
            14_400,
            exit_policy=ExitPolicy(
                thesis_kind=ThesisKind.CONTINUATION,
                style=ExitStyle.SWING,
                runner_fraction=0.5,
            ),
        ),
    )

    validate_scenario_geometry(targetless)


def test_scenario_has_no_risk_order_or_runtime_state_fields():
    names = {field.name for field in fields(ScenarioCandidate)}
    forbidden = {
        "qty",
        "notional",
        "leverage",
        "risk_cash",
        "order_id",
        "client_order_id",
        "filled_legs",
        "remaining_budget",
        "state",
    }
    assert names.isdisjoint(forbidden)


def test_candidate_rejects_duplicate_legs_or_expired_creation():
    duplicate = (
        _leg(LegRole.LEG1, 100, 101, 0.5, "one"),
        _leg(LegRole.LEG1, 98, 99, 0.4, "two"),
    )
    with pytest.raises(ValueError, match="duplicate"):
        _candidate(legs=duplicate)
    with pytest.raises(ValueError, match="expires"):
        _candidate(expires_at=NOW - timedelta(seconds=1))


def test_add_leg_violating_invalidation_is_rejected_both_sides():
    """codex T3 S1(2026-08-04): 중앙 기하 관문이 ADD 레그를 건너뛰어 무효화선을 침범한 ADD
    밴드(LONG stop=95, ADD=[94,96])가 통과하던 구멍 — 생성 경로와 무관하게 여기서 닫힌다."""
    bad_long = _candidate(
        Side.LONG,
        legs=(
            _leg(LegRole.LEG1, 100.0, 101.0, 0.4, "support-shallow"),
            _leg(LegRole.ADD, 94.0, 96.0, 0.3, "support-deep"),  # stop 95 가 밴드 안
        ),
        allocation=AllocationPlan(
            {LegRole.LEG1: 0.4, LegRole.ADD: 0.3}, 0.1, "leg1 + violating add"
        ),
    )
    with pytest.raises(BlueprintCannotMaterialize, match="long_add_geometry_invalid"):
        validate_scenario_geometry(bad_long)

    bad_short = _candidate(
        Side.SHORT,
        legs=(
            _leg(LegRole.LEG1, 100.0, 101.0, 0.4, "resistance-shallow"),
            _leg(LegRole.ADD, 105.0, 107.0, 0.3, "resistance-deep"),  # stop 106 이 밴드 안
        ),
        allocation=AllocationPlan(
            {LegRole.LEG1: 0.4, LegRole.ADD: 0.3}, 0.1, "leg1 + violating add"
        ),
    )
    with pytest.raises(BlueprintCannotMaterialize, match="short_add_geometry_invalid"):
        validate_scenario_geometry(bad_short)

    ok_long = _candidate(
        Side.LONG,
        legs=(
            _leg(LegRole.LEG1, 100.0, 101.0, 0.4, "support-shallow"),
            _leg(LegRole.ADD, 96.0, 97.0, 0.3, "support-deep"),  # stop 95 아래 밴드 = 정상
        ),
        allocation=AllocationPlan(
            {LegRole.LEG1: 0.4, LegRole.ADD: 0.3}, 0.1, "leg1 + valid add"
        ),
    )
    validate_scenario_geometry(ok_long)


def test_entry_execution_preference_members_are_distinct():
    """잠금(maker E 사전수정): 멤버 동등성 오염 회귀 방지.

    슬라이스 D 가 Enum 위에 @dataclass(frozen=True)를 얹어 필드 0개 __eq__/__hash__ 가
    멤버를 전부 상호-동등으로 만든 실사고(2026-08-05 실측 True/True/True). resolver 의
    preference 분기가 이 동등성에 걸리므로 쌍별 비동등·해시 구분·값 왕복을 잠근다.
    """
    from auto_trade.scenario.models import EntryExecutionPreference as P

    members = list(P)
    assert len(members) == 3
    for i, a in enumerate(members):
        for b in members[i + 1:]:
            assert a != b, f"{a.name} == {b.name} — enum equality corrupted"
            assert hash(a) != hash(b) or a is b
    assert len({m: m.name for m in members}) == 3
    for m in members:
        assert P(m.value) is m
