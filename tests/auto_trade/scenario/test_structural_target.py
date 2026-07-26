"""TP 목표의 비용 하한 계약 (2026-07-26).

**왜 존재하나.** 라이브 공개데이터 실측(6심볼×양방향=12면, 프로덕션 fetch limit)에서 무기가 고르던
TP1 은 중앙 0.058%, **12건 중 7건이 왕복 수수료 0.08% 보다 가까웠다** — 정확히 맞아도 손실인 목표다.
파이프라인 어디에도 이를 막는 게이트가 없었다(`validate_scenario_geometry`=순서만, `cost_edge_pending`
=해소자 없음, `RiskLimits.max_entry_cost_r`=스톱 거리만). 이 파일은 그 구멍을 계약으로 막는다.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.levels.models import (
    Level,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.risk.models import RiskLimits
from auto_trade.scenario.geometry_primitives.structural_target import (
    StructuralTargetPolicy,
    MIN_TARGET_REWARD_FRACTION,
    nearest_target_clearing_cost,
    target_clears_cost,
)
from auto_trade.strategy.models import Side

WM = datetime(2026, 7, 26, tzinfo=timezone.utc)


def _level(role: LevelRole, lo: float, hi: float) -> Level:
    return Level(
        id=f"lvl-{role.value}-{lo}-{hi}",
        symbol="BTCUSDT",
        role=role,
        kind=LevelKind.VPVR_HVN,
        lo=lo,
        mid=(lo + hi) / 2.0,
        hi=hi,
        base_strength=0.8,
        uncertainty=0.1,
        evidence=LevelEvidence(),
        provenance=(
            LevelProvenance(
                source="vpvr",
                timeframe="1h",
                observed_at=WM,
                confirmed_at=WM,
                input_frame_id="frame-t",
            ),
        ),
    )


# ── 임계는 유도값이지 자유 파라미터가 아니다 ─────────────────────────────


def test_default_threshold_identity_is_locked_across_layer_defaults():
    """직접 조립용 기본값은 동일하고, 프로덕션 값은 bootstrap 주입 테스트가 별도로 잠근다."""
    from auto_trade.manage.payoff import PayoffConfig
    from auto_trade.scenario.geometry_primitives.ladder import LadderConfig

    limits = RiskLimits()
    payoff = PayoffConfig()
    ladder = LadderConfig()

    # ① 왕복 수수료가 네 곳에서 같은 값
    assert payoff.round_trip_fee_fraction == pytest.approx(limits.round_trip_fee_fraction)
    assert ladder.round_trip_fee_fraction == pytest.approx(limits.round_trip_fee_fraction)
    # ② 비용 배수(1/0.33)가 스톱·사다리·목표에서 같은 값
    assert payoff.min_stop_fee_mult == pytest.approx(1.0 / limits.max_entry_cost_r)
    assert ladder.min_rung_fee_multiple == pytest.approx(1.0 / limits.max_entry_cost_r)
    # ③ 목표 하한 = ①×②  (보상 쪽에 리스크 쪽 불변식을 대칭 적용한 것)
    assert MIN_TARGET_REWARD_FRACTION == pytest.approx(
        limits.round_trip_fee_fraction / limits.max_entry_cost_r
    )
    # ④ 스톱 쪽이 실제로 소비하는 값과 동일한 물리량 (동어반복 아님 — 소비 필드끼리 비교).
    #    지연 가정이 주입되지 않은 기본 조립에서는 비용 == 수수료라 두 하한이 정확히 같다.
    assert payoff.round_trip_cost() == pytest.approx(payoff.round_trip_fee_fraction)
    assert MIN_TARGET_REWARD_FRACTION == pytest.approx(
        payoff.round_trip_cost() * payoff.min_stop_fee_mult
    )
    # ⑤ FEE-1: 지연이 주입되면 **스톱 하한만** 그만큼 넓어진다(목표 하한은 수수료 그대로 — 집행
    #    tail 은 04 feasibility 소유라 이중 계상 금지). 두 하한이 갈리는 방향을 못박는다.
    with_latency = PayoffConfig(round_trip_cost_fraction=limits.round_trip_fee_fraction + 0.0002)
    assert with_latency.round_trip_cost() > with_latency.round_trip_fee_fraction
    assert (
        with_latency.round_trip_cost() * with_latency.min_stop_fee_mult
        > MIN_TARGET_REWARD_FRACTION
    )


def test_threshold_actually_clears_the_round_trip_fee():
    # 하한이 수수료보다 낮으면 게이트가 있으나 마나다 — 3배 이상이어야 한다(0.33 의 역수).
    limits = RiskLimits()
    assert MIN_TARGET_REWARD_FRACTION > limits.round_trip_fee_fraction
    # 왕복 0.10%(taker 0.05% x 2, Binance USDⓈ-M Regular User) / 0.33 = 0.3030%.
    assert MIN_TARGET_REWARD_FRACTION == pytest.approx(0.003030, abs=1e-6)


def test_runtime_fee_policy_changes_the_floor_without_importing_risk():
    policy = StructuralTargetPolicy(
        round_trip_fee_fraction=0.0012,
        max_cost_to_reward=0.33,
    )

    assert policy.min_target_reward_fraction == pytest.approx(0.0012 / 0.33)
    borderline = _level(LevelRole.RESISTANCE, 100.30, 100.40)
    assert target_clears_cost(
        borderline,
        reference=100.0,
        side=Side.LONG,
        policy=policy,
    ) is False


def test_runtime_target_policy_prices_the_ladder_from_the_same_values():
    from auto_trade.scenario.geometry_primitives.ladder import LadderConfig

    policy = StructuralTargetPolicy(
        round_trip_fee_fraction=0.0012,
        max_cost_to_reward=0.25,
    )
    ladder = LadderConfig.from_target_policy(policy)

    assert ladder.round_trip_fee_fraction == pytest.approx(0.0012)
    assert ladder.min_rung_fee_multiple == pytest.approx(4.0)


# ── target_clears_cost: 밴드의 가까운 쪽 끝으로 잰다 ──────────────────────


def test_long_measures_from_the_near_edge_not_the_middle():
    # 밴드 [100.1, 100.5] 의 mid 는 100.3(0.30% — 통과)이지만 lo 는 100.1(0.10% — 미달).
    # 밴드 안 아무 가격에서나 체결될 수 있으므로 보수적인 lo 로 재야 한다.
    level = _level(LevelRole.RESISTANCE, 100.1, 100.5)
    assert target_clears_cost(level, reference=100.0, side=Side.LONG) is False


def test_short_measures_from_the_near_edge_too():
    level = _level(LevelRole.SUPPORT, 99.5, 99.9)  # hi=99.9 -> 0.10% 미달
    assert target_clears_cost(level, reference=100.0, side=Side.SHORT) is False


@pytest.mark.parametrize(
    "side,lo,hi,reference,expected",
    (
        (Side.LONG, 100.31, 100.9, 100.0, True),    # lo 0.31% > 0.3030%
        (Side.LONG, 100.30, 100.9, 100.0, False),   # lo 0.30% < 0.3030%
        (Side.SHORT, 99.1, 99.69, 100.0, True),     # hi 0.31%
        (Side.SHORT, 99.1, 99.70, 100.0, False),    # hi 0.30%
    ),
)
def test_boundary_is_inclusive_at_the_floor(side, lo, hi, reference, expected):
    role = LevelRole.RESISTANCE if side is Side.LONG else LevelRole.SUPPORT
    assert target_clears_cost(_level(role, lo, hi), reference=reference, side=side) is expected


@pytest.mark.parametrize("reference", (0.0, -1.0))
def test_non_positive_reference_never_qualifies(reference):
    # 0 나눗셈 방지 + fail-closed: 기준가가 불가용이면 목표를 승인하지 않는다.
    level = _level(LevelRole.RESISTANCE, 100.25, 100.9)
    assert target_clears_cost(level, reference=reference, side=Side.LONG) is False


# ── nearest_target_clearing_cost: 거부가 아니라 다음 구조로 민다 ─────────


def test_pushes_past_a_sub_cost_target_to_the_next_structure():
    """핵심 거동: 가까운 노이즈 목표를 버리고 그 다음 진짜 목표를 고른다(거부 아님).

    실측 예 재현 — BTCUSDT LONG 은 3m@0.001% 가 최근접이었고 그 다음이 4h@0.591% 였다.
    """
    noise = _level(LevelRole.RESISTANCE, 100.001, 100.002)
    real = _level(LevelRole.RESISTANCE, 100.59, 100.65)
    far = _level(LevelRole.RESISTANCE, 101.9, 102.0)
    picked = nearest_target_clearing_cost(
        [far, noise, real], reference=100.0, side=Side.LONG
    )
    assert picked is real  # 노이즈는 건너뛰되 가장 먼 것도 아닌, 하한 위 최근접


def test_short_mirror_picks_the_nearest_qualifying_below():
    noise = _level(LevelRole.SUPPORT, 99.98, 99.99)
    real = _level(LevelRole.SUPPORT, 99.5, 99.6)
    far = _level(LevelRole.SUPPORT, 98.0, 98.1)
    picked = nearest_target_clearing_cost(
        [far, noise, real], reference=100.0, side=Side.SHORT
    )
    assert picked is real


def test_returns_none_only_when_nothing_clears():
    # 하한을 넘는 후보가 하나도 없으면 None -> 각 무기의 기존 "목표 없음" 경로(BlueprintCannot-
    # Materialize)가 동작한다. 새 실패 모드가 아니다.
    only_noise = [
        _level(LevelRole.RESISTANCE, 100.01, 100.02),
        _level(LevelRole.RESISTANCE, 100.1, 100.2),
    ]
    assert nearest_target_clearing_cost(only_noise, reference=100.0, side=Side.LONG) is None


def test_empty_candidates_is_none_not_an_error():
    assert nearest_target_clearing_cost([], reference=100.0, side=Side.LONG) is None


def test_selection_is_deterministic_across_input_order():
    a = _level(LevelRole.RESISTANCE, 100.4, 100.5)
    b = _level(LevelRole.RESISTANCE, 100.6, 100.7)
    assert nearest_target_clearing_cost([a, b], reference=100.0, side=Side.LONG) is a
    assert nearest_target_clearing_cost([b, a], reference=100.0, side=Side.LONG) is a


def test_equal_price_selection_uses_level_id_as_replay_tiebreak():
    a = _level(LevelRole.RESISTANCE, 100.4, 100.5)
    b = Level(
        id="aaa-stable-winner",
        symbol=a.symbol,
        role=a.role,
        kind=a.kind,
        lo=a.lo,
        mid=a.mid,
        hi=a.hi,
        base_strength=a.base_strength,
        uncertainty=a.uncertainty,
        evidence=a.evidence,
        provenance=a.provenance,
    )

    forward = nearest_target_clearing_cost(
        [a, b], reference=100.0, side=Side.LONG
    )
    reverse = nearest_target_clearing_cost(
        [b, a], reference=100.0, side=Side.LONG
    )
    assert forward is b
    assert reverse is b
