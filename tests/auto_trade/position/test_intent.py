"""42f — pure lane assemblers: ManageDecision -> ManageIntent / typed directives."""

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.models import ManagementApproval, OrderAction
from auto_trade.position import intent as intent_mod
from auto_trade.position.intent import (
    BracketSupersede,
    CancelRestingDirective,
    DirectiveOutcome,
    FlattenDirective,
    ManageIntent,
    RearmDirective,
    ReduceDirective,
    SupersedeScope,
    TightenDirective,
    build_add_intent,
    build_cancel_resting_directive,
    build_flatten_directive,
    build_protect_or_exit_directive,
    build_rearm_directive,
    build_reduce_directive,
    build_tighten_directive,
)
from auto_trade.position.models import (
    ManageAction,
    ProposedGeometry,
    Situation,
    SituationFact,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.priority import resolve_manage_action
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 16, 12, 4, tzinfo=timezone.utc)


def _fact(situation):
    return SituationFact(
        situation=situation,
        observed_at=NOW,
        evidence_refs=(f"evidence:{situation.value}",),
    )


def _decision(situation, *, position_version=7, geometry=None, conviction=False):
    return resolve_manage_action(
        "position-1",
        "frame-1",
        position_version,
        (_fact(situation),),
        degree_permits_alternate=conviction,
        proposed_geometry=geometry,
    )


def _position(
    *,
    side=Side.LONG,
    open_quantity=2.0,
    current_stop=None,
    position_version=7,
    entry_price=100.0,
    leg_id="leg-1",
):
    return PositionSnapshot(
        position_id="position-1",
        position_version=position_version,
        symbol="BTCUSDT",
        side=side,
        entry_price=entry_price,
        open_quantity=open_quantity,
        scenario_id="scenario-1",
        leg_id=leg_id,
        current_stop=current_stop,
    )


def _frame(position, *, mark_price=100.0):
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark_price,
        kill_exit_required=False,
        protected_quantity=0.0,
        position=position,
    )


def _cell_key(side=Side.LONG):
    return CellKey(strategy_id="strat-1", regime="risk_on", side=side, style="swing")


# =========================== ADD lane (RISK_INCREASE) ========================


def test_manage_intent_has_no_quantity_or_leverage_field():
    names = {field.name for field in dataclasses.fields(ManageIntent)}
    assert "quantity" not in names
    assert "leverage" not in names
    assert "notional" not in names
    # cell_key is a required identity field (F8).
    assert "cell_key" in names
    # 42i-f judgment 2: TWO leg identities — the physical parent leg and the planned add-leg id.
    assert "leg_id" in names
    assert "planned_add_leg_id" in names


def test_build_add_intent_carries_parent_leg_and_planned_add_leg_separately():
    # Judgment 2: leg_id = the position's PARENT leg (physical/blend identity); planned_add_leg_id =
    # the scenario rung id (consumption bookkeeping). They are distinct fields, not aliased.
    decision = _decision(
        Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 101.0))
    )
    frame = _frame(_position(leg_id="parent-leg"))
    result = build_add_intent(
        decision,
        frame,
        cell_key=_cell_key(),
        planned_add_leg_id="ladder-rung-2",
        created_at=NOW,
        ttl_sec=60,
    )
    assert result.leg_id == "parent-leg"
    assert result.planned_add_leg_id == "ladder-rung-2"


def test_build_add_intent_distinct_planned_leg_yields_distinct_id_at_same_parent():
    # Two rungs of ONE position (same parent leg) must stay distinct so the second rung is not
    # deduped onto the first's exactly-once key.
    decision = _decision(
        Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 101.0))
    )
    frame = _frame(_position(leg_id="parent-leg"))
    rung_a = build_add_intent(
        decision, frame, cell_key=_cell_key(), planned_add_leg_id="rung-a", created_at=NOW, ttl_sec=60
    )
    rung_b = build_add_intent(
        decision, frame, cell_key=_cell_key(), planned_add_leg_id="rung-b", created_at=NOW, ttl_sec=60
    )
    assert rung_a.manage_intent_id != rung_b.manage_intent_id
    assert rung_a.payload_digest != rung_b.payload_digest


