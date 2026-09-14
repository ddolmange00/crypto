"""B4 macro consumption — service seam: the ManageHoldContext floor + the macro trail-and-hold.

Locks the two NEW behaviors of the B4 slice at the service layer:

  * ``_time_axis_hold_permitted`` — the single seam consumption point — now enforces the BOUNDED
    ``hold_floor_r`` (a macro-favorable runner holds past its time-stop only down to the floor, never
    an unbounded negative), and ``ManageHoldContext`` validates the floor to [-1, 0].
  * ``run_manage_tick(macro_context=...)`` — a SCENARIO_EXPIRED position that has dipped slightly
    below breakeven trail-and-holds (TIGHTEN_STOP) ONLY when the US-macro read is FAVORABLE to its
    side and within the floor; absent/adverse/beyond-floor keeps the conservative FULL_EXIT (미장
    부재/불리 = 연장 없음 = 상대적 단축).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.models import LevelBook, LevelBookQuality
from auto_trade.position.conviction import Conviction
from auto_trade.position.models import ManageAction, Situation
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import (
    ManageHoldContext,
    ManageTickPlan,
    _time_axis_hold_permitted,
    run_manage_tick,
)
from auto_trade.market_data.macro_calendar import resolve_event_context
from auto_trade.market_data.market_context import MacroField, MarketContext, UsMarketContext
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc)
_ALIVE = Conviction(delta=0.3, n_groups=2)
_TTL = 300.0


# ------------------------------------------------------------ ManageHoldContext + seam unit


def test_hold_context_rejects_out_of_range_floor() -> None:
    with pytest.raises(ValueError):
        ManageHoldContext(favor_extends_hold=True, hold_floor_r=0.5)  # > 0 (no-op / illegal)
    with pytest.raises(ValueError):
        ManageHoldContext(favor_extends_hold=True, hold_floor_r=-1.5)  # unbounded negative


def test_hold_context_default_floor_is_breakeven() -> None:
    # A bare favor_extends_hold=True (a direct seam test) permits holding only down to exactly 0.
    ctx = ManageHoldContext(favor_extends_hold=True)
    assert ctx.hold_floor_r == 0.0


def test_seam_winner_always_holds_regardless_of_context() -> None:
    assert _time_axis_hold_permitted(0.5, None) is True


def test_seam_loser_without_context_does_not_hold() -> None:
    assert _time_axis_hold_permitted(-0.1, None) is False
    assert _time_axis_hold_permitted(0.0, None) is False


def test_seam_favor_extends_hold_is_bounded_by_the_floor() -> None:
    ctx = ManageHoldContext(favor_extends_hold=True, hold_floor_r=-0.25)
    assert _time_axis_hold_permitted(-0.1, ctx) is True  # within the floor
    assert _time_axis_hold_permitted(-0.25, ctx) is True  # exactly at the floor
    assert _time_axis_hold_permitted(-0.5, ctx) is False  # BELOW the floor — still flattened


def test_seam_never_holds_on_missing_r_even_with_extension() -> None:
    ctx = ManageHoldContext(favor_extends_hold=True, hold_floor_r=-0.25)
    assert _time_axis_hold_permitted(None, ctx) is False


# ------------------------------------------------------------ run_manage_tick integration


def _macro_context(spy_change_pct: float) -> MarketContext:
    field = MacroField(
        name="SPY",
        kind="etf",
        value=100.0,
        event_time=NOW,
        freshness=MacroFreshness.FRESH,
        change_pct=spy_change_pct,
        prev_close=100.0,
    )
    us = UsMarketContext(resolved_at=NOW, session_state=UsSessionState.REGULAR, fields={"SPY": field})
    return MarketContext(resolved_at=NOW, us_market=us, events=resolve_event_context(NOW))


def _expired_position(side: Side = Side.LONG) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=1,
        symbol="BTCUSDT",
        side=side,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scn-1",
        leg_id="leg-1",
        current_stop=None,
        # Guard sits on the loss side of entry: below for a LONG, above for a SHORT.
        liquidation_guard_price=70.0 if side is Side.LONG else 130.0,
        scenario_expiry=NOW - timedelta(minutes=1),  # expired -> SCENARIO_EXPIRED
    )


def _frame(position: PositionSnapshot) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=100.0,
        kill_exit_required=False,
        protected_quantity=position.open_quantity,
        position=position,
    )


def _unusable_book() -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-lvl",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="fp",
        supports=(),
        resistances=(),
        nodes=(),
        quality=LevelBookQuality.UNUSABLE,
    )


def _run(position: PositionSnapshot, *, favorable_r: float, macro_context=None) -> ManageTickPlan:
    return run_manage_tick(
        _frame(position),
        candles=(),
        level_book=_unusable_book(),
        conviction=_ALIVE,  # live conviction so the time-axis soften is reachable
        config=PayoffConfig(),
        now=NOW,
        directive_ttl_sec=_TTL,
        favorable_r=favorable_r,
        max_favorable_r=favorable_r,
        has_unknown_orders=False,
        macro_context=macro_context,
    )


def test_expired_thesis_alive_holds_without_macro() -> None:
    # S3 (2026-07-25 대표님 A "무효화선이 진짜 손절선"): an expired scenario whose thesis is still ALIVE
    # (no death fact firing) holds to the −1R invalidation floor instead of flattening on the clock —
    # a soft time exit on a live thesis is incoherent (scan would re-enter). A −0.1R dip is well within
    # the floor, so the latching flatten softens to the TIGHTEN_STOP trail even with NO macro tailwind
    # (thesis-state supersedes the pre-S3 pure profit gate).
    plan = _run(_expired_position(), favorable_r=-0.1, macro_context=None)
    assert plan.decision.situation is Situation.SCENARIO_EXPIRED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP


def test_expired_below_breakeven_trail_holds_when_macro_favorable() -> None:
    # LONG + risk-on (SPY up) + within the -0.25 floor -> the macro seam extends the hold -> the
    # latching flatten softens to the TIGHTEN_STOP runner trail (대표님 example, long side).
    plan = _run(_expired_position(Side.LONG), favorable_r=-0.1, macro_context=_macro_context(2.0))
    assert plan.decision.situation is Situation.SCENARIO_EXPIRED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP


def test_expired_short_trail_holds_when_macro_risk_off() -> None:
    # 대표님 example verbatim: a SHORT in a risk-OFF (SPY down) tape holds longer past its time-stop.
    plan = _run(_expired_position(Side.SHORT), favorable_r=-0.1, macro_context=_macro_context(-2.0))
    assert plan.decision.situation is Situation.SCENARIO_EXPIRED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP


def test_expired_thesis_alive_holds_even_when_macro_adverse() -> None:
    # S3: adverse macro no longer flattens an expired THESIS-ALIVE position — the thesis-state hold
    # (floor −1R) supersedes the macro read. The macro seam still narrows/absent-extends when the
    # thesis is dead, but a live thesis holds to its invalidation regardless of the macro backdrop.
    plan = _run(_expired_position(Side.LONG), favorable_r=-0.1, macro_context=_macro_context(-2.0))
    assert plan.decision.situation is Situation.SCENARIO_EXPIRED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP


def test_expired_thesis_alive_holds_a_moderate_loss_to_the_invalidation() -> None:
    # S3: a −0.5R dip with the thesis alive holds to the −1R invalidation floor (it was flattened at
    # the shallower −0.25 macro floor pre-S3; the thesis-state floor is deeper because the STRUCTURE,
    # not a macro tailwind, justifies holding to the real stop).
    plan = _run(_expired_position(Side.LONG), favorable_r=-0.5, macro_context=_macro_context(2.0))
    assert plan.decision.situation is Situation.SCENARIO_EXPIRED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP


def test_expired_flattens_when_loss_exceeds_the_thesis_floor() -> None:
    # S3 bound: a loss BEYOND the −1R invalidation floor is NEVER held — the latching flatten stands.
    # (In live flow a position this deep has its structural invalidation broken → STRUCTURAL_INVALIDATION
    # out-ranks and flattens anyway; this pins the seam's own bound so the hold can't run unbounded.)
    plan = _run(_expired_position(Side.LONG), favorable_r=-1.5, macro_context=None)
    assert plan.decision.situation is Situation.SCENARIO_EXPIRED
    assert plan.decision.action is ManageAction.FULL_EXIT
