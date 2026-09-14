"""42g — R4'' management (ADD) intent evaluation: the single risk-increase gate.

evaluate_management_intent mirrors the entry evaluator (same min-combine + reservation) but on
*blended* coordinates and with the S1 hardening (F1-F5): an ADD inherits the position's single
isolated leverage (F1), is sized at the worst-fill band extreme (F2), needs the whole band clear
of the stop (F3), nets its already-open risk out of the per-trade R budget (F4), and requires a
context that matches the durable portfolio exactly (F5). LONG/SHORT are symmetric.
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.position.intent import ManageIntent, build_add_intent
from auto_trade.position.models import ProposedGeometry, Situation, SituationFact
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.priority import resolve_manage_action
from auto_trade.risk.management import (
    build_open_position_context,
    evaluate_management_intent,
    expected_manage_intent_payload_digest,
)
from auto_trade.risk.models import (
    OpenPositionContext,
    PortfolioRiskSnapshot,
    PositionRisk,
    ReservationState,
    RiskLimits,
    RiskReservation,
    VenueBracket,
)
from auto_trade.setup.edge import CellKey, EdgeEstimate
from auto_trade.setup.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 16, 12, 2, tzinfo=timezone.utc)


def _cell_key(*, side: Side = Side.LONG):
    return CellKey(strategy_id="A_pullback_swing", regime="trend", side=side, style="swing")


def _intent(**overrides):
    base = dict(
        manage_intent_id="mngi-00000000000000000001",
        payload_digest="digest-recomputed-below",
        decision_id="decision-1",
        idempotency_key="idem-1",
        position_id="position-1",
        position_version=7,
        scenario_id="scenario-1",
        # 42i-f judgment 2: leg_id = the PARENT position leg (shared by every add); the consumption
        # bookkeeping keys on the DISTINCT planned add-leg id instead.
        leg_id="leg-1",
        planned_add_leg_id="add-leg-2",
        symbol="BTCUSDT",
        side=Side.LONG,
        cell_key=_cell_key(),
        add_band=(90.0, 100.0),
        created_at=NOW - timedelta(seconds=1),
        expires_at=NOW + timedelta(seconds=60),
    )
    base.update(overrides)
    intent = ManageIntent(**base)
    return replace(intent, payload_digest=expected_manage_intent_payload_digest(intent))


def _position(**overrides):
    base = dict(
        position_id="position-1",
        position_version=7,
        symbol="BTCUSDT",
        side=Side.LONG,
        open_quantity=2.0,
        entry_price=100.0,
        current_stop=80.0,
        leverage=4.0,
        consumed_leg_ids=(),
        unknown_order_count=0,
    )
    base.update(overrides)
    return OpenPositionContext(**base)


def _position_risk(**overrides):
    base = dict(
        position_id="position-1",
        position_version=7,
        symbol="BTCUSDT",
        side=Side.LONG,
        quantity=2.0,
        entry_price=100.0,
        mark_price=100.0,
        stop_price=80.0,
        leverage=4,
        correlation_cluster="btc-beta",
    )
    base.update(overrides)
    return PositionRisk(**base)


def _edge(**overrides):
    values = dict(
        strategy_id="A_pullback_swing",
        scenario_id="scenario-1",
        regime="trend",
        side=Side.LONG,
        style="swing",
        graduated=True,
        calibration_band="B",
        liquidity_state="normal",
        n_eff=100.0,
        gross_r_mean=1.2,
        cost_r=0.1,
        funding_r=0.0,
        net_r_mean=1.1,
        net_r_lcb=1.0,
        gross_r_lcb=1.2,
        cost_r_tail=0.2,
        capacity_notional=100_000.0,
        calibrated_at=NOW - timedelta(days=1),
        expires_at=NOW + timedelta(hours=1),
        model_version="edge-v1",
        provenance=("locked-walk-forward",),
    )
    values.update(overrides)
    if "gross_r_lcb" not in overrides:
        values["gross_r_lcb"] = values["net_r_lcb"] + values["cost_r_tail"] + values["funding_r"]
    return EdgeEstimate(**values)


def _feasibility(**overrides):
    values = dict(
        scenario_id="scenario-1",
        as_of=NOW - timedelta(seconds=1),
        expires_at=NOW + timedelta(seconds=30),
        liquidity_state="normal",
        spread_r=0.01,
        expected_impact_r=0.02,
        impact_tail_r=0.05,
        fill_probability=0.8,
        adverse_selection_r=0.02,
        participation_cap=0.1,
        capacity_notional=100_000.0,
        assumed_notional=100_000.0,
        latency_budget_ms=500,
        gap_through_r=0.1,
        cancel_risk=0.05,
        quality=FeasibilityQuality.VALID,
        provenance=("public-depth-replay",),
        # S03: ADD 레인의 R 분모 = R_pos(|worst fill − 현 스톱|). 이 픽스처 기하가 그 값이다.
        r_denominator_quote=1.0,
    )
    values.update(overrides)
    return ExecutionFeasibility(**values)


def _portfolio(
    *,
    positions=None,
    reservations=(),
    kill=False,
    daily=0.0,
    drawdown=0.0,
    as_of=NOW,
    protection_debt_quantity=0.0,
    correlation_clusters=None,
    available_balance=8_000.0,
):
    if positions is None:
        positions = (_position_risk(),)
    return PortfolioRiskSnapshot(
        version=3,
        as_of=as_of,
        equity=10_000.0,
        available_balance=available_balance,
        daily_pnl=daily,
        drawdown_fraction=drawdown,
        positions=positions,
        reservations=reservations,
        kill_entries=kill,
        kill_epoch=4,
        allowed_symbols=frozenset({"BTCUSDT"}),
        bracket_version="brackets-v1",
        health_version="health-v1",
        correlation_clusters=correlation_clusters or {"BTCUSDT": "btc-beta"},
        protection_debt_quantity=protection_debt_quantity,
    )


def _bracket(**overrides):
    values = dict(
        symbol="BTCUSDT",
        version="brackets-v1",
        max_notional=1_000_000.0,
        max_leverage=20,
        maintenance_margin_rate=0.004,
        maintenance_amount=0.0,
        margin_mode="isolated",
        as_of=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(hours=1),
        # ADD-1 venue order grid — fine step / permissive minimums, because these fixtures exercise
        # the BLENDED BUDGET gates at a synthetic ~100 price. The dust filters have their own tests.
        step_size=0.001,
        min_quantity=0.001,
        min_notional=5.0,
    )
    values.update(overrides)
    return VenueBracket(**values)


def _evaluate(**overrides):
    kwargs = dict(
        intent=_intent(),
        position=_position(),
        edge=_edge(),
        feasibility=_feasibility(),
        portfolio=_portfolio(),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )
    kwargs.update(overrides)
    return evaluate_management_intent(**kwargs)


# ============================ allow path =====================================


def _same_group_reservation(**overrides):
    """An ACTIVE reservation in this scenario's OWN reservation group (a sibling ladder rung)."""
    values = dict(
        reservation_id="sibling-reservation",
        group_id="reserve-scenario-1",
        intent_id="sibling-intent",
        intent_payload_digest="sibling-digest",
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=40.0,
        notional=200.0,
        initial_margin=50.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(seconds=1),
        expires_at=NOW + timedelta(seconds=5),
    )
    values.update(overrides)
    return RiskReservation(**values)


