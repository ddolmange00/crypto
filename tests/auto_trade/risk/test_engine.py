from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.idempotency import (
    build_entry_intent,
    expected_entry_intent_payload_digest,
)
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import (
    PortfolioRiskSnapshot,
    PositionRisk,
    RiskLimits,
    RiskReservation,
    ReservationState,
    VenueBracket,
)
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.scenario.models import LegRole, PriceBand
from auto_trade.strategy.models import Side
from tests.auto_trade.entry.test_models_idempotency import _cell_key, _evidence, _scenario


NOW = datetime(2026, 7, 16, 12, 2, tzinfo=timezone.utc)


def _intent():
    scenario = _scenario()
    evidence = _evidence()
    return build_entry_intent(
        scenario,
        scenario.legs[0],
        evidence,
        decision_id="decision-1",
        cell_key=_cell_key(),
    )


def _add_intent():
    """A LEG1 intent re-roled to a follow-on ADD leg (same setup identity/allocation).

    ADD/LEG2 are exempt from the same-symbol setup dedup *only with own-setup
    attribution* (a same-side parent position or a same-group reservation), so this is
    the canonical intent for exercising min-combine against same-side same-symbol
    exposure.
    """
    base = replace(_intent(), leg_role=LegRole.ADD)
    return replace(base, payload_digest=expected_entry_intent_payload_digest(base))


def _leg2_intent():
    """A LEG1 intent re-roled to a follow-on LEG2 leg (same setup identity)."""
    base = replace(_intent(), leg_role=LegRole.LEG2)
    return replace(base, payload_digest=expected_entry_intent_payload_digest(base))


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
    )
    values.update(overrides)
    return ExecutionFeasibility(**values)


def _portfolio(
    *,
    positions=(),
    reservations=(),
    kill=False,
    daily=0.0,
    drawdown=0.0,
    as_of=NOW,
    protection_debt_quantity=0.0,
    correlation_clusters=None,
):
    return PortfolioRiskSnapshot(
        version=3,
        as_of=as_of,
        equity=10_000.0,
        available_balance=8_000.0,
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
        # ADD-1 venue order grid. These fixtures price BTCUSDT at a synthetic ~100 and exercise the
        # BUDGET gates, so the grid is deliberately fine and its minimums permissive — the venue
        # filter itself is exercised with realistic values in the dedicated tests below and in
        # tests/auto_trade/risk/test_venue_quantity_filter.py.
        step_size=0.001,
        min_quantity=0.001,
        min_notional=5.0,
    )
    values.update(overrides)
    return VenueBracket(**values)


def _assert_cap_binds(approval, *, notional=None, risk_cash=None) -> None:
    """A cap-bound leg lands within ONE venue lot BELOW its cap — and never above it.

    E-1 prices the leg at the adverse band edge (101 here, not the 100 reference), so the quantity
    that exactly exhausts a cap is no longer a whole multiple of the ``_bracket()`` 0.001 lot grid
    and ``quantize_quantity`` truncates the last step. The cap is still the binding constraint;
    only the final lot is unreachable, which is the direction that can never over-risk.
    """
    lot = 0.001  # _bracket() step_size
    if notional is not None:
        floor = notional - lot * approval.approved_entry_price
        assert floor <= approval.notional <= notional + 1e-9
    if risk_cash is not None:
        unit = abs(approval.approved_entry_price - approval.stop_price)
        assert risk_cash - lot * unit <= approval.risk_cash <= risk_cash + 1e-9


def _thin_invalidation_intent(stop_price: float):
    """An entry whose THESIS invalidation sits a hair away (the live L1_fvg_reclaim_day geometry)."""
    base = _intent()
    thin = replace(base, invalidation=replace(base.invalidation, boundary=stop_price))
    return replace(thin, payload_digest=expected_entry_intent_payload_digest(thin))


def test_fee_floor_denies_a_stop_that_cannot_pay_for_its_own_round_trip():
    """THE 2026-07-21 POST-MORTEM LOCK (defence in depth). The stop is now the WIDER of the policy
    floor and the thesis invalidation, so under the SHIPPED policy (1.0x notional -> a 1.00% floor)
    this gate is redundant by construction — it can only fire if the notional policy is
    misconfigured wide enough to push the floor under the invalidation AND the invalidation is
    itself hair-thin. That is exactly the state that burned the account before the inversion:
    L1_fvg_reclaim_day ran a 0.108% median stop (min 0.007%) against a ~0.08% round trip, paid more
    in fees than its whole risk budget on 10 of 30 positions, and produced a 6% win rate. Keep the
    gate so a bad dial can never re-open that door."""
    entry = _intent().entry_band.reference
    decision = evaluate_entry_intent(
        _thin_invalidation_intent(entry * 0.9995),  # 0.05% invalidation
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        # 20x notional -> policy floor 1%/20 = 0.05%, so the max() is 0.05% and the round trip
        # (0.10% at the 2026-07-26 taker rate) costs 2.0R. Denied.
        RiskLimits(target_notional_fraction=20.0),
        NOW,
    )
    assert not decision.allowed
    assert "entry_cost_over_fee_floor" in decision.reasons


def test_target_fee_floor_denies_a_persisted_intent_under_runtime_fee():
    """Defence in depth: old durable scenarios bypass new materialization checks.

    The 06 gate owns the final risk-increase decision and receives the resolved runtime fee, so a
    READY intent restored from SQLite must be denied even when it was born under an older policy.
    """
    base = _intent()
    near = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=100.20, high=100.25, reference=100.225),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(near,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))

    decision = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(round_trip_fee_fraction=0.0012),
        NOW,
    )

    assert not decision.allowed
    assert "target_reward_under_fee_floor" in decision.reasons


