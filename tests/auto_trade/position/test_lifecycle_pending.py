"""M10 durable lifecycle restore: pending facts, transition provenance, restart matrix (pure).

Before M10 the service passed three literals into the reducer (``prior=None`` /
``exit_pending=False`` / ``within_grace=False``), so a restart forgot every pending state. These
tests pin the restored contract:

* the default :class:`LifecyclePendingFacts` reproduces the pre-M10 literals EXACTLY (a byte-parity
  property over a generated input matrix, so the seam is provably dormant when unwired);
* a restart from EVERY legal pending-state combination reduces without raising and never contradicts
  the process-dominance order (unknown > closed > exit-pending > payoff);
* an ILLEGAL restored prior (leaving CLOSED / re-entering SEED) is journaled as an anomaly and the
  target is re-derived — a history anomaly must never abort a protective tick;
* NaN / inf / missing R inputs abstain to the conservative pre-proof states.
"""

from __future__ import annotations

import itertools
from datetime import datetime, timezone

import pytest

from auto_trade.position.lifecycle import (
    TRANSITION_ADVANCED,
    TRANSITION_ILLEGAL_PRIOR_IGNORED,
    TRANSITION_NO_PRIOR,
    TRANSITION_UNCHANGED,
    LifecyclePendingFacts,
    LifecycleState,
    LifecycleTransition,
    classify_lifecycle,
    classify_lifecycle_transition,
    illegal_prior_reason,
)

NOW = datetime(2026, 7, 26, 7, 30, tzinfo=timezone.utc)

# The generated input matrix every property below runs over: the two process flags, the closed /
# unknown dominators, and the R/trend inputs INCLUDING the non-finite and missing cases.
_R_VALUES = (None, 0.0, 0.1, 0.6, 1.5, float("nan"), float("inf"), float("-inf"))
_TREND = (None, True, False)


def _payoff_matrix():
    for favorable_r, max_favorable_r, trend_aligned in itertools.product(
        _R_VALUES, _R_VALUES, _TREND
    ):
        yield favorable_r, max_favorable_r, trend_aligned


def _process_matrix():
    for is_closed, has_unknown, exit_pending, within_grace in itertools.product(
        (False, True), repeat=4
    ):
        yield is_closed, has_unknown, exit_pending, within_grace


# --------------------------------------------------------------- pending-facts contract


def test_default_pending_facts_are_the_pre_m10_literals():
    facts = LifecyclePendingFacts()
    assert facts.prior is None
    assert facts.exit_pending is False
    assert facts.within_grace is False
    assert facts.pending_effect_id is None
    assert facts.pending_action is None
    assert facts.pending_since is None
    assert facts.protection_version is None
    assert facts.resume_disposition is None


def test_exit_pending_fresh_requires_an_in_flight_exit():
    # The gate input is meaningless without an in-flight exit — fail closed so a miswired caller
    # cannot suppress a mutation on a phantom pending effect.
    with pytest.raises(ValueError):
        LifecyclePendingFacts(exit_pending=False, exit_pending_fresh=True)
    assert LifecyclePendingFacts(exit_pending=True, exit_pending_fresh=True).exit_pending_fresh
    # Freshness does not touch the reduced state — it is consumed by the duplicate-exit gate only.
    for fresh in (False, True):
        transition = classify_lifecycle_transition(
            pending=LifecyclePendingFacts(exit_pending=True, exit_pending_fresh=fresh),
            is_closed=False,
            has_unknown_orders=False,
            favorable_r=0.9,
            max_favorable_r=1.0,
            trend_aligned=True,
        )
        assert transition.after is LifecycleState.EXIT_PENDING


def test_pending_facts_normalize_and_validate():
    facts = LifecyclePendingFacts(
        prior="proof",  # str-enum tolerance: a journaled value restores to the enum
        exit_pending=True,
        pending_effect_id="  mng-reduce:abc  ",
        pending_action=" reduce ",
        pending_since=NOW,
        protection_version=2,
        resume_disposition=" exit_claimed_unfilled ",
    )
    assert facts.prior is LifecycleState.PROOF
    assert facts.pending_effect_id == "mng-reduce:abc"
    assert facts.pending_action == "reduce"
    assert facts.resume_disposition == "exit_claimed_unfilled"
    assert facts.protection_version == 2


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(prior="not_a_state"),
        dict(exit_pending=1),
        dict(exit_pending_fresh="yes"),
        dict(within_grace="yes"),
        dict(pending_effect_id="   "),
        dict(pending_action=""),
        dict(resume_disposition="  "),
        dict(pending_since=datetime(2026, 7, 26, 7, 30)),  # naive
        dict(protection_version=-1),
        dict(protection_version=True),
        dict(protection_version=1.5),
    ],
)
def test_pending_facts_reject_malformed_inputs(kwargs):
    with pytest.raises(ValueError):
        LifecyclePendingFacts(**kwargs)


# ------------------------------------------------------- byte parity with the pre-M10 literals