def test_the_add_lane_is_bounded_by_the_allocation_it_binds_to():
    """S07 검수 (Codex ① — "ADD 레인도 동일 cap"): ADD 도 배분이 준 R 밖으로 자라지 않는다.

    ADD 는 공동 배분 벡터의 **자유 열이 아니다** — R4 §2-c 항목 4 가 ADD 를 부모 포지션과 같은
    셋업 열에 놓기 때문이다. 그래서 이 레인이 무는 상한은 04 배치 결속의 ``allocated_r`` = 그 해가
    **쓰지 않고 남긴 공유 자본**이다: 마지막 공동 해가 남긴 여유 안에서만 자란다.

    결속이 없으면 상한도 없다(구 행·관리 단독 기동) — 기록되지 않은 상한은 0 상한이 아니다.
    """
    from auto_trade.risk.joint_allocation import AllocationBinding

    calm = _evaluate()
    assert calm.allowed
    unit_cash = _portfolio().equity * max(RiskLimits().style_base_r.values())
    consumed_r = calm.approval.risk_cash / unit_cash

    generous = _evaluate(
        allocation_binding=AllocationBinding("a", "b", allocated_r=consumed_r * 100.0)
    )
    assert generous.allowed
    # A ceiling above every other candidate is a no-op — never a size increase.
    assert generous.approval.quantity == pytest.approx(calm.approval.quantity)

    halved = _evaluate(
        allocation_binding=AllocationBinding("a", "b", allocated_r=consumed_r / 2.0)
    )
    assert halved.allowed
    assert halved.approval.quantity == pytest.approx(calm.approval.quantity / 2.0)
    assert halved.approval.allocation_version == "a"
    assert halved.approval.distribution_digest == "b"

    # The last solve left nothing: the ADD cannot claim capacity the allocation never granted.
    exhausted = _evaluate(
        allocation_binding=AllocationBinding("a", "b", allocated_r=0.0)
    )
    assert exhausted.allowed is False
    assert "no_addable_quantity" in exhausted.reasons


def test_a_hazard_multiplier_halves_the_add_increment_instead_of_collapsing_it():
    """HF-3: a hazard must SHRINK an ADD by the multiplier, not collapse its budget.

    SCOPE (FIX-D): "not deny" here means not denied for a BUDGET-COORDINATE reason — the defect below.
    A hazard CAN still deny by shrinking the leg under an absolute ADD-1 floor
    (``below_venue_minimum`` / ``add_below_min_unit``); that is pinned in
    ``test_venue_quantity_filter.py`` and in the subnormal-multiplier test above.

    Calm baseline (asserted by the test below): per-trade R = 10_000 * 0.01 = 100, the existing leg
    nets 40 out of it (F4), so the increment budget is 60 -> qty 3.0 at a stop distance of 20.

    History of this assertion. The first wiring shrank ``RiskLimits`` for the ADD lane: budget
    0.5*100 = 50 minus the FULL existing 40 = 10 -> qty 0.5 (and with a slightly larger existing leg,
    <= 0 = ``no_addable_quantity``). HF-2 coupled the two R terms, which fixed THIS fixture but left
    the defect alive in the other two terms of the same sum (see the two tests below). HF-3 applies the
    multiplier ONCE to the min-combine's winning notional instead, so the ADD is exactly ``m`` times
    the calm ADD whatever bound it: 0.5 * 300 = 150 notional -> qty 1.5, risk 30, and the blended risk
    40+30 = 70 is still inside the UNSCALED per-trade cap of 100.
    """
    calm = _evaluate()
    assert calm.allowed
    assert calm.approval.quantity == pytest.approx(3.0)
    assert calm.approval.risk_cash == pytest.approx(60.0)

    hazard = _evaluate(size_multiplier=0.5)
    assert hazard.allowed is True, "a hazard must not manufacture a budget-coordinate deny"
    assert hazard.approval.quantity == pytest.approx(1.5)  # exactly half the calm increment
    assert hazard.approval.risk_cash == pytest.approx(30.0)
    assert hazard.approval.notional == pytest.approx(150.0)
    assert hazard.approval.leverage == pytest.approx(4.0)  # inherited, unscaled (F1)
    assert hazard.approval.initial_margin == pytest.approx(37.5)  # 150 / 4 — also exactly half
    # The blended position still sits inside the UNSCALED per-trade cap (never more permissive).
    assert 40.0 + hazard.approval.risk_cash <= 100.0
    # Neutral multiplier = byte-identical judgment.
    assert _evaluate(size_multiplier=1.0).approval == calm.approval


def test_a_hazard_cannot_collapse_the_group_budget_of_an_add_with_sibling_reservations():
    """HF-3 S2-1(a) reproduction (RED before the fix): the group budget mixes two coordinate systems.

    ``remaining_group = group_cap - (SUM(active reservation risk) + existing_leg_risk)``. Scaling the
    LIMITS scales the cap and (after HF-2) the existing leg, but an already-reserved sibling rung's
    ``risk_cash`` is a durable CASH number that no multiplier touches — so the sum became
    ``m*cap - SIGMA_R - m*X`` and went NEGATIVE whenever ``SIGMA_R > m*(cap - X)``. Here cap=100,
    SIGMA_R=40, X=40: calm leaves 20 of group budget (qty 1.0), while the old hazard path computed
    50 - 40 - 20 = -10 -> 0 -> ``no_addable_quantity``. A hazard manufacturing a BUDGET refusal out of
    mixed coordinate systems is exactly what this axis is forbidden to do (it may still refuse on an
    absolute ADD-1 floor — a different, intended cause; FIX-D).
    """
    portfolio = _portfolio(reservations=(_same_group_reservation(),))

    calm = _evaluate(portfolio=portfolio)
    assert calm.allowed, calm.reasons
    assert "group_budget" in calm.approval.constraint_bindings
    assert calm.approval.quantity == pytest.approx(1.0)  # 20 of R left / 20 stop distance
    assert calm.approval.risk_cash == pytest.approx(20.0)

    hazard = _evaluate(portfolio=portfolio, size_multiplier=0.5)
    assert hazard.allowed is True, hazard.reasons
    assert hazard.approval.quantity == pytest.approx(0.5)  # exactly half, not a denial
    assert hazard.approval.risk_cash == pytest.approx(10.0)
    # The winner label still names the cap that was actually tightest (unscaled fact, not a hazard).
    assert "group_budget" in hazard.approval.constraint_bindings


@pytest.mark.parametrize(
    "overrides,binding",
    [
        ({"intent": _intent(max_add_quantity=1.5)}, "proof_cushion"),
        ({"portfolio": _portfolio(available_balance=50.0)}, "margin_capacity"),
    ],
)
def test_a_hazard_shrinks_by_exactly_the_multiplier_on_a_non_r_binding_cap(overrides, binding):
    """HF-3 S2-2 reproduction (RED before the fix): a NON-R binding cap made the hazard a NO-OP.

    Scaling ``RiskLimits`` only moves the ``trade_risk`` / ``group_budget`` candidates. When the
    min-combine winner is any other cap — here the PYR-1 proof cushion (1.5 units = 150 notional) and
    the inherited-leverage margin capacity (50 available * 4x = 200 notional) — the scaled R candidates
    stayed ABOVE it, so the winner was unchanged and a FOMC release sized the ADD exactly as a calm
    tape would. The multiplier is now applied to the winner itself, so the shrink is exactly ``m``
    regardless of which budget won.
    """
    calm = _evaluate(**overrides)
    assert calm.allowed, calm.reasons
    assert binding in calm.approval.constraint_bindings

    hazard = _evaluate(**overrides, size_multiplier=0.5)
    assert hazard.allowed is True, hazard.reasons
    assert hazard.approval.quantity == pytest.approx(calm.approval.quantity * 0.5)
    assert hazard.approval.notional == pytest.approx(calm.approval.notional * 0.5)
    assert hazard.approval.risk_cash == pytest.approx(calm.approval.risk_cash * 0.5)
    assert hazard.approval.initial_margin == pytest.approx(calm.approval.initial_margin * 0.5)
    # The binding label describes the book, not the hazard: same winner as the calm evaluation.
    assert hazard.approval.constraint_bindings == calm.approval.constraint_bindings