def test_build_add_intent_rejects_empty_planned_add_leg_id():
    decision = _decision(
        Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 101.0))
    )
    frame = _frame(_position())
    with pytest.raises(ValueError):
        build_add_intent(
            decision, frame, cell_key=_cell_key(), planned_add_leg_id="  ", created_at=NOW, ttl_sec=60
        )


def test_build_add_intent_uses_geometry_band_single_source():
    decision = _decision(
        Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 101.0))
    )
    frame = _frame(_position(side=Side.LONG))
    result = build_add_intent(
        decision, frame, cell_key=_cell_key(), planned_add_leg_id="add-leg-1", created_at=NOW, ttl_sec=60
    )
    assert result.add_band == (100.0, 101.0)
    assert result.side is Side.LONG
    assert result.cell_key == _cell_key()
    assert result.manage_intent_id.startswith("mngi-")
    assert result.expires_at > result.created_at


def test_build_add_intent_carries_the_add_specific_reward_coordinate():
    decision = _decision(
        Situation.PLANNED_LADDER_READY,
        geometry=ProposedGeometry(add_band=(100.0, 101.0), take_profit_price=102.0),
    )
    frame = _frame(_position(side=Side.LONG))

    result = build_add_intent(
        decision,
        frame,
        cell_key=_cell_key(),
        planned_add_leg_id="add-leg-1",
        created_at=NOW,
        ttl_sec=60,
    )

    assert result.target_near_edge == pytest.approx(102.0)


def test_add_intent_identity_and_digest_include_the_reward_coordinate():
    frame = _frame(_position(side=Side.LONG))
    targetless = build_add_intent(
        _decision(
            Situation.PLANNED_LADDER_READY,
            geometry=ProposedGeometry(add_band=(100.0, 101.0)),
        ),
        frame,
        cell_key=_cell_key(),
        planned_add_leg_id="add-leg-1",
        created_at=NOW,
        ttl_sec=60,
    )
    targeted = build_add_intent(
        _decision(
            Situation.PLANNED_LADDER_READY,
            geometry=ProposedGeometry(add_band=(100.0, 101.0), take_profit_price=102.0),
        ),
        frame,
        cell_key=_cell_key(),
        planned_add_leg_id="add-leg-1",
        created_at=NOW,
        ttl_sec=60,
    )

    assert targetless.target_near_edge is None
    assert targetless.manage_intent_id != targeted.manage_intent_id
    assert targetless.payload_digest != targeted.payload_digest


def test_build_add_intent_requires_geometry_add_band():
    decision = _decision(Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry())
    frame = _frame(_position())
    with pytest.raises(ValueError):
        build_add_intent(
            decision, frame, cell_key=_cell_key(), planned_add_leg_id="add-leg-1", created_at=NOW, ttl_sec=60
        )


def test_build_add_intent_rejects_cell_key_side_mismatch():
    decision = _decision(
        Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 101.0))
    )
    frame = _frame(_position(side=Side.LONG))
    with pytest.raises(ValueError):
        build_add_intent(
            decision,
            frame,
            cell_key=_cell_key(side=Side.SHORT),
            planned_add_leg_id="add-leg-1",
            created_at=NOW,
            ttl_sec=60,
        )


def test_build_add_intent_logical_key_is_rung_stable_across_ticks():
    # grok S1-1: the SAME rung re-assembled on a LATER tick (different created_at / ttl — a different
    # frame) yields the SAME manage_intent_id AND payload_digest, so 07's exactly-once ledger dedups a
    # double submit of one rung. The id/digest are keyed on the economic rung (position + rung id +
    # version + band), NOT the per-tick frame/decision/freshness.
    decision = _decision(
        Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 101.0))
    )
    frame = _frame(_position())
    tick1 = build_add_intent(
        decision, frame, cell_key=_cell_key(), planned_add_leg_id="add-leg-1", created_at=NOW, ttl_sec=60
    )
    tick2 = build_add_intent(
        decision,
        frame,
        cell_key=_cell_key(),
        planned_add_leg_id="add-leg-1",
        created_at=NOW + timedelta(minutes=1),
        ttl_sec=90,
    )
    assert tick1.manage_intent_id == tick2.manage_intent_id
    assert tick1.payload_digest == tick2.payload_digest
    assert tick1.created_at != tick2.created_at  # ...even though the tick (freshness) differs


