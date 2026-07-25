from datetime import datetime, timezone

import pytest

from auto_trade.manage import llm, models, priority
from auto_trade.manage.models import (
    ACTION_RISK_ORDER,
    ManageAction,
    Priority,
    Situation,
    SituationFact,
)
from auto_trade.manage.priority import _POLICY, resolve_manage_action
from auto_trade.manage.stops import enforce_no_retreat
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 16, 12, 4, tzinfo=timezone.utc)


def _fact(situation):
    return SituationFact(
        situation=situation,
        observed_at=NOW,
        evidence_refs=(f"evidence:{situation.value}",),
    )


def test_situation_contract_contains_exactly_27_unique_states():
    # 21 Goal-lattice situations + SCALE_IN_INVALIDATED (#22, 42j-b MF6 extension)
    # + MACRO_FAVORABLE_HOLD (#23, B4 soft macro-consumption hold)
    # + SIGNAL_DECAY (#24, S4 signal-driven scale-out replacing TP1 for ExitPolicy scenarios)
    # + PROFIT_BARRIER_REJECTION (#25, S3b structure take-profit at the opposing VPVR barrier).
    # + TARGET_ZONE_REACHED / INVALIDATION_ZONE_APPROACHED (#26-27): P4 judgment begins here;
    # neither coordinate is an immediate order command.
    assert len(Situation) == 27
    assert len({item.value for item in Situation}) == 27


def test_hard_invalidation_beats_positive_runner_and_add_candidates():
    decision = resolve_manage_action(
        position_id="position-1",
        frame_id="frame-1",
        position_version=7,
        facts=(
            _fact(Situation.TREND_ALIVE),
            _fact(Situation.PYRAMID_PROOF_READY),
            _fact(Situation.STRUCTURAL_INVALIDATION),
        ),
    )
    assert decision.situation is Situation.STRUCTURAL_INVALIDATION
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.priority is Priority.P1_HARD_INVALIDATION
    assert set(decision.suppressed_situations) == {
        Situation.TREND_ALIVE,
        Situation.PYRAMID_PROOF_READY,
    }


def test_priority_resolution_is_deterministic_and_order_independent():
    facts = (
        _fact(Situation.TP1_REACHED),
        _fact(Situation.TIME_BUDGET_EXHAUSTED),
        _fact(Situation.NO_MATERIAL_CHANGE),
    )
    first = resolve_manage_action("position-1", "frame-1", 7, facts)
    second = resolve_manage_action("position-1", "frame-1", 7, tuple(reversed(facts)))
    assert first == second
    # TIME_BUDGET_EXHAUSTED (EXIT_OR_REDUCE) now defaults to the conservative
    # FULL_EXIT (rank 0), which wins the P3 tie over TP1's PARTIAL_EXIT.
    assert first.situation is Situation.TIME_BUDGET_EXHAUSTED
    assert first.action is ManageAction.FULL_EXIT


def test_same_priority_prefers_stronger_risk_reduction():
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (
            _fact(Situation.ADVERSE_LIQUIDITY_SHIFT),
            _fact(Situation.REVERSAL_EVIDENCE),
        ),
    )
    assert decision.action is ManageAction.EXIT_ONLY
    assert decision.situation is Situation.REVERSAL_EVIDENCE


@pytest.mark.parametrize(
    ("side", "current", "proposed", "expected"),
    (
        (Side.LONG, 95.0, 96.0, 96.0),
        (Side.LONG, 95.0, 94.0, 95.0),
        (Side.SHORT, 105.0, 104.0, 104.0),
        (Side.SHORT, 105.0, 106.0, 105.0),
    ),
)
def test_stop_no_retreat_is_symmetric(side, current, proposed, expected):
    assert enforce_no_retreat(side, current, proposed) == expected


def test_scenario_expired_defaults_to_full_exit_without_conviction():
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.SCENARIO_EXPIRED),),
    )
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.priority is Priority.P2_FORCED_REDUCE


def test_scenario_expired_trail_holds_a_winner_but_flattens_a_loser():
    # TRAIL-AND-HOLD (대표님 2026-07-20): SCENARIO_EXPIRED is LATCHING, so the pre-fix conviction
    # softening to PARTIAL_EXIT nibbled a winner every tick. It now softens to the TIGHTEN_STOP runner
    # trail — but ONLY when the profit gate (``time_axis_hold_permitted``) is set (a still-winning
    # runner). Conviction alone (a losing/unevaluable expired scenario) keeps the conservative FULL_EXIT.
    conviction_only = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.SCENARIO_EXPIRED),),
        conviction_permits_alternate=True,
    )
    assert conviction_only.action is ManageAction.FULL_EXIT
    assert conviction_only.priority is Priority.P2_FORCED_REDUCE

    trail_hold = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.SCENARIO_EXPIRED),),
        conviction_permits_alternate=True,
        time_axis_hold_permitted=True,
    )
    assert trail_hold.action is ManageAction.TIGHTEN_STOP
    assert trail_hold.priority is Priority.P2_FORCED_REDUCE


def test_conviction_reduce_seam_never_softens_hard_invalidation():
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.STRUCTURAL_INVALIDATION),),
        conviction_permits_alternate=True,
    )
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.priority is Priority.P1_HARD_INVALIDATION