def test_a_hazard_never_writes_a_shrunken_cap_into_the_durable_reservation():
    """HF-3 S2-3: the caps a reservation row carries must be the UNSCALED policy caps.

    ``SqliteEffectStore.prepare`` folds a new leg's cap with ``MIN(group_risk_cap_cash)`` over the
    group's active rows (``infra/effect_store.py``), so a hazard-scaled cap persisted by one rung
    becomes the EFFECTIVE cap for every later rung of the same scenario — including a calm one, which
    would then be refused with ``ReservationCapExceeded`` (a refusal the ADD lane does not even
    attribute to the hazard). Sizing the leg down must not rewrite the policy cap.
    """
    calm = _evaluate()
    hazard = _evaluate(size_multiplier=0.5)

    assert calm.reservation.group_risk_cap_cash == pytest.approx(100.0)  # equity * risk_fraction
    assert hazard.reservation.group_risk_cap_cash == pytest.approx(
        calm.reservation.group_risk_cap_cash
    )
    for name in (
        "portfolio_risk_cap_cash",
        "cluster_risk_cap_cash",
        "portfolio_margin_cap_cash",
    ):
        assert getattr(hazard.reservation, name) == pytest.approx(
            getattr(calm.reservation, name)
        ), name
    # Only the leg's OWN consumption shrinks (that is the whole point of the axis).
    assert hazard.reservation.risk_cash == pytest.approx(calm.reservation.risk_cash * 0.5)
    assert hazard.reservation.notional == pytest.approx(calm.reservation.notional * 0.5)


@pytest.mark.parametrize("bad", [0.0, -0.5, 1.5, float("nan"), float("inf"), True])
def test_a_relaxing_or_corrupt_size_multiplier_fails_loud(bad):
    # Shrink-only by contract: a multiplier above 1 would RELAX a risk budget and a non-finite one
    # would silently distort sizing.
    with pytest.raises(ValueError):
        _evaluate(size_multiplier=bad)


def test_a_multiplier_that_shrinks_below_representable_size_refuses_with_a_typed_reason():
    """The dust boundary refuses instead of raising out of ``quantity_from_risk``.

    Unreachable through the policy (``hazard_size_multiplier`` floors the composition at 1e-6), so
    this pins the GUARDS — both of them, in the order the resolution meets them:

    * 1e-320 still sizes a REPRESENTABLE risk fraction, so it clears ``hazard_shrunk_to_dust`` and is
      then caught by the ADD-1 venue grid: a 3e-318 unit is far below one 0.001 step, hence
      ``below_venue_minimum``. (Before ADD-1 this case was ALLOWED and produced exactly the
      unsubmittable sliver the surgery removes.)
    * 1e-323 underflows the risk fraction itself, which is the hazard factor's own typed denial.
    """
    unsubmittable = _evaluate(size_multiplier=1e-320)
    assert not unsubmittable.allowed
    assert unsubmittable.reasons == ("below_venue_minimum",)
    dust = _evaluate(size_multiplier=1e-323)
    assert not dust.allowed
    assert dust.reasons == ("hazard_shrunk_to_dust",)


def test_add_produces_blended_approval_and_reservation():
    # per-trade R = 10_000 * 0.01 = 100; existing open risk = 2 * |100-80| = 40 (F4),
    # so the blended add budget is 60. worst-fill (F2) LONG = band high = 100, stop 80 =>
    # stop distance 20 => qty 3, notional 300, risk 60. leverage is the position's 4 (F1).
    decision = _evaluate()
    assert decision.allowed
    approval = decision.approval
    reservation = decision.reservation
    assert approval.intent_id == _intent().manage_intent_id
    assert approval.intent_payload_digest == _intent().payload_digest
    assert approval.approved_entry_price == pytest.approx(100.0)  # worst-fill band high (F2)
    assert approval.stop_price == pytest.approx(80.0)  # existing current_stop
    assert approval.quantity == pytest.approx(3.0)
    assert approval.notional == pytest.approx(300.0)
    assert approval.risk_cash == pytest.approx(60.0)  # per-trade R (100) minus open risk (40)
    assert approval.leverage == pytest.approx(4.0)  # inherited (F1)
    assert approval.initial_margin == pytest.approx(75.0)  # 300 / 4
    assert approval.constraint_bindings == ("trade_risk", "group_budget")  # order fixed (F7)
    assert reservation.group_id == "reserve-scenario-1"
    assert reservation.allocation_frac == pytest.approx(1.0)


def test_proof_cushion_bound_enters_min_combine_and_can_only_reduce():
    # PYR-1 (quant S1): the 08 cushion bound rides the intent and enters 06 as ONE MORE candidate.
    # Baseline (no bound) sizes 3.0; a 1.5 bound binds and halves it, and the binding is reported.
    baseline = _evaluate()
    assert baseline.approval.quantity == pytest.approx(3.0)

    bounded = _evaluate(intent=_intent(max_add_quantity=1.5))
    assert bounded.allowed
    assert bounded.approval.quantity == pytest.approx(1.5)
    assert bounded.approval.notional == pytest.approx(150.0)  # 1.5 @ worst-fill 100
    assert "proof_cushion" in bounded.approval.constraint_bindings

    # A bound ABOVE every existing budget changes nothing — it can only ever reduce (no cap relaxed).
    loose = _evaluate(intent=_intent(max_add_quantity=99.0))
    assert loose.approval.quantity == pytest.approx(baseline.approval.quantity)
    assert loose.approval.risk_cash == pytest.approx(baseline.approval.risk_cash)
    assert "proof_cushion" not in loose.approval.constraint_bindings


def test_a_tampered_cushion_bound_fails_the_payload_digest():
    # The bound is economic (it caps sizing), so it is inside the canonical digest: swapping it
    # post-hash is a digest mismatch, not a silently larger add.
    honest = _intent(max_add_quantity=1.5)
    tampered = replace(honest, max_add_quantity=9.0)
    decision = _evaluate(intent=tampered)
    assert not decision.allowed
    assert "manage_intent_payload_digest_mismatch" in decision.reasons


#: These two fee-floor tests price a target 0.33% above the band against an 11-point stop — an RR
#: of 0.03 that the reward-to-risk floor (added 2026-09-05) would deny on its own. The floor is
#: parked at a token positive value so the assertions still isolate the FEE floor's verdict.
# S03: RR 하한은 기준값으로 강등돼 판정에 참여하지 않으므로 "수수료 축만" 픽스처는 기본 한도와
# 같아졌다. 이름은 그 축이 무엇을 재는지 계속 가리키므로 유지한다.
_FEE_FLOOR_ONLY = RiskLimits()