def test_target_fee_floor_consumes_the_feasibility_tail_not_only_the_birth_band():
    """A current execution tail can move a just-valid target below the runtime floor."""
    base = _intent()
    # 하한 0.3030%(왕복 0.10% / 0.33): 기본 tail 의 adverse entry 101.00 은 101.306 을 요구하고,
    # tail 이 늘어난 쪽(adverse 101.05)은 101.356 을 요구한다 — 그 사이에 목표를 둔다.
    target = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=101.32, high=101.40, reference=101.36),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(target,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))

    # 이 픽스처가 잠그는 계약은 **수수료 하한과 집행 tail** 이지 보상/리스크 비가 아니다. 목표를
    # 하한 근처(101.32)에 두는 것이 이 테스트의 요건이라 RR 은 0.063(보상 0.317% / 스톱 5.00%)이
    # 되므로, 목표를 옮기는 대신 RR 하한만 명시적으로 낮춰 이 축을 비활성화한다(2026-09-05).
    limits = RiskLimits(min_reward_to_risk=0.05)
    allowed = evaluate_entry_intent(
        intent, _edge(), _feasibility(), _portfolio(), _bracket(), limits, NOW
    )
    denied = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(gap_through_r=0.13),  # total tail 0.21R -> adverse entry 101.05
        _portfolio(),
        _bracket(),
        limits,
        NOW,
    )

    assert allowed.allowed
    assert not denied.allowed
    assert "target_reward_under_fee_floor" in denied.reasons


def test_targetless_signal_exit_intent_is_not_rejected_by_the_target_floor():
    base = _intent()
    targetless = replace(base, payoff=replace(base.payoff, targets=()))
    targetless = replace(
        targetless, payload_digest=expected_entry_intent_payload_digest(targetless)
    )

    decision = evaluate_entry_intent(
        targetless,
        _edge(),
        _feasibility(gap_through_r=0.50),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert decision.allowed


# ── 보상/리스크 비 하한 (2026-09-05, 2 렌즈 독립 감사 S1) ──────────────────────────────
#
# 기존 경제 게이트 2종은 각각 한쪽만 본다: ``entry_cost_over_fee_floor`` 는 수수료 대 스톱,
# ``target_reward_under_fee_floor`` 는 수수료 대 목표. 목표와 스톱을 **서로** 비교하는 게이트가
# 없어서, 비용 하한(0.303%)만 겨우 넘는 목표가 1.00%(정책)·5.00%(이 픽스처) 스톱과 짝지어져도
# 통과했다. 미졸업 셀에선 ``economically_selectable`` 이 건너뛰어지므로 부트스트랩 전 구간에
# 경제 게이트가 사실상 부재였다.


def _intent_with_target(low: float, high: float):
    """TP1 밴드만 옮긴 기본 LONG 진입 (진입/스톱 기하는 그대로).

    기본 기하: 진입 밴드 [99, 101] ref 100 · 논지 무효화 95 → 무장되는 스톱은 정책 하한(0.90%)이
    아니라 무효화(5.00%) = 95.00 이고 불리한 진입가는 101.00(밴드 상단; 픽스처 tail 0.18R × 5.00
    = 0.90 < 1.00)이므로, 06 이 재는 보상/리스크 비는 **두 다리 모두 불리한 진입가 기준**
    ``(low - 101) / (101 - 95)`` 다 (2026-09-05 quant REFUTE S1-1 — 보상은 불리한 진입가, 리스크는
    reference 기준으로 재던 첫 판은 비를 ~30% 과대평가했다).
    """
    base = _intent()
    moved = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=low, high=high, reference=low),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(moved,)))
    return replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))