def test_conviction_softening_never_falls_below_same_priority_floor():
    # SCENARIO_EXPIRED (P2, base FULL_EXIT, conviction TIGHTEN_STOP trail) co-fires with
    # REVERSAL_EVIDENCE (P2, base EXIT_ONLY). Even with the profit gate ON, softening the winner to the
    # TIGHTEN_STOP trail (rank 6) would fall below the co-firing EXIT_ONLY floor (rank 1) — the
    # rank-then-soften lattice inversion. The resolver must abandon the softening and keep FULL_EXIT:
    # a genuine adverse P2 (a reversal) overrides trail-and-hold, so the expired winner flattens.
    decision = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        (_fact(Situation.SCENARIO_EXPIRED), _fact(Situation.REVERSAL_EVIDENCE)),
        conviction_permits_alternate=True,
        time_axis_hold_permitted=True,
    )
    assert decision.situation is Situation.SCENARIO_EXPIRED
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.action is not ManageAction.TIGHTEN_STOP


@pytest.mark.parametrize(
    ("situation", "base_action", "alternate_action", "needs_hold_gate"),
    (
        # TRAIL-AND-HOLD (대표님 2026-07-20): the two LATCHING time-axis flattens soften to the
        # TIGHTEN_STOP trail, but ONLY behind the profit gate (``time_axis_hold_permitted``).
        (Situation.SCENARIO_EXPIRED, ManageAction.FULL_EXIT, ManageAction.TIGHTEN_STOP, True),
        (
            Situation.TIME_BUDGET_EXHAUSTED,
            ManageAction.FULL_EXIT,
            ManageAction.TIGHTEN_STOP,
            True,
        ),
        (
            Situation.EVENT_WINDOW_APPROACHING,
            ManageAction.PARTIAL_EXIT,
            ManageAction.TIGHTEN_STOP,
            False,
        ),
        # REGIME_TRANSITION now trails (was HOLD) when conviction is alive — a still-supported runner
        # through a regime shift locks profit via the trail instead of freezing its SL. Ungated (base
        # is already a reduce; the trail self-abstains on a non-winner).
        (Situation.REGIME_TRANSITION, ManageAction.PARTIAL_EXIT, ManageAction.TIGHTEN_STOP, False),
        (Situation.SECONDARY_SIGNAL_SUPPORTS, ManageAction.HOLD, ManageAction.ADD_PARTIAL, False),
    ),
)
def test_x_or_y_seam_uses_base_by_default_and_alternate_with_conviction(
    situation, base_action, alternate_action, needs_hold_gate
):
    facts = (_fact(situation),)
    conservative = resolve_manage_action("position-1", "frame-1", 7, facts)
    assert conservative.action is base_action
    # The two time-axis flatten situations only soften once the trail-and-hold profit gate is set;
    # conviction alone keeps the conservative flatten (a losing/unevaluable expired scenario flattens).
    if needs_hold_gate:
        conviction_only = resolve_manage_action(
            "position-1", "frame-1", 7, facts, conviction_permits_alternate=True
        )
        assert conviction_only.action is base_action
    permitted = resolve_manage_action(
        "position-1",
        "frame-1",
        7,
        facts,
        conviction_permits_alternate=True,
        time_axis_hold_permitted=True,
    )
    assert permitted.action is alternate_action


def test_validate_policy_rejects_conviction_action_in_hard_band():
    from auto_trade.manage import priority as priority_mod

    bad = {
        Situation.KILL_EXIT_REQUIRED: priority_mod._PolicyEntry(
            Priority.P1_HARD_INVALIDATION,
            ManageAction.FULL_EXIT,
            conviction_action=ManageAction.PARTIAL_EXIT,
        ),
    }
    with pytest.raises(ValueError):
        priority_mod._validate_policy(bad)


def test_validate_policy_rejects_risk_increase_alternate_outside_low_bands():
    from auto_trade.manage import priority as priority_mod

    bad = {
        Situation.REGIME_TRANSITION: priority_mod._PolicyEntry(
            Priority.P3_PROFIT_PROTECT,
            ManageAction.PARTIAL_EXIT,
            conviction_action=ManageAction.ADD_PARTIAL,
        ),
    }
    with pytest.raises(ValueError):
        priority_mod._validate_policy(bad)


def test_action_risk_order_has_single_source_of_truth():
    assert priority.ACTION_RISK_ORDER is models.ACTION_RISK_ORDER
    assert llm.ACTION_RISK_ORDER is models.ACTION_RISK_ORDER
    assert not hasattr(priority, "_ACTION_RISK_ORDER")
    assert not hasattr(llm, "_RISK_REDUCTION_ORDER")


def test_cancel_resting_is_produced_only_by_scale_in_invalidated():
    # 42j-b: CANCEL_RESTING is now the SCALE_IN_INVALIDATED policy action (P2), and its SOLE producer.
    assert ManageAction.CANCEL_RESTING in ACTION_RISK_ORDER
    assert _POLICY[Situation.SCALE_IN_INVALIDATED].action is ManageAction.CANCEL_RESTING
    assert _POLICY[Situation.SCALE_IN_INVALIDATED].priority is Priority.P2_FORCED_REDUCE
    producers = {
        situation
        for situation, entry in _POLICY.items()
        if entry.action is ManageAction.CANCEL_RESTING
    }
    assert producers == {Situation.SCALE_IN_INVALIDATED}
    # It is never a conviction alternate (no soft path softens INTO a cancel).
    assert ManageAction.CANCEL_RESTING not in {
        entry.conviction_action for entry in _POLICY.values()
    }