def test_add_target_fee_floor_uses_the_current_execution_tail():
    intent = _intent(
        add_band=(90.0, 91.0),
        target_near_edge=91.30,
    )
    position = _position(current_stop=80.0)
    allowed = _evaluate(
        intent=intent,
        position=position,
        limits=_FEE_FLOOR_ONLY,
        feasibility=_feasibility(
            spread_r=0.0, impact_tail_r=0.0, adverse_selection_r=0.0, gap_through_r=0.0
        ),
    )
    denied = _evaluate(
        intent=intent,
        position=position,
        limits=_FEE_FLOOR_ONLY,
        feasibility=_feasibility(
            spread_r=0.0,
            impact_tail_r=0.0,
            adverse_selection_r=0.0,
            # S03: 픽스처 feasibility 의 생산 분모는 1.0 이므로 tail 0.25R = 금액 0.25 다.
            # 그만큼 판정 앵커가 밀리면 목표 91.30 의 순보상이 왕복 수수료 밑으로 떨어진다.
            gap_through_r=0.25,
        ),
    )

    assert allowed.allowed
    assert not denied.allowed
    assert "target_cannot_pay_round_trip" in denied.reasons


def test_a_low_reward_to_risk_add_is_no_longer_denied_but_is_recorded():
    """S03 재표현 — ADD 레인도 진입 레인과 **같은 계약**을 읽으므로 RR 하한 강등도 같이 받는다.

    밴드 (90, 91)·스톱 80·tail 0 → 불리한 체결 91, 리스크 11. 목표 103.0 은 RR 1.09 로 구
    게이트가 거부하던 기하이지만, 순보상(12 − 왕복 수수료)이 양수이므로 이제 통과한다. 옛
    게이트가 무엇을 했을지는 ``geometry.baseline.would_deny`` 관측치로 남는다.
    """
    zero_tail = _feasibility(
        spread_r=0.0, impact_tail_r=0.0, adverse_selection_r=0.0, gap_through_r=0.0
    )
    position = _position(current_stop=80.0)
    low_rr = _evaluate(
        intent=_intent(add_band=(90.0, 91.0), target_near_edge=103.0),
        position=position,
        feasibility=zero_tail,
    )
    admitted = _evaluate(
        intent=_intent(add_band=(90.0, 91.0), target_near_edge=105.0),
        position=position,
        feasibility=zero_tail,
    )
    assert low_rr.allowed
    assert low_rr.geometry.gross_rr == pytest.approx(12.0 / 11.0)
    assert "reward_to_risk_below_floor" in low_rr.geometry.baseline.would_deny
    assert admitted.allowed
    assert admitted.geometry.baseline.would_deny == ()


def test_a_low_reward_to_risk_short_add_is_recorded_not_denied():
    """S03 재표현 — SHORT 대칭. 밴드 (109, 110)·스톱 120·tail 0 → 불리한 체결 109, 리스크 11.
    목표 97.0 은 RR 1.09 로 구 게이트가 거부하던 기하이며 이제는 기준값 관측치로만 남는다."""
    zero_tail = _feasibility(
        spread_r=0.0, impact_tail_r=0.0, adverse_selection_r=0.0, gap_through_r=0.0
    )
    position = _position(side=Side.SHORT, entry_price=100.0, current_stop=120.0)
    position_risk = _position_risk(
        side=Side.SHORT, entry_price=100.0, mark_price=100.0, stop_price=120.0
    )
    common = dict(
        position=position,
        edge=_edge(side=Side.SHORT),
        feasibility=zero_tail,
        portfolio=_portfolio(positions=(position_risk,)),
    )
    denied = _evaluate(
        intent=_intent(
            side=Side.SHORT,
            cell_key=_cell_key(side=Side.SHORT),
            add_band=(109.0, 110.0),
            target_near_edge=97.0,
        ),
        **common,
    )
    admitted = _evaluate(
        intent=_intent(
            side=Side.SHORT,
            cell_key=_cell_key(side=Side.SHORT),
            add_band=(109.0, 110.0),
            target_near_edge=95.0,
        ),
        **common,
    )
    assert denied.allowed
    assert "reward_to_risk_below_floor" in denied.geometry.baseline.would_deny
    assert admitted.allowed
    assert admitted.geometry.baseline.would_deny == ()


def test_short_add_target_fee_floor_uses_the_current_execution_tail_symmetrically():
    intent = _intent(
        side=Side.SHORT,
        cell_key=_cell_key(side=Side.SHORT),
        add_band=(109.0, 110.0),
        # S03: 하한은 "목표가 왕복 비용을 갚는가". tail 0 이면 앵커 109.0 에서 순보상 +0.271,
        # tail 0.30(생산 분모 1.0)이면 앵커 108.70 으로 밀려 순보상 -0.029 가 된다.
        target_near_edge=108.62,
    )
    position = _position(side=Side.SHORT, entry_price=100.0, current_stop=120.0)
    position_risk = _position_risk(
        side=Side.SHORT,
        entry_price=100.0,
        mark_price=100.0,
        stop_price=120.0,
    )
    edge = _edge(side=Side.SHORT)
    zero_tail = _feasibility(
        spread_r=0.0,
        impact_tail_r=0.0,
        adverse_selection_r=0.0,
        gap_through_r=0.0,
    )

    allowed = _evaluate(
        intent=intent,
        position=position,
        edge=edge,
        limits=_FEE_FLOOR_ONLY,
        feasibility=zero_tail,
        portfolio=_portfolio(positions=(position_risk,)),
    )
    denied = _evaluate(
        intent=intent,
        position=position,
        edge=edge,
        limits=_FEE_FLOOR_ONLY,
        feasibility=replace(zero_tail, gap_through_r=0.30),
        portfolio=_portfolio(positions=(position_risk,)),
    )

    assert allowed.allowed
    assert not denied.allowed
    assert "target_cannot_pay_round_trip" in denied.reasons


def test_ladder_rung_is_repriced_against_the_current_runtime_fee_policy():
    """An old active scenario cannot submit a rung that the current fee policy would omit."""
    intent = _intent(
        add_band=(97.0, 98.0),
        ladder_entry_near_edge=100.0,
    )
    zero_tail = _feasibility(
        spread_r=0.0,
        expected_impact_r=0.0,
        impact_tail_r=0.0,
        adverse_selection_r=0.0,
        gap_through_r=0.0,
        cancel_risk=0.0,
    )

    allowed = _evaluate(intent=intent, feasibility=zero_tail)
    denied = _evaluate(
        intent=intent,
        feasibility=zero_tail,
        # S03: rung 하한은 "개선분이 왕복 비용을 갚는가" 하나다(강등된 0.33 배수 없음). 개선분
        # 2.0 은 왕복 2.1% x 98 = 2.058 을 못 갚는다.
        limits=RiskLimits(round_trip_fee_fraction=0.021),
    )

    assert allowed.allowed
    assert not denied.allowed
    assert "add_rung_reward_under_fee_floor" in denied.reasons

    # Birth geometry alone is not enough: after a better actual LEG1 fill, a straddling rung can
    # worsen the current average even while it remains below the birth-plan edge.
    worsens_actual_average = _evaluate(
        intent=intent,
        position=_position(entry_price=97.5, current_stop=90.0),
        portfolio=_portfolio(
            positions=(_position_risk(entry_price=97.5, stop_price=90.0),)
        ),
        feasibility=zero_tail,
    )
    assert not worsens_actual_average.allowed
    assert "add_rung_reward_under_fee_floor" in worsens_actual_average.reasons


