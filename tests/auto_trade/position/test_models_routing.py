"""42f — ManageDecision MF5 routing/geometry fields + total ACTION_ROUTE table."""

from datetime import datetime, timezone

import pytest

from auto_trade.position.lifecycle import LifecycleState
from auto_trade.position.models import (
    ACTION_ROUTE,
    MANAGE_POLICY_VERSION,
    DownstreamRoute,
    ManageAction,
    ProposedGeometry,
    Situation,
    SituationFact,
)
from auto_trade.position.priority import resolve_manage_action


NOW = datetime(2026, 7, 16, 12, 4, tzinfo=timezone.utc)


def _fact(situation):
    return SituationFact(
        situation=situation,
        observed_at=NOW,
        evidence_refs=(f"evidence:{situation.value}",),
    )


def _resolve(situation, **kwargs):
    return resolve_manage_action(
        "position-1", "frame-1", 7, (_fact(situation),), **kwargs
    )


# --- ACTION_ROUTE totality (42c fail-fast invariant pattern) -----------------


def test_action_route_maps_every_manage_action():
    assert set(ACTION_ROUTE) == set(ManageAction)


def test_validate_route_totality_rejects_incomplete_mapping():
    # F10: the import-time guard is a real function (not a strippable assert). A mapping
    # missing an action must raise — deleting the call would let this mutation ship.
    from auto_trade.position import models as models_mod

    complete = dict(ACTION_ROUTE)
    models_mod._validate_route_totality(complete)  # the full table validates
    partial = dict(ACTION_ROUTE)
    partial.pop(ManageAction.HOLD)
    with pytest.raises(ValueError):
        models_mod._validate_route_totality(partial)
    extra = dict(ACTION_ROUTE)
    extra["not-an-action"] = next(iter(ACTION_ROUTE.values()))
    with pytest.raises(ValueError):
        models_mod._validate_route_totality(extra)


@pytest.mark.parametrize(
    ("action", "route"),
    (
        (ManageAction.ADD_PARTIAL, DownstreamRoute.RISK_INCREASE),
        (ManageAction.FULL_EXIT, DownstreamRoute.RISK_REDUCE),
        (ManageAction.EXIT_ONLY, DownstreamRoute.RISK_REDUCE),
        (ManageAction.PROTECT_OR_EXIT, DownstreamRoute.RISK_REDUCE),
        (ManageAction.REARM_PROTECTION, DownstreamRoute.RISK_REDUCE),
        (ManageAction.PARTIAL_EXIT, DownstreamRoute.RISK_REDUCE),
        (ManageAction.CANCEL_RESTING, DownstreamRoute.RISK_REDUCE),
        (ManageAction.TIGHTEN_STOP, DownstreamRoute.RISK_REDUCE),
        (ManageAction.HOLD, DownstreamRoute.NONE),
    ),
)
def test_action_route_direction_is_correct_per_action(action, route):
    assert ACTION_ROUTE[action] is route


# --- resolver fills the MF5 fields -------------------------------------------


def test_resolver_derives_route_from_final_action():
    add = _resolve(Situation.PLANNED_LADDER_READY)
    assert add.action is ManageAction.ADD_PARTIAL
    assert add.required_downstream_route is DownstreamRoute.RISK_INCREASE
    assert add.required_downstream_route is ACTION_ROUTE[add.action]

    exit_ = _resolve(Situation.STRUCTURAL_INVALIDATION)
    assert exit_.required_downstream_route is DownstreamRoute.RISK_REDUCE

    hold = _resolve(Situation.NO_MATERIAL_CHANGE)
    assert hold.required_downstream_route is DownstreamRoute.NONE


def test_resolver_route_follows_conviction_softened_action():
    # SECONDARY_SIGNAL_SUPPORTS base HOLD (NONE route) -> conviction upgrades to
    # ADD_PARTIAL, and the route must track the *final* action, not the base.
    base = _resolve(Situation.SECONDARY_SIGNAL_SUPPORTS)
    assert base.action is ManageAction.HOLD
    assert base.required_downstream_route is DownstreamRoute.NONE
    upgraded = _resolve(
        Situation.SECONDARY_SIGNAL_SUPPORTS,
        degree_permits_alternate=True,
        risk_increase_conviction_permits=True,
    )
    assert upgraded.action is ManageAction.ADD_PARTIAL
    assert upgraded.required_downstream_route is DownstreamRoute.RISK_INCREASE


