"""Side-specific geometry checks for scenario candidates."""

from __future__ import annotations

from auto_trade.scenario.blueprint import BlueprintCannotMaterialize
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    StructuralTargetPolicy,
    target_reward_fraction,
)
from auto_trade.scenario.models import LegRole, ScenarioCandidate
from auto_trade.strategy.models import Side


def _reward_fraction(candidate: ScenarioCandidate, leg1) -> float:
    """TP1 까지의 거리(진입 대비 분수), **가장 불리한 체결가 기준**.

    LONG 은 진입 밴드의 위쪽 끝(가장 비싸게 사는 경우)에서 목표 밴드의 아래쪽 끝(가장 일찍 닿는
    곳)까지 — 즉 실현 가능한 **최소** 보상이다. SHORT 은 대칭. 중앙(``reference``)으로 재면 실제로는
    하한 안쪽에서 끝나는 기하를 통과시킨다.
    """
    target = candidate.payoff.targets[0].band
    if candidate.side is Side.LONG:
        worst_entry = leg1.band.high
        target_near_edge = target.low
    else:
        worst_entry = leg1.band.low
        target_near_edge = target.high
    return target_reward_fraction(
        entry_price=worst_entry,
        target_near_edge=target_near_edge,
        side=candidate.side,
    )


def validate_scenario_geometry(
    candidate: ScenarioCandidate,
    *,
    target_policy: StructuralTargetPolicy = DEFAULT_STRUCTURAL_TARGET_POLICY,
) -> None:
    by_role = {leg.role: leg for leg in candidate.legs}
    leg1 = by_role.get(LegRole.LEG1)
    if leg1 is None:
        raise BlueprintCannotMaterialize("scenario_leg1_missing")
    leg2 = by_role.get(LegRole.LEG2)
    first_target = (
        candidate.payoff.targets[0].band if candidate.payoff.targets else None
    )
    stop = candidate.invalidation.boundary

    if candidate.side is Side.LONG:
        if stop >= leg1.band.low:
            raise BlueprintCannotMaterialize("long_invalidation_geometry_invalid")
        if leg2 is not None:
            if not stop < leg2.band.low <= leg2.band.high <= leg1.band.low:
                raise BlueprintCannotMaterialize("long_leg2_geometry_invalid")
        if first_target is not None and first_target.low <= leg1.band.high:
            raise BlueprintCannotMaterialize("long_target_geometry_invalid")
    else:
        if stop <= leg1.band.high:
            raise BlueprintCannotMaterialize("short_invalidation_geometry_invalid")
        if leg2 is not None:
            if not leg1.band.high <= leg2.band.low <= leg2.band.high < stop:
                raise BlueprintCannotMaterialize("short_leg2_geometry_invalid")
        if first_target is not None and first_target.high >= leg1.band.low:
            raise BlueprintCannotMaterialize("short_target_geometry_invalid")

    # ADD 레그도 이 단일 관문을 지난다 (codex T3 S1, 2026-08-04): 종전엔 LEG1/LEG2 만 검사해
    # 무효화선을 침범한 ADD 밴드(예: LONG stop=95, ADD=[94,96])가 중앙 검증을 그대로 통과했다.
    # 현행 공용 ladder 생성식은 안전하지만, 이 함수의 계약은 "모든 후보 fail-closed" 이므로
    # 생성 경로와 무관하게 여기서 닫는다. ADD 는 leg1 대비 위치가 자유(되돌림/연장 모두 허용)라
    # 무효화선 침범만 금지한다 — 방향별로 스톱이 밴드 전체보다 불리한 쪽에 있어야 한다.
    for leg in candidate.legs:
        if leg.role is not LegRole.ADD:
            continue
        if candidate.side is Side.LONG:
            if stop >= leg.band.low:
                raise BlueprintCannotMaterialize("long_add_geometry_invalid")
        else:
            if stop <= leg.band.high:
                raise BlueprintCannotMaterialize("short_add_geometry_invalid")

    # ── 비용 하한 (2026-07-26) — 이 파일이 **모든 후보가 반드시 지나는 단일 관문**이다
    # (materializer.py의 ``validate_scenario_geometry`` 호출, 무기가 어떤 경로로 목표를 만들었든
    # 여기를 통과해야 한다 — 숫자 line 참조 대신 symbol로 고정해 편집 drift를 막는다).
    #
    # 왜 무기 쪽이 아니라 여기인가: 목표를 만드는 경로가 최소 4종이다 — 레벨북에서 고르기(11개 무기),
    # 밴드 중심(RF1 envelope-mean), 계산된 투영(BM1 measured-move), 앵커 직결(L2 naked POC).
    # 무기마다 하한을 얹으면 새 무기가 또 우회한다(적대검수가 실제로 4경로 우회를 잡아냈다).
    # 순서 검증과 같은 자리에 두면 **경로와 무관하게** 닫힌다.
    #
    # 왜 이 크기인가 (S03 개정 + 교정 2차, Codex REFUTE 4·R2 항목 3): 하한은 **왕복 집행 비용
    # 그 자체**이고 **방향별**이다(``StructuralTargetPolicy.min_cost_recovery_reward_fraction_for``
    # = 06 의 ``net_reward > 0`` 과 같은 함수). 구 하한은 목표 **선택** 배수
    # (``fee / max_entry_cost_r`` = 0.303%)를 이 **거부** 경로에도 썼고, 그래서 04 가 06 보다 3 배
    # 빡빡했다. 1 차 교정은 그 배수를 걷어냈지만 LONG 식(``2φ/(1−φ)``)을 SHORT 에도 적용해,
    # 06 이 순보상 +0.000072 로 통과시키는 SHORT(진입 100 · 목표 99.88)를 여기서 죽였다 —
    # 이제 방향을 넘겨 같은 부등식을 푼다. 0.33 배수는 목표 하한 어디에도 남아 있지 않다.
    # 거리는 **가장 불리한 체결**에서 잰다 — 진입은 밴드고, 밴드 끝에서 체결되면 중앙 기준 하한은
    # 샌다(적대검수가 A·S 무기에서 실측한 누수: 밴드폭 0.25%면 실효 배수가 3.03x → 1.25x 로 붕괴).
    #
    # ValueError 가 아니라 DEFER 로 낸다: 위의 순서 위반들은 무기가 잘못 만든 **프로그래밍 오류**지만,
    # "지금 이 가격에서는 수수료를 넘는 목표가 없다"는 **시장 조건**이고 다음 틱이면 달라진다.
    # 둘을 같은 예외로 내면 퍼널 진단이 오염된다(적대검수 지적).
    if first_target is None:
        return
    reward = _reward_fraction(candidate, leg1)
    if reward <= target_policy.min_cost_recovery_reward_fraction_for(candidate.side):
        raise BlueprintCannotMaterialize("target_inside_cost_floor", defer=True)


__all__ = ["validate_scenario_geometry"]