def test_short_ladder_rung_is_repriced_against_current_fee_policy_symmetrically():
    intent = _intent(
        side=Side.SHORT,
        cell_key=_cell_key(side=Side.SHORT),
        add_band=(102.0, 103.0),
        ladder_entry_near_edge=100.0,
    )
    position = _position(side=Side.SHORT, entry_price=100.0, current_stop=120.0)
    position_risk = _position_risk(
        side=Side.SHORT,
        entry_price=100.0,
        mark_price=100.0,
        stop_price=120.0,
    )
    edge = _edge(side=Side.SHORT)
    zero_tail = _feasibility(
        spread_r=0.0,
        expected_impact_r=0.0,
        impact_tail_r=0.0,
        adverse_selection_r=0.0,
        gap_through_r=0.0,
        cancel_risk=0.0,
    )

    allowed = _evaluate(
        intent=intent,
        position=position,
        edge=edge,
        feasibility=zero_tail,
        portfolio=_portfolio(positions=(position_risk,)),
    )
    denied = _evaluate(
        intent=intent,
        position=position,
        edge=edge,
        feasibility=zero_tail,
        portfolio=_portfolio(positions=(position_risk,)),
        # S03: rung 하한은 "개선분이 왕복 비용을 갚는가" 하나다(강등된 0.33 배수 없음). 개선분
        # 2.0 은 왕복 2.1% x 98 = 2.058 을 못 갚는다.
        limits=RiskLimits(round_trip_fee_fraction=0.021),
    )

    assert allowed.allowed
    assert not denied.allowed
    assert "add_rung_reward_under_fee_floor" in denied.reasons


def test_allow_is_deterministic():
    first = _evaluate()
    second = _evaluate()
    assert first.allowed and second.allowed
    assert first.approval.approval_id == second.approval.approval_id
    assert first.reservation.reservation_id == second.reservation.reservation_id
    assert first.approval.quantity == second.approval.quantity


def test_reservation_expiry_is_min_of_all_horizons():
    edge = _edge(expires_at=NOW + timedelta(seconds=3))
    decision = _evaluate(edge=edge)
    assert decision.allowed
    assert decision.reservation.expires_at == NOW + timedelta(seconds=3)
    assert decision.approval.expires_at == NOW + timedelta(seconds=3)


def test_short_add_is_fully_symmetric_to_long():
    # Mirror of the LONG base: LONG worst-fill = band high 100 with stop 80 (distance 20); the
    # SHORT mirror is worst-fill = band low 100 with stop 120 (distance 20), so add_band (100, 110).
    long_decision = _evaluate()
    short_decision = _evaluate(
        intent=_intent(side=Side.SHORT, cell_key=_cell_key(side=Side.SHORT), add_band=(100.0, 110.0)),
        position=_position(side=Side.SHORT, current_stop=120.0),
        edge=_edge(side=Side.SHORT),
        portfolio=_portfolio(
            positions=(_position_risk(side=Side.SHORT, mark_price=100.0, stop_price=120.0),)
        ),
    )
    assert short_decision.allowed
    assert short_decision.approval.side is Side.SHORT
    assert short_decision.approval.approved_entry_price == pytest.approx(100.0)  # SHORT band low
    assert short_decision.approval.stop_price == pytest.approx(120.0)
    # F7: notional / risk / bindings must match the LONG case exactly (side-symmetric).
    assert short_decision.approval.notional == pytest.approx(long_decision.approval.notional)
    assert short_decision.approval.risk_cash == pytest.approx(long_decision.approval.risk_cash)
    assert short_decision.approval.quantity == pytest.approx(long_decision.approval.quantity)
    assert short_decision.approval.constraint_bindings == long_decision.approval.constraint_bindings


# ============================ deny — identity / safety =======================


def test_kill_entries_blocks_a_risk_increasing_add():
    portfolio = _portfolio(kill=True)
    decision = _evaluate(portfolio=portfolio)
    assert not decision.allowed
    assert "kill_entries" in decision.reasons
    # 교정 3차 D: 사이징 전에 죽은 ADD 행도 평가자산 W 를 싣는다(ENTRY 레인과 같은 규약).
    assert decision.geometry is not None
    assert decision.geometry.equity_quote == pytest.approx(portfolio.equity)


def test_an_approved_add_records_both_liquidation_projections():
    """교정 3차 E: ADD 는 부모와 한 isolated 포지션이라 **합산** 좌표가 실제 청산가다.

    레그 단독 값만 실으면 원장이 그것을 포지션 값으로 읽는다 — 합산이 항상 더 빡빡하다.
    """
    # 부모 2@100 · 스톱 80 · L4 (기본 픽스처) 위에 **90 에서** 얹는 rung — Codex 좌표 그대로.
    # 기본 add_band(90, 100)는 worst-fill 이 100 이라 블렌드 진입가가 부모와 같아져 두 투영이
    # 일치한다(그 경우 값이 같은 것이 옳다). 여기서는 실제로 더 유리하게 사는 rung 을 본다.
    decision = _evaluate(intent=_intent(add_band=(88.0, 90.0)))

    assert decision.allowed
    geometry = decision.geometry
    assert geometry is not None
    assert geometry.liquidation_price is not None
    assert geometry.blended_liquidation_price is not None
    # 레그 단독 투영은 90 좌표에서, 합산 투영은 (100·2 + 90·q)/(2+q) 좌표에서 나온다.
    assert geometry.blended_liquidation_price > geometry.liquidation_price
    assert (
        geometry.blended_liquidation_headroom_quote
        < geometry.liquidation_headroom_quote
    )


def test_expired_intent_is_stale():
    expired = _intent(
        created_at=NOW - timedelta(seconds=10), expires_at=NOW - timedelta(seconds=5)
    )
    decision = _evaluate(intent=expired)
    assert not decision.allowed
    assert "intent_stale" in decision.reasons


def test_tampered_payload_digest_is_rejected():
    forged = replace(_intent(), payload_digest="deadbeef")
    decision = _evaluate(intent=forged)
    assert not decision.allowed
    assert "manage_intent_payload_digest_mismatch" in decision.reasons


def test_edge_cell_key_must_match_intent_cell_key():
    decision = _evaluate(edge=_edge(regime="range"))
    assert not decision.allowed
    assert "edge_cell_key_mismatch" in decision.reasons


def test_protection_debt_blocks_add():
    decision = _evaluate(portfolio=_portfolio(protection_debt_quantity=0.1))
    assert not decision.allowed
    assert "protection_debt" in decision.reasons


def test_unknown_orders_block_add():
    decision = _evaluate(position=_position(unknown_order_count=1))
    assert not decision.allowed
    assert "unknown_orders" in decision.reasons


def test_already_consumed_leg_is_idempotently_blocked():
    # Keys on the planned add-leg id (42i-f judgment 2), so a consumed rung re-fire is blocked.
    decision = _evaluate(position=_position(consumed_leg_ids=("add-leg-2",)))
    assert not decision.allowed
    assert "leg_already_consumed" in decision.reasons