def test_build_add_intent_id_changes_when_geometry_changes():
    # F3: the intent id derives from idempotency_key (which folds the geometry digest).
    frame = _frame(_position())
    a = build_add_intent(
        _decision(Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 101.0))),
        frame,
        cell_key=_cell_key(),
        planned_add_leg_id="add-leg-1",
        created_at=NOW,
        ttl_sec=60,
    )
    b = build_add_intent(
        _decision(Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 102.0))),
        frame,
        cell_key=_cell_key(),
        planned_add_leg_id="add-leg-1",
        created_at=NOW,
        ttl_sec=60,
    )
    assert a.manage_intent_id != b.manage_intent_id


def test_build_add_intent_rejects_non_add_route():
    reduce_decision = _decision(
        Situation.TARGET_ZONE_REACHED, geometry=ProposedGeometry(exit_fraction=0.5)
    )
    frame = _frame(_position())
    with pytest.raises(ValueError):
        build_add_intent(
            reduce_decision, frame, cell_key=_cell_key(), planned_add_leg_id="add-leg-1", created_at=NOW, ttl_sec=60
        )


@pytest.mark.parametrize("ttl_sec", (-5.0, 0.0))
def test_build_add_intent_validates_ttl(ttl_sec):
    decision = _decision(
        Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 101.0))
    )
    frame = _frame(_position())
    with pytest.raises(ValueError):
        build_add_intent(
            decision, frame, cell_key=_cell_key(), planned_add_leg_id="add-leg-1", created_at=NOW, ttl_sec=ttl_sec
        )


# =================== REDUCE lane: PARTIAL_EXIT (RISK_REDUCE) ==================


def test_partial_exit_reduces_by_fraction_and_residual_balances():
    decision = _decision(Situation.TARGET_ZONE_REACHED, geometry=ProposedGeometry(exit_fraction=0.5))
    frame = _frame(_position(open_quantity=2.0))
    directive = build_reduce_directive(
        decision, frame, issued_at=NOW, ttl_sec=60
    )
    assert isinstance(directive, ReduceDirective)
    assert directive.approval.action is OrderAction.REDUCE
    assert directive.approval.quantity == pytest.approx(1.0)
    assert directive.approval.close_position is False
    assert directive.approval.stop_price is None
    assert directive.approval.source_decision_id == decision.decision_id
    assert directive.supersede.full_close is False
    assert directive.supersede.scope is SupersedeScope.ALL_PROTECTIVE_LEGS
    assert directive.supersede.residual_quantity == pytest.approx(1.0)
    assert (
        directive.approval.quantity + directive.supersede.residual_quantity
        == pytest.approx(2.0)
    )


def test_partial_exit_short_symmetry():
    decision = _decision(Situation.TARGET_ZONE_REACHED, geometry=ProposedGeometry(exit_fraction=0.25))
    frame = _frame(_position(side=Side.SHORT, open_quantity=4.0))
    directive = build_reduce_directive(
        decision, frame, issued_at=NOW, ttl_sec=60
    )
    assert directive.approval.position_ref.side is Side.SHORT
    assert directive.approval.quantity == pytest.approx(1.0)
    assert directive.supersede.residual_quantity == pytest.approx(3.0)


def test_partial_exit_missing_fraction_is_rejected():
    decision = _decision(Situation.TARGET_ZONE_REACHED, geometry=ProposedGeometry())
    frame = _frame(_position())
    with pytest.raises(ValueError):
        build_reduce_directive(decision, frame, issued_at=NOW, ttl_sec=60)


