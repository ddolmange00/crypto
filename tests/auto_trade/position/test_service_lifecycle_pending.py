"""M10 service seam: the durable lifecycle facts reach the plan without changing any decision.

``run_manage_tick`` used to hard-code the reducer's three process inputs. These tests pin the
restored seam at the SERVICE boundary:

* **Dormant when unwired** — omitting ``lifecycle_pending`` yields a plan byte-identical to the
  pre-M10 one (same decision, same directive, same journal lines) plus a ``no_prior`` transition;
* **Decision-neutral when wired** — supplying ANY legal pending state changes only the lifecycle
  labels (``lifecycle_before`` / ``lifecycle_after`` / the transition), never the elected action,
  route, decision id, idempotency key, directive or journal reason;
* **long/short metamorphic symmetry** — a mirrored SHORT position reduces to the SAME lifecycle
  state and elects the SAME action as its LONG twin, for every pending state;
* **restart never raises** — an illegal restored prior is journaled, not thrown (a thrown reducer
  would strand an open position with no protective action for the tick).
"""

from __future__ import annotations

import itertools
from dataclasses import replace

import pytest

from auto_trade.position.lifecycle import (
    TRANSITION_ILLEGAL_PRIOR_IGNORED,
    TRANSITION_NO_PRIOR,
    LifecyclePendingFacts,
    LifecycleState,
)
from auto_trade.position.models import ManageAction, Situation
from auto_trade.position.service import (
    REASON_EXIT_ALREADY_IN_FLIGHT,
    ManageTickPlan,
    run_manage_tick,
)
from auto_trade.market_data.models import MarketRegime
from auto_trade.strategies.models import Side
from tests.auto_trade.position.test_service import (
    _CONFIG,
    _NEUTRAL,
    _TTL,
    NOW,
    _frame,
    _level_book,
    _management_charter,
    _position,
)

# The mirror axis for the metamorphic twin: every LONG price p maps to 2*ENTRY - p, so the SHORT
# geometry is the exact reflection of the LONG one (entry, stop, guard, TP, mark).
_ENTRY = 100.0


def _mirror(price):
    return None if price is None else 2 * _ENTRY - price


def _run(
    frame,
    *,
    pending=None,
    favorable_r=None,
    max_favorable_r=None,
    has_unknown_orders=False,
    current_regime=None,
    birth_regime=None,
):
    return run_manage_tick(
        frame,
        candles=(),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=has_unknown_orders,
        lifecycle_pending=pending,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        current_regime=current_regime,
        birth_regime=birth_regime,
    )


# The declared target is the authoritative S1-prime quantity-partial driver. A shifted regime may
# co-fire, but the target owns the election and its birth fraction.
_PARTIAL_REGIMES = dict(
    current_regime=MarketRegime.RANGE, birth_regime=MarketRegime.TREND
)


def _run_partial(frame, **kwargs):
    targeted = replace(
        frame,
        position=replace(
            frame.position,
            charter=_management_charter(target_price=105.0, exit_frac=0.5),
        ),
    )
    return _run(targeted, **_PARTIAL_REGIMES, **kwargs)


def _short_frame(**kwargs):
    long_position = _position(**kwargs)
    short_position = replace(
        long_position,
        side=Side.SHORT,
        current_stop=_mirror(long_position.current_stop),
        liquidation_guard_price=_mirror(long_position.liquidation_guard_price),
        take_profit_1=_mirror(long_position.take_profit_1),
        invalidation_price=_mirror(long_position.invalidation_price),
    )
    return short_position


def _decision_identity(plan: ManageTickPlan):
    """Everything a lifecycle label must NOT be able to influence."""
    return (
        plan.decision.decision_id,
        plan.decision.idempotency_key,
        plan.decision.situation,
        plan.decision.action,
        plan.decision.priority,
        plan.decision.required_downstream_route,
        plan.decision.suppressed_situations,
        plan.decision.proposed_geometry,
        plan.reason,
        plan.add_lane_deferred,
        type(plan.directive),
        tuple(
            (e.situation, e.action, e.route, e.reason) for e in plan.journal_entries
        ),
    )


# ------------------------------------------------------------------ dormant when unwired


def test_omitting_the_seam_reproduces_the_pre_m10_lifecycle():
    plan = _run(_frame(_position()))
    assert plan.lifecycle_transition is not None
    assert plan.lifecycle_transition.before is None
    assert plan.lifecycle_transition.transition_reason == TRANSITION_NO_PRIOR
    # The pre-M10 literals (no grace, no pending exit) classify an unproven position as PROOF.
    assert plan.lifecycle_transition.after is LifecycleState.PROOF
    assert plan.decision.lifecycle_before is None
    assert plan.decision.lifecycle_after is LifecycleState.PROOF
    # An explicitly-default facts object is identical to omitting it.
    explicit = _run(_frame(_position()), pending=LifecyclePendingFacts())
    assert _decision_identity(explicit) == _decision_identity(plan)
    assert explicit.lifecycle_transition == plan.lifecycle_transition