def test_parent_leg_in_consumed_does_not_false_block_the_add():
    # Judgment 2 lock: the PARENT position leg ("leg-1") is shared by every add. Listing it in
    # consumed_leg_ids must NOT block the add — only the DISTINCT planned add-leg id keys idempotency.
    decision = _evaluate(position=_position(consumed_leg_ids=("leg-1",)))
    assert decision.allowed
    assert "leg_already_consumed" not in decision.reasons


def test_stale_position_version_is_blocked():
    decision = _evaluate(position=_position(position_version=6))
    assert not decision.allowed
    assert "stale_position_version" in decision.reasons


def test_unprotected_position_cannot_take_risk_increase():
    decision = _evaluate(
        position=_position(current_stop=None),
        portfolio=_portfolio(positions=(_position_risk(stop_price=None),)),
    )
    assert not decision.allowed
    assert "unprotected_position_add" in decision.reasons


def test_position_identity_mismatch_is_blocked():
    decision = _evaluate(position=_position(position_id="other-position"))
    assert not decision.allowed
    assert "position_identity_mismatch" in decision.reasons


def test_position_side_mismatch_is_blocked():
    decision = _evaluate(position=_position(side=Side.SHORT, current_stop=120.0))
    assert not decision.allowed
    assert "position_side_mismatch" in decision.reasons


def test_all_denials_accumulate_not_first_only():
    forged = replace(
        _intent(
            created_at=NOW - timedelta(seconds=10),
            expires_at=NOW - timedelta(seconds=5),
        ),
        payload_digest="deadbeef",
    )
    decision = _evaluate(intent=forged, portfolio=_portfolio(kill=True))
    assert not decision.allowed
    assert {
        "intent_stale",
        "manage_intent_payload_digest_mismatch",
        "kill_entries",
    } <= set(decision.reasons)


# ===================== F1 — single inherited leverage ========================


def test_position_leverage_above_leg_safe_leverage_is_denied():
    # A 20x position + a 20% stop: the add leg's isolated buffer only survives to ~4x, so the
    # inherited 20x is refused rather than sized (heterogeneous-IM false-allow closed, F1).
    decision = _evaluate(
        position=_position(leverage=20.0),
        portfolio=_portfolio(positions=(_position_risk(leverage=20),)),
    )
    assert not decision.allowed
    assert "position_leverage_exceeds_safe" in decision.reasons


def test_blended_liquidation_denies_even_when_add_leg_alone_passes():
    # Existing 200 @ 100, 20x (tiny 1_000 margin), stop 90. The add leg alone clears its own
    # tight-stop buffer, but the add *inherits* 20x (F1) so its margin is small; the blended
    # 300-unit position at avg 97 loses 2_100 to the stop against 1_455 blended margin => breach.
    # (With a free 1x add this would have falsely passed — the grok repro.)
    limits = RiskLimits(
        max_trade_risk_fraction=0.25,
        style_base_r={"scalp": 0.005, "day": 0.25, "swing": 0.21},
        max_portfolio_heat_fraction=0.9,
        max_cluster_heat_fraction=0.9,
        max_total_margin_fraction=1.0,
        max_symbol_notional_fraction=100.0,
        max_leverage=25,
    )
    decision = _evaluate(
        intent=_intent(add_band=(90.5, 91.0)),
        position=_position(open_quantity=200.0, entry_price=100.0, current_stop=90.0, leverage=20.0),
        portfolio=_portfolio(
            positions=(
                _position_risk(quantity=200.0, entry_price=100.0, stop_price=90.0, leverage=20),
            )
        ),
        limits=limits,
    )
    assert not decision.allowed
    assert "liquidation_buffer_unavailable" in decision.reasons


def test_short_blended_liquidation_denies_with_stop_ratio_above_one():
    # SHORT mirror of the blended breach: stop 110 above the 103 blended average => stop/avg > 1.
    limits = RiskLimits(
        max_trade_risk_fraction=0.25,
        style_base_r={"scalp": 0.005, "day": 0.25, "swing": 0.21},
        max_portfolio_heat_fraction=0.9,
        max_cluster_heat_fraction=0.9,
        max_total_margin_fraction=1.0,
        max_symbol_notional_fraction=100.0,
        max_leverage=25,
    )
    decision = _evaluate(
        intent=_intent(
            side=Side.SHORT, cell_key=_cell_key(side=Side.SHORT), add_band=(109.0, 109.5)
        ),
        position=_position(
            side=Side.SHORT, open_quantity=200.0, entry_price=100.0, current_stop=110.0, leverage=20.0
        ),
        edge=_edge(side=Side.SHORT),
        portfolio=_portfolio(
            positions=(
                _position_risk(
                    side=Side.SHORT,
                    quantity=200.0,
                    entry_price=100.0,
                    mark_price=100.0,
                    stop_price=110.0,
                    leverage=20,
                ),
            )
        ),
        limits=limits,
    )
    assert not decision.allowed
    assert "liquidation_buffer_unavailable" in decision.reasons


# ===================== F2 — worst-fill sizing ================================


def test_worst_fill_price_not_midpoint_anchors_the_add():
    # add_band (90, 100): midpoint would be 95, worst-fill LONG is 100. The approved price must
    # reflect 100 (any actual fill <= 100 then has risk <= budget).
    decision = _evaluate()
    assert decision.allowed
    assert decision.approval.approved_entry_price == pytest.approx(100.0)


# ===================== F3 — full-band stop clearance =========================


def test_stop_inside_the_band_is_rejected_even_if_midpoint_clears():
    # stop 99.5 clears the midpoint (100) but not band low (99) — a partial-band fill would
    # enter already past invalidation, so the whole band must clear the stop.
    decision = _evaluate(
        intent=_intent(add_band=(99.0, 101.0)),
        position=_position(current_stop=99.5),
        portfolio=_portfolio(positions=(_position_risk(stop_price=99.5),)),
    )
    assert not decision.allowed
    assert "add_band_crosses_stop" in decision.reasons


# ===================== F4 — blended owns one per-trade R =====================


def test_open_risk_at_or_above_the_per_trade_budget_denies_no_addable():
    # existing open risk = 20 * |100-95| = 100 == per-trade R (10_000 * 0.01), so the blended
    # position already owns the full budget: no room to add.
    decision = _evaluate(
        intent=_intent(add_band=(96.0, 100.0)),
        position=_position(open_quantity=20.0, current_stop=95.0),
        portfolio=_portfolio(
            positions=(_position_risk(quantity=20.0, stop_price=95.0),)
        ),
    )
    assert not decision.allowed
    assert "no_addable_quantity" in decision.reasons


def test_existing_symbol_exposure_shrinks_add_to_remaining_symbol_cap():
    # symbol cap = equity * 0.25 = 2_500; existing 20 @ 100 = 2_000 open notional => 500 room.
    # (tight 99 stop keeps open risk small so the symbol cap, not F4, is the binding constraint.)
    decision = _evaluate(
        intent=_intent(add_band=(99.5, 100.0)),
        position=_position(open_quantity=20.0, current_stop=99.0),
        portfolio=_portfolio(positions=(_position_risk(quantity=20.0, stop_price=99.0),)),
        limits=RiskLimits(max_symbol_notional_fraction=0.25),
    )
    assert decision.allowed
    assert decision.approval.notional == pytest.approx(500.0)
    assert "symbol_notional" in decision.approval.constraint_bindings


