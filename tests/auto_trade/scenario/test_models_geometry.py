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


# ── S03 검수 반영(항목 5, Codex REFUTE 4): 04 의 거부 하한 = 왕복 비용 그 자체 ──────────────
#
# 강등된 0.33 배수가 마지막까지 살아 있던 자리가 여기였다: ``bootstrap -> StructuralTargetPolicy
# -> validate_scenario_geometry -> materializer`` 의 범용 거부 경로. 06 은 순보상 > 0 으로
# 통과시키는 후보를 04 가 ``target_inside_cost_floor`` 로 DEFER 했다 = 04 가 06 보다 3 배 빡빡.


def _target_at(candidate, near_edge: float):
    from auto_trade.scenario.models import PayoffPlan, TargetSpec

    target = TargetSpec(
        "tp1", "resistance-1", PriceBand(near_edge, near_edge + 1.0, near_edge + 0.5), 0.5
    )
    return replace_payoff(candidate, PayoffPlan((target,), "structure_trail", 14400))


def _short_target_at(candidate, near_edge: float):
    """SHORT 의 목표 근단은 밴드의 **hi** 다 — 그 끝이 주어진 가격이 되게 조립한다."""
    from auto_trade.scenario.models import PayoffPlan, TargetSpec

    target = TargetSpec(
        "tp1", "support-1", PriceBand(near_edge - 1.0, near_edge, near_edge - 0.5), 0.5
    )
    return replace_payoff(candidate, PayoffPlan((target,), "structure_trail", 14400))


def replace_payoff(candidate, payoff):
    from dataclasses import replace

    return replace(candidate, payoff=payoff)


def test_the_universal_cost_floor_is_the_round_trip_itself_not_a_multiple():
    """왕복 비용을 갚는 목표는 04 를 통과한다(구 하한 = 그 3 배였다).

    기본 정책(수수료 0.0010 + 다리당 지연 0.0001)에서 거부 하한은 그 비용을 정확히 갚는 수익률
    (LONG 0.120072%)이다. 임의 배수(fee/0.33 = 0.303%)는 **거부에도 선택에도** 남지 않는다
    (교정 2차 1) — 그 사이 구간(0.1201%~0.303%)이 구 코드가 죽이던 후보다.
    """
    from auto_trade.scenario.geometry_primitives.structural_target import (
        DEFAULT_STRUCTURAL_TARGET_POLICY,
    )

    policy = DEFAULT_STRUCTURAL_TARGET_POLICY
    floor = policy.min_cost_recovery_reward_fraction_for(Side.LONG)
    old_multiple = policy.round_trip_fee_fraction / policy.max_cost_to_reward
    assert floor < old_multiple
    worst_entry = 101.0  # LONG 밴드 손실측 끝(거리는 가장 불리한 체결에서 잰다)
    between = worst_entry * (1.0 + (floor + old_multiple) / 2.0)
    under = worst_entry * (1.0 + floor / 2.0)

    # 옛 하한(0.303%)에는 못 미치지만 왕복 비용은 갚는 목표 → 통과.
    validate_scenario_geometry(_target_at(_candidate(Side.LONG), between))

    # 비용 자체를 못 갚는 목표 → 여전히 DEFER(시장 조건이지 프로그래밍 오류가 아니다).
    with pytest.raises(BlueprintCannotMaterialize) as excinfo:
        validate_scenario_geometry(_target_at(_candidate(Side.LONG), under))
    assert excinfo.value.code == "target_inside_cost_floor"
    assert excinfo.value.defer is True


def test_the_universal_cost_floor_is_direction_specific():
    """교정 2차 3 — SHORT 하한은 LONG 식이 아니다(진입가가 분모라 대칭이 아니다).

    반례: SHORT 진입 100 · 목표 99.88 은 06 순보상 +0.000072 로 통과인데, LONG 식
    (0.120072%)을 그대로 적용하면 04 가 ``target_inside_cost_floor`` 로 죽였다.
    """
    from auto_trade.scenario.geometry_primitives.structural_target import (
        DEFAULT_STRUCTURAL_TARGET_POLICY,
    )

    policy = DEFAULT_STRUCTURAL_TARGET_POLICY
    long_floor = policy.min_cost_recovery_reward_fraction_for(Side.LONG)
    short_floor = policy.min_cost_recovery_reward_fraction_for(Side.SHORT)
    assert short_floor < long_floor
    worst_entry = 100.0  # SHORT LEG1 밴드의 손실측 끝(band.low)
    # 두 하한 사이의 수익률 — SHORT 계약으로는 통과, LONG 식이었다면 거부였다.
    between_fraction = (short_floor + long_floor) / 2.0
    validate_scenario_geometry(
        _short_target_at(_candidate(Side.SHORT), worst_entry * (1.0 - between_fraction))
    )
    with pytest.raises(BlueprintCannotMaterialize) as excinfo:
        validate_scenario_geometry(
            _short_target_at(
                _candidate(Side.SHORT), worst_entry * (1.0 - short_floor / 2.0)
            )
        )
    assert excinfo.value.code == "target_inside_cost_floor"