def test_reward_to_risk_floor_denies_a_target_that_cannot_pay_for_the_stop_it_arms():
    """보상 2.50 vs 리스크 6.00 = RR 0.417. 수수료 하한(0.303%)은 여유롭게 넘으므로 이 거부는
    오직 새 게이트의 것이어야 한다(사유 단독)."""
    decision = evaluate_entry_intent(
        _intent_with_target(103.5, 104.0),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert decision.reasons == ("reward_to_risk_below_floor",)


def test_reward_to_risk_floor_admits_a_target_worth_more_than_the_stop():
    """보상 7.60 vs 리스크 6.00 = RR 1.267 → 기본 하한 1.2 통과."""
    decision = evaluate_entry_intent(
        _intent_with_target(108.6, 109.0),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed


def test_reward_to_risk_floor_moves_with_its_dial():
    """RR 1.10 (6.60 / 6.00) 은 기본 하한 1.2 에선 거부, 하한을 1.0 으로 낮추면 같은 기하가 통과한다."""
    intent = _intent_with_target(107.6, 108.0)
    strict = evaluate_entry_intent(
        intent, _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    relaxed = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(min_reward_to_risk=1.0),
        NOW,
    )
    assert not strict.allowed
    assert strict.reasons == ("reward_to_risk_below_floor",)
    assert relaxed.allowed


def test_reward_to_risk_uses_the_armed_stop_to_price_the_execution_tail():
    """S1-2: R->가격 환산은 무장되는 스톱 기준이다.

    무효화를 진입에 바짝 붙여(99.5, 0.5%) 정책 하한 1.00% 이 스톱(99.0, R = 1.00)을 무장하게
    하고, 진입 밴드를 [99.9, 100.1] 로 좁힌다(픽스처 tail 0.18R). 첫 판은 tail 을 **무효화 거리
    0.5** 로 환산해 0.09 — 밴드 상단 100.1 이 이겨 불리한 진입가 100.10. 지금은 **무장 스톱 거리
    1.00** 으로 환산해 0.18 → 불리한 진입가 100.18. 그래서 RR = (low - 100.18) / (100.18 - 99.0)
    = (low - 100.18) / 1.18: 목표 101.5 는 1.12 → 거부(첫 판 좌표라면 (101.5 - 100.1) / 1.1 = 1.27
    로 통과했을 기하), 101.7 은 1.29 → 통과.
    """
    base = _intent()
    tight = replace(
        base,
        invalidation=replace(base.invalidation, boundary=99.5),
        entry_band=replace(base.entry_band, low=99.9, high=100.1),
    )
    tight = replace(tight, payload_digest=expected_entry_intent_payload_digest(tight))

    def with_target(low: float) -> object:
        moved = replace(
            tight.payoff.targets[0],
            band=replace(tight.payoff.targets[0].band, low=low, high=low + 0.4, reference=low),
        )
        intent = replace(tight, payoff=replace(tight.payoff, targets=(moved,)))
        return replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))

    denied = evaluate_entry_intent(
        with_target(101.5), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    admitted = evaluate_entry_intent(
        with_target(101.7), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert not denied.allowed
    assert denied.reasons == ("reward_to_risk_below_floor",)
    assert admitted.allowed


def test_targetless_intent_is_not_rejected_by_the_reward_to_risk_floor():
    """목표가 없으면 나눌 보상이 없다 — 수수료 목표 하한과 똑같이 이 축은 참여하지 않는다."""
    base = _intent()
    targetless = replace(base, payoff=replace(base.payoff, targets=()))
    targetless = replace(
        targetless, payload_digest=expected_entry_intent_payload_digest(targetless)
    )

    decision = evaluate_entry_intent(
        targetless,
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(min_reward_to_risk=10.0),  # 참여했다면 어떤 목표로도 통과 불가한 하한
        NOW,
    )

    assert decision.allowed


def test_policy_floor_widens_a_hair_thin_thesis_invalidation():
    """THE INVERSION'S CORE GUARANTEE: a razor invalidation can no longer buy a huge position.
    The policy floor (risk_fraction / target_notional_fraction = 1.00%) replaces it, so notional
    stays at the 1.0x-equity target instead of exploding to the notional cap."""
    entry = _intent().entry_band.reference
    decision = evaluate_entry_intent(
        _thin_invalidation_intent(entry * 0.9995),  # 0.05% invalidation
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    # Floor applied: stop is 1.00% below the 100.0 reference, not the 0.05% invalidation.
    assert decision.approval.stop_price == pytest.approx(99.0)
    # E-1: the leg is sized on the band edge farthest from that stop (101, not the 100 reference),
    # so the budgeted unit risk is 2.0 rather than 1.0 and the notional halves. That is the point —
    # this fixture's band is 2% wide against a 1% stop, so a fill at the band top really does risk
    # 2x what the reference-priced size assumed.
    assert decision.approval.notional == pytest.approx(4545.0)


def test_fee_floor_admits_the_default_notional_policy():
    """The floor must NOT choke off bootstrap data collection: the shipped 1.0x policy yields a
    1.00% stop (~3.2x the measured 15m ATR of the core symbols) at a 0.08R fee cost."""
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    assert "entry_cost_over_fee_floor" not in decision.reasons


def test_positive_after_cost_lcb_produces_digest_bound_approval_without_grade():
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    approval = decision.approval
    assert approval.intent_payload_digest == _intent().payload_digest
    assert approval.risk_cash == pytest.approx(90.0)
    # Sizing direction inverted (2026-07-21) but the stop is the WIDER of the policy floor
    # (risk_fraction/target_notional_fraction = 1.00%) and this fixture's thesis invalidation
    # (95.0 = 5.00%), so the invalidation still governs the STOP here.
    # E-1 (2026-09-03): the QUANTITY is priced at the adverse band edge (101, not the 100
    # reference), so the budgeted unit risk is 6.0 and 90 / 6 = 15 units at 101 = 1,515.
    assert approval.notional == pytest.approx(1515.0)
    assert approval.quantity == pytest.approx(15.0)
    assert approval.stop_price == pytest.approx(95.0)
    assert decision.reservation.allocation_frac == pytest.approx(0.9)
    assert decision.reservation.group_risk_cap_cash == pytest.approx(100.0)
    assert approval.health_version == "health-v1"
    assert approval.reservation_version == decision.reservation.version
    assert approval.edge_digest
    assert approval.feasibility_digest
    assert approval.arming_state == "armed_tiered"
    assert not hasattr(approval, "grade")


@pytest.mark.parametrize(
    ("edge", "feasibility", "portfolio", "reason"),
    (
        (
            _edge(net_r_lcb=0.0),
            _feasibility(),
            _portfolio(),
            "edge_not_selectable_after_current_cost",
        ),
        (_edge(), _feasibility(quality=FeasibilityQuality.DEGRADED), _portfolio(), "execution_not_feasible"),
        (_edge(), _feasibility(), _portfolio(kill=True), "kill_entries"),
        (_edge(), _feasibility(), _portfolio(daily=-600.0), "daily_loss_limit"),
    ),
)
def test_hard_eligibility_gates_are_independent_of_kelly(edge, feasibility, portfolio, reason):
    decision = evaluate_entry_intent(
        _intent(), edge, feasibility, portfolio, _bracket(), RiskLimits(), NOW
    )
    assert not decision.allowed
    assert reason in decision.reasons


def test_future_edge_and_execution_evidence_fail_closed_at_risk_boundary() -> None:
    future_edge = evaluate_entry_intent(
        _intent(),
        _edge(calibrated_at=NOW + timedelta(seconds=1)),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    future_book = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(as_of=NOW + timedelta(seconds=1)),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not future_edge.allowed
    assert "edge_not_selectable" in future_edge.reasons
    assert not future_book.allowed
    assert "execution_not_feasible" in future_book.reasons


def test_current_execution_tail_cost_can_deny_an_old_positive_edge() -> None:
    feasibility = _feasibility(
        spread_r=0.20,
        impact_tail_r=0.50,
        adverse_selection_r=0.20,
        gap_through_r=0.40,
    )
    decision = evaluate_entry_intent(
        _intent(), _edge(), feasibility, _portfolio(), _bracket(), RiskLimits(), NOW
    )

    assert not decision.allowed
    assert "edge_not_selectable_after_current_cost" in decision.reasons


def test_bootstrap_edge_bypasses_economic_lcb_and_edge_capacity_only():
    bootstrap = _edge(
        graduated=False,
        calibration_band=None,
        n_eff=0.0,
        gross_r_mean=0.0,
        cost_r=0.0,
        funding_r=0.0,
        net_r_mean=0.0,
        net_r_lcb=0.0,
        gross_r_lcb=0.0,
        cost_r_tail=0.0,
        capacity_notional=0.0,
    )
    decision = evaluate_entry_intent(
        _intent(),
        bootstrap,
        _feasibility(capacity_notional=2_000.0),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert decision.allowed
    assert decision.approval.risk_cash == pytest.approx(90.0)
    assert decision.approval.arming_state == "bootstrap"
    assert "edge_capacity" not in decision.approval.constraint_bindings


def test_edge_style_must_match_entry_intent_style():
    decision = evaluate_entry_intent(
        _intent(),
        _edge(style="day"),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not decision.allowed
    assert "edge_style_mismatch" in decision.reasons


def test_edge_cell_key_must_exactly_match_the_point_in_time_intent_key():
    decision = evaluate_entry_intent(
        _intent(),
        _edge(regime="range"),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not decision.allowed
    assert "edge_cell_key_mismatch" in decision.reasons


def test_matching_forged_cell_key_pair_cannot_reuse_stale_intent_digest():
    intent = _intent()
    forged_key = replace(intent.cell_key, regime="range")
    forged_intent = replace(intent, cell_key=forged_key)

    decision = evaluate_entry_intent(
        forged_intent,
        _edge(regime="range"),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not decision.allowed
    assert "intent_payload_digest_mismatch" in decision.reasons


def test_capacity_and_existing_heat_shrink_via_min_combine():
    capacity_limited = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(capacity_notional=1000.0),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert capacity_limited.allowed
    _assert_cap_binds(capacity_limited.approval, notional=1000.0)
    assert "execution_capacity" in capacity_limited.approval.constraint_bindings

    reservation = RiskReservation(
        reservation_id="existing-reservation",
        group_id="other-group",
        intent_id="other-intent",
        intent_payload_digest="other-digest",
        portfolio_version=3,
        version=1,
        symbol="ETHUSDT",
        side=Side.LONG,
        correlation_cluster="eth-beta",
        risk_cash=550.0,
        notional=27500.0,
        initial_margin=2750.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=5),
    )
    heat_limited = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(
            reservations=(reservation,),
            correlation_clusters={"BTCUSDT": "btc-beta", "ETHUSDT": "eth-beta"},
        ),
        _bracket(), RiskLimits(), NOW
    )
    assert heat_limited.allowed
    _assert_cap_binds(heat_limited.approval, risk_cash=50.0)
    assert "portfolio_heat" in heat_limited.approval.constraint_bindings


def test_exact_same_intent_with_active_reservation_is_denied_as_duplicate():
    first = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert first.allowed
    second = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(reservations=(first.reservation,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not second.allowed
    assert "intent_already_reserved" in second.reasons


def test_distinct_leg_intent_consumes_shared_ladder_budget():
    first = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert first.allowed
    second_intent = replace(
        _intent(),
        intent_id="intent-leg-2",
        leg_id="leg-2",
    )
    second_intent = replace(
        second_intent,
        payload_digest=expected_entry_intent_payload_digest(second_intent),
    )
    # The leftover group budget is a crumb (10 of 90 intended) — this test locks the CAP mechanics,
    # so the economic floor is switched off here; the floor itself is tested below.
    second = evaluate_entry_intent(
        second_intent,
        _edge(),
        _feasibility(),
        _portfolio(reservations=(first.reservation,)),
        _bracket(),
        RiskLimits(min_size_fraction_of_intent=0.0),
        NOW,
    )

    assert second.allowed
    _assert_cap_binds(second.approval, risk_cash=10.0)
    assert "group_budget" in second.approval.constraint_bindings


def test_open_position_without_stop_makes_heat_unknown_and_denies_new_risk():
    unknown = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 105.0, None, 2, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(positions=(unknown,)),
        _bracket(), RiskLimits(), NOW
    )
    assert not decision.allowed
    assert "portfolio_heat_unknown_stop" in decision.reasons


@pytest.mark.parametrize(
    ("portfolio", "reason"),
    (
        (_portfolio(as_of=NOW - timedelta(seconds=11)), "portfolio_snapshot_stale"),
        (_portfolio(protection_debt_quantity=0.1), "protection_debt"),
    ),
)
def test_stale_portfolio_or_protection_debt_denies_new_risk(portfolio, reason):
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), portfolio, _bracket(), RiskLimits(), NOW
    )
    assert not decision.allowed
    assert reason in decision.reasons


def test_margin_and_liquidation_cap_apply_after_edge_target():
    # A $100 margin budget at 3x shrinks the leg to a crumb — cap mechanics under test, floor off.
    limits = RiskLimits(
        max_total_margin_fraction=0.01, max_leverage=3, min_size_fraction_of_intent=0.0
    )
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), limits, NOW
    )
    assert decision.allowed
    assert decision.approval.initial_margin <= 100.0 + 1e-9
    assert decision.approval.leverage <= 3
    assert "margin_capacity" in decision.approval.constraint_bindings


def test_venue_maintenance_amount_is_used_in_isolated_stop_buffer_model():
    limits = RiskLimits(max_total_margin_fraction=0.01, max_leverage=10)
    without_amount = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(maintenance_margin_rate=0.10, maintenance_amount=0.0),
        limits,
        NOW,
    )
    with_amount = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(maintenance_margin_rate=0.10, maintenance_amount=100.0),
        limits,
        NOW,
    )

    assert without_amount.allowed and with_amount.allowed
    _assert_cap_binds(without_amount.approval, notional=600.0)
    _assert_cap_binds(with_amount.approval, notional=1000.0)
    assert without_amount.approval.leverage == 6
    assert with_amount.approval.leverage == 10


def test_cluster_heat_min_combines_existing_position_and_new_risk() -> None:
    existing = PositionRisk(
        "position-1",
        "BTCUSDT",
        Side.LONG,
        175.0,
        100.0,
        100.0,
        98.0,
        10,
        "btc-beta",
    )
    limits = RiskLimits(
        max_trade_risk_fraction=0.03,
        max_portfolio_heat_fraction=0.06,
        max_cluster_heat_fraction=0.04,
        # Keep CLUSTER HEAT the binding constraint under the inverted sizing (2026-07-21): the
        # policy notional (1.0x equity) would otherwise trip the symbol-notional cap first and this
        # test would stop exercising the cluster-heat min-combine it exists for.
        max_symbol_notional_fraction=10.0,
    )
    decision = evaluate_entry_intent(
        _add_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,)),
        _bracket(),
        limits,
        NOW,
    )

    assert decision.allowed
    _assert_cap_binds(decision.approval, risk_cash=50.0)
    assert "cluster_heat" in decision.approval.constraint_bindings


