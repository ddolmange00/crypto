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

from auto_trade.structure.models import LevelBook, LevelBookQuality
from auto_trade.position.conviction import Conviction
from auto_trade.position.intent import (
    FlattenDirective,
    ReduceDirective,
    RearmDirective,
)
from auto_trade.position.models import (
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    Priority,
    Situation,
)
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import (
    ADD_DEFER_CELL_KEY_SIDE_MISMATCH,
    ADD_DEFER_NO_ADD_BAND,
    ADD_DEFER_NO_CELL_KEY,
    ADD_DEFER_NO_PERMISSION,
    ADD_DEFER_NO_QUANTITY,
    REASON_ADD_INTENT_ASSEMBLED,
    REASON_ADD_LANE_DEFERRED,
    REASON_HOLD,
    ManageTickPlan,
    add_lane_deferred_reason,
    _assemble_add_intent,
    _assemble_directive,
    _regime_alignment,
    _runner_slack_mult,
    run_manage_tick,
)
from auto_trade.market_data.models import CandleBar, MarketRegime
from auto_trade.strategies.models import Side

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
    charter=None,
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
        charter=charter,
    )


def _management_charter(
    *, second_entry="NONE", target_price=None, exit_frac=0.5, breakeven_min_r=1.0
):
    """Explicit S1-prime charter for tests exercising target or second-entry authority."""
    from auto_trade.position.charter import CharterBook, resolve_management_charter
    from auto_trade.setup.models import (
        ExitStyle,
        ManagementCharterSpec,
        PriceBand,
        TargetSpec,
        ThesisKind,
    )

    target = None if target_price is None else TargetSpec(
        "tp1", "fixture-target", PriceBand(target_price, target_price, target_price), exit_frac
    )
    spec = ManagementCharterSpec(
        ThesisKind.CONTINUATION,
        ExitStyle.SWING,
        1.0,
        2,
        (1.0, 0.5),
        "3m",
        2.5,
        14,
        "trend",
        14_400,
        second_entry=second_entry,
        breakeven_min_r=breakeven_min_r,
        tp1_target=target,
        runner_policy="structure_trail",
    )
    charter = resolve_management_charter(
        spec,
        CharterBook(0.5, 0.5, 1.0, 3, 0.5, 1.0 / 0.33, 0.001, 180),
        entry_price=100.0,
        stop_distance=5.0,
        invalidation_boundary=95.0,
    )
    assert charter is not None
    return charter


def _frame(
    position: PositionSnapshot,
    *,
    mark_price: float = 100.0,
    kill_exit_required: bool = False,
    kill_exit_manual_origin: bool | None = None,
    protected_quantity=None,
) -> ManageFrame:
    # Slice-9 (S2): a kill_exit flatten defaults to MANUAL origin (the default flatten allowlist is
    # {``manual:``}), so an unspecified manual-origin mirrors kill_exit_required — the realistic case
    # every pre-Slice-9 kill_exit test intended. A test exercising a metric-origin flatten (yields to
    # degraded) passes ``kill_exit_manual_origin=False`` explicitly.
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark_price,
        kill_exit_required=kill_exit_required,
        kill_exit_manual_origin=(
            kill_exit_required if kill_exit_manual_origin is None else kill_exit_manual_origin
        ),
        protected_quantity=(
            position.open_quantity if protected_quantity is None else protected_quantity
        ),
        position=position,
    )


def _run(
    frame: ManageFrame,
    *,
    candles=(),
    current_regime=None,
    birth_regime=None,
) -> ManageTickPlan:
    return run_manage_tick(
        frame,
        candles=candles,
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        current_regime=current_regime,
        birth_regime=birth_regime,
        has_unknown_orders=False,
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


def test_a_lone_tp1_touch_is_a_p4_hold_observation() -> None:
    # S3 (2026-07-27, 설계 SSOT §8): the legacy price-touch partial is DEMOTED to a P4 HOLD zone-fact.
    # mark 106 >= tp1 105 (LONG); protected == open so no protection debt preempts — and the tick now
    # produces NO directive at all: the touch merely opens judgment.
    position = _position(open_quantity=1.0, take_profit_1=105.0)
    plan = _run(_frame(position, mark_price=106.0))

    assert plan.decision.situation is Situation.TP1_REACHED
    assert plan.decision.action is ManageAction.HOLD
    assert plan.decision.priority is Priority.P4_HOLD
    assert plan.decision.required_downstream_route is DownstreamRoute.NONE
    assert plan.directive is None
    assert plan.reason == REASON_HOLD


def test_a_partial_exit_carries_the_scaleout_fraction_and_balances_the_residual() -> None:
    # The partial MACHINE (fraction -> reduce quantity + residual supersede) is unchanged by the S3
    # demotion; the declared target is now the authoritative quantity-partial driver.
    position = _position(
        open_quantity=1.0,
        charter=_management_charter(target_price=105.0, exit_frac=_CONFIG.tp1_scaleout_base),
    )
    plan = _run(
        _frame(position, mark_price=106.0),
        current_regime=MarketRegime.RANGE,
        birth_regime=MarketRegime.TREND,
    )

    assert plan.decision.situation is Situation.TARGET_ZONE_REACHED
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
        has_unknown_orders=False,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
    )


def test_favorable_r_drives_the_lifecycle_out_of_the_degenerate_proof() -> None:
    # 42i-a: real favorable-R now feeds the lifecycle. No R data (the pre-42i-a None-fixed input)
    # pins an open position at the pre-proof PROOF; a sub-proof favorable_r stays PROOF; a proven
    # favorable_r (>= proof_r 0.5) with the trend unconfirmed reduces to EXHAUSTION — a state
    # UNREACHABLE from the old None input, so it proves the value is really wired.
    from auto_trade.position.lifecycle import LifecycleState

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


