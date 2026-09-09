from datetime import datetime, timedelta, timezone

import pytest

import auto_trade.risk.heat as heat_module
import auto_trade.risk.edge_policy as edge_policy
from auto_trade.risk.models import RiskLimits
from auto_trade.scenario.arbiter import (
    ArbitrationAction,
    OpportunityArbiter,
    OpportunityCandidate,
)
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.strategy.models import Side
from tests.auto_trade.risk.test_engine import _portfolio


NOW = datetime(2026, 7, 16, tzinfo=timezone.utc)


def _feasibility(scenario_id, **overrides):
    values = {
        "scenario_id": scenario_id,
        "as_of": NOW,
        "expires_at": NOW + timedelta(minutes=1),
        "liquidity_state": "normal",
        "spread_r": 0.02,
        "expected_impact_r": 0.03,
        "impact_tail_r": 0.05,
        "fill_probability": 0.8,
        "adverse_selection_r": 0.02,
        "participation_cap": 0.05,
        "capacity_notional": 100000.0,
        "assumed_notional": 100000.0,
        "latency_budget_ms": 500,
        "gap_through_r": 0.03,
        "cancel_risk": 0.1,
        "quality": FeasibilityQuality.VALID,
        "provenance": ("book:frame-1",),
        "r_denominator_quote": 1.0,
    }
    values.update(overrides)
    return ExecutionFeasibility(**values)


def _edge(scenario_id, net_lcb=0.3, net_mean=0.5, **overrides):
    values = {
        "strategy_id": f"strategy-{scenario_id}",
        "scenario_id": scenario_id,
        "regime": "trend",
        "side": Side.LONG,
        "style": "swing",
        "graduated": True,
        "calibration_band": "B",
        "liquidity_state": "normal",
        "n_eff": 40.0,
        "gross_r_mean": 0.7,
        "cost_r": 0.15,
        "funding_r": 0.05,
        "net_r_mean": net_mean,
        "net_r_lcb": net_lcb,
        "gross_r_lcb": net_lcb + 0.25,
        "cost_r_tail": 0.20,
        "capacity_notional": 100000.0,
        "calibrated_at": NOW,
        "expires_at": NOW + timedelta(days=1),
        "model_version": "edge-v1",
        "provenance": ("walk-forward:cell-1",),
    }
    values.update(overrides)
    if "gross_r_lcb" not in overrides:
        values["gross_r_lcb"] = values["net_r_lcb"] + values["cost_r_tail"] + values["funding_r"]
    return EdgeEstimate(**values)


def _candidate(scenario_id, **overrides):
    values = {
        "scenario_id": scenario_id,
        "symbol": "BTCUSDT",
        "side": Side.LONG,
        "thesis_key": f"thesis-{scenario_id}",
        "correlation_cluster": scenario_id,
        "liquidity_pool": scenario_id,
        "capacity_claim_fraction": 0.3,
        "edge": _edge(scenario_id),
        "feasibility": _feasibility(scenario_id),
    }
    values.update(overrides)
    return edge_policy.build_risk_budgeted_candidate(
        **values,
        equity=10_000.0,
        limits=RiskLimits(),
    )


def _budget(portfolio=500.0, clusters=None, unknown_reason=None):
    return heat_module.HeatBudget(
        portfolio_remaining_cash=portfolio,
        cluster_remaining_cash=clusters or {},
        unknown_reason=unknown_reason,
    )


def test_edge_splits_structural_freshness_from_graduated_economics():
    edge = _edge("s1")
    assert edge.fresh_and_matched(
        NOW,
        strategy_id="strategy-s1",
        scenario_id="s1",
        side=Side.LONG,
        style="swing",
    )
    assert edge.economically_selectable(0.05)
    assert not _edge("s1", net_lcb=0.0).economically_selectable(0.05)
    assert not _edge("s1", capacity_notional=0.0).economically_selectable(0.05)
    with pytest.raises(ValueError):
        _edge("s1", cost_r=float("nan"))
    with pytest.raises(ValueError, match="identity"):
        OpportunityCandidate(
            scenario_id="s1",
            symbol="BTCUSDT",
            side=Side.LONG,
            thesis_key="t",
            correlation_cluster="c",
            liquidity_pool="p",
            provisional_risk_cash=100.0,
            capacity_claim_fraction=0.1,
            edge=_edge("other"),
            feasibility=_feasibility("s1"),
        )