def test_partial_exit_dust_residual_is_rejected():
    # F7: a fraction leaving < DUST_RESIDUAL_FRACTION residual is a full close.
    decision = _decision(
        Situation.TARGET_ZONE_REACHED, geometry=ProposedGeometry(exit_fraction=0.99999)
    )
    frame = _frame(_position(open_quantity=2.0))
    with pytest.raises(ValueError, match="dust"):
        build_reduce_directive(decision, frame, issued_at=NOW, ttl_sec=60)


def test_reduce_directive_rejects_non_reduce_route():
    add_decision = _decision(
        Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(add_band=(100.0, 101.0))
    )
    frame = _frame(_position())
    with pytest.raises(ValueError):
        build_reduce_directive(add_decision, frame, issued_at=NOW, ttl_sec=60)


def test_reduce_directive_rejects_full_exit_action():
    full = _decision(Situation.STRUCTURAL_INVALIDATION, geometry=ProposedGeometry(stop_price=95.0))
    frame = _frame(_position())
    with pytest.raises(ValueError):
        build_reduce_directive(full, frame, issued_at=NOW, ttl_sec=60)


def test_reduce_directive_requires_both_approval_and_supersede():
    decision = _decision(Situation.TARGET_ZONE_REACHED, geometry=ProposedGeometry(exit_fraction=0.5))
    frame = _frame(_position())
    built = build_reduce_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert isinstance(built.approval, ManagementApproval)
    assert isinstance(built.supersede, BracketSupersede)
    with pytest.raises(TypeError):
        ReduceDirective(approval=built.approval)  # supersede is mandatory


def test_intent_module_exposes_no_bare_approval_builder():
    exported = set(intent_mod.__all__)
    assert "build_management_approval" not in exported
    assert "build_reduce_approval" not in exported
    assert {
        "build_reduce_directive",
        "build_flatten_directive",
        "build_tighten_directive",
        "build_rearm_directive",
        "build_protect_or_exit_directive",
    } <= exported


# =================== FLATTEN lane: FULL_EXIT / EXIT_ONLY (F2) =================


def test_full_exit_maps_to_immediate_reduce_close_flatten():
    decision = _decision(
        Situation.STRUCTURAL_INVALIDATION, geometry=ProposedGeometry(stop_price=95.0)
    )
    frame = _frame(_position(open_quantity=2.0))
    directive = build_flatten_directive(
        decision, frame, issued_at=NOW, ttl_sec=60
    )
    assert isinstance(directive, FlattenDirective)
    # F2 X5b-superseding matrix: REDUCE + close_position=True + full quantity, no protective price.
    assert directive.approval.action is OrderAction.REDUCE
    assert directive.approval.close_position is True
    assert directive.approval.quantity == pytest.approx(2.0)
    assert directive.approval.stop_price is None
    assert directive.approval.take_profit_price is None
    assert directive.approval.source_decision_id == decision.decision_id
    assert directive.supersede.full_close is True
    assert directive.supersede.residual_quantity == 0.0
    assert directive.supersede.scope is SupersedeScope.ALL_PROTECTIVE_LEGS


def test_exit_only_is_also_an_immediate_flatten():
    decision = _decision(Situation.REVERSAL_EVIDENCE)
    frame = _frame(_position(side=Side.SHORT, open_quantity=3.0))
    directive = build_flatten_directive(
        decision, frame, issued_at=NOW, ttl_sec=60
    )
    assert isinstance(directive, FlattenDirective)
    assert directive.approval.close_position is True
    assert directive.approval.quantity == pytest.approx(3.0)
    assert directive.approval.position_ref.side is Side.SHORT


def test_flatten_directive_rejects_non_flatten_action():
    partial = _decision(Situation.TARGET_ZONE_REACHED, geometry=ProposedGeometry(exit_fraction=0.5))
    frame = _frame(_position())
    with pytest.raises(ValueError):
        build_flatten_directive(partial, frame, issued_at=NOW, ttl_sec=60)


# =================== TIGHTEN lane: CAS-gated PROTECT re-arm ===================