def _add_decision(*, geometry=None) -> ManageDecision:
    return ManageDecision(
        decision_id="manage-add-1",
        position_id="pos-1",
        frame_id="frame-1",
        position_version=3,
        situation=Situation.PLANNED_LADDER_READY,
        action=ManageAction.ADD_PARTIAL,
        priority=Priority.P5_PLANNED_ADD,
        evidence_refs=("frame:frame-1",),
        suppressed_situations=(),
        required_downstream_route=DownstreamRoute.RISK_INCREASE,
        proposed_geometry=geometry,
        idempotency_key="mng-addkey",
    )


def _ladder_bar():
    # A LONG dip-hold-resume bar inside the rung band (90, 95), closed at the observation instant.
    return CandleBar(
        open_time=NOW - timedelta(minutes=3),
        close_time=NOW,
        open=92.0,
        high=95.5,
        low=90.5,
        close=94.0,
        volume=5.0,
    )


def test_planned_ladder_resolves_and_assembles_a_quantity_free_add_intent() -> None:
    # A LONG position pulled back into the planned rung (mark 94 in [90, 95]) with a dip-hold-resume
    # bar and NO other fact -> PLANNED_LADDER_READY (P5) resolves to ADD_PARTIAL and the intent
    # assembles (07 submission is 42i-g).
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.setup.edge import CellKey

    position = _position(current_stop=85.0, liquidation_guard_price=80.0,
                         charter=_management_charter(second_entry="BOTH"))
    plan = run_manage_tick(
        _frame(position, mark_price=94.0),
        candles=(_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing"),
        # A present (non-adverse) dynamic read so the fail-CLOSED composite gate permits: a live RANGE
        # regime contributes a neutral 0.0 (>= the 0.0 floor). Without ANY dynamic read the gate would
        # now fail-close (판단 불가면 add 안 함) — proven separately below.
        current_regime=MarketRegime.RANGE,
    )
    assert plan.decision.situation is Situation.PLANNED_LADDER_READY
    assert plan.decision.action is ManageAction.ADD_PARTIAL
    assert plan.decision.required_downstream_route is DownstreamRoute.RISK_INCREASE
    assert plan.directive is None
    assert plan.add_lane_deferred is False
    assert plan.add_intent is not None
    assert plan.add_intent.planned_add_leg_id == "ladder-rung-1"
    assert plan.add_intent.leg_id == "leg-1"  # the physical parent leg (judgment 2)
    assert plan.add_intent.add_band == (90.0, 95.0)
    assert plan.reason == REASON_ADD_INTENT_ASSEMBLED


def test_adverse_dynamic_composite_blocks_the_ladder_in_the_service() -> None:
    # 대표님 2026-07-21: the ladder rung is structurally valid (mark in band + dip-hold-resume) but a
    # NET-ADVERSE the-moment composite — a bearish conviction AND a TRANSITION regime for a LONG —
    # blocks the add end-to-end through run_manage_tick (proves the composite is wired, not dead).
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.setup.edge import CellKey

    position = _position(current_stop=85.0, liquidation_guard_price=80.0,
                         charter=_management_charter(second_entry="BOTH"))
    plan = run_manage_tick(
        _frame(position, mark_price=94.0),
        candles=(_ladder_bar(),),
        level_book=_level_book(),
        conviction=Conviction(delta=-0.8, n_groups=3),  # strong against-thesis read
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing"),
        current_regime=MarketRegime.TRANSITION,  # regime rotating -> adverse continuation context
    )
    assert plan.decision.situation is not Situation.PLANNED_LADDER_READY
    assert plan.decision.action is not ManageAction.ADD_PARTIAL
    assert plan.add_intent is None


def test_unevaluable_dynamic_composite_fail_closes_the_ladder_in_the_service() -> None:
    # 대표님 2026-07-21 fail-CLOSED end-to-end: a structurally valid ladder rung but NO evaluable
    # dynamic read at all — a neutral conviction (n_groups == 0 -> dropped), no regime (UNKNOWN/None
    # -> dropped), no macro context -> the composite is None -> the add ABSTAINS (판단 불가면 add
    # 안 함). This proves the gate is fail-closed at the service boundary, not merely a unit default.
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.setup.edge import CellKey

    position = _position(current_stop=85.0, liquidation_guard_price=80.0,
                         charter=_management_charter(second_entry="BOTH"))
    plan = run_manage_tick(
        _frame(position, mark_price=94.0),
        candles=(_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,  # n_groups == 0 -> no conviction read
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing"),
        # current_regime omitted (None/UNKNOWN -> regime dropped) and no macro_context -> all reads absent.
    )
    assert plan.decision.situation is not Situation.PLANNED_LADDER_READY
    assert plan.decision.action is not ManageAction.ADD_PARTIAL
    assert Situation.PLANNED_LADDER_READY not in plan.decision.suppressed_situations
    assert plan.add_intent is None


def test_regime_alignment_boosts_only_thesis_aligned_trend() -> None:
    # grok+quant S3: TREND is direction-agnostic, so its continuation boost is gated on the
    # side-normalized thesis momentum. Aligned momentum (> 0) -> +1; a trend running AGAINST the
    # position (momentum < 0) or an unknown direction (momentum None) -> 0 (no unearned boost), never
    # the old unconditional +1. TRANSITION stays adverse (-1), RANGE neutral (0), UNKNOWN -> None.
    assert _regime_alignment(MarketRegime.TREND, 0.8) == 1.0
    assert _regime_alignment(MarketRegime.TREND, -0.8) == 0.0  # counter-trend: no favor
    assert _regime_alignment(MarketRegime.TREND, 0.0) == 0.0  # flat: no favor
    assert _regime_alignment(MarketRegime.TREND, None) == 0.0  # direction unknown: no favor
    assert _regime_alignment(MarketRegime.TRANSITION, 0.8) == -1.0  # breaking down: adverse
    assert _regime_alignment(MarketRegime.RANGE, 0.8) == 0.0  # not trending: neutral
    assert _regime_alignment(MarketRegime.UNKNOWN, 0.8) is None  # uncomputable: dropped
    assert _regime_alignment(None, 0.8) is None


def test_planned_ladder_without_cell_key_defers_the_intent() -> None:
    from auto_trade.position.adds import PlannedAddLeg

    position = _position(current_stop=85.0, liquidation_guard_price=80.0,
                         charter=_management_charter(second_entry="BOTH"))
    plan = run_manage_tick(
        _frame(position, mark_price=94.0),
        candles=(_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0)),
        cell_key=None,  # no cell_key -> the intent cannot assemble yet
        current_regime=MarketRegime.TREND,
    )
    assert plan.decision.action is ManageAction.ADD_PARTIAL
    assert plan.add_intent is None
    assert plan.add_lane_deferred is True
    # M2-4: the deferral names its CAUSE — this fixture withholds the learning cell key.
    assert plan.reason == add_lane_deferred_reason(ADD_DEFER_NO_CELL_KEY)


def test_disqualifier_tick_produces_no_add_fact_at_all() -> None:
    # grok S1-2: a THESIS_DISQUALIFIER_FIRED (P1, produced by classify_disqualifier_situations, NOT
    # classify_hard_situations) must suppress ADD PRODUCTION — not merely lattice-suppress execution.
    # Even with a valid ladder setup, no PLANNED_LADDER_READY is produced (absent from the elected
    # situation AND from suppressed_situations), so the journal/attribution never shows an add beside
    # a dead thesis.
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.setup.edge import CellKey

    position = _position(current_stop=85.0, liquidation_guard_price=80.0,
                         charter=_management_charter(second_entry="BOTH"))
    plan = run_manage_tick(
        _frame(position, mark_price=94.0),
        candles=(_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing"),
        # A firing disqualifier: born RANGE, now definitively TREND -> range_regime_ended (P1).
        declared_disqualifiers=("range_regime_ended",),
        current_regime=MarketRegime.TREND,
        birth_regime=MarketRegime.RANGE,
        bars_held=10,
    )
    assert plan.decision.situation is Situation.THESIS_DISQUALIFIER_FIRED
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert Situation.PLANNED_LADDER_READY not in plan.decision.suppressed_situations
    assert plan.add_intent is None


def test_augmentation_add_assembles_beside_a_tighten_directive() -> None:
    # 42i-g augmentation lane (PYRAMID격자 = ADD 증강 레인): a P5 add fact fires (suppressed) while a
    # profit-protect fact ELECTS a TIGHTEN_STOP — the plan carries BOTH the protective TIGHTEN
    # directive AND the assembled ADD intent (Turtle: raise stop + add on one tick), with a distinct
    # journal line for each. This is the gate the lead fixed: the ADD is decoupled from the lattice
    # election (it no longer needs ADD_PARTIAL to be the elected action).
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.setup.edge import CellKey

    position = _position(current_stop=85.0, liquidation_guard_price=80.0,
                         charter=_management_charter(second_entry="BOTH"))
    plan = run_manage_tick(
        _frame(position, mark_price=94.0),
        candles=(_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        # A proven-runner payoff read -> BREAKEVEN_EARNED (P3, TIGHTEN_STOP) ELECTS and suppresses the
        # co-firing P5 ladder. The elected action being TIGHTEN_STOP (not ADD_PARTIAL) is exactly the
        # case the augmentation gate now covers — the ADD is decoupled from the lattice election.
        favorable_r=1.2,
        max_favorable_r=1.4,
        momentum_value=1.0,
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing"),
        current_regime=MarketRegime.RANGE,  # a present (neutral) dynamic read so the gate permits
    )
    # The elected lattice decision is the protective TIGHTEN (unchanged by the augmentation).
    assert plan.decision.situation is Situation.BREAKEVEN_EARNED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    # The P5 ladder remains visible as a suppressed lattice candidate while the benign P3 tighten
    # wins; the separate augmentation lane may therefore assemble it.
    assert Situation.PLANNED_LADDER_READY in plan.decision.suppressed_situations
    # The augmentation ADD is assembled BESIDE the protective (TIGHTEN) decision — the plan carries
    # the add intent even though the elected action was NOT ADD_PARTIAL.
    assert plan.add_intent is not None
    assert plan.add_intent.planned_add_leg_id == "ladder-rung-1"
    assert plan.add_intent.add_band == (90.0, 95.0)
    # Two journal lines: the protective TIGHTEN + the augmentation ADD (both observable).
    situations = {entry.situation for entry in plan.journal_entries}
    assert situations == {"breakeven_earned", "planned_ladder_ready"}
    add_journal = next(e for e in plan.journal_entries if e.situation == "planned_ladder_ready")
    assert add_journal.action == "add_partial"
    assert add_journal.route == "risk_increase"


def test_partial_exit_elect_never_assembles_an_augmentation_add() -> None:
    # The augmentation gate is HOLD / TIGHTEN_STOP only: a PARTIAL_EXIT / reduce elect never carries an
    # ADD (a risk increase beside a risk reduction is forbidden). A P2 adverse-flow fact blocks the
    # P5 ladder at fact production, so the ladder is not retained as a misleading suppressed fact.
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.position.flow_facts import FlowReads
    from auto_trade.setup.edge import CellKey

    position = _position(current_stop=85.0, liquidation_guard_price=80.0,
                         charter=_management_charter(second_entry="BOTH"))
    plan = run_manage_tick(
        _frame(position, mark_price=94.0),
        candles=(_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        current_regime=MarketRegime.TREND,
        momentum_value=1.0,
        flow_reads=FlowReads(
            oi_delta_z=-3.0,
            price_change_frac=-0.01,
            taker_ratio_run_signed=-4,
            taker_ratio_z=-2.0,
        ),
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="range", side=Side.LONG, style="swing"),
    )
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    assert Situation.PLANNED_LADDER_READY not in plan.decision.suppressed_situations
    assert plan.add_intent is None  # no ADD beside a reduce


def test_unknown_orders_reduce_lifecycle_to_reconcile_and_block_the_add() -> None:
    # 42i-f: a real has_unknown_orders read reduces the lifecycle to UNKNOWN_RECONCILE and the P5 add
    # abstains (Goal §4.3-4) even with a valid ladder setup.
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.position.lifecycle import LifecycleState
    from auto_trade.setup.edge import CellKey

    position = _position(current_stop=85.0, liquidation_guard_price=80.0,
                         charter=_management_charter(second_entry="BOTH"))
    plan = run_manage_tick(
        _frame(position, mark_price=94.0),
        candles=(_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing"),
        has_unknown_orders=True,
    )
    assert plan.decision.lifecycle_after is LifecycleState.UNKNOWN_RECONCILE
    assert plan.decision.action is not ManageAction.ADD_PARTIAL
    assert plan.add_intent is None


def test_risk_increasing_add_without_cell_key_or_leg_is_a_typed_deferred_skip() -> None:
    # No cell_key + no planned leg -> the intent cannot assemble: a visible typed skip (never crash).
    from auto_trade.position.models import ProposedGeometry

    decision = _add_decision(geometry=ProposedGeometry(add_band=(90.0, 95.0)))
    intent, reason = _assemble_add_intent(
        decision,
        _frame(_position()),
        cell_key=None,
        planned_add_leg=None,
        now=NOW,
        directive_ttl_sec=_TTL,
    )
    assert intent is None
    # M2-4: cell_key is checked first, so THIS fixture's cause is the missing cell key; the sibling
    # test below pins the permission cause so the two can never collapse back into one bucket.
    assert reason == add_lane_deferred_reason(ADD_DEFER_NO_CELL_KEY)


def test_every_add_deferral_cause_gets_its_own_journal_reason() -> None:
    """M2-4: five structurally different refusals used to share ONE opaque string.

    Live consequence (manage journal, 2026-09-03): 366 ``add_lane_deferred_42i`` rows with no way to
    tell "no learning cell" from "no permission" from "no band" from "no quantity" — four causes with
    four different investigations. Each now names itself, and this test is the anti-collapse lock:
    every cause must be DISTINCT, and all must share the prefix so a prefix census keeps working.
    """
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.position.models import ProposedGeometry
    from auto_trade.setup.edge import CellKey

    band_geometry = ProposedGeometry(add_band=(90.0, 95.0))
    long_cell = CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing")
    short_cell = CellKey(strategy_id="strat-1", regime="trend", side=Side.SHORT, style="swing")
    planned = PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0))

    def _reason(**kwargs) -> str:
        _, reason = _assemble_add_intent(
            _add_decision(geometry=kwargs.pop("geometry", band_geometry)),
            _frame(_position()),
            now=NOW,
            directive_ttl_sec=_TTL,
            **kwargs,
        )
        return reason

    causes = {
        ADD_DEFER_NO_CELL_KEY: _reason(cell_key=None, planned_add_leg=planned),
        ADD_DEFER_NO_PERMISSION: _reason(cell_key=long_cell, planned_add_leg=None),
        ADD_DEFER_CELL_KEY_SIDE_MISMATCH: _reason(
            cell_key=short_cell, planned_add_leg=planned
        ),
        ADD_DEFER_NO_ADD_BAND: _reason(
            cell_key=long_cell, planned_add_leg=planned, geometry=None
        ),
        ADD_DEFER_NO_QUANTITY: _reason(
            cell_key=long_cell, planned_add_leg=planned, max_add_quantity=0.0
        ),
    }
    for cause, reason in causes.items():
        assert reason == f"{REASON_ADD_LANE_DEFERRED}:{cause}", cause
    assert len(set(causes.values())) == len(causes), "두 원인이 같은 문자열로 무너졌다"
    # The bare prefix is no longer produced by any path (the census is fully subtyped).
    assert REASON_ADD_LANE_DEFERRED not in set(causes.values())
    with pytest.raises(ValueError):
        add_lane_deferred_reason("  ")


def test_risk_increasing_add_assembles_intent_with_cell_key_and_planned_leg() -> None:
    # cell_key (matching side) + planned leg + add-band geometry -> the quantity-free intent assembles.
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.position.models import ProposedGeometry
    from auto_trade.setup.edge import CellKey

    decision = _add_decision(geometry=ProposedGeometry(add_band=(90.0, 95.0)))
    cell_key = CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing")
    planned = PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0))
    intent, reason = _assemble_add_intent(
        decision,
        _frame(_position()),
        cell_key=cell_key,
        planned_add_leg=planned,
        now=NOW,
        directive_ttl_sec=_TTL,
    )
    assert reason == REASON_ADD_INTENT_ASSEMBLED
    assert intent is not None
    # judgment 2: leg_id = the physical parent leg; planned_add_leg_id = the scenario rung id.
    assert intent.leg_id == "leg-1"
    assert intent.planned_add_leg_id == "ladder-rung-1"
    assert intent.add_band == (90.0, 95.0)