def test_symbol_notional_cap_subtracts_open_and_reserved_same_symbol_exposure():
    existing = PositionRisk(
        "position-1",
        "BTCUSDT",
        Side.LONG,
        10.0,
        100.0,
        100.0,
        99.0,
        10,
        "btc-beta",
    )
    pending = RiskReservation(
        reservation_id="pending-btc",
        group_id="other-group",
        intent_id="other-intent",
        intent_payload_digest="other-digest",
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=10.0,
        notional=500.0,
        initial_margin=50.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=5),
    )
    decision = evaluate_entry_intent(
        _add_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,), reservations=(pending,)),
        _bracket(),
        RiskLimits(max_symbol_notional_fraction=0.20),
        NOW,
    )

    assert decision.allowed
    _assert_cap_binds(decision.approval, notional=500.0)
    assert "symbol_notional" in decision.approval.constraint_bindings


def test_venue_bracket_cap_subtracts_existing_same_symbol_exposure():
    existing = PositionRisk(
        "position-1",
        "BTCUSDT",
        Side.LONG,
        90.0,
        100.0,
        100.0,
        99.0,
        10,
        "btc-beta",
    )
    decision = evaluate_entry_intent(
        _add_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,)),
        _bracket(max_notional=10_000.0),
        RiskLimits(),
        NOW,
    )

    assert decision.allowed
    _assert_cap_binds(decision.approval, notional=1_000.0)
    assert "venue_bracket" in decision.approval.constraint_bindings