def test_full_symbol_cap_denies_no_addable_even_though_add_alone_would_pass():
    decision = _evaluate(
        intent=_intent(add_band=(99.5, 100.0)),
        position=_position(open_quantity=20.0, current_stop=99.0),
        portfolio=_portfolio(positions=(_position_risk(quantity=20.0, stop_price=99.0),)),
        limits=RiskLimits(max_symbol_notional_fraction=0.20),
    )
    assert not decision.allowed
    assert "no_addable_quantity" in decision.reasons


# ===================== F5 — context <-> portfolio match ======================


def test_phantom_position_context_is_fail_closed():
    decision = _evaluate(portfolio=_portfolio(positions=()))
    assert not decision.allowed
    assert "position_context_mismatch" in decision.reasons


def test_multiple_same_side_parents_match_the_exact_parent_and_keep_symbol_cap():
    other = _position_risk(position_id="other-parent", quantity=3.0, position_version=99)
    decision = _evaluate(portfolio=_portfolio(positions=(other, _position_risk())),
                         limits=RiskLimits(max_symbol_notional_fraction=0.06))
    assert decision.allowed
    assert decision.approval.notional == pytest.approx(100.0)
    assert "symbol_notional" in decision.approval.constraint_bindings


@pytest.mark.parametrize("changes", [
    {"position_id": "other-parent"}, {"position_version": None}, {"position_version": 8},
    {"quantity": 2.0 + 1e-11}, {"leverage": 4.0 + 1e-11},
    {"side": Side.SHORT, "stop_price": 120.0},
])
def test_parent_match_rejects_legacy_wrong_identity_version_or_nonexact_scalars(changes):
    decision = _evaluate(portfolio=_portfolio(positions=(_position_risk(**changes),)))
    assert not decision.allowed
    assert "position_context_mismatch" in decision.reasons


def test_other_parent_cannot_mask_a_stale_exact_parent():
    decision = _evaluate(portfolio=_portfolio(positions=(
        _position_risk(position_version=8), _position_risk(position_id="matching-scalars"),
    )))
    assert not decision.allowed
    assert "position_context_mismatch" in decision.reasons


def test_open_quantity_mismatch_is_fail_closed():
    decision = _evaluate(
        position=_position(open_quantity=5.0),
        portfolio=_portfolio(positions=(_position_risk(quantity=1.0),)),
    )
    assert not decision.allowed
    assert "position_context_mismatch" in decision.reasons


def test_leverage_mismatch_between_context_and_portfolio_is_fail_closed():
    decision = _evaluate(
        position=_position(leverage=8.0),
        portfolio=_portfolio(positions=(_position_risk(leverage=4),)),
    )
    assert not decision.allowed
    assert "position_context_mismatch" in decision.reasons


# ===================== F6 — digest producer SSOT =============================


def _real_intent(*, decision_id_wrap=lambda value: value):
    fact = SituationFact(
        situation=Situation.PLANNED_LADDER_READY,
        observed_at=NOW,
        evidence_refs=("evidence:planned_ladder_ready",),
    )
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (fact,),
        proposed_geometry=ProposedGeometry(add_band=(90.0, 100.0)),
    )
    decision = replace(decision, decision_id=decision_id_wrap(decision.decision_id))
    snapshot = PositionSnapshot(
        position_id="position-1",
        position_version=7,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=2.0,
        scenario_id="scenario-1",
        leg_id="leg-2",
        current_stop=80.0,
    )
    frame = ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=100.0,
        kill_exit_required=False,
        protected_quantity=0.0,
        position=snapshot,
    )
    return build_add_intent(
        decision,
        frame,
        cell_key=_cell_key(),
        planned_add_leg_id="add-leg-2",
        created_at=NOW,
        ttl_sec=60,
    )


# ===================== 42i-f — OpenPositionContext producer =================


def test_build_open_position_context_maps_durable_scalars_and_feeds_the_gate():
    # The f-2 producer (previously "생산자 0"): assembles the 06 ADD input from a position's
    # already-read scalars + the consumed planned add-leg ids (scenario LegRuntime SSOT) + the durable
    # unknown-order count. The produced context is accepted by the evaluator unchanged.
    context = build_open_position_context(
        position_id="position-1",
        position_version=7,
        symbol="BTCUSDT",
        side=Side.LONG,
        open_quantity=2.0,
        entry_price=100.0,
        current_stop=80.0,
        leverage=4.0,
        consumed_leg_ids=("add-leg-9",),
        unknown_order_count=0,
    )
    assert context.consumed_leg_ids == ("add-leg-9",)
    assert context.unknown_order_count == 0
    decision = _evaluate(intent=_real_intent(), position=context)
    assert decision.allowed  # planned_add_leg_id "add-leg-2" is not the consumed "add-leg-9"


def test_build_open_position_context_accepts_a_breakeven_plus_stop():
    # Reclassified (#9): a profit-side (breakeven-or-better) stop is VALID, not degenerate — a LONG
    # winner whose no-retreat trail advanced the stop to/above entry has locked profit, so the ADD
    # evaluation must NOT crash. (Old contract wrongly raised here.)
    context = build_open_position_context(
        position_id="position-1",
        position_version=7,
        symbol="BTCUSDT",
        side=Side.LONG,
        open_quantity=2.0,
        entry_price=100.0,
        current_stop=110.0,  # BE+ (above entry) — profit locked
        leverage=4.0,
        consumed_leg_ids=(),
        unknown_order_count=0,
    )
    assert context.current_stop == pytest.approx(110.0)
    short = build_open_position_context(
        position_id="position-2",
        position_version=7,
        symbol="BTCUSDT",
        side=Side.SHORT,
        open_quantity=2.0,
        entry_price=100.0,
        current_stop=90.0,  # BE+ for a SHORT (below entry)
        leverage=4.0,
        consumed_leg_ids=(),
        unknown_order_count=0,
    )
    assert short.current_stop == pytest.approx(90.0)


def test_build_open_position_context_still_rejects_a_non_positive_stop():
    # The genuinely-invalid stop (the "wrong" case after reclassification) is a non-positive /
    # non-finite price — still guarded by ``_positive``.
    for bad_stop in (0.0, -5.0):
        with pytest.raises(ValueError):
            build_open_position_context(
                position_id="position-1",
                position_version=7,
                symbol="BTCUSDT",
                side=Side.LONG,
                open_quantity=2.0,
                entry_price=100.0,
                current_stop=bad_stop,
                leverage=4.0,
                consumed_leg_ids=(),
                unknown_order_count=0,
            )


