"""Selection identities retain original scenario evidence and arbitration constraints."""

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.scenario.arbiter import ArbitrationAction, ArbitrationDecision, OpportunityArbiter
from auto_trade.scenario.feasibility import FeasibilityQuality
from auto_trade.strategy.models import Side
from tests.auto_trade.scenario.test_edge_arbiter import NOW, _budget, _candidate, _edge, _feasibility


def decide(candidates, **budget):
    return OpportunityArbiter().decide(candidates, now=NOW, heat_budget=_budget(**budget))


def test_legacy_four_positional_fields_and_scenario_key_fallback():
    legacy = ArbitrationDecision(ArbitrationAction.SELECT_ONE, ("source",), (), "legacy")
    assert legacy.selected_keys == ()
    candidate = _candidate("source")
    assert candidate.selection_key is None
    result = decide((candidate,), clusters={"source": 500})
    assert result.selected_scenario_ids == result.selected_keys == ("source",)


def test_explicit_keys_keep_original_evidence_and_actual_selected_order():
    first = _candidate("source", thesis_key="one", capacity_claim_fraction=.3)
    second = replace(first, thesis_key="two")
    keyed = (replace(second, selection_key="request-z"), replace(first, selection_key=" request-a "))
    result = decide(keyed, clusters={"source": 500})
    assert result.action is ArbitrationAction.SELECT_SET
    assert result.selected_scenario_ids == ("source", "source")
    assert result.selected_keys == ("request-a", "request-z")
    assert keyed[1].selection_key == "request-a"
    assert keyed[1].edge is first.edge and keyed[1].feasibility is first.feasibility
    assert all(c.edge.scenario_id == c.feasibility.scenario_id == c.scenario_id == "source" for c in keyed)
    with pytest.raises(ValueError, match="identity mismatch"):
        replace(keyed[0], edge=_edge("unrelated"))


@pytest.mark.parametrize("key", ["", " \t ", 7, True])
def test_invalid_explicit_key_is_rejected(key):
    with pytest.raises(ValueError, match="selection_key"):
        replace(_candidate("source"), selection_key=key)


@pytest.mark.parametrize("kind", ["legacy", "explicit", "fallback_collision", "trim_collision"])
@pytest.mark.parametrize("unknown_heat", [False, True])
def test_duplicate_effective_identity_rejected_before_any_early_return(kind, unknown_heat):
    first = _candidate("source")
    if kind == "legacy":
        second = replace(first, thesis_key="another")
    elif kind == "explicit":
        first = replace(first, selection_key="request")
        second = replace(_candidate("other"), selection_key="request")
    elif kind == "fallback_collision":
        second = replace(_candidate("other"), selection_key="source")
    else:
        first = replace(first, selection_key="request")
        second = replace(_candidate("other"), selection_key=" request ")
    with pytest.raises(ValueError, match="duplicate candidate selection identity"):
        decide((first, second), clusters={"source": 500, "other": 500},
               unknown_reason="unknown" if unknown_heat else None)


@pytest.mark.parametrize("reason", ["no_candidates", "heat_budget_unavailable:unknown",
    "candidate_data_or_capacity_degraded", "no_positive_net_edge", "portfolio_or_capacity_conflict"])
def test_every_nonselection_return_has_empty_selected_keys(reason):
    candidate = replace(_candidate("source"), selection_key="request")
    candidates, budget = (candidate,), dict(clusters={"source": 500})
    if reason == "no_candidates":
        candidates = ()
    elif reason.startswith("heat_budget"):
        budget["unknown_reason"] = "unknown"
    elif reason == "candidate_data_or_capacity_degraded":
        candidates = (replace(candidate, feasibility=_feasibility("source", quality=FeasibilityQuality.DEGRADED)),)
    elif reason == "no_positive_net_edge":
        candidates = (replace(candidate, edge=_edge("source", net_lcb=-.1)),)
    else:
        budget["portfolio"] = 0
    result = decide(candidates, **budget)
    assert result.reason == reason
    assert result.selected_keys == () and result.selected_scenario_ids == ()


@pytest.mark.parametrize("constraint", ["same_thesis", "side", "portfolio", "cluster", "pool"])
def test_distinct_keys_do_not_relax_existing_constraints(constraint):
    first = replace(_candidate("a"), selection_key="request-a")
    second = replace(_candidate("b"), selection_key="request-b")
    budget = dict(portfolio=500, clusters={"a": 500, "b": 500})
    if constraint == "same_thesis":
        second = replace(second, thesis_key=first.thesis_key)
    elif constraint == "side":
        second = replace(second, side=Side.SHORT, edge=_edge("b", side=Side.SHORT))
    elif constraint == "portfolio":
        budget["portfolio"] = first.provisional_risk_cash * 1.5
    elif constraint == "cluster":
        second = replace(second, correlation_cluster="a")
        budget["clusters"] = {"a": first.provisional_risk_cash * 1.5}
    else:
        first = replace(first, capacity_claim_fraction=.6)
        second = replace(second, liquidity_pool=first.liquidity_pool, capacity_claim_fraction=.6)
    result = decide((second, first), **budget)
    assert result.action is ArbitrationAction.SELECT_ONE
    assert result.selected_scenario_ids == ("a",) and result.selected_keys == ("request-a",)
    assert result.deferred_scenario_ids == ("b",)


def test_rank_uses_request_key_only_after_economics_and_scenario_tie():
    scenario_a = replace(_candidate("a", thesis_key="same"), selection_key="z")
    scenario_b = replace(_candidate("b", thesis_key="same"), selection_key="a")
    result = decide((scenario_b, scenario_a), clusters={"a": 500, "b": 500})
    assert result.selected_keys == ("z",)  # original scenario tie break wins

    same = replace(_candidate("source"), selection_key="a")
    better = replace(same, selection_key="z", edge=_edge("source", net_lcb=.4))
    assert decide((same, better), clusters={"source": 500}).selected_keys == ("z",)
    tied = replace(same, selection_key="b")
    assert decide((tied, same), clusters={"source": 500}).selected_keys == ("a",)
    assert decide((same, tied), clusters={"source": 500}).selected_keys == ("a",)


def test_same_scenario_returns_later_actual_choice_when_first_ranked_parent_cannot_fit():
    first = replace(_candidate("source"), selection_key="a", provisional_risk_cash=300)
    later = replace(first, selection_key="b", provisional_risk_cash=50)
    result = decide((first, later), portfolio=100, clusters={"source": 100})
    assert result.selected_scenario_ids == result.deferred_scenario_ids == ("source",)
    assert result.selected_keys == ("b",)  # scenario/rank inference would wrongly return a


def test_same_scenario_future_peer_cannot_inherit_selected_key():
    first = replace(_candidate("source"), selection_key="a", feasibility=_feasibility(
        "source", as_of=NOW + timedelta(seconds=1)))
    second = replace(first, selection_key="b", feasibility=_feasibility("source"))
    result = decide((first, second), clusters={"source": 500})
    assert result.selected_scenario_ids == result.deferred_scenario_ids == ("source",)
    assert result.selected_keys == ("b",)