def test_unknown_candidate_correlation_cluster_fails_closed() -> None:
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(correlation_clusters={"ETHUSDT": "eth-beta"}),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "correlation_cluster_unknown" in decision.reasons


def test_open_same_symbol_position_denies_a_new_primary_entry():
    existing = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


def test_add_leg_is_exempt_from_the_same_symbol_setup_dedup():
    existing = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _add_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_leg2_follow_on_is_exempt_even_when_leg1_already_filled():
    # V2 leg2 carve-out parity: a planned second leg adding to the *same* setup must
    # not be deduped against its own leg1 position (the ladder deepens after leg1 fills).
    filled_leg1 = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "btc-beta"
    )
    base = replace(_intent(), leg_role=LegRole.LEG2)
    leg2 = replace(base, payload_digest=expected_entry_intent_payload_digest(base))
    decision = evaluate_entry_intent(
        leg2,
        _edge(),
        _feasibility(),
        _portfolio(positions=(filled_leg1,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_open_position_on_a_different_symbol_does_not_dedup():
    other = PositionRisk(
        "position-1", "ETHUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "eth-beta"
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(
            positions=(other,),
            correlation_clusters={"BTCUSDT": "btc-beta", "ETHUSDT": "eth-beta"},
        ),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_foreign_scenario_reservation_alone_denies_a_new_primary_entry():
    foreign = RiskReservation(
        reservation_id="foreign-btc",
        group_id="reserve-other-scenario",
        intent_id="other-intent",
        intent_payload_digest="other-digest",
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=10.0,
        notional=500.0,
        initial_margin=50.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=5),
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(reservations=(foreign,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


def test_opposite_side_same_symbol_position_denies_a_primary_leg1():
    # The LEG1 same-symbol blocker is side-agnostic (V2 duplicate_position_guard.py:104-107
    # matches on symbol + qty > 0 only): a SHORT already open on BTCUSDT still blocks a
    # fresh LONG LEG1 from stacking on the same symbol.
    opposite = PositionRisk(
        "position-1", "BTCUSDT", Side.SHORT, 1.0, 100.0, 100.0, 101.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(opposite,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


def _own_group_reservation():
    return RiskReservation(
        reservation_id="own-group-reservation",
        group_id="reserve-scenario-1",
        intent_id="own-group-intent",
        intent_payload_digest="own-group-digest",
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=10.0,
        notional=500.0,
        initial_margin=50.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=5),
        group_risk_cap_cash=100.0,
    )


def test_same_group_reservation_does_not_block_a_primary_leg1():
    # A same reservation_group_id active reservation is this setup's own other leg, so the
    # LEG1 dedup exempts it (only a *foreign*-group same-symbol reservation blocks). This
    # is the group carve-out branch: reserve-scenario-1 == the intent's group.
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(reservations=(_own_group_reservation(),)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_leg2_facing_an_opposite_direction_position_is_denied_like_a_stack():
    # grok reproduction: a LEG2 LONG must NOT be waved through onto an existing SHORT on
    # the same symbol. The follow-on role alone is not own-setup attribution — with no
    # same-side parent and no same-group reservation this is an independent stack (V2
    # duplicate_position_guard.py:194 opposite_side_open).
    opposite = PositionRisk(
        "position-1", "BTCUSDT", Side.SHORT, 1.0, 100.0, 100.0, 101.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _leg2_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(opposite,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


def test_leg2_with_a_same_side_parent_position_is_exempt():
    # Normal scale-in: a same-direction open position is own-setup attribution (V2
    # duplicate_position_guard.py:196 scale_in_leg2_same_side), so the LEG2 add is allowed.
    parent = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _leg2_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(parent,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_leg2_with_a_same_group_reservation_is_exempt():
    # The setup's own other leg (same reservation_group_id) is own-setup attribution, so a
    # LEG2 is not deduped against it even before any position of this setup is open.
    decision = evaluate_entry_intent(
        _leg2_intent(),
        _edge(),
        _feasibility(),
        _portfolio(reservations=(_own_group_reservation(),)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_a_parentless_leg2_is_denied_like_a_primary_entry():
    # No same-side parent and no same-group reservation -> the LEG2 has no setup to add to,
    # so it is treated exactly like a new primary entry (V2 no_parent_position).
    decision = evaluate_entry_intent(
        _leg2_intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


# ── maker E: reservation/approval TTL 의 집행 계획 결합 (설계 §③ "5초 reservation expiry") ──


def test_reservation_expiry_default_path_is_the_five_second_cap():
    from datetime import timedelta as _td

    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    assert decision.reservation.expires_at == NOW + _td(seconds=5)
    assert decision.approval.expires_at == NOW + _td(seconds=5)


def test_taker_plan_is_byte_identical_to_no_plan():
    from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute

    bare = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    routed = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        execution_plan=EntryExecutionPlan(
            EntryExecutionRoute.TAKER, None, None, ("aggressive_required",)
        ),
    )
    assert routed == bare


def test_passive_plan_binds_reservation_expiry_to_the_resting_budget():
    from datetime import timedelta as _td

    from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute

    plan = EntryExecutionPlan(
        EntryExecutionRoute.PASSIVE_THEN_TAKER, 99.9, 120.0, ("passive_preferred_resolved",)
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        execution_plan=plan,
    )
    assert decision.allowed
    # 120s 예산 + 30s grace — feasibility(30s)·edge(1h)·bracket(1h) 만료는 min 에서 제외
    # (설계: resting 은 승인-입력 신선도 창 밖까지 기다리는 주문이다). intent TTL 은 상위
    # 시계로 남는다 — 이 픽스처의 intent 는 잔여 ~14분이라 비구속.
    assert decision.reservation.expires_at == NOW + _td(seconds=150)
    assert decision.approval.expires_at == NOW + _td(seconds=150)
    # 판정 자체(사이징·게이트)는 경로와 무관 — 승인 수량/스톱은 taker 와 동일해야 한다.
    bare = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.approval.quantity == bare.approval.quantity
    assert decision.approval.stop_price == bare.approval.stop_price


def test_passive_limit_over_fill_risk_drift_cap_is_denied_before_claim():
    """A known resting price cannot bypass the same risk multiple used at fill time.

    E-1 moved the budget denominator to the adverse band edge, so the resting price this gate must
    still refuse is one OUTSIDE the declared band: the fixture band tops at 101 against a 95 stop
    (a 6.0 budgeted unit risk), and a 109 limit carries 14.0 — 2.33x the 1.8x cap.
    """
    from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute

    intent = _intent()
    plan = EntryExecutionPlan(
        EntryExecutionRoute.PASSIVE_THEN_TAKER,
        109.0,
        120.0,
        ("passive_preferred_resolved",),
    )

    decision = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(max_fill_risk_drift=1.8),
        NOW,
        execution_plan=plan,
    )

    assert not decision.allowed
    assert decision.reasons == ("passive_limit_risk_drift_exceeded",)


# ===================== per-position margin footprint (2026-09-03 live post-mortem) ==============


def _open_position(symbol: str, cluster: str, *, quantity: float, leverage: int) -> PositionRisk:
    # price 100, stop 99 -> risk_cash = quantity, initial_margin = quantity * 100 / leverage.
    return PositionRisk(
        f"position-{symbol}", symbol, Side.LONG, quantity, 100.0, 100.0, 99.0, leverage, cluster
    )


def _wide_heat_limits(**overrides):
    values = dict(
        max_portfolio_heat_fraction=0.5,
        max_cluster_heat_fraction=0.5,
        max_trade_risk_fraction=0.02,
    )
    values.update(overrides)
    return RiskLimits(**values)


def test_per_leg_margin_dial_unset_is_byte_identical_to_the_whole_budget_basis():
    clusters = {"BTCUSDT": "btc-beta", "ETHUSDT": "eth-beta", "SOLUSDT": "sol-beta"}
    # Two open positions already hold $2,000 of the $5,000 (0.5 x 10,000) margin budget.
    existing = (
        _open_position("ETHUSDT", "eth-beta", quantity=100.0, leverage=10),
        _open_position("SOLUSDT", "sol-beta", quantity=100.0, leverage=10),
    )
    portfolio = _portfolio(positions=existing, correlation_clusters=clusters)
    unset = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), portfolio, _bracket(), _wide_heat_limits(), NOW
    )
    explicit = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        portfolio,
        _bracket(),
        _wide_heat_limits(per_leg_margin_fraction=0.5),
        NOW,
    )
    assert unset.allowed and explicit.allowed
    assert unset.approval.notional == pytest.approx(explicit.approval.notional)
    assert unset.approval.leverage == explicit.approval.leverage
    assert unset.approval.initial_margin == pytest.approx(explicit.approval.initial_margin)
    # The whole-budget basis picks the LOWEST leverage that fits the leg into the remaining $3,000:
    # the fixture's 1,800 notional goes out at 1x and swallows 1,800 of it (the live
    # one-position-bot failure in miniature).
    assert unset.approval.leverage == 1
    assert unset.approval.initial_margin == pytest.approx(unset.approval.notional)


def test_per_leg_margin_footprint_keeps_the_same_notional_on_a_smaller_margin():
    clusters = {"BTCUSDT": "btc-beta", "ETHUSDT": "eth-beta", "SOLUSDT": "sol-beta"}
    existing = (
        _open_position("ETHUSDT", "eth-beta", quantity=100.0, leverage=10),
        _open_position("SOLUSDT", "sol-beta", quantity=100.0, leverage=10),
    )
    portfolio = _portfolio(positions=existing, correlation_clusters=clusters)
    whole = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), portfolio, _bracket(), _wide_heat_limits(), NOW
    )
    footprint = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        portfolio,
        _bracket(),
        _wide_heat_limits(per_leg_margin_fraction=0.1),
        NOW,
    )
    assert whole.allowed and footprint.allowed
    # SAME notional and SAME risk: the dial only changes which leverage carries the leg.
    assert footprint.approval.notional == pytest.approx(whole.approval.notional)
    assert footprint.approval.risk_cash == pytest.approx(whole.approval.risk_cash)
    # 1,515 notional (E-1 adverse-edge sizing) against a $1,000 footprint -> the lowest leverage
    # that fits is 2 (757.5 margin).
    assert footprint.approval.leverage == 2
    assert footprint.approval.initial_margin == pytest.approx(757.5)
    assert footprint.approval.initial_margin <= 1_000.0 + 1e-9
    assert footprint.approval.initial_margin < whole.approval.initial_margin
    tight = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        portfolio,
        _bracket(),
        _wide_heat_limits(per_leg_margin_fraction=0.05),
        NOW,
    )
    assert tight.allowed
    assert tight.approval.notional == pytest.approx(whole.approval.notional)
    assert tight.approval.leverage == 4
    assert tight.approval.initial_margin == pytest.approx(378.75)  # 1,515 / 4 (E-1 sizing)
    assert tight.approval.leverage <= _wide_heat_limits().max_leverage


def test_per_leg_margin_footprint_gives_a_follow_on_leg_its_own_footprint():
    # A follow-on ADD on BTCUSDT gets its OWN footprint (a position grows in footprint-sized units):
    # with $1,000 already carried by the parent at a 0.1 footprint the add is still admitted, its own
    # margin stays inside one footprint, and the remaining total-margin budget still bounds it.
    parent = _open_position("BTCUSDT", "btc-beta", quantity=100.0, leverage=10)
    portfolio = _portfolio(positions=(parent,))
    add = evaluate_entry_intent(
        _add_intent(),
        _edge(),
        _feasibility(),
        portfolio,
        _bracket(),
        _wide_heat_limits(per_leg_margin_fraction=0.1),
        NOW,
    )
    assert add.allowed
    assert add.approval.initial_margin <= 1_000.0 + 1e-9
    assert parent.initial_margin + add.approval.initial_margin <= 5_000.0 + 1e-9


def test_exhausted_margin_budget_records_the_margin_candidate_as_the_empty_cap():
    from auto_trade.risk.sizing import SizingTrace

    hog = _open_position("ETHUSDT", "eth-beta", quantity=500.0, leverage=10)
    trace = SizingTrace()
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(
            positions=(hog,),
            correlation_clusters={"BTCUSDT": "btc-beta", "ETHUSDT": "eth-beta"},
        ),
        _bracket(),
        _wide_heat_limits(),
        NOW,
        sizing_trace=trace,
    )
    assert not decision.allowed
    # The margin budget itself was the empty cap — recorded as 0, never "absent" (that would read as
    # "died on a pre-margin budget" under the trace's documented semantic).
    assert trace.candidates["margin_capacity"] == pytest.approx(0.0)
    assert trace.outcome == "margin_capacity_exhausted"


def test_exhausted_margin_budget_is_named_not_blamed_on_the_liquidation_buffer():
    # One position already carries the WHOLE $5,000 margin budget (50,000 notional at 10x). The
    # old code let the leverage solver return 0 for a zero basis and reported it as
    # ``liquidation_buffer_unavailable`` (52 live denies while the buffer still admitted 41x).
    hog = _open_position("ETHUSDT", "eth-beta", quantity=500.0, leverage=10)
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(
            positions=(hog,),
            correlation_clusters={"BTCUSDT": "btc-beta", "ETHUSDT": "eth-beta"},
        ),
        _bracket(),
        _wide_heat_limits(),
        NOW,
    )
    assert not decision.allowed
    assert decision.reasons == ("margin_capacity_exhausted",)
    assert "liquidation_buffer_unavailable" not in decision.reasons


def test_economic_size_floor_denies_a_dust_leg_and_names_the_budget_that_shrank_it():
    # A $100 margin budget at 3x (max 300 notional against an 1,800 intent) is 17% of the intended
    # risk: dust. With the floor on (default 0.25) the leg is refused and the intent retries later.
    limits = RiskLimits(max_total_margin_fraction=0.01, max_leverage=3)
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), limits, NOW
    )
    assert not decision.allowed
    assert decision.reasons == ("size_below_economic_floor",)
    # Just above the floor the SAME leg is admitted (floor is a fraction of intent, not a cash value).
    admitted = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(max_total_margin_fraction=0.01, max_leverage=3, min_size_fraction_of_intent=0.15),
        NOW,
    )
    assert admitted.allowed
    assert admitted.approval.risk_cash < 0.25 * 90.0
    assert admitted.approval.risk_cash >= 0.15 * 90.0