def test_add_intent_ttl_binds_to_evidence_watermark_not_wall_now() -> None:
    # Fix #12: the ADD intent TTL is measured from the frame's EVIDENCE watermark (observed_at =
    # coherent watermark), NOT wall ``now`` — so an intent assembled from an older-evidence frame
    # expires sooner (or is born expired) and the reaper drops it rather than firing a risk increase
    # on stale evidence.
    from dataclasses import replace

    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.position.models import ProposedGeometry
    from auto_trade.setup.edge import CellKey

    decision = _add_decision(geometry=ProposedGeometry(add_band=(90.0, 95.0)))
    cell_key = CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing")
    planned = PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0))
    evidence_at = NOW - timedelta(seconds=30)  # frame captured 30s before this wall tick
    frame = replace(_frame(_position()), observed_at=evidence_at)

    intent, reason = _assemble_add_intent(
        decision,
        frame,
        cell_key=cell_key,
        planned_add_leg=planned,
        now=NOW,  # wall clock strictly AFTER the evidence watermark
        directive_ttl_sec=_TTL,
    )

    assert reason == REASON_ADD_INTENT_ASSEMBLED
    assert intent is not None
    # Bound to the evidence watermark, not wall now: created_at == observed_at, expiry follows it.
    assert intent.created_at == evidence_at
    assert intent.expires_at == evidence_at + timedelta(seconds=_TTL)


