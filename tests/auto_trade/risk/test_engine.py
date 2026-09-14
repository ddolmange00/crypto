from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.idempotency import (
    build_entry_intent,
    expected_entry_intent_payload_digest,
)
from auto_trade.execution_costs import RoundTripCostRates
from auto_trade.risk.economic_geometry import (
    BaselineInputs,
    BaselineLane,
    GeometryVerdict,
    solve_economic_geometry,
)

#: 프로덕션 기본 요율(taker 0.05% x 2 + 다리당 지연 1bp)을 직접 조립한 것 — 계획 좌표.
_COST_RATES = RoundTripCostRates(fee_leg_fraction=0.0005, latency_leg_fraction=0.0001)
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.sizing import available_margin_at_fill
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
        # S03: 이 tail 들을 무차원으로 만든 생산 분모. 기본 픽스처 기하(ref 100 · 무효화 95)의
        # 논지 R 이자 무장 R 이라, 기본 경로의 비용 금액은 구 레인과 같다(0.18R x 5.0 = 0.9).
        r_denominator_quote=5.0,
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


def test_a_cost_above_one_r_is_recorded_but_does_not_deny():
    """S03 검수 반영 — ``cost_r >= 1`` 은 **잘못된 필요조건**이라 게이트에서 제거됐다.

    Codex 반례(2026-09-08 모델-독립 검수): 고정 비용 0.10 · 스톱 거리 0.05 · 목표 거리 1.00 이면
    ``cost_r = 2`` 지만 순이익 +18R · 순손실 -3R 이라 승률 50%, r=0.01 에서 기대 로그 성장은
    ``0.5·log(1.18) + 0.5·log(0.97) = +0.0675 > 0`` 이다 — 비용을 스톱 거리 하나로 잰 비율은
    분포의 부호를 결정하지 못한다. 여기 좌표는 그 반례를 20 배 스케일로 옮긴 것이다:
    진입 100 · 스톱 99(R = 1.00) · 집행 tail 1.88 · 목표 120 → ``cost_r ≈ 2.01`` ·
    보상 ≈ 18.1R · 스톱 도달 손실 ≈ 3.0R. 판정은 **통과**이고, 비용 배수는 기록으로만 남는다.

    미졸업(부트스트랩) 셀을 쓰는 이유: 졸업 셀이면 이 거대한 tail 을 **엣지 LCB** 가 먼저
    거부한다(그것이 기대값 판정의 올바른 소유자다 — 기하가 아니라). 이 테스트가 묻는 것은
    "기하가 자기 권한 밖의 배제를 하지 않는가"이다.
    """
    base = _thin_invalidation_intent(99.0)
    pinned = replace(base, entry_band=PriceBand(100.0, 100.0, 100.0))
    far_target = replace(
        pinned.payoff.targets[0],
        band=replace(pinned.payoff.targets[0].band, low=120.0, high=121.0, reference=120.0),
    )
    pinned = replace(pinned, payoff=replace(pinned.payoff, targets=(far_target,)))
    pinned = replace(pinned, payload_digest=expected_entry_intent_payload_digest(pinned))
    decision = evaluate_entry_intent(
        pinned,
        _edge(graduated=False, calibration_band=None),
        _feasibility(spread_r=0.0, impact_tail_r=1.0, adverse_selection_r=0.38,
                     gap_through_r=0.5, r_denominator_quote=1.0),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    geometry = decision.geometry
    assert geometry.cost_r > 1.0
    assert "stop_cannot_pay_round_trip" not in decision.reasons
    assert geometry.gross_rr == pytest.approx(18.12)
    assert geometry.net_reward_quote > 0
    # 옛 레인도 이 거래를 거부하지 않았다(정책 스톱 1.00% = 이 무효화와 동폭) — 즉 이 배제는
    # 강등이 만든 것이 아니라 **첫 S03 판이 새로 만든 오류**였고, 그 사실이 기준값에 남는다.
    assert decision.geometry.baseline.would_deny == ()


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
    assert "target_cannot_pay_round_trip" in decision.reasons


def test_target_fee_floor_consumes_the_feasibility_tail_not_only_the_birth_band():
    """A current execution tail can move a just-valid target below the runtime floor."""
    base = _intent()
    # S03 재표현: 하한은 "목표가 **왕복 집행 비용**(수수료 + 양 다리 지연)을 갚는가" 하나다.
    # 기본 tail 의 판정 앵커는 101.85(= 밴드 상단 101 + 터치 위 추가 체결비용 0.17R x 5.00),
    # tail 이 늘어난 쪽은 102.00 이다. 목표 102.00 은 앞에서 순보상 +0.028 로 통과하고 뒤에서
    # -0.122 로 거부된다 — 그 사이에 목표를 둔다.
    target = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=102.00, high=102.30, reference=102.00),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(target,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))

    # RR 하한은 S03 에서 기준값으로 강등됐으므로 이 축을 비활성화할 필요가 없어졌다.
    limits = RiskLimits()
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
    assert "target_cannot_pay_round_trip" in denied.reasons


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