def test_economic_size_floor_is_a_no_op_for_a_full_size_leg():
    default = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    off = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(min_size_fraction_of_intent=0.0),
        NOW,
    )
    assert default.allowed and off.allowed
    assert default.approval.notional == pytest.approx(off.approval.notional)
    assert default.approval.risk_cash == pytest.approx(off.approval.risk_cash)


# ── E-1: worst-fill (adverse) sizing coordinate ───────────────────────────────────────────


def _short_intent(band: PriceBand, *, boundary: float):
    """A SHORT entry whose band/invalidation are placed explicitly (stop ABOVE the band)."""
    scenario = _scenario()
    leg = replace(scenario.legs[0], band=band)
    short = replace(
        scenario,
        side=Side.SHORT,
        legs=(leg,),
        invalidation=replace(scenario.invalidation, boundary=boundary),
        payoff=replace(
            scenario.payoff,
            targets=(replace(scenario.payoff.targets[0], band=PriceBand(89.0, 91.0, 90.0)),),
        ),
    )
    return build_entry_intent(
        short,
        leg,
        _evidence(),
        decision_id="decision-1",
        cell_key=_cell_key(side=Side.SHORT),
    )


def test_long_entry_is_sized_on_the_band_edge_farthest_from_the_stop():
    """E-1 (2026-09-03 live post-mortem): 06 must budget the WORST fill inside its own band.

    Sizing on the band's mid reference budgeted a fill only the luckiest tick delivers: the live
    ETH short approved at reference 2383.295, filled at 2374.4325 against a fixed 2407.128 stop and
    carried 137.52 USDT of risk on a 100.24 budget (fill_risk_drift 1.372) WITHOUT leaving its band.
    The ADD lane has always sized on the loss-side band extreme (risk/management._worst_fill_price
    F2); this is the entry lane's missing half."""
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    band = _intent().entry_band
    approval = decision.approval
    # LONG: the stop sits below, so the farthest (max-risk) fill is the band TOP.
    assert approval.approved_entry_price == pytest.approx(band.high)
    # The invariant this buys: a fill anywhere in the band risks <= the approved budget.
    for fill in (band.low, band.reference, band.high):
        assert approval.quantity * abs(fill - approval.stop_price) <= approval.risk_cash + 1e-9