def test_tighten_accepts_improving_stop_and_arms_protect():
    decision = _decision(
        Situation.BREAKEVEN_EARNED, position_version=7, geometry=ProposedGeometry(stop_price=96.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=7))
    outcome = build_tighten_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert isinstance(outcome, DirectiveOutcome)
    assert outcome.reason == "accepted"
    assert isinstance(outcome.directive, TightenDirective)
    assert outcome.directive.approval.action is OrderAction.PROTECT
    assert outcome.directive.approval.close_position is True
    assert outcome.directive.approval.stop_price == 96.0
    assert outcome.directive.approval.quantity is None
    assert outcome.directive.approval.source_decision_id == decision.decision_id
    assert outcome.directive.supersede.scope is SupersedeScope.STOP_LEG_ONLY
    assert outcome.directive.supersede.residual_quantity == pytest.approx(2.0)


def test_tighten_stale_version_is_typed_none():
    decision = _decision(
        Situation.BREAKEVEN_EARNED, position_version=7, geometry=ProposedGeometry(stop_price=96.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=8))
    outcome = build_tighten_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert outcome.directive is None
    assert outcome.reason == "stale_version"


def test_tighten_retreat_is_typed_no_improvement():
    decision = _decision(
        Situation.BREAKEVEN_EARNED, position_version=7, geometry=ProposedGeometry(stop_price=94.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=7))
    outcome = build_tighten_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert outcome.directive is None
    assert outcome.reason == "no_improvement"


def test_tighten_first_install_arms_when_version_matches():
    decision = _decision(
        Situation.BREAKEVEN_EARNED, position_version=7, geometry=ProposedGeometry(stop_price=96.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=None, position_version=7))
    outcome = build_tighten_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert isinstance(outcome.directive, TightenDirective)
    assert outcome.directive.approval.stop_price == 96.0


def test_tighten_first_install_stale_is_typed_none():
    decision = _decision(
        Situation.BREAKEVEN_EARNED, position_version=7, geometry=ProposedGeometry(stop_price=96.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=None, position_version=8))
    outcome = build_tighten_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert outcome.directive is None
    assert outcome.reason == "stale_version"


def test_tighten_rejects_stop_on_wrong_side_of_mark():
    # F5: a LONG stop above mark would fire immediately -> reject at assembly.
    decision = _decision(
        Situation.BREAKEVEN_EARNED, position_version=7, geometry=ProposedGeometry(stop_price=105.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=7), mark_price=100.0)
    with pytest.raises(ValueError, match="loss side|below the mark"):
        build_tighten_directive(decision, frame, issued_at=NOW, ttl_sec=60)


def test_tighten_short_symmetry():
    frame = _frame(
        _position(side=Side.SHORT, current_stop=105.0, entry_price=100.0, position_version=7),
        mark_price=100.0,
    )
    tighten = _decision(
        Situation.BREAKEVEN_EARNED, position_version=7, geometry=ProposedGeometry(stop_price=104.0)
    )
    accepted = build_tighten_directive(tighten, frame, issued_at=NOW, ttl_sec=60)
    assert accepted.directive.approval.stop_price == 104.0
    retreat = _decision(
        Situation.BREAKEVEN_EARNED, position_version=7, geometry=ProposedGeometry(stop_price=106.0)
    )
    outcome = build_tighten_directive(retreat, frame, issued_at=NOW, ttl_sec=60)
    assert outcome.directive is None
    assert outcome.reason == "no_improvement"


def test_tighten_rejects_non_tighten_action():
    rearm = _decision(
        Situation.PROTECTION_DEBT, geometry=ProposedGeometry(stop_price=96.0)
    )
    frame = _frame(_position(current_stop=95.0))
    with pytest.raises(ValueError):
        build_tighten_directive(rearm, frame, issued_at=NOW, ttl_sec=60)


def test_tighten_rejects_non_reduce_route():
    add_decision = _decision(
        Situation.PLANNED_LADDER_READY, geometry=ProposedGeometry(stop_price=96.0)
    )
    frame = _frame(_position(current_stop=95.0))
    with pytest.raises(ValueError):
        build_tighten_directive(add_decision, frame, issued_at=NOW, ttl_sec=60)


# ==================== REARM lane: protection-debt recovery (F1) ===============


