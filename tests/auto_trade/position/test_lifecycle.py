from datetime import datetime, timezone

import pytest

from auto_trade.position.lifecycle import LifecycleState, classify_lifecycle
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 16, 12, 4, tzinfo=timezone.utc)


def _classify(**overrides):
    base = dict(
        prior=None,
        is_closed=False,
        has_unknown_orders=False,
        exit_pending=False,
        within_grace=False,
        favorable_r=None,
        max_favorable_r=None,
        trend_aligned=None,
    )
    base.update(overrides)
    return classify_lifecycle(**base)


# ---------------------------------------------------------------- payoff core


def test_within_grace_unproven_is_seed():
    assert _classify(within_grace=True, favorable_r=0.1) is LifecycleState.SEED


def test_out_of_grace_unproven_is_proof():
    assert _classify(within_grace=False, favorable_r=0.1) is LifecycleState.PROOF


def test_missing_favorable_r_is_grace_dependent():
    assert _classify(within_grace=True, favorable_r=None) is LifecycleState.SEED
    assert _classify(within_grace=False, favorable_r=None) is LifecycleState.PROOF


def test_proven_aligned_within_giveback_is_trend_alive():
    assert (
        _classify(favorable_r=1.0, max_favorable_r=1.2, trend_aligned=True)
        is LifecycleState.TREND_ALIVE
    )


def test_proven_but_misaligned_is_exhaustion():
    assert (
        _classify(favorable_r=1.0, max_favorable_r=1.2, trend_aligned=False)
        is LifecycleState.EXHAUSTION
    )


def test_proven_but_giveback_exceeds_cap_is_exhaustion():
    assert (
        _classify(favorable_r=1.0, max_favorable_r=2.0, trend_aligned=True)
        is LifecycleState.EXHAUSTION
    )


def test_proven_with_unknown_peak_is_conservative_exhaustion():
    assert (
        _classify(favorable_r=1.0, max_favorable_r=None, trend_aligned=True)
        is LifecycleState.EXHAUSTION
    )


def test_fresh_high_above_stale_peak_is_trend_alive():
    # Observation lag can leave the recorded max below a fresh favorable read (a new high in
    # progress). Peak is normalized to fav, giveback is zero, and the runner stays alive.
    assert (
        _classify(favorable_r=2.0, max_favorable_r=1.0, trend_aligned=True)
        is LifecycleState.TREND_ALIVE
    )


@pytest.mark.parametrize("bad", (float("nan"), float("inf"), 0.0, -1.0))
def test_non_positive_or_non_finite_proof_r_is_rejected(bad):
    with pytest.raises(ValueError, match="proof_r"):
        _classify(favorable_r=1.0, proof_r=bad)


@pytest.mark.parametrize("bad", (float("nan"), float("inf"), -1.0))
def test_non_finite_or_negative_giveback_cap_is_rejected(bad):
    with pytest.raises(ValueError, match="giveback_cap"):
        _classify(favorable_r=1.0, giveback_cap=bad)


def test_proof_threshold_is_overridable():
    # fav=0.4 is below the 0.5 default (PROOF) but above an overridden 0.3 proof (proven runner).
    assert _classify(favorable_r=0.4, within_grace=False) is LifecycleState.PROOF
    assert (
        _classify(
            favorable_r=0.4,
            within_grace=False,
            proof_r=0.3,
            max_favorable_r=0.4,
            trend_aligned=True,
        )
        is LifecycleState.TREND_ALIVE
    )


# --------------------------------------------------- process states dominate


def test_unknown_order_forces_reconcile_over_everything():
    assert (
        _classify(
            has_unknown_orders=True,
            is_closed=True,
            exit_pending=True,
            favorable_r=1.0,
            max_favorable_r=1.0,
            trend_aligned=True,
        )
        is LifecycleState.UNKNOWN_RECONCILE
    )


def test_closed_beats_exit_pending_and_payoff():
    assert (
        _classify(is_closed=True, exit_pending=True, favorable_r=1.0)
        is LifecycleState.CLOSED
    )


def test_exit_pending_beats_payoff():
    assert (
        _classify(exit_pending=True, favorable_r=1.0, max_favorable_r=1.0, trend_aligned=True)
        is LifecycleState.EXIT_PENDING
    )


# ------------------------------------------------------- transition legality


@pytest.mark.parametrize(
    ("prior", "target_kwargs", "expected"),
    (
        (LifecycleState.SEED, dict(within_grace=False, favorable_r=0.1), LifecycleState.PROOF),
        (
            LifecycleState.PROOF,
            dict(favorable_r=1.0, max_favorable_r=1.0, trend_aligned=True),
            LifecycleState.TREND_ALIVE,
        ),
        (
            LifecycleState.TREND_ALIVE,
            dict(favorable_r=1.0, max_favorable_r=2.0, trend_aligned=True),
            LifecycleState.EXHAUSTION,
        ),
        (LifecycleState.EXHAUSTION, dict(exit_pending=True), LifecycleState.EXIT_PENDING),
        (LifecycleState.EXIT_PENDING, dict(is_closed=True), LifecycleState.CLOSED),
        (LifecycleState.TREND_ALIVE, dict(has_unknown_orders=True), LifecycleState.UNKNOWN_RECONCILE),
        (LifecycleState.CLOSED, dict(is_closed=True), LifecycleState.CLOSED),
    ),
)
def test_legal_transitions(prior, target_kwargs, expected):
    assert _classify(prior=prior, **target_kwargs) is expected