# --------------------------------------------------------------- decision neutrality


_PENDING_CASES = tuple(
    LifecyclePendingFacts(
        prior=prior,
        exit_pending=exit_pending,
        within_grace=within_grace,
        pending_effect_id=None if not exit_pending else "mng-reduce:abc",
        pending_action=None if not exit_pending else "reduce",
        protection_version=1,
        resume_disposition="exit_claimed_unfilled" if exit_pending else "no_pending",
    )
    for prior, exit_pending, within_grace in itertools.product(
        (None, *LifecycleState), (False, True), (False, True)
    )
)


@pytest.mark.parametrize("pending", _PENDING_CASES, ids=lambda p: f"{p.prior}-{p.exit_pending}-{p.within_grace}")
def test_any_restored_pending_state_leaves_the_decision_identical(pending):
    baseline = _run_partial(_frame(_position(), mark_price=106.0))
    restored = _run_partial(_frame(_position(), mark_price=106.0), pending=pending)
    # The elected partial (situation/action/geometry/directive/journal) is invariant …
    assert _decision_identity(restored) == _decision_identity(baseline)
    assert restored.decision.situation is Situation.TARGET_ZONE_REACHED
    assert restored.decision.action is ManageAction.PARTIAL_EXIT
    # … while the lifecycle LABEL follows the restored durable state.
    assert restored.lifecycle_transition is not None
    if pending.exit_pending:
        assert restored.lifecycle_transition.after is LifecycleState.EXIT_PENDING
    assert restored.decision.lifecycle_before == restored.lifecycle_transition.before
    assert restored.decision.lifecycle_after is restored.lifecycle_transition.after


def test_a_durable_in_flight_exit_is_labelled_exit_pending_with_provenance():
    pending = LifecyclePendingFacts(
        prior=LifecycleState.PROOF,
        exit_pending=True,
        pending_effect_id="mng-reduce:crash",
        pending_action="reduce",
        protection_version=2,
        resume_disposition="exit_claimed_unfilled",
    )
    plan = _run(_frame(_position()), pending=pending)
    assert plan.lifecycle_transition.before is LifecycleState.PROOF
    assert plan.lifecycle_transition.after is LifecycleState.EXIT_PENDING
    # A protective decision is still produced (an in-flight exit does not silence protection).
    assert plan.journal_entries


def test_fill_grace_labels_an_unproven_position_seed():
    plan = _run(
        _frame(_position()), pending=LifecyclePendingFacts(within_grace=True)
    )
    assert plan.lifecycle_transition.after is LifecycleState.SEED


def test_an_illegal_restored_prior_is_journaled_not_raised():
    # A restored PROOF prior with a fresh fill grace is illegal history (SEED is monotonic). The tick
    # must still produce its plan — the anomaly rides the transition reason.
    plan = _run(
        _frame(_position()),
        pending=LifecyclePendingFacts(prior=LifecycleState.PROOF, within_grace=True),
    )
    assert plan.lifecycle_transition.after is LifecycleState.SEED
    assert plan.lifecycle_transition.transition_reason.startswith(
        TRANSITION_ILLEGAL_PRIOR_IGNORED
    )
    assert plan.decision.action in tuple(ManageAction)


def test_unknown_orders_still_dominate_a_restored_pending_exit():
    plan = _run(
        _frame(_position()),
        pending=LifecyclePendingFacts(prior=LifecycleState.PROOF, exit_pending=True),
        has_unknown_orders=True,
    )
    assert plan.lifecycle_transition.after is LifecycleState.UNKNOWN_RECONCILE


# --------------------------------------------- S0-1 duplicate-exit gate (narrow by design)


def _partial_frame():
    # TARGET_ZONE_REACHED (driven via ``_run_partial``) -> quantity-partial reduce.
    return _frame(_position(), mark_price=106.0)


def _fresh_pending(**overrides):
    facts = dict(
        exit_pending=True,
        exit_pending_fresh=True,
        pending_effect_id="mng-reduce:frame1",
        pending_action="reduce",
        resume_disposition="exit_claimed_unfilled",
    )
    facts.update(overrides)
    return LifecyclePendingFacts(**facts)


def test_a_fresh_in_flight_exit_suppresses_a_second_partial():
    # The measured defect (two 50% intents flattening a position) is prevented here, one layer above
    # the store: the elected PARTIAL_EXIT assembles NO directive and journals a typed reason.
    plan = _run_partial(_partial_frame(), pending=_fresh_pending())
    assert plan.decision.situation is Situation.TARGET_ZONE_REACHED
    assert plan.decision.action is ManageAction.PARTIAL_EXIT  # the decision is unchanged …
    assert plan.directive is None  # … but no second reduce is issued
    assert plan.reason == REASON_EXIT_ALREADY_IN_FLIGHT
    (entry,) = plan.journal_entries
    assert entry.reason == REASON_EXIT_ALREADY_IN_FLIGHT
    assert plan.lifecycle_transition.after is LifecycleState.EXIT_PENDING