def test_future_calibration_and_future_book_snapshot_are_never_selectable() -> None:
    future = _edge(
        "future-edge",
        calibrated_at=NOW + timedelta(minutes=1),
        expires_at=NOW + timedelta(days=1),
    )
    assert not future.fresh_and_matched(
        NOW,
        strategy_id=future.strategy_id,
        scenario_id=future.scenario_id,
        side=future.side,
        style="swing",
    )
    assert not _feasibility(
        "future-book",
        as_of=NOW + timedelta(seconds=1),
        expires_at=NOW + timedelta(minutes=1),
    ).usable(NOW)


def test_cost_after_impact_can_reverse_candidate_ranking():
    high_gross_high_cost = _candidate(
        "expensive",
        edge=_edge("expensive", net_lcb=0.12, net_mean=0.25, gross_r_mean=1.1, cost_r=0.8),
    )
    lower_gross_low_cost = _candidate(
        "efficient",
        edge=_edge("efficient", net_lcb=0.35, net_mean=0.45, gross_r_mean=0.65, cost_r=0.15),
        symbol="ETHUSDT",
    )
    decision = OpportunityArbiter().decide(
        (high_gross_high_cost, lower_gross_low_cost),
        now=NOW,
        heat_budget=_budget(
            150.0,
            {"expensive": 150.0, "efficient": 150.0},
        ),
    )
    assert decision.action is ArbitrationAction.SELECT_ONE
    assert decision.selected_scenario_ids == ("efficient",)


def test_current_execution_tail_can_turn_calibrated_edge_flat() -> None:
    candidate = _candidate(
        "tail-loss",
        edge=_edge("tail-loss", net_lcb=0.20),
        feasibility=_feasibility(
            "tail-loss",
            spread_r=0.10,
            impact_tail_r=0.30,
            adverse_selection_r=0.10,
            gap_through_r=0.15,
        ),
    )
    decision = OpportunityArbiter().decide(
        (candidate,),
        now=NOW,
        heat_budget=_budget(500.0, {"tail-loss": 500.0}),
    )
    assert decision.action is ArbitrationAction.FLAT


def test_cluster_heat_cap_is_separate_from_raw_portfolio_heat() -> None:
    first = _candidate(
        "cluster-a",
        symbol="BTCUSDT",
        correlation_cluster="beta",
    )
    second = _candidate(
        "cluster-b",
        symbol="ETHUSDT",
        correlation_cluster="beta",
    )
    decision = OpportunityArbiter().decide(
        (first, second),
        now=NOW,
        heat_budget=_budget(500.0, {"beta": 150.0}),
    )
    assert decision.action is ArbitrationAction.SELECT_ONE
    assert len(decision.deferred_scenario_ids) == 1


def test_opposite_sides_same_symbol_are_atomically_resolved():
    long = _candidate("long", edge=_edge("long", net_lcb=0.4))
    short = _candidate(
        "short",
        side=Side.SHORT,
        edge=_edge("short", net_lcb=0.2, side=Side.SHORT),
    )
    decision = OpportunityArbiter().decide(
        (short, long),
        now=NOW,
        heat_budget=_budget(500.0, {"long": 500.0, "short": 500.0}),
    )
    assert decision.selected_scenario_ids == ("long",)
    assert "short" in decision.deferred_scenario_ids


def test_nonconflicting_candidates_can_select_set_with_capacity_and_heat_caps():
    first = _candidate("a", symbol="BTCUSDT")
    second = _candidate("b", symbol="ETHUSDT")
    decision = OpportunityArbiter().decide(
        (second, first),
        now=NOW,
        heat_budget=_budget(500.0, {"a": 500.0, "b": 500.0}),
    )
    assert decision.action is ArbitrationAction.SELECT_SET
    assert decision.selected_scenario_ids == ("a", "b")


