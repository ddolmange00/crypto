"""Slice 42i-h service wiring: the ADVERSE / REVERSAL detectors concatenated into run_manage_tick.

Asserts the dormant default is byte-identical (no flow reads -> both abstain -> HOLD), that a fired
ADVERSE routes to a PARTIAL_EXIT reduce and a fired REVERSAL to an EXIT_ONLY flatten, and that a
same-tick ADVERSE+REVERSAL co-fire elects REVERSAL (the more risk-reducing EXIT_ONLY) with ADVERSE
suppressed — the resolver-integration parity the task requires.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.structure.models import LevelBook, LevelBookQuality
from auto_trade.position.conviction import Conviction
from auto_trade.position.flow_facts import AdverseFlowConfig, FlowReads, ReversalConfig
from auto_trade.position.intent import FlattenDirective, ReduceDirective
from auto_trade.position.models import ManageAction, Situation
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import run_manage_tick
from auto_trade.market_data.models import CandleBar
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


def _frame(*, side: Side = Side.LONG) -> ManageFrame:
    position = PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=side,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
        current_stop=95.0,
        liquidation_guard_price=90.0,  # set, not breached -> no P0 EXCHANGE_DEGRADED
    )
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=100.0,
        kill_exit_required=False,
        protected_quantity=position.open_quantity,
        position=position,
    )


def _bar(idx: int, o: float, h: float, low: float, c: float, vol: float) -> CandleBar:
    open_time = NOW - timedelta(hours=30 - idx)
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(hours=1),
        open=o,
        high=h,
        low=low,
        close=c,
        volume=vol,
    )


def _bearish_reversal_htf():
    bars = [_bar(i, 100.0, 100.5, 99.5, 100.0, 100.0) for i in range(23)]
    bars.append(_bar(23, 100.0, 104.5, 99.8, 104.0, 100.0))
    bars.append(_bar(24, 105.0, 105.2, 98.5, 99.0, 300.0))
    return bars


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


def test_dormant_default_holds_no_detector_fact() -> None:
    # No flow reads, no HTF candles -> both detectors abstain -> the pre-42i-h HOLD path.
    plan = _run(_frame())
    assert plan.decision.situation is Situation.NO_MATERIAL_CHANGE
    assert plan.decision.action is ManageAction.HOLD
    assert plan.directive is None


def test_all_none_flow_reads_is_byte_identical_hold() -> None:
    plan = _run(
        _frame(),
        flow_reads=FlowReads(),
        reversal_config=ReversalConfig(),
        adverse_flow_config=AdverseFlowConfig(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.9,  # collapse present, but no flow factor -> REVERSAL cannot fire
    )
    assert plan.decision.situation is Situation.NO_MATERIAL_CHANGE
    assert plan.directive is None


def test_adverse_routes_to_partial_exit_reduce() -> None:
    plan = _run(
        _frame(),
        flow_reads=FlowReads(
            oi_delta_z=-3.0,
            price_change_frac=-0.01,
            taker_ratio_run_signed=-4,
            taker_ratio_z=-2.0,
        ),
    )
    assert plan.decision.situation is Situation.ADVERSE_LIQUIDITY_SHIFT
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    assert isinstance(plan.directive, ReduceDirective)


def test_reversal_routes_to_exit_only_flatten() -> None:
    plan = _run(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.7,
        flow_reads=FlowReads(oi_delta_z=-3.0, price_change_frac=-0.01),
    )
    assert plan.decision.situation is Situation.REVERSAL_EVIDENCE
    assert plan.decision.action is ManageAction.EXIT_ONLY
    assert isinstance(plan.directive, FlattenDirective)
    assert plan.directive.supersede.full_close is True


def test_co_fire_elects_reversal_over_adverse() -> None:
    # Two flow factors (ADVERSE fires) + pattern + momentum collapse (REVERSAL fires). Both P2; the
    # EXIT_ONLY (rank 1) beats PARTIAL_EXIT (rank 3), so REVERSAL is elected and ADVERSE suppressed.
    plan = _run(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.7,
        flow_reads=FlowReads(
            oi_delta_z=-3.0,
            price_change_frac=-0.01,
            taker_ratio_run_signed=-4,
            taker_ratio_z=-2.0,
        ),
    )
    assert plan.decision.situation is Situation.REVERSAL_EVIDENCE
    assert plan.decision.action is ManageAction.EXIT_ONLY
    assert Situation.ADVERSE_LIQUIDITY_SHIFT in plan.decision.suppressed_situations
    assert isinstance(plan.directive, FlattenDirective)