@pytest.mark.parametrize(
    "pending",
    [
        # no in-flight exit at all
        LifecyclePendingFacts(),
        # in-flight but age UNPROVABLE (no durable instant) -> never suppress, or an orphaned effect
        # would seal this position's exits for the rest of its life
        LifecyclePendingFacts(exit_pending=True, pending_effect_id="mng-reduce:ageless"),
        # settled-partial (not in flight)
        LifecyclePendingFacts(
            pending_effect_id="mng-reduce:settled",
            resume_disposition="exit_partially_settled",
        ),
    ],
)
def test_an_unprovable_or_absent_in_flight_exit_never_suppresses(pending):
    plan = _run_partial(_partial_frame(), pending=pending)
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    assert plan.directive is not None  # the partial is issued (fail-open on this axis)
    assert plan.reason != REASON_EXIT_ALREADY_IN_FLIGHT


@pytest.mark.parametrize(
    "frame_kwargs,expected_action",
    [
        # a kill exit / structural invalidation flatten must ALWAYS fire — sealing an exit is worse
        # than a duplicate partial
        (dict(kill_exit_required=True), ManageAction.FULL_EXIT),
        (dict(mark_price=97.0), ManageAction.FULL_EXIT),  # invalidation breached
    ],
)
def test_the_gate_never_suppresses_a_flatten(frame_kwargs, expected_action):
    position = _position(invalidation_price=98.0, liquidation_guard_price=90.0)
    frame = _frame(position, **frame_kwargs)
    plan = _run(frame, pending=_fresh_pending())
    assert plan.decision.action is expected_action
    assert plan.directive is not None
    assert plan.reason != REASON_EXIT_ALREADY_IN_FLIGHT


def test_the_gate_never_suppresses_a_protective_rearm():
    # PROTECTION_DEBT -> REARM_PROTECTION: a protective move, not an exit. Freezing it while an exit
    # effect is pending would leave the position unprotected.
    plan = _run(
        _frame(_position(current_stop=95.0), protected_quantity=0.5),
        pending=_fresh_pending(),
    )
    assert plan.decision.action is ManageAction.REARM_PROTECTION
    assert plan.directive is not None
    assert plan.reason != REASON_EXIT_ALREADY_IN_FLIGHT


def test_fresh_without_pending_is_rejected_by_construction():
    with pytest.raises(ValueError):
        LifecyclePendingFacts(exit_pending=False, exit_pending_fresh=True)


# ------------------------------------------------------- long/short metamorphic symmetry


@pytest.mark.parametrize(
    "pending",
    [
        LifecyclePendingFacts(),
        LifecyclePendingFacts(within_grace=True),
        LifecyclePendingFacts(exit_pending=True),
        LifecyclePendingFacts(prior=LifecycleState.SEED),
        LifecyclePendingFacts(prior=LifecycleState.TREND_ALIVE, exit_pending=True),
    ],
)
def test_long_and_mirrored_short_reduce_to_the_same_lifecycle_and_action(pending):
    long_position = _position(take_profit_1=105.0)
    long_plan = _run(
        _frame(long_position, mark_price=106.0),
        pending=pending,
        favorable_r=0.6,
        max_favorable_r=0.7,
    )
    short_position = _short_frame(take_profit_1=105.0)
    short_plan = _run(
        _frame(short_position, mark_price=_mirror(106.0)),
        pending=pending,
        favorable_r=0.6,
        max_favorable_r=0.7,
    )
    assert short_plan.lifecycle_transition == long_plan.lifecycle_transition
    assert short_plan.decision.situation is long_plan.decision.situation
    assert short_plan.decision.action is long_plan.decision.action
    assert short_plan.decision.required_downstream_route is (
        long_plan.decision.required_downstream_route
    )
    assert short_plan.reason == long_plan.reason


@pytest.mark.parametrize("favorable_r", [None, float("nan"), float("inf"), -2.0, 0.1, 3.0])
def test_non_finite_and_missing_r_never_break_the_tick(favorable_r):
    # The frame-level property: a corrupt/absent R denominator abstains conservatively instead of
    # raising, under a restored prior too.
    plan = _run(
        _frame(_position()),
        pending=LifecyclePendingFacts(prior=LifecycleState.PROOF),
        favorable_r=favorable_r,
        max_favorable_r=favorable_r,
    )
    assert isinstance(plan.lifecycle_transition.after, LifecycleState)
    assert plan.journal_entries