def test_no_positive_edge_is_flat_but_degraded_candidate_is_deferred():
    flat = OpportunityArbiter().decide(
        (_candidate("bad", edge=_edge("bad", net_lcb=-0.1)),),
        now=NOW,
        heat_budget=_budget(500.0, {"bad": 500.0}),
    )
    assert flat.action is ArbitrationAction.FLAT

    degraded = OpportunityArbiter().decide(
        (
            _candidate(
                "degraded",
                feasibility=_feasibility("degraded", quality=FeasibilityQuality.DEGRADED),
            ),
        ),
        now=NOW,
        heat_budget=_budget(500.0, {"degraded": 500.0}),
    )
    assert degraded.action is ArbitrationAction.DEFER


def test_tie_break_is_scenario_id_stable_not_input_order():
    left = _candidate("a", thesis_key="same")
    right = _candidate("b", thesis_key="same")
    arbiter = OpportunityArbiter()
    budget = _budget(500.0, {"a": 500.0, "b": 500.0})
    one = arbiter.decide((right, left), now=NOW, heat_budget=budget)
    two = arbiter.decide((left, right), now=NOW, heat_budget=budget)
    assert one.selected_scenario_ids == two.selected_scenario_ids == ("a",)


def test_bootstrap_candidate_does_not_require_positive_lcb_or_edge_capacity():
    candidate = _candidate(
        "bootstrap",
        edge=_edge(
            "bootstrap",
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
        ),
    )

    decision = OpportunityArbiter().decide(
        (candidate,),
        now=NOW,
        heat_budget=_budget(500.0, {"bootstrap": 500.0}),
    )

    assert decision.action is ArbitrationAction.SELECT_ONE


def test_risk_owned_candidate_factory_binds_provisional_cash_to_tier_policy():
    candidate = _candidate(
        "tier-a",
        edge=_edge("tier-a", style="swing", calibration_band="A"),
    )

    assert candidate.provisional_risk_cash == pytest.approx(140.0)


def test_risk_projected_heat_budget_and_provisional_sizer_feed_one_arbiter_unit():
    limits = RiskLimits()
    budget = heat_module.project_heat(_portfolio(), limits)
    candidate = _candidate(
        "risk-owned",
        correlation_cluster="btc-beta",
    )

    decision = OpportunityArbiter().decide(
        (candidate,),
        now=NOW,
        heat_budget=budget,
    )

    assert candidate.provisional_risk_cash == pytest.approx(100.0)
    assert budget.portfolio_remaining_cash == pytest.approx(600.0)
    assert budget.cluster_remaining_cash["btc-beta"] == pytest.approx(400.0)
    assert decision.action is ArbitrationAction.SELECT_ONE


def test_unregistered_candidate_cluster_is_deferred_fail_closed():
    decision = OpportunityArbiter().decide(
        (_candidate("unknown", correlation_cluster="unregistered"),),
        now=NOW,
        heat_budget=_budget(500.0, {"registered": 500.0}),
    )

    assert decision.action is ArbitrationAction.DEFER
    assert decision.deferred_scenario_ids == ("unknown",)


def test_unknown_heat_budget_defers_all_candidates_fail_closed():
    decision = OpportunityArbiter().decide(
        (_candidate("unknown-stop"),),
        now=NOW,
        heat_budget=_budget(
            0.0,
            {"unknown-stop": 0.0},
            "portfolio_heat_unknown_stop:position-1",
        ),
    )

    assert decision.action is ArbitrationAction.DEFER
    assert decision.deferred_scenario_ids == ("unknown-stop",)


def test_unknown_heat_defer_carries_the_producers_own_diagnosis() -> None:
    """An unknown heat budget defers the WHOLE batch, so its cause must survive the boundary.

    Live 2026-09-03: 19 batch-wide defers logged only the bare verdict, so which of
    ``risk/heat.project_heat``'s two causes fired (a position with no active protective STOP vs an
    unregistered correlation cluster) is unrecoverable after the fact.
    """
    candidate = _candidate("blocked")

    decision = OpportunityArbiter().decide(
        (candidate,),
        now=NOW,
        heat_budget=_budget(
            0.0,
            {"blocked": 0.0},
            unknown_reason="portfolio_heat_unknown_stop:scenario-abc:leg1:ETHUSDT:short",
        ),
    )

    assert decision.action is ArbitrationAction.DEFER
    assert decision.deferred_scenario_ids == ("blocked",)
    assert decision.reason.split(":", 1)[0] == "heat_budget_unavailable"
    assert decision.reason == (
        "heat_budget_unavailable:portfolio_heat_unknown_stop:"
        "scenario-abc:leg1:ETHUSDT:short"
    )