def test_add_on_breakeven_plus_winner_nets_zero_existing_leg_risk():
    # #9 core: a pyramid ADD above a breakeven-locked stop (LONG entry 100, stop 101 = BE+, add band
    # 102-104 above the stop so band-cross passes). existing_loss_distance = 100 - 101 < 0 => the
    # existing leg contributes ZERO risk (max(., 0)), so the FULL per-trade R (10_000*0.01 = 100) is
    # available to the add — vs the 60 the default (loss-stop) case leaves after netting 40.
    # Realistic BE+ winner: the mark has run past the BE+ stop (LONG mark 110 > stop 101 > entry 100),
    # so the stop stays a valid loss-from-mark stop (portfolio_reducer does NOT clamp it to None).
    long_decision = _evaluate(
        intent=_intent(add_band=(102.0, 104.0)),
        position=_position(entry_price=100.0, current_stop=101.0),
        portfolio=_portfolio(
            positions=(
                _position_risk(entry_price=100.0, mark_price=110.0, stop_price=101.0),
            )
        ),
    )
    assert long_decision.allowed
    assert long_decision.approval.quantity > 0
    # Full R, existing risk floored to 0 — measured on the VENUE GRID (ADD-1): 100/3 = 33.3333.. units
    # truncates DOWN to the 0.001 step (33.333), so the realized risk is one step of stop distance
    # short of the budget and can only ever be short, never over.
    assert long_decision.approval.risk_cash == pytest.approx(100.0, abs=3.0 * 0.001)
    assert long_decision.approval.risk_cash <= 100.0
    # SHORT mirror: entry 100, stop 99 (BE+ = below entry), add band 96-98 below the stop; mark 90 has
    # run past the stop (stop 99 > mark 90) so it stays a valid loss-from-mark short stop.
    short_decision = _evaluate(
        intent=_intent(
            side=Side.SHORT, cell_key=_cell_key(side=Side.SHORT), add_band=(96.0, 98.0)
        ),
        position=_position(side=Side.SHORT, entry_price=100.0, current_stop=99.0),
        edge=_edge(side=Side.SHORT),
        portfolio=_portfolio(
            positions=(
                _position_risk(
                    side=Side.SHORT, entry_price=100.0, mark_price=90.0, stop_price=99.0
                ),
            )
        ),
    )
    assert short_decision.allowed
    assert short_decision.approval.quantity > 0
    assert short_decision.approval.risk_cash == pytest.approx(100.0, abs=3.0 * 0.001)
    assert short_decision.approval.risk_cash <= 100.0


def test_add_on_exact_breakeven_stop_nets_zero_existing_leg_risk():
    # #9 boundary: the EXACT breakeven stop (stop == entry) — the max(loss_distance, 0) floor's edge.
    # existing_loss_distance = entry - stop = 0 (LONG) / stop - entry = 0 (SHORT), so the existing leg
    # contributes ZERO risk and the FULL per-trade R (10_000*0.01 = 100) is available to the add
    # (identical to the BE+ case, proving the boundary is on the profit/zero side, not the loss side).
    long_decision = _evaluate(
        intent=_intent(add_band=(102.0, 104.0)),
        position=_position(entry_price=100.0, current_stop=100.0),  # stop == entry (exact BE)
        portfolio=_portfolio(
            positions=(
                # mark past the stop so it stays a valid loss-from-mark stop (not clamped to None)
                _position_risk(entry_price=100.0, mark_price=110.0, stop_price=100.0),
            )
        ),
    )
    assert long_decision.allowed
    assert long_decision.approval.quantity > 0
    assert long_decision.approval.risk_cash == pytest.approx(100.0)  # full R, existing risk floored to 0
    # SHORT mirror: entry 100, stop 100 (exact BE), add band 96-98; mark 90 past the stop.
    short_decision = _evaluate(
        intent=_intent(
            side=Side.SHORT, cell_key=_cell_key(side=Side.SHORT), add_band=(96.0, 98.0)
        ),
        position=_position(side=Side.SHORT, entry_price=100.0, current_stop=100.0),
        edge=_edge(side=Side.SHORT),
        portfolio=_portfolio(
            positions=(
                _position_risk(
                    side=Side.SHORT, entry_price=100.0, mark_price=90.0, stop_price=100.0
                ),
            )
        ),
    )
    assert short_decision.allowed
    assert short_decision.approval.quantity > 0
    assert short_decision.approval.risk_cash == pytest.approx(100.0)


def test_real_build_add_intent_digest_is_accepted_by_the_evaluator():
    result = _evaluate(intent=_real_intent())
    assert "manage_intent_payload_digest_mismatch" not in result.reasons
    assert result.allowed


def test_whitespace_decision_id_does_not_drift_the_digest():
    # Producer/verifier share one canonical payload built from the *normalized* intent (F6), so a
    # raw decision_id carrying whitespace no longer hashes differently from the stripped verifier.
    result = _evaluate(intent=_real_intent(decision_id_wrap=lambda value: f"  {value}  "))
    assert "manage_intent_payload_digest_mismatch" not in result.reasons
    assert result.allowed


# ── S03 검수 반영(항목 6, Codex REFUTE 4): baseline 은 **그 레인의 옛 구현**을 재현한다 ──────
#
# 첫 판의 비교 계산은 레인을 몰라서 ADD 좌표에 ENTRY 전용 게이트(``entry_cost_over_fee_floor``)를
# 적용하고, 사다리 rung 게이트는 부모/사다리 입력이 없어 재현조차 못 했다. 그 상태로 census 를
# 만들면 "옛 정책 대비 신규 통과"가 양방향으로 오분류된다.


def test_the_add_baseline_reproduces_the_add_lane_gates_only():
    """ADD 좌표에 ENTRY 전용 비용 게이트를 적용하지 않는다 (Codex 반례 1행).

    좌표: ADD 밴드 [99.9, 100] · 스톱 99.8 · 목표 101 · tail 0. 옛 ADD 레인에는 스톱 폭 대비
    수수료 게이트가 없었으므로 ``would_deny`` 에 그 사유가 나오면 안 된다 — 평가한 게이트 집합
    자체를 ``gates`` 로 함께 싣는다(무엇을 재현했는지 모르는 census 는 뜻이 없다).
    """
    zero_tail = _feasibility(
        spread_r=0.0, impact_tail_r=0.0, adverse_selection_r=0.0, gap_through_r=0.0
    )
    decision = _evaluate(
        intent=_intent(add_band=(99.9, 100.0), target_near_edge=101.0),
        position=_position(current_stop=99.8),
        feasibility=zero_tail,
    )
    baseline = decision.geometry.baseline
    assert baseline.lane.value == "add"
    assert "entry_cost_over_fee_floor" not in baseline.gates
    assert "entry_cost_over_fee_floor" not in baseline.would_deny
    assert "passive_limit_risk_drift_exceeded" not in baseline.gates
    # ADD 레인의 옛 좌표: worst fill(밴드 상단) 에서 살아 있는 스톱까지.
    assert baseline.anchor == pytest.approx(100.0)
    assert baseline.stop_price == pytest.approx(99.8)


def test_the_add_baseline_reproduces_the_ladder_rung_gate():
    """사다리 rung 게이트는 부모/사다리 기준가를 먹어야 재현된다 (Codex 반례 2행).

    좌표: LADDER 밴드 [99.7, 99.8] · 스톱 99 · 부모 진입 100 · 사다리 근단 100 · tail 0.
    옛 게이트는 "LEG1 대비 개선분이 수수료 하한(0.303%)을 넘는가"를 물었고 개선분 0.2% 는 그
    아래라 **거부**했다. 첫 판은 이 입력이 없어 빈 목록을 냈다(= 옛 정책도 통과했다는 거짓 기록).
    """
    zero_tail = _feasibility(
        spread_r=0.0, impact_tail_r=0.0, adverse_selection_r=0.0, gap_through_r=0.0
    )
    decision = _evaluate(
        intent=_intent(
            add_band=(99.7, 99.8), target_near_edge=101.8, ladder_entry_near_edge=100.0
        ),
        position=_position(current_stop=99.0, entry_price=100.0),
        feasibility=zero_tail,
    )
    baseline = decision.geometry.baseline
    assert "add_rung_reward_under_fee_floor" in baseline.gates
    assert "add_rung_reward_under_fee_floor" in baseline.would_deny
