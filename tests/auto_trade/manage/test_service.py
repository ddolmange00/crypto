"""Slice 42h pure service: ManageFrame -> ManageTickPlan over the hard-fact subset.

Each test drives ``run_manage_tick`` through ONE resolved hard fact and asserts the assembled
downstream directive + journal line, plus the closed-bar guard and the deferred-ADD journal.
The frame is constructed directly (the pure service takes no I/O), so a liquidation guard is set
to a non-breached level whenever a lower-priority fact is the subject — otherwise a missing guard
would emit EXCHANGE_DEGRADED (P0) and preempt it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.levels.models import LevelBook, LevelBookQuality
from auto_trade.manage.conviction import Conviction
from auto_trade.manage.intent import (
    FlattenDirective,
    ReduceDirective,
    RearmDirective,
)
from auto_trade.manage.models import (
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    Priority,
    Situation,
)
from auto_trade.manage.payoff import PayoffConfig
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.manage.service import (
    REASON_ADD_LANE_DEFERRED,
    REASON_HOLD,
    ManageTickPlan,
    _assemble_directive,
    run_manage_tick,
)
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)
_NEUTRAL = Conviction(delta=0.0, n_groups=0)
_CONFIG = PayoffConfig()
_TTL = 300.0


def _level_book() -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="lb-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="fp-1",
        supports=(),
        resistances=(),
        nodes=(),
        quality=LevelBookQuality.UNUSABLE,
    )


def _position(
    *,
    open_quantity: float = 1.0,
    current_stop=95.0,
    liquidation_guard_price=90.0,
    take_profit_1=None,
    invalidation_price=None,
    scenario_expiry=None,
    time_budget_deadline=None,
) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=open_quantity,
        scenario_id="scenario-1",
        leg_id="leg-1",
        current_stop=current_stop,
        liquidation_guard_price=liquidation_guard_price,
        take_profit_1=take_profit_1,
        invalidation_price=invalidation_price,
        scenario_expiry=scenario_expiry,
        time_budget_deadline=time_budget_deadline,
    )


def _frame(
    position: PositionSnapshot,
    *,
    mark_price: float = 100.0,
    kill_exit_required: bool = False,
    protected_quantity=None,
) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark_price,
        kill_exit_required=kill_exit_required,
        protected_quantity=(
            position.open_quantity if protected_quantity is None else protected_quantity
        ),
        position=position,
    )


def _run(frame: ManageFrame, *, candles=()) -> ManageTickPlan:
    return run_manage_tick(
        frame,
        candles=candles,
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
    )


def test_kill_exit_resolves_to_a_flatten_directive() -> None:
    # Guard set (not breached) so EXCHANGE_DEGRADED (P0) does not preempt the P1 kill.
    plan = _run(_frame(_position(), kill_exit_required=True))

    assert plan.decision.situation is Situation.KILL_EXIT_REQUIRED
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert plan.decision.required_downstream_route is DownstreamRoute.RISK_REDUCE
    assert isinstance(plan.directive, FlattenDirective)
    assert plan.directive.supersede.full_close is True
    assert plan.reason == "accepted"
    assert plan.add_lane_deferred is False
    (entry,) = plan.journal_entries
    assert entry.situation == Situation.KILL_EXIT_REQUIRED.value
    assert entry.action == ManageAction.FULL_EXIT.value
    assert entry.reason == "accepted"


def test_structural_invalidation_resolves_to_a_flatten_directive() -> None:
    # mark 97 breaches invalidation 98 (LONG) but stays above the liquidation guard 90.
    position = _position(invalidation_price=98.0, liquidation_guard_price=90.0)
    plan = _run(_frame(position, mark_price=97.0))

    assert plan.decision.situation is Situation.STRUCTURAL_INVALIDATION
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert isinstance(plan.directive, FlattenDirective)


def test_protection_debt_resolves_to_a_rearm_directive() -> None:
    # protected 0.5 < open 1.0, no other fact -> PROTECTION_DEBT (P0) -> REARM.
    plan = _run(_frame(_position(current_stop=95.0), protected_quantity=0.5))

    assert plan.decision.situation is Situation.PROTECTION_DEBT
    assert plan.decision.action is ManageAction.REARM_PROTECTION
    assert isinstance(plan.directive, RearmDirective)
    # The recorded protective stop is re-armed verbatim (protection-debt recovery).
    assert plan.directive.approval.stop_price == pytest.approx(95.0)
    assert plan.reason == "accepted"


def test_tp1_reached_resolves_to_a_partial_reduce_with_the_scaleout_fraction() -> None:
    # mark 106 >= tp1 105 (LONG); protected == open so no protection debt preempts.
    position = _position(open_quantity=1.0, take_profit_1=105.0)
    plan = _run(_frame(position, mark_price=106.0))

    assert plan.decision.situation is Situation.TP1_REACHED
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    # A neutral conviction takes the config base scale-out fraction and folds it into the plan.
    assert plan.decision.proposed_geometry is not None
    assert plan.decision.proposed_geometry.exit_fraction == pytest.approx(
        _CONFIG.tp1_scaleout_base
    )
    assert isinstance(plan.directive, ReduceDirective)
    assert plan.directive.approval.quantity == pytest.approx(
        _CONFIG.tp1_scaleout_base * 1.0
    )
    assert plan.directive.supersede.residual_quantity == pytest.approx(
        1.0 - _CONFIG.tp1_scaleout_base
    )
    assert plan.reason == "accepted"


def test_no_material_change_resolves_to_a_hold_journal_only() -> None:
    # Guard present + not breached, no invalidation/tp1/debt/expiry -> NO_MATERIAL_CHANGE -> HOLD.
    plan = _run(_frame(_position()))

    assert plan.decision.situation is Situation.NO_MATERIAL_CHANGE
    assert plan.decision.action is ManageAction.HOLD
    assert plan.decision.required_downstream_route is DownstreamRoute.NONE
    assert plan.directive is None
    assert plan.reason == REASON_HOLD
    assert plan.add_lane_deferred is False
    (entry,) = plan.journal_entries
    assert entry.reason == REASON_HOLD


def _run_with_r(favorable_r, max_favorable_r):
    return run_manage_tick(
        _frame(_position()),
        candles=(),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
    )


def test_favorable_r_drives_the_lifecycle_out_of_the_degenerate_proof() -> None:
    # 42i-a: real favorable-R now feeds the lifecycle. No R data (the pre-42i-a None-fixed input)
    # pins an open position at the pre-proof PROOF; a sub-proof favorable_r stays PROOF; a proven
    # favorable_r (>= proof_r 0.5) with the trend unconfirmed reduces to EXHAUSTION — a state
    # UNREACHABLE from the old None input, so it proves the value is really wired.
    from auto_trade.manage.lifecycle import LifecycleState

    assert _run(_frame(_position())).decision.lifecycle_after is LifecycleState.PROOF
    assert _run_with_r(0.2, 0.3).decision.lifecycle_after is LifecycleState.PROOF
    assert _run_with_r(0.7, 0.9).decision.lifecycle_after is LifecycleState.EXHAUSTION


def test_exchange_degraded_missing_guard_rearms_when_a_stop_source_exists() -> None:
    # No liquidation guard on an open position -> EXCHANGE_DEGRADED (P0) -> PROTECT_OR_EXIT;
    # a recorded stop exists, so it re-arms rather than flattening.
    position = _position(current_stop=95.0, liquidation_guard_price=None)
    plan = _run(_frame(position))

    assert plan.decision.situation is Situation.EXCHANGE_DEGRADED_WITH_POSITION
    assert plan.decision.action is ManageAction.PROTECT_OR_EXIT
    assert isinstance(plan.directive, RearmDirective)


def test_exchange_degraded_without_a_stop_source_flattens() -> None:
    # No guard AND no stop source -> PROTECT_OR_EXIT cannot arm protection -> flatten.
    position = _position(current_stop=None, liquidation_guard_price=None)
    plan = _run(_frame(position))

    assert plan.decision.situation is Situation.EXCHANGE_DEGRADED_WITH_POSITION
    assert isinstance(plan.directive, FlattenDirective)
    assert plan.reason == "accepted"


def test_unclosed_bar_fails_closed() -> None:
    # A candle whose close_time follows the frame observation instant is a lookahead-class error.
    unclosed = CandleBar(
        open_time=NOW,
        close_time=NOW + timedelta(minutes=3),
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.5,
        volume=5.0,
    )
    with pytest.raises(ValueError, match="closed bars"):
        _run(_frame(_position(), kill_exit_required=True), candles=(unclosed,))


def test_closed_bar_at_the_observation_instant_is_accepted() -> None:
    # Boundary: close_time == observed_at is closed (<=), so it does not raise.
    closed = CandleBar(
        open_time=NOW - timedelta(minutes=3),
        close_time=NOW,
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.5,
        volume=5.0,
    )
    plan = _run(_frame(_position(), kill_exit_required=True), candles=(closed,))
    assert plan.decision.action is ManageAction.FULL_EXIT


def test_risk_increasing_add_route_is_a_typed_deferred_journal_skip() -> None:
    # No hard fact resolves to ADD, so the deferred branch is exercised directly with a
    # synthetic RISK_INCREASE decision: it journals a typed skip and builds no intent (42i).
    decision = ManageDecision(
        decision_id="manage-add-1",
        position_id="pos-1",
        frame_id="frame-1",
        position_version=3,
        situation=Situation.SECONDARY_SIGNAL_SUPPORTS,
        action=ManageAction.ADD_PARTIAL,
        priority=Priority.P5_PLANNED_ADD,
        evidence_refs=("frame:frame-1",),
        suppressed_situations=(),
        required_downstream_route=DownstreamRoute.RISK_INCREASE,
    )
    directive, reason, add_deferred = _assemble_directive(
        decision, _frame(_position()), now=NOW, directive_ttl_sec=_TTL
    )

    assert directive is None
    assert reason == REASON_ADD_LANE_DEFERRED
    assert add_deferred is True