def test_unwired_seam_is_byte_identical_to_the_pre_m10_reducer_call():
    # The whole matrix: default pending facts must equal the literal call the service used to make.
    for is_closed, has_unknown, _exit_pending, _within_grace in _process_matrix():
        for favorable_r, max_favorable_r, trend_aligned in _payoff_matrix():
            legacy = classify_lifecycle(
                prior=None,
                is_closed=is_closed,
                has_unknown_orders=has_unknown,
                exit_pending=False,
                within_grace=False,
                favorable_r=favorable_r,
                max_favorable_r=max_favorable_r,
                trend_aligned=trend_aligned,
            )
            transition = classify_lifecycle_transition(
                pending=LifecyclePendingFacts(),
                is_closed=is_closed,
                has_unknown_orders=has_unknown,
                favorable_r=favorable_r,
                max_favorable_r=max_favorable_r,
                trend_aligned=trend_aligned,
            )
            assert transition.after is legacy
            assert transition.before is None
            assert transition.transition_reason == TRANSITION_NO_PRIOR


def test_restored_prior_never_changes_the_target_state():
    # ``prior`` gates transition LEGALITY only — the classified state is prior-independent. This is
    # what makes the M10 restore decision-neutral (labels/provenance change, actions cannot).
    for prior in (None, *LifecycleState):
        for is_closed, has_unknown, exit_pending, within_grace in _process_matrix():
            pending = LifecyclePendingFacts(
                prior=prior, exit_pending=exit_pending, within_grace=within_grace
            )
            prior_free = LifecyclePendingFacts(
                exit_pending=exit_pending, within_grace=within_grace
            )
            with_prior = classify_lifecycle_transition(
                pending=pending,
                is_closed=is_closed,
                has_unknown_orders=has_unknown,
                favorable_r=0.7,
                max_favorable_r=0.8,
                trend_aligned=True,
            )
            without = classify_lifecycle_transition(
                pending=prior_free,
                is_closed=is_closed,
                has_unknown_orders=has_unknown,
                favorable_r=0.7,
                max_favorable_r=0.8,
                trend_aligned=True,
            )
            assert with_prior.after is without.after


# ------------------------------------------------------------------- restart matrix (generator)


def test_restart_from_every_legal_pending_state_reduces_without_raising():
    # The full generated restart matrix: every prior (incl. none) x every process/payoff combination.
    # A restart must ALWAYS produce a state + a journalable reason, never an exception (an exception
    # here would strand an open position with no protective action for the tick).
    seen_reasons = set()
    for prior in (None, *LifecycleState):
        for is_closed, has_unknown, exit_pending, within_grace in _process_matrix():
            for favorable_r, max_favorable_r, trend_aligned in _payoff_matrix():
                transition = classify_lifecycle_transition(
                    pending=LifecyclePendingFacts(
                        prior=prior,
                        exit_pending=exit_pending,
                        within_grace=within_grace,
                    ),
                    is_closed=is_closed,
                    has_unknown_orders=has_unknown,
                    favorable_r=favorable_r,
                    max_favorable_r=max_favorable_r,
                    trend_aligned=trend_aligned,
                )
                assert isinstance(transition, LifecycleTransition)
                assert isinstance(transition.after, LifecycleState)
                assert transition.before is (
                    None if prior is None else LifecycleState(prior)
                )
                assert transition.transition_reason.strip()
                seen_reasons.add(transition.transition_reason.split(":")[0])
                # Process dominance is preserved under every restored prior.
                if has_unknown:
                    assert transition.after is LifecycleState.UNKNOWN_RECONCILE
                elif is_closed:
                    assert transition.after is LifecycleState.CLOSED
                elif exit_pending:
                    assert transition.after is LifecycleState.EXIT_PENDING
    # The matrix exercises all four reason classes (so none of them is dead code).
    assert seen_reasons == {
        TRANSITION_NO_PRIOR,
        TRANSITION_UNCHANGED,
        TRANSITION_ADVANCED,
        TRANSITION_ILLEGAL_PRIOR_IGNORED,
    }


def test_unchanged_and_advanced_reasons_split_on_the_prior():
    kwargs = dict(
        is_closed=False,
        has_unknown_orders=False,
        favorable_r=0.1,
        max_favorable_r=0.1,
        trend_aligned=None,
    )
    unchanged = classify_lifecycle_transition(
        pending=LifecyclePendingFacts(prior=LifecycleState.PROOF), **kwargs
    )
    assert unchanged.after is LifecycleState.PROOF
    assert unchanged.transition_reason == TRANSITION_UNCHANGED

    advanced = classify_lifecycle_transition(
        pending=LifecyclePendingFacts(prior=LifecycleState.SEED), **kwargs
    )
    assert advanced.after is LifecycleState.PROOF
    assert advanced.transition_reason == TRANSITION_ADVANCED


# ----------------------------------------------------------------- illegal prior fail-safe