def test_rearm_same_stop_reproceeds_instead_of_being_swallowed():
    # F1 core: PROTECTION_DEBT with an unchanged logical stop must RE-ARM (not vanish to None).
    decision = _decision(
        Situation.PROTECTION_DEBT, position_version=7, geometry=ProposedGeometry(stop_price=95.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=7))
    outcome = build_rearm_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert isinstance(outcome.directive, RearmDirective)
    assert outcome.reason == "no_improvement_rearm_proceeded"
    assert outcome.directive.approval.stop_price == 95.0
    assert outcome.directive.supersede.scope is SupersedeScope.STOP_LEG_ONLY


def test_rearm_improving_stop_is_accepted():
    decision = _decision(
        Situation.PROTECTION_DEBT, position_version=7, geometry=ProposedGeometry(stop_price=96.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=7))
    outcome = build_rearm_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert outcome.reason == "accepted"
    assert outcome.directive.approval.stop_price == 96.0


def test_rearm_without_geometry_rearms_recorded_stop():
    # F1: geometry=None must NOT raise — the recorded current_stop is re-armed verbatim.
    decision = _decision(Situation.PROTECTION_DEBT, position_version=7, geometry=None)
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=7))
    outcome = build_rearm_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert isinstance(outcome.directive, RearmDirective)
    assert outcome.reason == "accepted"
    assert outcome.directive.approval.stop_price == 95.0


def test_rearm_no_stop_source_is_typed_none():
    decision = _decision(Situation.PROTECTION_DEBT, position_version=7, geometry=None)
    frame = _frame(_position(side=Side.LONG, current_stop=None, position_version=7))
    outcome = build_rearm_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert outcome.directive is None
    assert outcome.reason == "no_stop_source"


def test_rearm_stale_version_is_typed_none():
    decision = _decision(
        Situation.PROTECTION_DEBT, position_version=7, geometry=ProposedGeometry(stop_price=96.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=8))
    outcome = build_rearm_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert outcome.directive is None
    assert outcome.reason == "stale_version"


def test_rearm_retreat_falls_back_to_recorded_stop():
    decision = _decision(
        Situation.PROTECTION_DEBT, position_version=7, geometry=ProposedGeometry(stop_price=94.0)
    )
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=7))
    outcome = build_rearm_directive(decision, frame, issued_at=NOW, ttl_sec=60)
    assert isinstance(outcome.directive, RearmDirective)
    assert outcome.reason == "no_improvement_rearm_proceeded"
    assert outcome.directive.approval.stop_price == 95.0


def test_rearm_rejects_non_rearm_action():
    tighten = _decision(
        Situation.BREAKEVEN_EARNED, geometry=ProposedGeometry(stop_price=96.0)
    )
    frame = _frame(_position(current_stop=95.0))
    with pytest.raises(ValueError):
        build_rearm_directive(tighten, frame, issued_at=NOW, ttl_sec=60)


# =============== PROTECT_OR_EXIT lane (P0 EXCHANGE_DEGRADED, F4) ==============


def test_protect_or_exit_rearms_when_a_stop_source_exists():
    decision = _decision(
        Situation.EXCHANGE_DEGRADED_WITH_POSITION, position_version=7, geometry=None
    )
    frame = _frame(_position(side=Side.LONG, current_stop=95.0, position_version=7))
    outcome = build_protect_or_exit_directive(
        decision, frame, issued_at=NOW, ttl_sec=60
    )
    assert isinstance(outcome.directive, RearmDirective)
    assert outcome.directive.approval.stop_price == 95.0


def test_protect_or_exit_flattens_when_no_protection_possible():
    decision = _decision(
        Situation.EXCHANGE_DEGRADED_WITH_POSITION, position_version=7, geometry=None
    )
    frame = _frame(_position(side=Side.LONG, current_stop=None, position_version=7, open_quantity=2.0))
    outcome = build_protect_or_exit_directive(
        decision, frame, issued_at=NOW, ttl_sec=60
    )
    assert isinstance(outcome.directive, FlattenDirective)
    assert outcome.directive.approval.action is OrderAction.REDUCE
    assert outcome.directive.approval.close_position is True
    assert outcome.directive.approval.quantity == pytest.approx(2.0)