# =================== 42j-c #1 — F3-stale tighten-geometry add suppression ===================


def _straddle_ladder_bar():
    # A LONG dip-hold-resume bar inside a rung band (99, 101) straddling entry (100), closed at NOW.
    return CandleBar(
        open_time=NOW - timedelta(minutes=3),
        close_time=NOW,
        open=99.5,
        high=101.2,
        low=99.2,
        close=100.6,
        volume=5.0,
    )


@pytest.mark.parametrize(
    ("side", "stop", "band", "invades"),
    (
        # LONG: the stop must clear the WHOLE band on the profit side (stop < band_low).
        (Side.LONG, 89.99, (90.0, 95.0), False),  # clears below the band -> no invasion
        (Side.LONG, 90.0, (90.0, 95.0), True),    # exactly at band_low -> invades (strict <, mirrors F3)
        (Side.LONG, 92.0, (90.0, 95.0), True),    # inside the band
        (Side.LONG, 100.0, (90.0, 95.0), True),   # above the band
        # SHORT: the stop must clear above the band (stop > band_high).
        (Side.SHORT, 95.01, (90.0, 95.0), False),
        (Side.SHORT, 95.0, (90.0, 95.0), True),   # exactly at band_high -> invades
        (Side.SHORT, 92.0, (90.0, 95.0), True),
        (Side.SHORT, 88.0, (90.0, 95.0), True),
    ),
)
def test_tighten_invades_add_band_mirrors_f3(side, stop, band, invades) -> None:
    # The pure geometry helper is the exact complement of 06 F3 (add_band_crosses_stop): a stop that
    # does NOT clear the whole band on the profit side invades. Strict boundary both sides.
    from auto_trade.position.service import _tighten_invades_add_band

    assert _tighten_invades_add_band(side, stop, band) is invades