def test_short_entry_is_sized_on_the_band_edge_farthest_from_the_stop():
    """Side-symmetric: a SHORT's stop sits ABOVE, so its max-risk fill is the band BOTTOM."""
    intent = _short_intent(PriceBand(99.0, 101.0, 100.0), boundary=105.0)
    decision = evaluate_entry_intent(
        intent,
        _edge(side=Side.SHORT),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    approval = decision.approval
    assert approval.approved_entry_price == pytest.approx(99.0)
    for fill in (99.0, 100.0, 101.0):
        assert approval.quantity * abs(fill - approval.stop_price) <= approval.risk_cash + 1e-9


def test_degenerate_band_sizing_is_byte_identical_to_the_reference_lane():
    """low == high == reference: the adverse coordinate IS the reference, so nothing moves."""
    base = _intent()
    reference = base.entry_band.reference
    pinned = replace(base, entry_band=PriceBand(reference, reference, reference))
    pinned = replace(pinned, payload_digest=expected_entry_intent_payload_digest(pinned))
    decision = evaluate_entry_intent(
        pinned, _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    approval = decision.approval
    assert approval.approved_entry_price == pytest.approx(reference)
    # The pre-E-1 geometry verbatim (reference 100, invalidation 95, 0.9% risk of 10k equity).
    assert approval.stop_price == pytest.approx(95.0)
    assert approval.risk_cash == pytest.approx(90.0)
    assert approval.quantity == pytest.approx(18.0)
    assert approval.notional == pytest.approx(1800.0)


def test_worst_fill_sizing_does_not_move_the_protective_stop():
    """The stop is thesis/policy geometry — E-1 shrinks quantity, it never re-prices protection."""
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    assert decision.approval.stop_price == pytest.approx(95.0)  # the thesis invalidation, unmoved


# ── E-4: 승인 시점 adverse top-of-book 사이징 좌표 ────────────────────────────────────


def test_sizing_reference_none_is_byte_identical_to_the_band_edge_lane():
    """E-4 는 opt-in 이다 — 인자를 주지 않으면 E-1 밴드 far-edge 좌표 그대로다."""
    bare = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    explicit_none = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        sizing_reference=None,
    )
    assert explicit_none == bare


def test_long_sizes_on_the_best_ask_when_it_is_worse_than_the_band_edge():
    """라이브 부검(2026-09-03): 드리프트의 지배 성분은 밴드 안 위치가 아니라 승인->체결
    사이의 시장 변위였다(시나리오가 남아 있던 3건은 셋 다 자기 밴드 **밖**에서 체결). 시장가
    테이커의 기대 체결가는 승인 시점의 adverse top-of-book 이므로 그것으로 사이징하면 남는
    drift 는 호가 walk + 지연(수 bps)뿐이다."""
    band_edge = _intent().entry_band.high  # 101.0 — E-1 좌표
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        sizing_reference=103.0,  # best ask 가 밴드 위로 달아난 상태
    )
    assert decision.allowed
    approval = decision.approval
    assert approval.approved_entry_price == pytest.approx(103.0)
    # 스톱은 논지/정책 기하 소유 — 움직이지 않는다.
    assert approval.stop_price == pytest.approx(95.0)
    # 예산 단위리스크가 |103-95| = 8 로 넓어져 수량/명목가는 줄어든다.
    assert approval.quantity == pytest.approx(90.0 / 8.0)
    assert approval.notional == pytest.approx(90.0 / 8.0 * 103.0)
    edge_only = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert approval.notional < edge_only.approval.notional
    assert edge_only.approval.approved_entry_price == pytest.approx(band_edge)