def test_protect_or_exit_uses_geometry_stop_source():
    decision = _decision(
        Situation.EXCHANGE_DEGRADED_WITH_POSITION,
        position_version=7,
        geometry=ProposedGeometry(stop_price=96.0),
    )
    frame = _frame(_position(side=Side.LONG, current_stop=None, position_version=7), mark_price=100.0)
    outcome = build_protect_or_exit_directive(
        decision, frame, issued_at=NOW, ttl_sec=60
    )
    assert isinstance(outcome.directive, RearmDirective)
    assert outcome.directive.approval.stop_price == 96.0


def test_protect_or_exit_rejects_non_matching_action():
    partial = _decision(Situation.TARGET_ZONE_REACHED, geometry=ProposedGeometry(exit_fraction=0.5))
    frame = _frame(_position(current_stop=95.0))
    with pytest.raises(ValueError):
        build_protect_or_exit_directive(partial, frame, issued_at=NOW, ttl_sec=60)


# =========================== BracketSupersede scope (F9) ======================


def test_full_close_supersede_must_cancel_all_legs():
    with pytest.raises(ValueError):
        BracketSupersede(
            reason="bad", residual_quantity=0.0, full_close=True, scope=SupersedeScope.STOP_LEG_ONLY
        )


def test_partial_supersede_requires_positive_residual():
    with pytest.raises(ValueError):
        BracketSupersede(
            reason="bad",
            residual_quantity=0.0,
            full_close=False,
            scope=SupersedeScope.STOP_LEG_ONLY,
        )


# =========================== CANCEL_RESTING lane (42j-b) ======================


def test_build_cancel_resting_directive_from_a_scale_in_decision():
    decision = _decision(Situation.SCALE_IN_INVALIDATED)
    assert decision.action is ManageAction.CANCEL_RESTING
    directive = build_cancel_resting_directive(
        decision, _frame(_position()), planned_add_leg_id="add-leg-2", reason="cancel_resting_assembled"
    )
    assert isinstance(directive, CancelRestingDirective)
    assert directive.planned_add_leg_id == "add-leg-2"
    assert directive.scenario_id == "scenario-1"
    assert directive.position_id == "position-1"
    assert directive.decision_id == decision.decision_id
    assert directive.idempotency_key == decision.idempotency_key


def test_build_cancel_resting_rejects_a_non_cancel_action():
    decision = _decision(Situation.TARGET_ZONE_REACHED)  # PARTIAL_EXIT, not CANCEL_RESTING
    with pytest.raises(ValueError):
        build_cancel_resting_directive(
            decision, _frame(_position()), planned_add_leg_id="add-leg-2", reason="r"
        )


def test_build_cancel_resting_rejects_an_empty_leg_id():
    decision = _decision(Situation.SCALE_IN_INVALIDATED)
    with pytest.raises(ValueError):
        build_cancel_resting_directive(
            decision, _frame(_position()), planned_add_leg_id="   ", reason="r"
        )


# ===================== PARTIAL∩BE residual graft (42j-a) ======================


def test_reduce_directive_carries_the_residual_stop_graft():
    decision = _decision(
        Situation.TARGET_ZONE_REACHED,
        geometry=ProposedGeometry(exit_fraction=0.5, stop_price=100.0),
    )
    directive = build_reduce_directive(
        decision, _frame(_position(open_quantity=2.0)), issued_at=NOW, ttl_sec=60
    )
    assert isinstance(directive, ReduceDirective)
    assert directive.residual_stop_price == 100.0


def test_reduce_directive_residual_stop_is_optional():
    decision = _decision(
        Situation.TARGET_ZONE_REACHED, geometry=ProposedGeometry(exit_fraction=0.5)
    )
    directive = build_reduce_directive(
        decision, _frame(_position(open_quantity=2.0)), issued_at=NOW, ttl_sec=60
    )
    assert directive.residual_stop_price is None