def test_a_tighten_is_capped_below_the_rung_so_the_2nd_entry_survives() -> None:
    # 대표님 2026-07-22 재설계: 이전에는 BREAKEVEN 이 스톱을 진입가(100)로 올려 LADDER rung(99,101)을
    # 침범하면 2차 진입을 **포기**했다("structurally dead pair"). 대표님 설계는 정반대다 — 스톱을
    # 그냥 본절로 올리지 말고 "2차 가격 구간 밑으로만" 올려, 되돌림을 사려던 딥에서 자기 스톱에
    # 털리지 않게 하고 2차를 **살린다**. BE-to-entry 후보(100)는 rung 바닥(99)으로 제한되고, 2차
    # 진입은 억제되지 않는다. 계획이 죽으면(체결/취소/무효화) 본절·익절 관리가 정상 재개된다.
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.position.intent import TightenDirective
    from auto_trade.position.service import REASON_ADD_SUPPRESSED_BY_TIGHTEN_GEOMETRY
    from auto_trade.setup.edge import CellKey

    position = _position(
        current_stop=85.0,
        liquidation_guard_price=80.0,
        invalidation_price=96.0,
        charter=_management_charter(second_entry="BOTH", breakeven_min_r=0.05),
    )
    plan = run_manage_tick(
        _frame(position, mark_price=100.5),
        candles=(_straddle_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        favorable_r=0.1,
        max_favorable_r=0.3,
        momentum_value=1.0,
        bars_held=5,
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(99.0, 101.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing"),
        current_regime=MarketRegime.TREND,
    )
    assert plan.decision.situation is Situation.BREAKEVEN_EARNED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert isinstance(plan.directive, TightenDirective)
    # 스톱은 본절(100)이 아니라 무효화 경계(96)까지만 — rung 바닥(99)보다도 아래라, 되돌림 확정
    # 봉의 wick(실측 98.9)이 rung 바닥을 뚫어도 스톱에 안 걸린다. 무효화 아래로 가면 논지가 죽어
    # 스톱이 맞는 게 정답이다.
    assert plan.directive.approval.stop_price == pytest.approx(96.0)
    # 그리고 2차 진입은 **살아 있다**(이전 설계에서는 억제됐다).
    assert plan.add_intent is not None
    assert not any(
        e.reason == REASON_ADD_SUPPRESSED_BY_TIGHTEN_GEOMETRY
        for e in plan.journal_entries
    )


def test_augmentation_add_assembles_when_the_tighten_has_no_invading_stop() -> None:
    # 42j-c #1 non-invasion contrast: the existing stop is already at net BE, so the elected TIGHTEN
    # carries no new stop -> nothing invades the band -> the
    # augmentation ADD assembles normally. Isolates that the gate suppresses ONLY on an actual invading
    # stop, never on the mere presence of a TIGHTEN elect.
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.setup.edge import CellKey

    position = _position(
        current_stop=100.0,
        liquidation_guard_price=80.0,
        invalidation_price=96.0,
        charter=_management_charter(second_entry="BOTH", breakeven_min_r=0.05),
    )
    plan = run_manage_tick(
        _frame(position, mark_price=100.5),
        candles=(_straddle_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        favorable_r=0.1,
        max_favorable_r=0.3,
        momentum_value=1.0,
        # bars_held is irrelevant after S1-prime retired the elapsed-bar authorization.
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(99.0, 101.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="trend", side=Side.LONG, style="swing"),
        current_regime=MarketRegime.TREND,
    )
    assert plan.decision.situation is Situation.BREAKEVEN_EARNED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert plan.directive is None  # no improvable stop candidate this tick
    assert plan.add_intent is not None
    add_journal = next(e for e in plan.journal_entries if e.situation == "planned_ladder_ready")
    assert add_journal.reason == REASON_ADD_INTENT_ASSEMBLED


# =================== 42j-d — kill-combination cells (DEBT∩KILL / DEGRADED∩KILL) ===================


def test_protection_debt_and_kill_cofire_elects_the_flatten() -> None:
    # 42j-d #1 (carve-out, lead judgment): PROTECTION_DEBT (P0 REARM) co-fires KILL_EXIT_REQUIRED (P1
    # FULL_EXIT). The base lattice would elect DEBT (P0), but the service opts into the carve-out so the
    # KILL flatten wins — a flatten eliminates the debt in one action (no REARM-then-flatten churn +
    # protective-order churn). Result: FlattenDirective (full close, nothing to re-arm), DEBT suppressed.
    position = _position()  # guard 90 set + not breached -> no EXCHANGE_DEGRADED preempt
    plan = _run(_frame(position, kill_exit_required=True, protected_quantity=0.5))  # open 1.0 > 0.5 -> DEBT
    assert plan.decision.situation is Situation.KILL_EXIT_REQUIRED
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert Situation.PROTECTION_DEBT in plan.decision.suppressed_situations
    assert isinstance(plan.directive, FlattenDirective)
    assert plan.directive.supersede.full_close is True  # debt cleared by the flatten, no REARM


def test_exchange_degraded_and_kill_cofire_flattens_on_the_manual_kill() -> None:
    # G (대표님 2026-07-20 정책 전환 — kill-bypass = S0 기준): EXCHANGE_DEGRADED (P0 PROTECT_OR_EXIT)
    # co-fires KILL_EXIT_REQUIRED (an operator ``manual:`` flatten). The base lattice would elect
    # DEGRADED by band, but the service opts into ``manual_kill_overrides_degraded`` so the operator's
    # explicit unconditional-flatten command WINS even mid-degradation — degraded's conservative
    # protect-or-exit is only the right default for NON-kill situations. Result: FlattenDirective,
    # DEGRADED suppressed (pre-fix this rearmed on the degraded election instead of flattening).
    position = _position(liquidation_guard_price=None)  # missing guard -> EXCHANGE_DEGRADED (P0)
    plan = _run(_frame(position, kill_exit_required=True))
    assert plan.decision.situation is Situation.KILL_EXIT_REQUIRED
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert Situation.EXCHANGE_DEGRADED_WITH_POSITION in plan.decision.suppressed_situations
    assert isinstance(plan.directive, FlattenDirective)


def test_three_way_debt_degraded_kill_flattens_on_the_manual_kill() -> None:
    # 3-way DEBT∩DEGRADED∩KILL (G): the base election picks DEGRADED (P0 PROTECT_OR_EXIT rank 2 out-ranks
    # DEBT REARM rank 5), then the manual-kill carve-out re-elects the operator flatten. DEBT + DEGRADED
    # both suppressed; a single flatten clears the position (and its debt) unconditionally.
    position = _position(liquidation_guard_price=None)  # guard missing -> DEGRADED
    plan = _run(_frame(position, kill_exit_required=True, protected_quantity=0.5))  # open 1.0 > 0.5 -> DEBT
    assert plan.decision.situation is Situation.KILL_EXIT_REQUIRED
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert {Situation.PROTECTION_DEBT, Situation.EXCHANGE_DEGRADED_WITH_POSITION} <= set(
        plan.decision.suppressed_situations
    )


def test_metric_origin_kill_yields_to_degraded() -> None:
    # Slice-9 (S2): a NON-manual (metric-origin) kill_exit flatten — possible only when an operator
    # allowlists a metric prefix to flatten — must NOT out-rank EXCHANGE_DEGRADED. The carve-out is
    # gated on the flatten's MANUAL origin (frame threads it), so with manual_origin False the base
    # lattice keeps DEGRADED (conservative protect-or-exit mid-degradation); KILL is suppressed.
    position = _position(liquidation_guard_price=None)  # missing guard -> EXCHANGE_DEGRADED (P0)
    plan = _run(
        _frame(position, kill_exit_required=True, kill_exit_manual_origin=False)
    )
    assert plan.decision.situation is Situation.EXCHANGE_DEGRADED_WITH_POSITION
    assert plan.decision.action is ManageAction.PROTECT_OR_EXIT
    assert Situation.KILL_EXIT_REQUIRED in plan.decision.suppressed_situations


def _short_straddle_ladder_bar():
    # A SHORT dip-hold-resume (bearish) bar inside a rung band (99, 101) straddling entry (100).
    return CandleBar(
        open_time=NOW - timedelta(minutes=3),
        close_time=NOW,
        open=100.5,
        high=100.8,
        low=98.9,
        close=99.4,
        volume=5.0,
    )


def test_augmentation_add_suppressed_when_tighten_stop_invades_the_band_short() -> None:
    # 42j-c #1 SHORT e2e (grok rec 3): mirror of the LONG structural stop-cap contract.
    from auto_trade.position.adds import PlannedAddLeg
    from auto_trade.position.intent import TightenDirective
    from auto_trade.position.ports import PositionSnapshot
    from auto_trade.position.service import REASON_ADD_SUPPRESSED_BY_TIGHTEN_GEOMETRY
    from auto_trade.setup.edge import CellKey

    position = PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.SHORT,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
        current_stop=115.0,             # a SHORT stop above entry (loss side)
        liquidation_guard_price=130.0,  # loss side (above), not breached at mark 99.5
        invalidation_price=104.0,       # SHORT 무효화는 진입 위 (mark 99.5 미돌파)
        charter=_management_charter(second_entry="BOTH", breakeven_min_r=0.05),
    )
    plan = run_manage_tick(
        _frame(position, mark_price=99.5),
        candles=(_short_straddle_ladder_bar(),),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        favorable_r=0.1,
        max_favorable_r=0.3,
        momentum_value=1.0,
        bars_held=5,
        planned_add_leg=PlannedAddLeg(leg_id="ladder-rung-1", band=(99.0, 101.0)),
        cell_key=CellKey(strategy_id="strat-1", regime="trend", side=Side.SHORT, style="swing"),
        current_regime=MarketRegime.TREND,
    )
    assert plan.decision.situation is Situation.BREAKEVEN_EARNED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert isinstance(plan.directive, TightenDirective)
    # SHORT 거울상: 스톱은 본절(100)이 아니라 무효화 경계(104)까지만 — rung 천장(101)보다도 위.
    assert plan.directive.approval.stop_price == pytest.approx(104.0)
    # 2차 진입은 살아 있다.
    assert plan.add_intent is not None
    assert not any(
        e.reason == REASON_ADD_SUPPRESSED_BY_TIGHTEN_GEOMETRY
        for e in plan.journal_entries
    )


def test_structural_invalidation_and_debt_cofire_flattens_through_the_service() -> None:
    # 42j-c batch-2 (grok MAJOR — the EXTENSION through the live service): STRUCTURAL_INVALIDATION (P1
    # FULL_EXIT) co-fires PROTECTION_DEBT (P0 REARM). run_manage_tick ALWAYS opts into the carve-out, so
    # the flatten wins end to end — a dead thesis is closed now (the flatten eliminates the debt), NOT
    # re-armed then flattened next tick. This is the case batch-1 (KILL-only) left falsely REARM-first.
    position = _position(invalidation_price=98.0)  # guard 90 set, not breached at mark 97
    plan = _run(_frame(position, mark_price=97.0, protected_quantity=0.5))  # mark<=98 -> STRUCTURAL; open 1>0.5 -> DEBT
    assert plan.decision.situation is Situation.STRUCTURAL_INVALIDATION
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert Situation.PROTECTION_DEBT in plan.decision.suppressed_situations
    assert isinstance(plan.directive, FlattenDirective)
    assert plan.directive.supersede.full_close is True


# ==================== S2 winner-runner trail slack gate ====================


@pytest.mark.parametrize(
    ("situations", "peak_r", "expected"),
    (
        # confirmed runner (proven peak >= min_proven_r 0.5) -> slack applies
        (frozenset({Situation.TREND_ALIVE}), 0.6, 1.5),
        (frozenset({Situation.HEALTHY_PULLBACK}), 0.5, 1.5),  # boundary is inclusive
        # not a proven runner yet -> no slack
        (frozenset({Situation.TREND_ALIVE}), 0.49, 1.0),
        (frozenset({Situation.TREND_ALIVE}), None, 1.0),
        # thesis giving back its peak (mutually exclusive with TREND_ALIVE) -> stays tight
        (frozenset({Situation.EXHAUSTION_GIVEBACK}), 1.0, 1.0),
        # defense-in-depth: even if a future classifier let EXHAUSTION_GIVEBACK co-fire with
        # TREND_ALIVE (impossible today via the ``exhausted`` flag), the explicit guard keeps a
        # giving-back runner's trail tight (no slack).
        (frozenset({Situation.TREND_ALIVE, Situation.EXHAUSTION_GIVEBACK}), 1.0, 1.0),
        # neutral / no soft runner fact -> no slack
        (frozenset(), 1.0, 1.0),
        (frozenset({Situation.NO_MATERIAL_CHANGE}), 1.0, 1.0),
    ),
)
def test_runner_slack_mult_gate(situations, peak_r, expected) -> None:
    # _CONFIG defaults: trail_runner_slack=1.5, min_proven_r=0.5.
    assert _runner_slack_mult(situations, peak_r, _CONFIG) == pytest.approx(expected)


def test_runner_slack_mult_disabled_config_is_neutral() -> None:
    # trail_runner_slack=1.0 disables the slack even for a confirmed proven runner.
    cfg = PayoffConfig(trail_runner_slack=1.0)
    assert _runner_slack_mult(frozenset({Situation.TREND_ALIVE}), 1.0, cfg) == 1.0


# ============ missed_runner fix: trend-strength runner-slack dial (2026-07-25) ============
_RUNNER = frozenset({Situation.TREND_ALIVE})  # proven runner set below via peak >= 0.5


def test_runner_slack_wide_tier_only_in_trend_regime_with_room():
    # A proven runner in a TREND regime with continuation structure intact gets the WIDE strong tier —
    # the pullback-survival room (the missed_runner fix). _CONFIG: strong=3.0, mid=1.5.
    assert _runner_slack_mult(
        _RUNNER, 1.0, _CONFIG, current_regime=MarketRegime.TREND, continuation_intact=True
    ) == pytest.approx(_CONFIG.trail_runner_slack_strong)


def test_runner_slack_mid_tier_when_no_room_or_barrier_rejection():
    # TREND regime but no runway ahead (continuation_intact False) -> mid tier, never the wide room.
    assert _runner_slack_mult(
        _RUNNER, 1.0, _CONFIG, current_regime=MarketRegime.TREND, continuation_intact=False
    ) == pytest.approx(_CONFIG.trail_runner_slack)
    # a co-firing PROFIT_BARRIER_REJECTION (structure stalled at the barrier) also withholds the wide tier.
    assert _runner_slack_mult(
        frozenset({Situation.TREND_ALIVE, Situation.PROFIT_BARRIER_REJECTION}),
        1.0, _CONFIG, current_regime=MarketRegime.TREND, continuation_intact=True,
    ) == pytest.approx(_CONFIG.trail_runner_slack)


def test_runner_slack_mid_tier_outside_trend_regime():
    # RANGE / TRANSITION / UNKNOWN regime -> a proven runner keeps only the mid tier (no extra room in chop).
    for regime in (MarketRegime.RANGE, MarketRegime.TRANSITION, MarketRegime.UNKNOWN, None):
        assert _runner_slack_mult(
            _RUNNER, 1.0, _CONFIG, current_regime=regime, continuation_intact=True
        ) == pytest.approx(_CONFIG.trail_runner_slack), regime


def test_runner_slack_dial_never_tightens_below_the_mid_tier():
    # PURE WIDENING invariant: for any proven-runner tick, the dial is >= the mid tier (== pre-fix 1.5),
    # so the fix can never make a winner's trail TIGHTER than S2 did. Only exhaustion / non-runner tighten.
    for regime in (MarketRegime.TREND, MarketRegime.RANGE, MarketRegime.TRANSITION, None):
        for intact in (True, False):
            assert _runner_slack_mult(
                _RUNNER, 1.0, _CONFIG, current_regime=regime, continuation_intact=intact
            ) >= _CONFIG.trail_runner_slack


def test_runner_slack_wide_tier_still_yields_to_exhaustion_and_non_runner():
    # The wide tier NEVER overrides the giveback / non-runner guards (giveback bound preserved).
    assert _runner_slack_mult(
        frozenset({Situation.TREND_ALIVE, Situation.EXHAUSTION_GIVEBACK}),
        1.0, _CONFIG, current_regime=MarketRegime.TREND, continuation_intact=True,
    ) == 1.0
    assert _runner_slack_mult(  # not yet a proven runner
        _RUNNER, 0.49, _CONFIG, current_regime=MarketRegime.TREND, continuation_intact=True
    ) == 1.0


def test_zeno_cap_gate_is_situation_wide_except_signal_decay() -> None:
    """캡 적용 게이트의 조립-계층 잠금 (2렌즈 REFUTE 채택, 2026-09-02).

    Zeno 캡의 단일 소유 = 순수 lane 조립 지점이며, 게이트는 격자 partial 전체에서
    SIGNAL_DECAY 하나만 면제한다(절대-목표 래칫). 구 predicate 기반 3종 게이트로의 회귀
    (= 나머지 partial 이 app 집행기에서 처음 캡돼 저널/replay digest 와 어긋나는 결함)를
    소스로 잠근다. 선출-해제 집합(_PARTIAL_BUDGET_CAPPED_SITUATIONS)은 별개 관심사로 유지.
    """
    import inspect

    from auto_trade.position import priority as priority_module
    from auto_trade.position import service as service_module

    source = inspect.getsource(service_module)
    assert "and decision.situation is not Situation.SIGNAL_DECAY" in source
    assert "is_partial_budget_capped_situation(" not in source
    # 은퇴한 predicate 가 부활해 이원화되지 않게 — 집합 자체(해제 루프 소유)는 남는다.
    assert not hasattr(priority_module, "is_partial_budget_capped_situation")
    # 집합의 내용을 명시로 잠근다(개수보다 강하다 — 무엇이 들어가고 빠졌는지가 계약이다).
    # M1-2 로 목표대 좌표가 합류: 래칭 P3 partial 인데 생산자 self-latch 가 없어 선출을 놓지
    # 않으면 러너 SL 이 영구 동결된다(c527 클래스).
    assert priority_module._PARTIAL_BUDGET_CAPPED_SITUATIONS == frozenset(
        {
            Situation.REGIME_TRANSITION,
            Situation.ADVERSE_LIQUIDITY_SHIFT,
            Situation.EVENT_WINDOW_APPROACHING,
            Situation.TARGET_ZONE_REACHED,
            Situation.EXHAUSTION_GIVEBACK,
        }
    )
