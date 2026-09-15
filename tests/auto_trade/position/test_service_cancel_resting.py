"""42j-b service wiring: SCALE_IN_INVALIDATED companion CANCEL_RESTING + 42j-a partial∩BE residual graft.

Drives ``run_manage_tick`` (the pure service) directly:

  * a thesis-invalidation tick (SCENARIO_EXPIRED) with an unconsumed planned add rung fires
    SCALE_IN_INVALIDATED (always suppressed by its trigger) and, when the position is NOT fully
    flattened, assembles the companion :class:`CancelRestingDirective` on ``plan.cancel_resting``;
  * a full-flatten tick suppresses SCALE_IN_INVALIDATED but assembles NO companion (the scenario reap
    retires the rung — no double processing);
  * no planned rung / no trigger fact → no SCALE_IN, no companion (byte-identical old path);
  * a declared-target PARTIAL∩BE tick rides the entry-price breakeven stop on the
    ReduceDirective's ``residual_stop_price``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.structure.models import LevelBook, LevelBookQuality
from auto_trade.position.adds import PlannedAddLeg
from auto_trade.position.conviction import Conviction
from auto_trade.position.intent import CancelRestingDirective, FlattenDirective, ReduceDirective
from auto_trade.position.models import ManageAction, Situation
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.market_data.models import MarketRegime
from auto_trade.position.service import (
    REASON_CANCEL_RESTING_ASSEMBLED,
    more_protective_stop,
    run_manage_tick,
)
from auto_trade.strategies.models import Side
from tests.auto_trade.position.test_service import _management_charter

import pytest

NOW = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)
_NEUTRAL = Conviction(delta=0.0, n_groups=0)
_ALIVE = Conviction(delta=0.1, n_groups=1)  # n_groups>0 + delta>=0 -> permits the conviction soften (now the TIGHTEN_STOP trail-and-hold, with favorable_r>0)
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


def _frame(
    *,
    mark: float = 100.0,
    current_stop: float = 95.0,
    tp1: float | None = None,
    expiry: datetime | None = None,
    charter=None,
) -> ManageFrame:
    position = PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=2.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
        current_stop=current_stop,
        liquidation_guard_price=90.0,  # set + not breached -> no P0 EXCHANGE_DEGRADED
        take_profit_1=tp1,
        scenario_expiry=expiry,
        charter=charter,
    )
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark,
        kill_exit_required=False,
        protected_quantity=position.open_quantity,
        position=position,
    )


_RUNG = PlannedAddLeg(leg_id="add-leg-2", band=(95.0, 99.0))  # a LONG pullback rung below entry


def _run(frame, **kwargs):
    base = dict(
        candles=(),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
    )
    base.update(kwargs)
    return run_manage_tick(frame, **base)


# =========================== companion CANCEL_RESTING =========================


def test_scenario_expired_with_rung_and_conviction_assembles_companion_cancel_resting():
    # TRAIL-AND-HOLD (대표님 2026-07-20): a WINNING (favorable_r>0) expired scenario with live
    # conviction softens to the TIGHTEN_STOP trail — the position is NOT flattened — so an unconsumed
    # rung fires SCALE_IN_INVALIDATED (suppressed) and the companion retires the rung. (The level book
    # is UNUSABLE here so the trail self-abstains to a no_stop_candidate skip; the companion still fires
    # off the non-flatten TIGHTEN elect.)
    frame = _frame(expiry=NOW - timedelta(minutes=1))
    plan = _run(frame, conviction=_ALIVE, planned_add_leg=_RUNG, favorable_r=0.5)
    assert plan.decision.situation is Situation.SCENARIO_EXPIRED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP  # trail-and-hold, not a full flatten
    assert Situation.SCALE_IN_INVALIDATED in plan.decision.suppressed_situations
    assert plan.directive is None  # UNUSABLE book -> trail abstains (no_stop_candidate), never flattens
    assert isinstance(plan.cancel_resting, CancelRestingDirective)
    assert plan.cancel_resting.planned_add_leg_id == "add-leg-2"
    assert plan.cancel_resting.scenario_id == "scenario-1"
    # A companion journal line names the retirement.
    reasons = {e.reason for e in plan.journal_entries}
    assert REASON_CANCEL_RESTING_ASSEMBLED in reasons
    actions = {e.action for e in plan.journal_entries}
    assert ManageAction.CANCEL_RESTING.value in actions


def test_full_flatten_tick_suppresses_scale_in_and_assembles_no_companion():
    # No conviction -> SCENARIO_EXPIRED stays FULL_EXIT (flatten). SCALE_IN_INVALIDATED is suppressed
    # but NO companion is produced — the scenario reap retires the rung (item 4b: no double processing).
    frame = _frame(expiry=NOW - timedelta(minutes=1))
    plan = _run(frame, conviction=_NEUTRAL, planned_add_leg=_RUNG)
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert Situation.SCALE_IN_INVALIDATED in plan.decision.suppressed_situations
    assert isinstance(plan.directive, FlattenDirective)
    assert plan.cancel_resting is None


def test_no_planned_rung_never_fires_scale_in_or_companion():
    frame = _frame(expiry=NOW - timedelta(minutes=1))
    plan = _run(frame, conviction=_ALIVE, planned_add_leg=None)
    assert Situation.SCALE_IN_INVALIDATED not in plan.decision.suppressed_situations
    assert plan.decision.situation is not Situation.SCALE_IN_INVALIDATED
    assert plan.cancel_resting is None


def test_no_trigger_fact_never_fires_scale_in_even_with_a_rung():
    # A rung present but the thesis intact (only the P4 TP1_REACHED touch, no P1/P2 trigger) -> no
    # SCALE_IN, no companion. The rung is only retired on invalidation.
    frame = _frame(mark=106.0, tp1=104.0)  # TP1 reached, no expiry/invalidation
    plan = _run(frame, planned_add_leg=_RUNG)
    assert Situation.SCALE_IN_INVALIDATED not in plan.decision.suppressed_situations
    assert plan.cancel_resting is None


def test_transient_p2_adverse_does_not_retire_the_rung_intended_asymmetry():
    # Intended asymmetry (grok REFUTE batch-2 S2-2): a TRANSIENT P2 (ADVERSE_LIQUIDITY_SHIFT — a flow
    # deterioration, NOT a thesis death) must NOT permanently retire the planned rung. It is not in
    # _SCALE_IN_INVALIDATION_TRIGGERS, so SCALE_IN does not fire and no companion is produced — the rung
    # is merely paused (add production is blocked by the <=P2 gate), reversible, never destroyed.
    from auto_trade.position.flow_facts import FlowReads

    frame = _frame()
    plan = _run(
        frame,
        planned_add_leg=_RUNG,
        flow_reads=FlowReads(
            oi_delta_z=-3.0,
            price_change_frac=-0.01,
            taker_ratio_run_signed=-4,
            taker_ratio_z=-2.0,
        ),
    )
    assert plan.decision.situation is Situation.ADVERSE_LIQUIDITY_SHIFT  # a partial trim fired
    assert Situation.SCALE_IN_INVALIDATED not in plan.decision.suppressed_situations
    assert plan.cancel_resting is None  # the rung is NOT retired on a transient flow wobble


def test_companion_cancel_resting_never_accompanies_an_add_intent():
    # Structural guarantee (ManageTickPlan __post_init__): a compromised thesis blocks add production,
    # so cancel_resting and add_intent are mutually exclusive — assert the invalidation tick has no add.
    frame = _frame(expiry=NOW - timedelta(minutes=1))
    plan = _run(frame, conviction=_ALIVE, planned_add_leg=_RUNG, favorable_r=0.5)
    assert plan.cancel_resting is not None
    assert plan.add_intent is None
    assert plan.add_lane_deferred is False


# ======================== PARTIAL∩BE residual graft (42j-a) ===================


def test_a_partial_grafts_the_breakeven_residual_stop():
    # The declared target elects the partial; a pre-target regime warning may only tighten.
    # BREAKEVEN_EARNED (favorable_r >= be_earn_r, stop below entry) co-fires and is suppressed by risk
    # rank. The reduce directive carries the net-BE stop as its residual_stop_price so the app raises
    # the residual to breakeven this tick.
    frame = _frame(
        mark=105.0,
        current_stop=95.0,
        charter=_management_charter(target_price=105.0),
    )
    plan = _run(
        frame,
        favorable_r=1.5,      # >= be_earn_r 1.0 -> BREAKEVEN_EARNED
        max_favorable_r=1.5,  # giveback 0 -> not EXHAUSTION
        bars_held=5,          # >= min_bars_before_breakeven 3
        current_regime=MarketRegime.RANGE,
        birth_regime=MarketRegime.TREND,
    )
    assert plan.decision.situation is Situation.TARGET_ZONE_REACHED
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    assert Situation.BREAKEVEN_EARNED in plan.decision.suppressed_situations
    assert isinstance(plan.directive, ReduceDirective)
    # net-BE = entry 100 x (1+f)/(1-f), f = one-way cost (#3 + FEE-1 exact form).
    assert plan.directive.residual_stop_price == pytest.approx(100.1000500250125, abs=1e-9)


def test_a_partial_without_breakeven_has_no_residual_graft():
    # A partial without a co-firing BREAKEVEN_EARNED (favorable_r not supplied) leaves
    # residual_stop_price None — the pre-carve-out behavior (the app re-arms the recorded stop only).
    frame = _frame(
        mark=105.0,
        current_stop=95.0,
        charter=_management_charter(target_price=105.0),
    )
    plan = _run(
        frame,
        current_regime=MarketRegime.RANGE,
        birth_regime=MarketRegime.TREND,
    )
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    assert isinstance(plan.directive, ReduceDirective)
    assert plan.directive.residual_stop_price is None


# =============== more_protective_stop (the graft's no-retreat core) ==========


@pytest.mark.parametrize(
    ("side", "recorded", "graft", "expected"),
    (
        # LONG: the more-protective (higher) stop wins — the graft can only RAISE, never lower.
        (Side.LONG, 95.0, 100.0, 100.0),  # BE (100) tighter than recorded (95) -> ratchet up
        (Side.LONG, 100.0, 95.0, 100.0),  # recorded (100) already tighter -> graft cannot loosen it
        (Side.LONG, None, 100.0, 100.0),  # no recorded stop -> arm the graft
        (Side.LONG, 95.0, None, 95.0),    # no graft -> pre-carve-out behavior (recorded only)
        (Side.LONG, None, None, None),
        # SHORT: the more-protective (lower) stop wins — the graft can only LOWER, never raise.
        (Side.SHORT, 105.0, 100.0, 100.0),
        (Side.SHORT, 100.0, 105.0, 100.0),
        (Side.SHORT, None, 100.0, 100.0),
        (Side.SHORT, 105.0, None, 105.0),
    ),
)
def test_more_protective_stop_never_retreats(side, recorded, graft, expected):
    assert more_protective_stop(side, recorded, graft) == expected