def test_a_low_reward_to_risk_target_is_no_longer_denied_but_is_recorded():
    """S03 재표현 — RR 1.2 하한은 기준값으로 강등됐다(DESIGN_V2_REBUILD §15.2).

    옛 게이트가 ``reward_to_risk_below_floor`` 로 거부하던 기하다(옛 좌표에서 RR 0.417). 이제
    판정은 "이 좌표에서 왕복 비용을 갚는가" 하나이고(순보상 +1.53 > 0), 옛 게이트가 무엇을 했을지는
    ``geometry.baseline.would_deny`` 관측치로만 남는다. 1.2 는 측정값이 아니라 prior 였고
    (``RiskLimits.min_reward_to_risk`` 주석이 그렇게 적고 있다), 승률 정보 없이 RR 만으로 거래를
    죽이는 것은 성장 최적 사이징의 판정이 아니다 — 기대값 판정은 캘리브레이션 엣지 LCB 가 소유한다.

    기록되는 ``gross_rr`` 은 **단일 R 분모**(|사이징 좌표 101 − 무장 스톱 95| = 6.00)로 나눈
    (103.5 − 101.85)/6.00 = 0.275 다: 보상은 판정 앵커(터치 위 추가 체결비용 포함)에서, 위험은
    수량이 실제로 나눈 거리에서 잰다. 기준값 관측치는 **옛 구현 그대로** 옛 앵커 101.00 · 옛 정책
    스톱 95.00 에서 0.4167 을 재현한다(하이브리드 좌표 금지 — quant REFUTE S2-1).
    """
    decision = evaluate_entry_intent(
        _intent_with_target(103.5, 104.0),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    geometry = decision.geometry
    assert geometry.gross_rr == pytest.approx((103.5 - 101.85) / 6.0)
    assert geometry.risk_per_unit_quote == pytest.approx(6.0)
    assert geometry.net_reward_quote > 0
    assert geometry.baseline.anchor == pytest.approx(101.0)
    assert geometry.baseline.stop_price == pytest.approx(95.0)
    assert geometry.baseline.reward_to_risk == pytest.approx(2.5 / 6.0)
    assert "reward_to_risk_below_floor" in geometry.baseline.would_deny


def test_reward_to_risk_floor_admits_a_target_worth_more_than_the_stop():
    """보상 7.60 vs 리스크 6.00 = RR 1.267 — 강등 전후 모두 통과한다(회귀 없음)."""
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
    assert decision.geometry.baseline.would_deny == ()


def test_the_reward_to_risk_dial_no_longer_moves_the_verdict():
    """강등의 정의: 다이얼을 움직여도 판정은 같고 **기준값 관측치만** 움직인다."""
    intent = _intent_with_target(107.6, 108.0)  # RR 1.10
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
    assert strict.allowed and relaxed.allowed
    assert strict.approval.quantity == pytest.approx(relaxed.approval.quantity)
    assert "reward_to_risk_below_floor" in strict.geometry.baseline.would_deny
    assert relaxed.geometry.baseline.would_deny == ()


def test_the_execution_tail_price_follows_the_denominator_it_was_produced_with():
    """S03 (b) 재표현 — 구 코드는 tail 을 **소비자의** R(무장 스톱)로 되곱아 부풀렸다.

    무효화를 진입에 바짝 붙이고(99.5) 밴드를 [99.9, 100.1] 로 좁힌다. 생산자는 이 진입의 스톱
    후보 거리(구조 0.5 ∨ 수수료 하한 0.3 = 0.5)로 tail 을 정규화했으므로 tail 0.18R 의 금액은
    0.09 이고, 판정 앵커는 ``max(밴드 상단 100.1, 100 + 0.09)`` = 100.10 이다. 구 코드처럼 무장
    스톱 거리로 되곱으면 금액이 tail x 무장 R 로 커져 앵커가 밀린다 — 같은 tail 이 소비자에 따라
    다른 금액이 되는 것이 (b) 불일치의 정의다.
    """
    base = _intent()
    tight = replace(
        base,
        invalidation=replace(base.invalidation, boundary=99.5),
        entry_band=replace(base.entry_band, low=99.9, high=100.1),
    )
    tight = replace(tight, payload_digest=expected_entry_intent_payload_digest(tight))
    decision = evaluate_entry_intent(
        tight,
        _edge(),
        _feasibility(r_denominator_quote=0.5),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    geometry = decision.geometry
    assert geometry.execution_cost_quote == pytest.approx(0.18 * 0.5)
    # 앵커 = max(사이징 좌표 100.10 + 터치 위 추가 체결비용 0.17R x 0.5, ref 100 + 전체 tail 0.09)
    # = 100.185. 뒷항(시장 이동)과 앞항(현재 호가에서의 추가 체결비용)은 **다른 성분**이라 분리해
    # 잰다(Codex REFUTE — 두 성분을 합쳐 하나로 보면 호가가 움직인 뒤 impact 가 사라진다).
    assert geometry.adverse_entry == pytest.approx(100.185)


def _pre_map_intent(*, invalidation: float, band, target: float):
    """사전 지도(01_flow_V3/06_risk/research.md S03) 좌표를 그대로 만든 진입."""
    base = _intent()
    moved = replace(base, invalidation=replace(base.invalidation, boundary=invalidation),
                    entry_band=band)
    target_band = replace(
        moved.payoff.targets[0],
        band=replace(moved.payoff.targets[0].band, low=target, high=target + 1.0,
                     reference=target),
    )
    moved = replace(moved, payoff=replace(moved.payoff, targets=(target_band,)))
    return replace(moved, payload_digest=expected_entry_intent_payload_digest(moved))


def test_pre_map_case_a_sizing_reference_re_prices_the_reward_geometry():
    """사전 지도 확정 불일치 (a) 의 **수치를 그대로 단언**한다 (검수 S2-6).

    좌표: 밴드 [99,101] · ref 100 · 무효화 97 · 목표 106. 호가가 없으면 승인 좌표 101 에서
    RR 1.25, 호가 103 이면 같은 도면의 RR 은 **0.50** 이다 — 구 코드는 두 경우 모두 1.25 로
    판정하고 사이징만 103 으로 옮겼다. 호가가 105.9 까지 밀리면 목표 106 은 왕복 비용도 못 갚아
    거부된다(구 코드는 승인했다 — 확정 손실 거래).
    """
    intent = _pre_map_intent(
        invalidation=97.0, band=PriceBand(99.0, 101.0, 100.0), target=106.0
    )
    feasibility = _feasibility(
        spread_r=0.0, impact_tail_r=0.0, adverse_selection_r=0.0, gap_through_r=0.0,
        r_denominator_quote=3.0,
    )
    plain = evaluate_entry_intent(
        intent, _edge(), feasibility, _portfolio(), _bracket(), RiskLimits(), NOW
    )
    quoted = evaluate_entry_intent(
        intent, _edge(), feasibility, _portfolio(), _bracket(), RiskLimits(), NOW,
        sizing_reference=103.0,
    )
    past_target = evaluate_entry_intent(
        intent, _edge(), feasibility, _portfolio(), _bracket(), RiskLimits(), NOW,
        sizing_reference=105.9,
    )
    assert plain.allowed and quoted.allowed
    assert plain.geometry.gross_rr == pytest.approx(1.25)
    assert quoted.geometry.gross_rr == pytest.approx(0.50)
    assert quoted.geometry.sizing_entry == pytest.approx(103.0)
    assert quoted.geometry.adverse_entry == pytest.approx(103.0)
    assert not past_target.allowed
    assert "target_cannot_pay_round_trip" in past_target.reasons


def test_pre_map_case_b_tail_is_priced_with_its_production_denominator():
    """사전 지도 확정 불일치 (b) 의 **수치를 그대로 단언**한다 (검수 S2-6).

    좌표: ref 100 · 무효화 99.8(논지 R 0.20) · tail 0.30R · 목표 101.5. 정직한 금액은
    0.30 x 0.20 = **0.060**(구 코드는 무장 R 1.00 으로 되곱아 0.300 = 5 배)이라 앵커는 100.06 이고
    RR 은 1.44/0.20 = **7.20** 이다.

    사전 지도가 적은 "정직 RR 1.358"·"5.539" 는 **옛 정책 스톱 99.0** 과 **판정 앵커 기준 R** 에서
    잰 값이다. S03 최종 계약은 (i) 스톱 = 구조 무효화 99.8 (ii) R 분모 = |사이징 좌표 − 무장 스톱|
    하나(Codex S1) 이므로 같은 좌표의 RR 은 7.20 이 된다 — 지도의 숫자를 **재현이 아니라 유도로**
    갱신한 것이고, 그 유도의 두 근거가 위 (i)(ii) 다.

    기준값 관측치는 그와 별개로 **옛 구현을 그대로** 재현해야 한다: 옛 앵커 100.30 · 옛 정책 스톱
    99.00 · RR **0.9231** → ``reward_to_risk_below_floor`` 거부(= 지도가 적은 그 거부). 첫 판의
    하이브리드 baseline 은 여기서 1.3585 를 내며 "옛 정책도 통과"라고 거짓 기록했다.
    """
    intent = _pre_map_intent(
        invalidation=99.8, band=PriceBand(99.9, 100.0, 100.0), target=101.5
    )
    decision = evaluate_entry_intent(
        intent,
        _edge(graduated=False, calibration_band=None),
        _feasibility(spread_r=0.0, impact_tail_r=0.30, adverse_selection_r=0.0,
                     gap_through_r=0.0, r_denominator_quote=0.20),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    geometry = decision.geometry
    assert geometry.execution_cost_quote == pytest.approx(0.060)
    assert geometry.adverse_entry == pytest.approx(100.06)
    assert geometry.armed_stop == pytest.approx(99.8)
    assert geometry.gross_rr == pytest.approx(7.20, rel=1e-6)
    assert geometry.baseline.anchor == pytest.approx(100.30)
    assert geometry.baseline.stop_price == pytest.approx(99.00)
    assert geometry.baseline.reward_to_risk == pytest.approx(1.2 / 1.30, rel=1e-6)
    assert "reward_to_risk_below_floor" in geometry.baseline.would_deny


def test_the_cost_in_r_uses_the_denominator_the_quantity_divides_by():
    """검수 반영(Codex S1) — 비용의 R 환산은 **수량이 나누는 그 거리**로만 한다.

    반례 그대로: 진입 100 · 스톱 99 · 집행 tail 금액 0.5. 판정 앵커(100.5) 기준 R 로 나누면
    비용은 0.333R 이라 ``gross_lcb 0.4R`` 짜리 셀이 **+0.067R 로 승인**되지만, 수량이 실제로
    나눈 자(|100 − 99| = 1.00)로는 0.5R 이라 LCB 는 **-0.1R** 이다. 승인 수량 90 에 대해 판정
    좌표의 위험액은 135 였다 — 같은 거래를 두 자로 재던 자리.
    """
    base = _intent()
    pinned = replace(base, invalidation=replace(base.invalidation, boundary=99.0),
                     entry_band=PriceBand(100.0, 100.0, 100.0))
    far = replace(
        pinned.payoff.targets[0],
        band=replace(pinned.payoff.targets[0].band, low=110.0, high=111.0, reference=110.0),
    )
    pinned = replace(pinned, payoff=replace(pinned.payoff, targets=(far,)))
    pinned = replace(pinned, payload_digest=expected_entry_intent_payload_digest(pinned))
    feasibility = _feasibility(
        spread_r=0.0, impact_tail_r=0.5, adverse_selection_r=0.0, gap_through_r=0.0,
        r_denominator_quote=1.0,
    )
    # 두 자의 차이를 먼저 못 박는다: 판정 앵커 R(1.5)로는 0.333, 단일 R(1.0)로는 0.5.
    assert feasibility.cost_tail_r_for(1.5) == pytest.approx(1.0 / 3.0)
    assert feasibility.cost_tail_r_for(1.0) == pytest.approx(0.5)
    decision = evaluate_entry_intent(
        pinned,
        _edge(gross_r_lcb=0.4, cost_r_tail=0.0, funding_r=0.0, net_r_lcb=0.4),
        feasibility,
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "edge_not_selectable_after_current_cost" in decision.reasons
    assert decision.geometry.risk_per_unit_quote == pytest.approx(1.0)


def test_the_adverse_anchor_charges_the_impact_at_the_current_quote():
    """검수 반영(Codex S1) — 시장 이동과 **현재 호가에서의 추가 체결비용**을 분리해 둘 다 문다.

    반례 그대로: ref 100 · 스톱 95 · 현재 ask 103 · 추가 impact 1.0 · 목표 103.5. 구 계산은
    ``max(사이징 103, ref + tail 101)`` = 103 이라 순보상 +0.397 로 통과했지만, 그 호가에서
    실제로 체결되려면 104 를 낸다 — 그러면 목표는 이미 지나 있고 순보상은 음수다.
    """
    base = _intent()
    intent = replace(base, invalidation=replace(base.invalidation, boundary=95.0),
                     entry_band=PriceBand(99.0, 100.0, 100.0))
    target = replace(
        intent.payoff.targets[0],
        band=replace(intent.payoff.targets[0].band, low=103.5, high=104.0, reference=103.5),
    )
    intent = replace(intent, payoff=replace(intent.payoff, targets=(target,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    decision = evaluate_entry_intent(
        intent,
        _edge(graduated=False, calibration_band=None),
        _feasibility(spread_r=0.0, impact_tail_r=0.2, adverse_selection_r=0.0,
                     gap_through_r=0.0, r_denominator_quote=5.0),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        sizing_reference=103.0,
    )
    assert not decision.allowed
    assert "target_cannot_pay_round_trip" in decision.reasons
    assert decision.geometry.sizing_entry == pytest.approx(103.0)
    assert decision.geometry.adverse_entry == pytest.approx(104.0)
    assert decision.geometry.net_reward_quote < 0


def test_each_leg_pays_its_own_notional_so_long_and_short_costs_differ():
    """검수 반영(quant S3-1) — ``왕복요율 x 판정앵커`` 근사를 방향별 정확식으로 교체했다.

    LONG 은 싸게 사서 비싸게 팔므로 청산 다리 명목가가 **더 크고**(비용 과소계상이었다), SHORT 은
    그 반대다. 교정 2차에서는 그 정확식이 다시 **다리별 수수료 x 지연 곱**으로 정밀해졌다
    (합산 φ 는 곱항 f·λ 를 버린 근사였다).
    """
    rates = _COST_RATES
    long_geometry = solve_economic_geometry(
        side=Side.LONG,
        entry_reference=100.0,
        band_low=100.0,
        band_high=100.0,
        invalidation_price=99.0,
        target_near_edge=110.0,
        execution_cost_tail_r=0.0,
        cost_r_denominator_quote=1.0,
        cost_rates=rates,
    )
    short_geometry = solve_economic_geometry(
        side=Side.SHORT,
        entry_reference=100.0,
        band_low=100.0,
        band_high=100.0,
        invalidation_price=101.0,
        target_near_edge=90.0,
        execution_cost_tail_r=0.0,
        cost_r_denominator_quote=1.0,
        cost_rates=rates,
    )
    # 다리마다 자기 명목가 x 자기 배수 — 곱항까지 포함한 실수치를 잠근다.
    assert long_geometry.round_trip_cost_quote == pytest.approx(
        110.0 * (1.0 - 0.9995 * 0.9999) + 100.0 * (1.0005 * 1.0001 - 1.0)
    )
    assert short_geometry.round_trip_cost_quote == pytest.approx(
        100.0 * (1.0 - 0.9995 * 0.9999) + 90.0 * (1.0005 * 1.0001 - 1.0)
    )
    assert long_geometry.round_trip_cost_quote > short_geometry.round_trip_cost_quote
    # 두 방향 모두 순보상 = 총보상 − 그 왕복 비용(부호 대칭).
    assert long_geometry.net_reward_quote == pytest.approx(
        10.0 - long_geometry.round_trip_cost_quote
    )
    assert short_geometry.net_reward_quote == pytest.approx(
        10.0 - short_geometry.round_trip_cost_quote
    )
    # 합산 근사(φ = f + λ)와는 다른 값이다 — 곱항을 버리면 비용을 과소계상한다.
    assert long_geometry.round_trip_cost_quote != pytest.approx(
        0.0006 * (110.0 + 100.0), abs=1e-12
    )


def test_a_realized_entry_does_not_pay_its_latency_twice():
    """교정 2차 2 — 체결 후 좌표는 청산 다리 λ 만 문다(진입 λ 는 체결가에 실현돼 있다).

    Codex 반례: LONG 실현 진입 100.01 · 목표 100.125 는 양쪽 λ 를 다시 물리면 순보상
    **-0.005081**(거부)이지만, 정직한 현금손익은 **+0.004925006** 이다. SHORT 대칭(99.99 ·
    99.875 → -0.004919 vs +0.005075006).
    """
    limits = RiskLimits()

    def realized(side, fill, target):
        stop = fill * 0.99 if side is Side.LONG else fill * 1.01
        return solve_economic_geometry(
            side=side,
            entry_reference=fill,
            band_low=fill,
            band_high=fill,
            invalidation_price=stop,
            target_near_edge=target,
            execution_cost_tail_r=0.0,
            cost_r_denominator_quote=1.0,
            cost_rates=limits.realized_entry_cost_rates,
            armed_stop_override=stop,
        )

    long_fill = realized(Side.LONG, 100.01, 100.125)
    short_fill = realized(Side.SHORT, 99.99, 99.875)
    assert long_fill.net_reward_quote == pytest.approx(0.004925006, abs=1e-9)
    assert short_fill.net_reward_quote == pytest.approx(0.005075006, abs=1e-9)
    assert long_fill.verdict is GeometryVerdict.FEASIBLE
    assert short_fill.verdict is GeometryVerdict.FEASIBLE
    # 계획 좌표(양 다리 λ)로 같은 숫자를 풀면 둘 다 거부다 — 그것이 이중 청구의 결과였다.
    planned = solve_economic_geometry(
        side=Side.LONG,
        entry_reference=100.01,
        band_low=100.01,
        band_high=100.01,
        invalidation_price=99.01,
        target_near_edge=100.125,
        execution_cost_tail_r=0.0,
        cost_r_denominator_quote=1.0,
        cost_rates=limits.cost_rates,
        armed_stop_override=99.01,
    )
    assert planned.verdict is GeometryVerdict.INVALID
    assert "target_cannot_pay_round_trip" in planned.reasons


def test_an_invalidation_on_the_profit_side_of_the_reference_is_not_a_stop():
    """검수 반영(quant S3-4) — 스톱은 **기준가 기준으로도** 손실 쪽이어야 한다.

    LONG 기준가 100 위의 무효화 100.5 가 밴드 [99,101] 안에 있으면, 사이징 좌표(101)만 보면
    "스톱이 아래"라 통과해버린다. 그 자리는 진입하자마자 논지가 죽은 좌표이지 보호선이 아니다.
    """
    geometry = solve_economic_geometry(
        side=Side.LONG,
        entry_reference=100.0,
        band_low=99.0,
        band_high=101.0,
        invalidation_price=100.5,
        target_near_edge=106.0,
        execution_cost_tail_r=0.0,
        cost_r_denominator_quote=1.0,
        cost_rates=_COST_RATES,
    )
    assert geometry.verdict is GeometryVerdict.INVALID
    assert "armed_stop_not_on_loss_side" in geometry.reasons


def test_degenerate_inputs_return_an_invalid_geometry_instead_of_raising():
    """검수 반영(safety S2) — 이 계약은 **total** 이다: 퇴화 입력도 사유로 돌아온다.

    구 판은 ``r_thesis_quote == 0`` / ``band_low > band_high`` 에서 ``ValueError`` 를 던졌고,
    ADD 레인은 사유를 쌓아둔 상태로 그것을 호출해 manage tick 이 통째로 폭발할 수 있었다.
    """
    for kwargs in (
        {"invalidation_price": 100.0},          # 무효화 == 기준가 (R = 0)
        {"band_low": 101.0, "band_high": 99.0},  # 뒤집힌 밴드
    ):
        payload = dict(
            side=Side.LONG,
            entry_reference=100.0,
            band_low=99.0,
            band_high=101.0,
            invalidation_price=97.0,
            target_near_edge=106.0,
            execution_cost_tail_r=0.1,
            cost_r_denominator_quote=3.0,
            cost_rates=_COST_RATES,
        )
        payload.update(kwargs)
        geometry = solve_economic_geometry(**payload)
        assert geometry.verdict is GeometryVerdict.INVALID
        assert geometry.reasons == ("economic_geometry_degenerate",)
        assert geometry.baseline.gates == ()


def test_targetless_intent_is_not_rejected_by_the_reward_axis():
    """목표가 없으면 나눌 보상이 없다 — 비용 회수 판정에 이 축은 참여하지 않는다."""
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


def test_the_armed_stop_is_the_structural_invalidation_not_a_notional_ratio():
    """S03 재표현 — ``risk_fraction / target_notional_fraction`` 역산 스톱은 폐지됐다(§15.4 R4).

    무장되는 스톱은 도면이 선언한 **구조 무효화∧노이즈 완충 경계 그 자체**이며, 위험 비율·명목가
    다이얼은 그것을 움직이지 못한다(움직이면 스톱이 시장 구조가 아니라 예산의 함수가 되어 성장
    최적 사이징의 전제가 깨진다). 얇은 무효화가 사는 명목가는 이제 min-combine 의 명목·증거금·
    레버리지 캡과 손익분기가 잡는다.
    """
    entry = _intent().entry_band.reference
    intent = _thin_invalidation_intent(entry * 0.9995)
    decision = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(r_denominator_quote=0.05),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert decision.approval.stop_price == pytest.approx(entry * 0.9995)
    moved = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(r_denominator_quote=0.05),
        _portfolio(),
        _bracket(),
        RiskLimits(target_notional_fraction=4.0),
        NOW,
    )
    assert moved.approval.stop_price == pytest.approx(decision.approval.stop_price)


def test_the_default_geometry_admits_the_bootstrap_lane():
    """하한은 부트스트랩 데이터 수집을 막지 않는다 — 기본 픽스처 기하는 그대로 통과한다."""
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    assert decision.geometry.verdict is GeometryVerdict.FEASIBLE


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
    """S03 재표현 — 엣지 LCB 는 이제 **이 거래의 단일 R**(|사이징 좌표 − 무장 스톱|) 단위의
    tail 을 먹는다.

    비용은 스톱을 넓히지 않으므로(스톱 = 구조 무효화 그 자체) 비용의 R 배수에는 구조적 상한이
    없다 — 얇은 무효화 + 비싼 호가면 그 배수는 그대로 커진다. 그래서 이 게이트가 무는 지점은
    단순하다: 오늘의 호가 비용이 gross LCB 를 넘으면 그 옛 엣지는 선택 불가가 된다. 이것이
    "현재 집행비용이 과거의 양(+) 엣지를 죽인다"의 정직한 형태다.
    """
    feasibility = _feasibility(
        spread_r=0.20,
        impact_tail_r=0.50,
        adverse_selection_r=0.20,
        gap_through_r=0.40,
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(net_r_lcb=0.02, cost_r_tail=0.2),
        feasibility,
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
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


def test_a_resting_limit_outside_the_entry_region_is_denied_before_claim():
    """S03 재표현 — maker 대기도 진입과 **같은 계약**(유효 가격 영역)을 읽는다.

    구 게이트는 강등된 ``max_fill_risk_drift`` 배수를 재사용했고, E-4 사이징 좌표 도입 뒤에는
    join 가격이 항상 밴드 안쪽이라 구조적으로 도달 불가능한 검사였다. 이제 판정은 "이 resting
    가격이 트리거가 선언한 유효 영역 안인가"이고, mark-inside-band 트리거의 영역은 밴드 그
    자체다 — 109 는 [99, 101] 밖이므로 승인 전에 거부된다.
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
    assert decision.reasons == ("passive_limit_outside_entry_region",)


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


def test_the_sizing_coordinate_never_loosens_the_armed_stop():
    """S03 재표현 — 옛 테스트는 "E-4 좌표가 수수료 바닥 게이트로 전파되면 안 된다"를 잠갔다.

    그 게이트는 폐지됐지만 근본 계약은 남는다: **사이징 좌표는 스톱을 움직이지 않는다.** 스톱은
    도면의 구조 무효화∧노이즈 완충 경계가 소유하므로, top-of-book 이 밴드 위로 달아나면 수량만
    줄어들 뿐 보호선은 그대로다(위험이 조용히 완화될 경로가 없다).
    """
    entry = _intent().entry_band.reference
    intent = _thin_invalidation_intent(entry * 0.9995)
    base = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(r_denominator_quote=0.05),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    drifted = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(r_denominator_quote=0.05),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        sizing_reference=103.0,
    )
    assert base.allowed and drifted.allowed
    assert drifted.approval.stop_price == pytest.approx(base.approval.stop_price)
    assert drifted.approval.quantity < base.approval.quantity


# ── S03 교정 2차(항목 6): baseline 의 passive drift 는 **옛 사이징 호가**로 나눈다 ────────────


def test_the_baseline_passive_drift_uses_the_old_approval_quote_denominator():
    """Codex 반례: ref 100 · 밴드 [99,101] · 옛 스톱 97 · 승인 호가 103.1 · passive 103.

    옛 분모는 ``103.1 - 97`` 이라 drift 0.9836 -> 통과였는데, 밴드 끝(101)으로 나누면 1.5 -> 거부로
    **기록**된다. baseline 은 관측치이므로 그 오분류가 곧 census 의 거짓이다.
    """
    from auto_trade.risk.economic_geometry import (
        BaselineInputs,
        BaselineLane,
        BaselinePolicy,
    )

    def solve(approval_quote):
        return solve_economic_geometry(
            side=Side.LONG,
            entry_reference=100.0,
            band_low=99.0,
            band_high=101.0,
            invalidation_price=97.0,
            target_near_edge=106.0,
            execution_cost_tail_r=0.0,
            cost_r_denominator_quote=3.0,
            cost_rates=_COST_RATES,
            sizing_reference=approval_quote,
            baseline=BaselinePolicy(max_fill_risk_drift=1.2),
            baseline_inputs=BaselineInputs(
                lane=BaselineLane.ENTRY,
                # 옛 정책 스톱을 97 로 고정(risk_fraction / target_notional_fraction = 0.03).
                risk_fraction=0.03,
                passive_limit_price=103.0,
                approval_quote=approval_quote,
            ),
        )

    with_quote = solve(103.1)
    assert with_quote.baseline.stop_price == pytest.approx(97.0)
    assert "passive_limit_risk_drift_exceeded" in with_quote.baseline.gates
    # 옛 분모 6.1 -> drift 0.9836 <= 1.2 이므로 옛 구현은 거부하지 않았다.
    assert "passive_limit_risk_drift_exceeded" not in with_quote.baseline.would_deny

    # 호가를 안 주면(TAKER 경로) 분모는 밴드 끝 4.0 -> drift 1.5 > 1.2 로 옛 구현이 거부했다.
    without_quote = solve(None)
    assert "passive_limit_risk_drift_exceeded" in without_quote.baseline.would_deny


def test_s1x_campaign_rr_uses_actual_stop_and_labels_retired_policy_comparison():
    from auto_trade.risk.economic_geometry import BaselinePolicy

    for side, direction in ((Side.LONG, 1), (Side.SHORT, -1)):
        kwargs = dict(
            side=side, entry_reference=100.0, band_low=100.0, band_high=100.0,
            invalidation_price=100.0 - direction, target_near_edge=100.0 + direction * 2.0,
            execution_cost_tail_r=0.0, cost_r_denominator_quote=1.0, cost_rates=_COST_RATES,
        )
        geometry = solve_economic_geometry(
            **kwargs, baseline=BaselinePolicy(target_notional_fraction=1.0),
            baseline_inputs=BaselineInputs(
                lane=BaselineLane.ENTRY, risk_fraction=0.02,
                planned_add_reference=100.0 - direction * 0.5, planned_add_frac=0.25,
            ),
        )
        assert geometry.armed_stop == 100.0 - direction
        assert geometry.baseline.stop_price == 100.0 - direction * 2.0
        assert geometry.baseline.campaign_rr == pytest.approx(2.4285714285714284)
        payload = geometry.baseline.as_payload()
        assert payload["campaign_rr"] == pytest.approx(2.4285714285714284)
        assert payload["retired_policy_campaign_rr"] == pytest.approx(1.1333333333333333)
        assert geometry.baseline.reward_to_risk == payload["retired_policy_campaign_rr"]
        # The observation must not participate in the execution geometry or approval identity.
        assert geometry.digest() == solve_economic_geometry(**kwargs).digest()


# ── S03 교정 3차(Codex R3 A·B): 체결 시 가용 증거금 산술의 두 축 ──────────────────────────
#
# 두 축은 서로 다른 질문이다: **얼마가 아직 예약에 묶여 있나**(수명주기)와 **되더할 돈이 정말 이
# 포지션의 것인가**(정체). 진입/ADD 레인의 반례는 tests/auto_trade/app 쪽에 있고, 여기서는 공유
# 함수 자체의 계약을 잠근다.


def _fill_reservation(intent_id: str, initial_margin: float, *, suffix: str):
    return RiskReservation(
        reservation_id=f"res-{suffix}",
        group_id=f"group-{suffix}",
        intent_id=intent_id,
        intent_payload_digest=f"digest-{suffix}",
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=1.0,
        notional=initial_margin * 10.0,
        initial_margin=initial_margin,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(seconds=5),
        expires_at=NOW + timedelta(minutes=5),
        allocation_frac=1.0,
    )


def _fill_position(position_id: str, *, quantity: float, leverage: int):
    return PositionRisk(
        position_id=position_id,
        symbol="BTCUSDT",
        side=Side.LONG,
        quantity=quantity,
        entry_price=100.0,
        mark_price=100.0,
        stop_price=None,
        leverage=leverage,
        correlation_cluster="btc-beta",
    )


def test_a_working_passive_residual_still_holds_its_reservation_margin() -> None:
    """유지되는 잔량은 **조회된 예약 증거금(= 현재 잔량) 대비** 비율로 가용에서 빠진다.

    가드 도달가능성: 종결(0.0)과 절반 유지(0.5)가 실제로 다른 답을 낸다 — 유지 비율을 무시하면
    아직 살아 있는 주문의 증거금을 두 번 쓸 수 있다. 분모가 승인 원금이 아니라 **현재 잔량**이라는
    계약은 아래 470/485 회귀가 따로 잠근다(교정 4차 (2)).
    """
    portfolio = replace(
        _portfolio(reservations=(_fill_reservation("own", 100.0, suffix="own"),)),
        available_balance=500.0,
    )

    terminated = available_margin_at_fill(
        portfolio,
        position_id="scenario-1:leg1:BTCUSDT:long",
        own_intent_id="own",
        own_retained_fraction=0.0,
    )
    half_working = available_margin_at_fill(
        portfolio,
        position_id="scenario-1:leg1:BTCUSDT:long",
        own_intent_id="own",
        own_retained_fraction=0.5,
    )
    assert terminated == pytest.approx(500.0)
    assert half_working == pytest.approx(450.0)


def test_only_the_same_position_identity_gives_its_margin_back() -> None:
    """되더하기는 원장 정체(``scenario:leg:symbol:side``) 단위다 — 형제 레그의 증거금이 아니다."""
    mine = _fill_position("scenario-1:leg1:BTCUSDT:long", quantity=1.0, leverage=10)
    sibling = _fill_position("scenario-1:leg9:BTCUSDT:long", quantity=1.0, leverage=10)
    portfolio = replace(
        _portfolio(positions=(mine, sibling)), equity=100.0, available_balance=80.0
    )

    assert available_margin_at_fill(
        portfolio,
        position_id="scenario-1:leg1:BTCUSDT:long",
        own_intent_id=None,
        own_retained_fraction=0.0,
    ) == pytest.approx(90.0)  # 80 + 자기 포지션 증거금 10 (형제 10 은 제외)
    assert available_margin_at_fill(
        portfolio,
        position_id="scenario-1:leg7:BTCUSDT:long",  # 열려 있지 않은 정체
        own_intent_id=None,
        own_retained_fraction=0.0,
    ) == pytest.approx(80.0)


def test_the_retained_fraction_is_measured_against_the_remaining_reservation() -> None:
    """교정 4차 (2), Codex R4: 조회된 ``initial_margin`` 은 승인 원금이 아니라 **현재 잔량**이다.

    승인 100 · 누적 체결 5/10 이면 원장은 ``residual_initial_margin = 100 × (1 − 0.5) = 50`` 을 쓰고
    조회는 그 50 을 ``initial_margin`` 자리에 싣는다. 이 체결로 누적이 7/10 이 되면 원장의 다음 잔량은
    30 이므로 helper 가 유지해야 할 금액도 30 이다 — 계약대로의 인자는 **잔량 대비**
    ``(10 − 7)/(10 − 5) = 0.6`` 이다. 원장 공식(전액 대비 미체결 비율) 0.3 을 그대로 넘기면 이미 줄어든
    50 에 다시 곱해 유지분 15 로 과소계상하고 가용을 485 로 부풀린다(정답 470).

    (오늘 세 호출 레인은 모두 0.0 을 넘기고, 비영 유지분을 만드는 반복 maker 체결은
    ``entry_execution._record_passive_delta`` 가 원장에 직접 기록하며 이 helper 를 부르지 않는다 —
    라이브 생산자가 없는 **단위 테스트로만 잠긴 계약**이라 이 회귀가 그 계약의 유일한 파수꾼이다.)
    """
    portfolio = replace(
        # 조회 시점의 잔량 = 50 (승인 100 에서 5/10 이 이미 체결된 상태)
        _portfolio(reservations=(_fill_reservation("own", 50.0, suffix="own"),)),
        available_balance=500.0,
    )

    against_remaining = available_margin_at_fill(
        portfolio,
        position_id="scenario-1:leg1:BTCUSDT:long",
        own_intent_id="own",
        own_retained_fraction=0.6,  # 계약: 남은 50 중 30 이 살아남는다
    )
    against_original_approval = available_margin_at_fill(
        portfolio,
        position_id="scenario-1:leg1:BTCUSDT:long",
        own_intent_id="own",
        own_retained_fraction=0.3,  # 계약 위반: 승인 100 기준 비율을 잔량 50 에 곱한 값
    )

    assert against_remaining == pytest.approx(470.0)
    assert against_original_approval == pytest.approx(485.0)


@pytest.mark.parametrize("bad", (-0.1, 1.1, float("nan"), True))
def test_the_retained_fraction_must_be_a_real_fraction(bad) -> None:
    with pytest.raises(ValueError, match="own_retained_fraction"):
        available_margin_at_fill(
            _portfolio(),
            position_id="scenario-1:leg1:BTCUSDT:long",
            own_intent_id=None,
            own_retained_fraction=bad,
        )


# ── S03 교정 3차 D·E·F: 거부 행의 W · 청산가 두 좌표 ──────────────────────────────────────


def test_a_pre_sizing_denial_still_carries_the_equity_denominator() -> None:
    """``kill_entries`` 로 사이징 전에 죽은 행도 평가자산 W 를 싣는다(교정 3차 D).

    W 는 사이징 결과가 아니라 판정 입력이다 — 없으면 census 가 그 행의 명목/W · 위험/W 를 계좌
    스냅샷 조인으로 복원해야 하고, 그 조인은 승인 시점 W 가 아니라 "가장 가까운" W 를 쓴다.
    """
    portfolio = _portfolio(kill=True)
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), portfolio, _bracket(), RiskLimits(), NOW
    )

    assert not decision.allowed and "kill_entries" in decision.reasons
    assert decision.geometry is not None
    assert decision.geometry.equity_quote == pytest.approx(portfolio.equity)
    # 사이징은 돌지 않았으므로 수량 계열은 여전히 비어 있다 — W 만 판정 입력으로 살아남는다.
    assert decision.geometry.quantity is None


def test_the_two_liquidation_projections_are_named_apart() -> None:
    """Codex 수치: 부모 2@100 + ADD 6@90 · 무장 스톱 80 · L4 · mmr 0.004.

    레그 단독 여유 12.228916 vs 합산 여유 10.346386 — 합산이 더 빡빡하다. 이름 하나로 뭉치면
    원장이 레그 값을 포지션 값으로 읽는다(교정 3차 E).
    """
    from auto_trade.risk.liquidation import projected_liquidation_price

    geometry = solve_economic_geometry(
        side=Side.LONG,
        entry_reference=90.0,
        band_low=90.0,
        band_high=90.0,
        invalidation_price=80.0,
        target_near_edge=120.0,
        execution_cost_tail_r=0.0,
        cost_r_denominator_quote=10.0,
        cost_rates=RiskLimits().cost_rates,
        armed_stop_override=80.0,
        baseline_inputs=BaselineInputs(lane=BaselineLane.ADD),
    )
    leg_only = projected_liquidation_price(
        side=Side.LONG, entry_price=90.0, quantity=6.0, margin=6.0 * 90.0 / 4.0,
        bracket_mmr=0.004,
    )
    blended_notional = 2.0 * 100.0 + 6.0 * 90.0
    blended = projected_liquidation_price(
        side=Side.LONG,
        entry_price=blended_notional / 8.0,
        quantity=8.0,
        margin=blended_notional / 4.0,
        bracket_mmr=0.004,
    )
    bound = geometry.with_sizing(
        quantity=6.0,
        notional_quote=540.0,
        risk_cash_quote=60.0,
        leverage=4.0,
        initial_margin_quote=135.0,
        liquidation_price=leg_only,
        blended_liquidation_price=blended,
    )

    assert bound.liquidation_headroom_quote == pytest.approx(12.228916, abs=1e-6)
    assert bound.blended_liquidation_headroom_quote == pytest.approx(10.346386, abs=1e-6)
    assert (
        bound.blended_liquidation_headroom_quote < bound.liquidation_headroom_quote
    )


def test_a_short_projection_at_one_times_leverage_is_not_zero() -> None:
    """교정 3차 F: "1 배면 청산이 없다"는 **LONG 에서만** 참이다.

    같은 좌표(진입 100 · 수량 1 · 증거금 100 · mmr 0.004)에서 LONG 투영은 0 이고 SHORT 투영은
    199.203187251 이다 — 그래서 이 필드는 양수를 강제하지 않고 유한성만 요구한다.
    """
    from auto_trade.risk.liquidation import projected_liquidation_price

    assert projected_liquidation_price(
        side=Side.LONG, entry_price=100.0, quantity=1.0, margin=100.0, bracket_mmr=0.004
    ) == pytest.approx(0.0)
    assert projected_liquidation_price(
        side=Side.SHORT, entry_price=100.0, quantity=1.0, margin=100.0, bracket_mmr=0.004
    ) == pytest.approx(199.203187251, abs=1e-9)