@pytest.mark.parametrize(
    "prior,kwargs,expected",
    [
        # SEED is monotonic: a restored non-SEED prior with a fresh fill grace is illegal history.
        (
            LifecycleState.PROOF,
            dict(within_grace=True, favorable_r=0.1),
            LifecycleState.SEED,
        ),
        # CLOSED is terminal for the payoff/exit core.
        (LifecycleState.CLOSED, dict(exit_pending=True), LifecycleState.EXIT_PENDING),
        (LifecycleState.CLOSED, dict(favorable_r=0.1), LifecycleState.PROOF),
    ],
)
def test_illegal_restored_prior_is_journaled_not_raised(prior, kwargs, expected):
    pending = LifecyclePendingFacts(
        prior=prior,
        exit_pending=bool(kwargs.get("exit_pending", False)),
        within_grace=bool(kwargs.get("within_grace", False)),
    )
    transition = classify_lifecycle_transition(
        pending=pending,
        is_closed=False,
        has_unknown_orders=False,
        favorable_r=kwargs.get("favorable_r"),
        max_favorable_r=None,
        trend_aligned=None,
    )
    assert transition.after is expected
    assert transition.before is prior
    assert transition.transition_reason == illegal_prior_reason(prior, expected)
    # The strict reducer still rejects the same transition — the fail-safe lives in the wrapper only,
    # so the invariant itself is not weakened for any other consumer.
    with pytest.raises(ValueError):
        classify_lifecycle(
            prior=prior,
            is_closed=False,
            has_unknown_orders=False,
            exit_pending=pending.exit_pending,
            within_grace=pending.within_grace,
            favorable_r=kwargs.get("favorable_r"),
            max_favorable_r=None,
            trend_aligned=None,
        )


def test_a_corrupt_payoff_dial_still_fails_loud():
    # Only the ILLEGAL-TRANSITION ValueError is absorbed; a distorted payoff core must not be silent.
    for bad in (float("nan"), 0.0, -1.0):
        with pytest.raises(ValueError):
            classify_lifecycle_transition(
                pending=LifecyclePendingFacts(),
                is_closed=False,
                has_unknown_orders=False,
                favorable_r=0.1,
                max_favorable_r=0.2,
                trend_aligned=None,
                proof_r=bad,
            )


# --------------------------------------------------------------- non-finite / missing inputs


def test_non_finite_and_missing_r_abstain_to_the_pre_proof_states():
    for favorable_r in (None, float("nan"), float("inf"), float("-inf")):
        for within_grace, expected in (
            (True, LifecycleState.SEED),
            (False, LifecycleState.PROOF),
        ):
            transition = classify_lifecycle_transition(
                pending=LifecyclePendingFacts(within_grace=within_grace),
                is_closed=False,
                has_unknown_orders=False,
                favorable_r=favorable_r,
                max_favorable_r=9.0,
                trend_aligned=True,
            )
            assert transition.after is expected


def test_a_proven_runner_with_a_non_finite_peak_is_exhaustion():
    for peak in (None, float("nan"), float("inf")):
        transition = classify_lifecycle_transition(
            pending=LifecyclePendingFacts(),
            is_closed=False,
            has_unknown_orders=False,
            favorable_r=1.0,
            max_favorable_r=peak,
            trend_aligned=True,
        )
        assert transition.after is LifecycleState.EXHAUSTION


def test_transition_is_idempotent_when_fed_its_own_output():
    # Re-feeding ``after`` as the next tick's ``prior`` on unchanged inputs is a fixpoint labelled
    # ``unchanged`` — the property a restart depends on (resume, do not re-derive a new history).
    for is_closed, has_unknown, exit_pending, within_grace in _process_matrix():
        for favorable_r, max_favorable_r, trend_aligned in _payoff_matrix():
            first = classify_lifecycle_transition(
                pending=LifecyclePendingFacts(
                    exit_pending=exit_pending, within_grace=within_grace
                ),
                is_closed=is_closed,
                has_unknown_orders=has_unknown,
                favorable_r=favorable_r,
                max_favorable_r=max_favorable_r,
                trend_aligned=trend_aligned,
            )
            second = classify_lifecycle_transition(
                pending=LifecyclePendingFacts(
                    prior=first.after,
                    exit_pending=exit_pending,
                    within_grace=within_grace,
                ),
                is_closed=is_closed,
                has_unknown_orders=has_unknown,
                favorable_r=favorable_r,
                max_favorable_r=max_favorable_r,
                trend_aligned=trend_aligned,
            )
            assert second.after is first.after
            assert second.transition_reason == TRANSITION_UNCHANGED


def test_transition_rejects_a_malformed_construction():
    with pytest.raises(ValueError):
        LifecycleTransition(before=None, after="proof", transition_reason="x")
    with pytest.raises(ValueError):
        LifecycleTransition(
            before="proof", after=LifecycleState.PROOF, transition_reason="x"
        )
    with pytest.raises(ValueError):
        LifecycleTransition(
            before=None, after=LifecycleState.PROOF, transition_reason="  "
        )