def test_resolver_populates_policy_version_and_geometry_and_lifecycle():
    geom = ProposedGeometry(stop_price=95.0)
    decision = _resolve(
        Situation.BREAKEVEN_EARNED,
        proposed_geometry=geom,
        lifecycle_before=LifecycleState.PROOF,
        lifecycle_after=LifecycleState.TREND_ALIVE,
    )
    assert decision.policy_version == MANAGE_POLICY_VERSION
    assert decision.proposed_geometry is geom
    assert decision.lifecycle_before is LifecycleState.PROOF
    assert decision.lifecycle_after is LifecycleState.TREND_ALIVE


def test_resolver_geometry_and_lifecycle_default_to_none():
    decision = _resolve(Situation.NO_MATERIAL_CHANGE)
    assert decision.proposed_geometry is None
    assert decision.lifecycle_before is None
    assert decision.lifecycle_after is None


# --- idempotency key determinism ---------------------------------------------


def test_idempotency_key_is_deterministic_for_identical_inputs():
    first = _resolve(Situation.TP1_REACHED)
    second = _resolve(Situation.TP1_REACHED)
    assert first.idempotency_key == second.idempotency_key
    assert first.idempotency_key.startswith("mng-")
    assert len(first.idempotency_key) == len("mng-") + 24


def test_idempotency_key_changes_when_the_decision_changes():
    one = _resolve(Situation.TP1_REACHED)
    other = _resolve(Situation.STRUCTURAL_INVALIDATION)
    assert one.idempotency_key != other.idempotency_key


def test_idempotency_key_folds_the_proposed_geometry_digest():
    # F3: two decisions with the SAME decision_id but different numbers (a changed exit
    # fraction) must get distinct idempotency keys so 07's ledger cannot dedup two
    # economically different effects. decision_id itself stays invariant (Goal §2).
    half = _resolve(Situation.TP1_REACHED, proposed_geometry=ProposedGeometry(exit_fraction=0.5))
    third = _resolve(Situation.TP1_REACHED, proposed_geometry=ProposedGeometry(exit_fraction=0.3))
    assert half.decision_id == third.decision_id
    assert half.idempotency_key != third.idempotency_key
    none_geom = _resolve(Situation.TP1_REACHED)
    assert none_geom.idempotency_key != half.idempotency_key


# --- ProposedGeometry validation (all-None allowed, else finite/ordered) ------


def test_proposed_geometry_allows_all_none_for_hold():
    geom = ProposedGeometry()
    assert geom.stop_price is None
    assert geom.take_profit_price is None
    assert geom.exit_fraction is None
    assert geom.add_band is None


def test_proposed_geometry_accepts_valid_fields():
    geom = ProposedGeometry(
        stop_price=95.0,
        take_profit_price=110.0,
        exit_fraction=0.4,
        add_band=(100.0, 101.0),
    )
    assert geom.add_band == (100.0, 101.0)


@pytest.mark.parametrize(
    "kwargs",
    (
        {"stop_price": 0.0},
        {"stop_price": -1.0},
        {"stop_price": float("inf")},
        {"take_profit_price": 0.0},
        {"take_profit_price": float("nan")},
        {"exit_fraction": 0.0},
        {"exit_fraction": 1.0},
        {"exit_fraction": -0.1},
        {"exit_fraction": 1.5},
        {"add_band": (101.0, 100.0)},
        {"add_band": (100.0, 100.0)},
        {"add_band": (-1.0, 100.0)},
        {"add_band": (100.0,)},
    ),
)
def test_proposed_geometry_rejects_malformed_fields(kwargs):
    with pytest.raises(ValueError):
        ProposedGeometry(**kwargs)
