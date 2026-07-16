from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.scenario.arbiter import (
    ArbitrationAction,
    OpportunityArbiter,
    OpportunityCandidate,
)
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.strategy.models import Side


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
    }
    values.update(overrides)
    return ExecutionFeasibility(**values)


def _edge(scenario_id, net_lcb=0.3, net_mean=0.5, **overrides):
    values = {
        "strategy_id": f"strategy-{scenario_id}",
        "scenario_id": scenario_id,
        "regime": "trend",
        "side": Side.LONG,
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
        "marginal_heat": 0.02,
        "capacity_claim_fraction": 0.3,
        "edge": _edge(scenario_id),
        "feasibility": _feasibility(scenario_id),
    }
    values.update(overrides)
    return OpportunityCandidate(**values)


def test_edge_requires_cost_identity_finite_lcb_and_capacity():
    assert _edge("s1").selectable(NOW)
    assert not _edge("s1", net_lcb=0.0).selectable(NOW)
    assert not _edge("s1", capacity_notional=0.0).selectable(NOW)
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
            marginal_heat=0.01,
            capacity_claim_fraction=0.1,
            edge=_edge("other"),
            feasibility=_feasibility("s1"),
        )


def test_future_calibration_and_future_book_snapshot_are_never_selectable() -> None:
    assert not _edge(
        "future-edge",
        calibrated_at=NOW + timedelta(minutes=1),
        expires_at=NOW + timedelta(days=1),
    ).selectable(NOW)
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
    decision = OpportunityArbiter(max_portfolio_heat=0.03).decide(
        (high_gross_high_cost, lower_gross_low_cost), now=NOW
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
    decision = OpportunityArbiter(max_portfolio_heat=0.05).decide(
        (candidate,), now=NOW
    )
    assert decision.action is ArbitrationAction.FLAT


def test_cluster_heat_cap_is_separate_from_raw_portfolio_heat() -> None:
    first = _candidate("cluster-a", symbol="BTCUSDT", correlation_cluster="beta", marginal_heat=0.02)
    second = _candidate("cluster-b", symbol="ETHUSDT", correlation_cluster="beta", marginal_heat=0.02)
    decision = OpportunityArbiter(
        max_portfolio_heat=0.05,
        max_cluster_heat=0.025,
    ).decide((first, second), now=NOW)
    assert decision.action is ArbitrationAction.SELECT_ONE
    assert len(decision.deferred_scenario_ids) == 1


def test_opposite_sides_same_symbol_are_atomically_resolved():
    long = _candidate("long", edge=_edge("long", net_lcb=0.4))
    short = _candidate(
        "short",
        side=Side.SHORT,
        edge=_edge("short", net_lcb=0.2, side=Side.SHORT),
    )
    decision = OpportunityArbiter(max_portfolio_heat=0.05).decide((short, long), now=NOW)
    assert decision.selected_scenario_ids == ("long",)
    assert "short" in decision.deferred_scenario_ids


def test_nonconflicting_candidates_can_select_set_with_capacity_and_heat_caps():
    first = _candidate("a", symbol="BTCUSDT", marginal_heat=0.02)
    second = _candidate("b", symbol="ETHUSDT", marginal_heat=0.02)
    decision = OpportunityArbiter(max_portfolio_heat=0.05).decide((second, first), now=NOW)
    assert decision.action is ArbitrationAction.SELECT_SET
    assert decision.selected_scenario_ids == ("a", "b")


def test_no_positive_edge_is_flat_but_degraded_candidate_is_deferred():
    flat = OpportunityArbiter(max_portfolio_heat=0.05).decide(
        (_candidate("bad", edge=_edge("bad", net_lcb=-0.1)),), now=NOW
    )
    assert flat.action is ArbitrationAction.FLAT

    degraded = OpportunityArbiter(max_portfolio_heat=0.05).decide(
        (
            _candidate(
                "degraded",
                feasibility=_feasibility("degraded", quality=FeasibilityQuality.DEGRADED),
            ),
        ),
        now=NOW,
    )
    assert degraded.action is ArbitrationAction.DEFER


def test_tie_break_is_scenario_id_stable_not_input_order():
    left = _candidate("a", thesis_key="same")
    right = _candidate("b", thesis_key="same")
    arbiter = OpportunityArbiter(max_portfolio_heat=0.05)
    one = arbiter.decide((right, left), now=NOW)
    two = arbiter.decide((left, right), now=NOW)
    assert one.selected_scenario_ids == two.selected_scenario_ids == ("a",)