def test_long_keeps_the_band_edge_when_the_best_ask_is_inside_it():
    """단조 fail-closed: top-of-book 이 밴드 안쪽이어도 E-1 좌표보다 완화되지 않는다.

    호가는 승인 다음 순간 밴드 끝까지 되돌아갈 수 있고, 그 체결도 여전히 허용 영역 안이다 —
    그러니 두 좌표 중 **손실측으로 더 먼 쪽**이 예산이어야 불변식이 유지된다."""
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        sizing_reference=99.5,  # 밴드 [99,101] 안쪽 = E-1 좌표보다 관대
    )
    assert decision.allowed
    assert decision.approval.approved_entry_price == pytest.approx(101.0)


def test_short_sizes_on_the_best_bid_when_it_is_worse_than_the_band_edge():
    """SHORT 대칭: 스톱이 위에 있으므로 adverse 는 아래 = best bid."""
    intent = _short_intent(PriceBand(99.0, 101.0, 100.0), boundary=105.0)
    decision = evaluate_entry_intent(
        intent,
        _edge(side=Side.SHORT),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        sizing_reference=97.0,  # best bid 가 밴드 아래로 달아난 상태
    )
    assert decision.allowed
    approval = decision.approval
    assert approval.approved_entry_price == pytest.approx(97.0)
    assert approval.quantity == pytest.approx(90.0 / abs(97.0 - approval.stop_price))


def test_short_keeps_the_band_edge_when_the_best_bid_is_inside_it():
    """SHORT 단조 fail-closed 대칭."""
    intent = _short_intent(PriceBand(99.0, 101.0, 100.0), boundary=105.0)
    decision = evaluate_entry_intent(
        intent,
        _edge(side=Side.SHORT),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        sizing_reference=100.5,
    )
    assert decision.allowed
    assert decision.approval.approved_entry_price == pytest.approx(99.0)


@pytest.mark.parametrize("bad", (0.0, -1.0, float("nan"), float("inf")))
def test_an_unusable_sizing_reference_fails_closed(bad):
    """호가가 병든 상태로 사이징하느니 거부한다(조용한 폴백 금지 — 다음 틱 재시도)."""
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        sizing_reference=bad,
    )
    assert not decision.allowed
    assert "sizing_reference_unusable" in decision.reasons


def test_the_fee_floor_gate_still_reads_the_reference_geometry():
    """E-4 좌표는 수수료 바닥 게이트로 전파되지 않는다 — 전파하면 실현 비용배수가 가장
    큰 근단을 무시하고 게이트가 조용히 완화된다. 20x 명목가 정책의 0.05% 스톱은 top-of-book
    이 어디에 있든 거부돼야 한다."""
    entry = _intent().entry_band.reference
    decision = evaluate_entry_intent(
        _thin_invalidation_intent(entry * 0.9995),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(target_notional_fraction=20.0),
        NOW,
        sizing_reference=103.0,
    )
    assert not decision.allowed
    assert "entry_cost_over_fee_floor" in decision.reasons