def test_closed_reopens_to_unknown_reconcile_for_ghost_order():
    # A ghost/orphan order observed after close legitimately reopens a reconcile need.
    assert (
        _classify(prior=LifecycleState.CLOSED, has_unknown_orders=True)
        is LifecycleState.UNKNOWN_RECONCILE
    )


def test_reconcile_may_return_to_closed():
    assert (
        _classify(prior=LifecycleState.UNKNOWN_RECONCILE, is_closed=True)
        is LifecycleState.CLOSED
    )


def test_leaving_closed_for_payoff_is_illegal():
    with pytest.raises(ValueError, match="illegal lifecycle transition"):
        _classify(prior=LifecycleState.CLOSED, favorable_r=1.0, max_favorable_r=1.0, trend_aligned=True)


def test_leaving_closed_for_exit_pending_is_illegal():
    with pytest.raises(ValueError, match="illegal lifecycle transition"):
        _classify(prior=LifecycleState.CLOSED, exit_pending=True)


def test_reentering_seed_is_illegal():
    with pytest.raises(ValueError, match="illegal lifecycle transition"):
        _classify(prior=LifecycleState.PROOF, within_grace=True, favorable_r=0.1)


def test_initial_classification_allows_any_state():
    assert _classify(prior=None, within_grace=True, favorable_r=0.1) is LifecycleState.SEED
    assert _classify(prior=None, is_closed=True) is LifecycleState.CLOSED


# --------------------------------------------------- idempotency / fixpoint


@pytest.mark.parametrize(
    "obs",
    (
        dict(within_grace=True, favorable_r=0.1),
        dict(favorable_r=1.0, max_favorable_r=1.1, trend_aligned=True),
        dict(favorable_r=1.0, max_favorable_r=3.0, trend_aligned=True),
        dict(exit_pending=True),
        dict(is_closed=True),
        dict(has_unknown_orders=True),
    ),
)
def test_same_tick_idempotent_and_fixpoint(obs):
    first = _classify(prior=None, **obs)
    # Same inputs -> same output (pure).
    assert _classify(prior=None, **obs) is first
    # Re-feeding the output as prior is a stable fixpoint (no illegal transition).
    assert _classify(prior=first, **obs) is first


# ------------------------------------------------------------------- ports


def _position(**overrides):
    base = dict(
        position_id="pos-1",
        position_version=3,
        symbol="btcusdt",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scn-1",
        leg_id="leg-1",
    )
    base.update(overrides)
    return PositionSnapshot(**base)


def test_position_snapshot_normalizes_and_is_frozen():
    pos = _position()
    assert pos.symbol == "BTCUSDT"
    with pytest.raises(Exception):
        pos.entry_price = 101.0  # type: ignore[misc]


def test_position_snapshot_rejects_bad_values():
    with pytest.raises(ValueError):
        _position(entry_price=0.0)
    with pytest.raises(ValueError):
        _position(open_quantity=-1.0)
    with pytest.raises(ValueError):
        _position(position_version=-1)
    with pytest.raises(ValueError):
        _position(position_id="  ")
    with pytest.raises(ValueError):
        _position(liquidation_guard_price=-5.0)


def test_position_snapshot_rejects_naive_deadline():
    with pytest.raises(ValueError):
        _position(scenario_expiry=datetime(2026, 7, 16, 12, 4))


def test_manage_frame_validation_and_frozen():
    frame = ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=101.0,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=_position(),
    )
    assert frame.position.symbol == "BTCUSDT"
    with pytest.raises(Exception):
        frame.mark_price = 102.0  # type: ignore[misc]


def test_manage_frame_rejects_bad_values():
    with pytest.raises(ValueError):
        ManageFrame(
            frame_id="frame-1",
            observed_at=NOW,
            mark_price=0.0,
            kill_exit_required=False,
            protected_quantity=1.0,
            position=_position(),
        )
    with pytest.raises(ValueError):
        ManageFrame(
            frame_id="  ",
            observed_at=NOW,
            mark_price=101.0,
            kill_exit_required=False,
            protected_quantity=1.0,
            position=_position(),
        )
    with pytest.raises(ValueError):
        ManageFrame(
            frame_id="frame-1",
            observed_at=datetime(2026, 7, 16, 12, 4),
            mark_price=101.0,
            kill_exit_required=False,
            protected_quantity=1.0,
            position=_position(),
        )