def test_the_arbiter_ranks_cost_in_the_r_the_approval_will_divide_by():
    """S03 검수 반영(항목 3) — 04 랭킹과 06 판정이 **같은 R 단위**의 비용을 읽는다.

    tail 은 생산 분모(논지 R)로 정규화된 무차원 수다. 04 가 그 숫자를 그대로 읽고 06 은 자기
    R(= 수량이 나누는 거리)로 환산해 읽으면, 두 층은 같은 후보를 다른 비용으로 평가한다 —
    04 가 고른 순서와 06 이 실제로 승인하는 순서가 갈라지는 자리다.

    여기서는 같은 tail·같은 엣지를 가진 두 후보에 **다른 자**를 실어 순서가 그 자에 반응하는지를
    잠근다: 자가 2 배면 같은 금액의 비용이 절반 R 이라 net LCB 가 높아 먼저 선택돼야 한다.
    """
    # 엣지 자신의 ``cost_r_tail`` 이 두 환산값보다 크면 ``net_lcb_after_execution_cost`` 의
    # ``max`` 가 그것을 먹어 자의 차이가 보이지 않는다 — 그 축을 0 으로 두고 호가 비용만 남긴다.
    cheap_edge = dict(cost_r_tail=0.0, funding_r=0.0, cost_r=0.0, net_mean=0.7)
    wide = _candidate(
        "wide", edge=_edge("wide", **cheap_edge), risk_per_unit_quote=2.0
    )
    narrow = _candidate(
        "narrow", edge=_edge("narrow", **cheap_edge), risk_per_unit_quote=1.0
    )
    assert wide.risk_per_unit_quote == pytest.approx(2.0)

    # 랭킹 키는 net LCB 내림차순이다(튜플 첫 원소가 음수 LCB) — 자가 큰 쪽이 비용을 적게 읽어
    # 먼저 온다. ``decide`` 의 선택 **집합**은 heat/충돌이 함께 정하므로 여기서는 순서 계약만 본다.
    assert OpportunityArbiter._rank(wide) < OpportunityArbiter._rank(narrow)
    assert OpportunityArbiter._rank(wide)[0] == pytest.approx(
        -wide.edge.net_lcb_after_execution_cost(
            wide.feasibility.cost_tail_r_for(2.0)
        )
    )
    assert OpportunityArbiter._rank(narrow)[0] == pytest.approx(
        -narrow.edge.net_lcb_after_execution_cost(
            narrow.feasibility.cost_tail_r_for(1.0)
        )
    )

    # 자를 싣지 않은 후보는 종전대로 생산 분모 단위로 랭킹한다(도구·단위테스트 호환).
    plain = _candidate("plain")
    assert plain.risk_per_unit_quote is None
    assert OpportunityArbiter._rank(plain)[0] == pytest.approx(
        -plain.edge.net_lcb_after_execution_cost(
            plain.feasibility.conservative_cost_tail_r
        )
    )
    with pytest.raises(ValueError, match="risk_per_unit_quote"):
        _candidate("bad", risk_per_unit_quote=0.0)


@pytest.mark.parametrize(("denominator", "gross", "selected"), [(20.0, 0.3, True), (5.0, 0.6, False), (10.0, 0.6, True), (None, 0.6, True)])
@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_graduated_admission_uses_the_same_cost_unit_as_ranking(denominator, gross, selected, side):
    """quote4 costs .2R at stop distance20, .8R at distance5; raw .4R is not universal."""
    candidate = OpportunityCandidate(
        scenario_id="units", symbol="BTCUSDT", side=side, thesis_key="t",
        correlation_cluster="c", liquidity_pool="p", provisional_risk_cash=10,
        capacity_claim_fraction=0.1, risk_per_unit_quote=denominator,
        edge=_edge("units", side=side, net_lcb=gross-0.1, net_mean=0.55,
                   gross_r_lcb=gross, cost_r_tail=0.1, funding_r=0.0),
        feasibility=_feasibility("units", spread_r=0.4, impact_tail_r=0.0,
            adverse_selection_r=0.0, gap_through_r=0.0, r_denominator_quote=10.0),
    )
    decision = OpportunityArbiter().decide([candidate], now=NOW,
        heat_budget=_budget(100, {"c":100}))
    assert bool(decision.selected_scenario_ids) is selected
    assert (OpportunityArbiter._rank(candidate)[0] < 0) is selected


# ── S07: the correlation coupling on the sequential budget deduction (R4 §2-c) ──────────


def _covariance(symbols, rho, *, variance=1.0):
    from auto_trade.risk.joint_allocation import CovarianceEstimate

    size = len(symbols)
    return CovarianceEstimate(
        symbols=tuple(symbols),
        matrix=tuple(
            tuple(variance if i == j else rho * variance for j in range(size))
            for i in range(size)
        ),
        sample_count=200,
        n_eff=120.0,
        shrinkage=0.05,
        window_start=None,
        window_end=None,
        source="normal",
    )


def _two_symbol_batch():
    """Two candidates on different symbols and clusters, each claiming real heat."""
    return [
        _candidate("scn-a", symbol="BTCUSDT", correlation_cluster="c", liquidity_pool="p-a"),
        _candidate("scn-b", symbol="ETHUSDT", correlation_cluster="c", liquidity_pool="p-b"),
    ]


def test_the_heat_deduction_stays_in_the_budgets_own_unit(monkeypatch) -> None:
    """S07 검수 (quant #7 / safety F6): 공유 heat 예산은 상관으로 완화되지 않는다.

    S07 초안은 arbiter 의 순차 차감을 ``sqrt(c^T R c)`` 증분(joint L2 노름)으로 바꿨다. 그런데
    ``HeatBudget.portfolio_remaining_cash`` 는 **표준편차가 아니라 표준위험액의 합**(열린 포지션·
    예약의 risk_cash 를 더해 캡에서 뺀 값)이다 — 서로 다른 노름을 한 부등식의 양변에 두면 그
    부등식은 더 이상 예산을 뜻하지 않는다. 게다가 상관 |ρ|<=1 에서 L2 증분은 **항상** 자기
    현금 이하라, 이 결합은 구조적으로 예산을 **푸는 방향으로만** 작동했다(부호를 넣으면 반대
    방향 다리가 사실상 공짜가 되어 더 위험하다 — R4 가 경고한 '한쪽만 체결된 헤지').

    상관 규율은 여기가 아니라 **배분 캡**(S07 항목 1: ``allocation_cap`` 사이징 후보)이 소유한다.
    이 테스트는 그 결합이 arbiter 예산 축에 되돌아오지 않게 잠근다.
    """
    arbiter = OpportunityArbiter()
    one_claim = _two_symbol_batch()[0].provisional_risk_cash
    # Room for one full standalone claim and a little more — never for two.
    budget = _budget(portfolio=one_claim * 1.5, clusters={"c": one_claim * 1.5})
    decision = arbiter.decide(_two_symbol_batch(), now=NOW, heat_budget=budget)
    assert len(decision.selected_scenario_ids) == 1
    # And there is no covariance seam to pass one through.
    with pytest.raises(TypeError):
        arbiter.decide(
            _two_symbol_batch(),
            now=NOW,
            heat_budget=budget,
            covariance=_covariance(("BTCUSDT", "ETHUSDT"), 0.0),
        )


def test_the_ranking_ssot_orders_the_batch_alone() -> None:
    """``_rank`` remains the ordering SSOT — it takes the candidate and nothing else."""
    arbiter = OpportunityArbiter()
    batch = _two_symbol_batch()
    generous = _budget(portfolio=1e9, clusters={"c": 1e9})
    decision = arbiter.decide(batch, now=NOW, heat_budget=generous)
    assert list(decision.selected_scenario_ids) == [
        candidate.scenario_id for candidate in sorted(batch, key=arbiter._rank)
    ]
