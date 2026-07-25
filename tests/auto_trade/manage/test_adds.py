"""42i-f — pure P5 add-precondition classifier + dynamic pyramid band.

Drives ``classify_add_situations`` through each Goal §4.3 precondition and each trigger, asserting
the anti-martingale / not-price-move-alone discipline: no planned leg, a hard fact, unknown orders,
a bare touch, or a loser add can never produce a fact. LONG/SHORT symmetric.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.manage.adds import (
    AddConfig,
    PlannedAddLeg,
    add_favorability,
    classify_add_situations,
    pyramid_add_band,
)
from auto_trade.manage.models import Situation
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)
_CONFIG = AddConfig()
_LADDER = PlannedAddLeg(leg_id="ladder-rung-1", band=(90.0, 95.0))


def _position(*, side=Side.LONG, entry_price=100.0) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=side,
        entry_price=entry_price,
        open_quantity=1.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
    )


def _frame(*, side=Side.LONG, mark_price=94.0) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark_price,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=_position(side=side),
    )


def _candle(*, open_, high, low, close) -> CandleBar:
    return CandleBar(
        open_time=NOW - timedelta(minutes=3),
        close_time=NOW,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=5.0,
    )


# A LONG dip-hold-resume bar at band (90, 95): dipped into the band, closed holding above the floor,
# and closed bullish (resume).
_LADDER_BAR_LONG = _candle(open_=92.0, high=95.5, low=90.5, close=94.0)
# A generic bullish resume bar (for pyramid, band-position-agnostic).
_RESUME_BAR_LONG = _candle(open_=108.0, high=112.0, low=107.0, close=111.0)


def _classify(**overrides):
    base = dict(
        planned_add_leg=_LADDER,
        has_unknown_orders=False,
        blocking_fact_present=False,
        favorable_r=None,
        max_favorable_r=None,
        momentum_value=None,
        candles=(_LADDER_BAR_LONG,),
        config=_CONFIG,
        # A present, non-adverse dynamic composite by default (at the 0.0 floor -> permits) so the
        # STRUCTURAL-trigger tests exercise the trigger. The dynamic-gate tests override this
        # explicitly (adverse -0.5, favorable 0.8, unevaluable None) to drive the fail-closed gate.
        favorability=0.0,
        # B1 structure gates (fail-closed defaults in the producer): the caller normally computes these
        # from the structure engine. The base grants runway + a forward objective so the pullback /
        # continuation triggers are exercised; the 끝물-guard tests override each explicitly.
        barrier_room_ok=True,
        forward_barrier=True,
    )
    base.update(overrides)
    frame = base.pop("frame", _frame())
    return classify_add_situations(frame, **base)


def _situations(facts):
    return {fact.situation for fact in facts}


# ============================ common gate (Goal §4.3) ========================


def test_no_planned_leg_abstains_martingale_block():
    # No pre-planned add leg -> an unplanned average-down is structurally impossible.
    assert _classify(planned_add_leg=None) == ()


def test_blocking_fact_present_abstains_thesis_broken():
    # Any <=P2 fact this tick (hard OR disqualifier) means the thesis is not intact -> no add is
    # even produced beside it (grok S1-2 generalized gate).
    assert _classify(blocking_fact_present=True) == ()


def test_unknown_orders_abstain():
    assert _classify(has_unknown_orders=True) == ()


def test_no_candles_abstains_no_resume_can_be_proven():
    assert _classify(candles=()) == ()


# ============================ PLANNED_LADDER_READY ===========================


def test_ladder_fires_on_band_reached_plus_dip_hold_resume():
    facts = _classify(frame=_frame(mark_price=94.0), candles=(_LADDER_BAR_LONG,))
    assert Situation.PLANNED_LADDER_READY in _situations(facts)


def test_ladder_abstains_when_mark_not_in_band():
    # Price has not reached the rung (mark 98 above band high 95) -> not "reached".
    facts = _classify(frame=_frame(mark_price=98.0), candles=(_LADDER_BAR_LONG,))
    assert Situation.PLANNED_LADDER_READY not in _situations(facts)


def test_ladder_abstains_on_bare_touch_without_resume_bar():
    # Price reached the band but the last closed bar is bearish (no resume) -> price-move alone
    # never fires (터치≠확정).
    bearish = _candle(open_=94.0, high=95.0, low=90.5, close=91.0)
    facts = _classify(frame=_frame(mark_price=94.0), candles=(bearish,))
    assert Situation.PLANNED_LADDER_READY not in _situations(facts)


def test_ladder_abstains_when_bar_did_not_dip_into_band():
    # A bullish bar that never dipped into the rung (low 96 above band high 95) is not a pullback.
    no_dip = _candle(open_=96.0, high=99.0, low=96.0, close=98.0)
    facts = _classify(frame=_frame(mark_price=94.0), candles=(no_dip,))
    assert Situation.PLANNED_LADDER_READY not in _situations(facts)


def test_ladder_short_symmetry():
    # SHORT rung sits ABOVE entry (100) — a rally-back pullback zone (S2-1). A bar spikes up into the
    # band, closes INSIDE it, and closes bearish (resume).
    short_rung = PlannedAddLeg(leg_id="ladder-rung-1", band=(105.0, 110.0))
    bar = _candle(open_=108.0, high=111.0, low=106.0, close=107.0)
    facts = _classify(
        frame=_frame(side=Side.SHORT, mark_price=107.0),
        planned_add_leg=short_rung,
        candles=(bar,),
    )
    assert Situation.PLANNED_LADDER_READY in _situations(facts)


def test_ladder_rejects_chase_band_above_entry_long():
    # S2-1: a LONG rung entirely ABOVE entry (100) is an upward chase, not a pullback -> LADDER
    # abstains (chase-adds are PYRAMID's proof-gated domain).
    chase = PlannedAddLeg(leg_id="chase", band=(101.0, 105.0))
    bar = _candle(open_=102.0, high=105.5, low=101.5, close=104.0)
    facts = _classify(
        frame=_frame(mark_price=104.0), planned_add_leg=chase, candles=(bar,)
    )
    assert Situation.PLANNED_LADDER_READY not in _situations(facts)


def test_ladder_rejects_stale_retouch_close_outside_band():
    # S2-2: a bar that dipped into the band but CLOSED above it (reclaimed) is a breakout, not a rung
    # resume -> no fire. (A subsequent bare live-mark re-entry cannot reuse a stale in-band bar.)
    reclaim = _candle(open_=92.0, high=97.0, low=90.5, close=96.0)  # close 96 > band high 95
    facts = _classify(frame=_frame(mark_price=94.0), candles=(reclaim,))
    assert Situation.PLANNED_LADDER_READY not in _situations(facts)


# ==================== dynamic composite favorability gate ====================
# 대표님 2026-07-21: band-reach is only "consider this add"; the actual add is a CONTINUOUS composite
# of conviction / regime / macro. A net-adverse composite abstains (애매/나쁨 = 스킵 = the martingale
# guard "동적 판단이 나쁘면 add 안 함"); None (unevaluable = 판단 불가) now FAIL-CLOSES the dynamic
# add too (grok 3-lens fix) — the structural gates (planned leg/pullback/dip-hold-resume/thesis) still
# gate independently, so fail-closed means "no add without a live dynamic score", not "no structure".


def test_add_favorability_blends_present_reads_and_drops_missing():
    cfg = AddConfig()
    # All present: weighted mean of conviction/regime/macro with the default (1.0, 0.5, 0.3) weights.
    assert add_favorability(1.0, 1.0, 1.0, cfg) == pytest.approx(1.0)
    assert add_favorability(-1.0, -1.0, -1.0, cfg) == pytest.approx(-1.0)
    # Missing reads are dropped (present-only), not treated as a neutral 0.
    assert add_favorability(0.6, None, None, cfg) == pytest.approx(0.6)
    # All-missing -> None (unevaluable).
    assert add_favorability(None, None, None, cfg) is None


def test_adverse_composite_abstains_even_with_valid_structural_trigger():
    # A structurally VALID ladder rung (band reached + dip-hold-resume) but a NET-ADVERSE dynamic
    # composite (conviction/regime/macro all against) -> the add is never even produced.
    facts = _classify(
        frame=_frame(mark_price=94.0),
        candles=(_LADDER_BAR_LONG,),
        favorability=-0.5,
    )
    assert facts == ()


def test_favorable_composite_permits_the_ladder():
    facts = _classify(
        frame=_frame(mark_price=94.0),
        candles=(_LADDER_BAR_LONG,),
        favorability=0.8,
    )
    assert Situation.PLANNED_LADDER_READY in _situations(facts)


def test_neutral_composite_at_floor_permits_the_ladder():
    # Exactly at the default 0.0 floor (net non-adverse) -> permitted (only strictly-below abstains).
    facts = _classify(
        frame=_frame(mark_price=94.0),
        candles=(_LADDER_BAR_LONG,),
        favorability=0.0,
    )
    assert Situation.PLANNED_LADDER_READY in _situations(facts)


def test_unevaluable_composite_fail_closes_the_add():
    # 대표님 2026-07-21 fail-CLOSED: favorability None (no evaluable dynamic read at all — conviction,
    # regime, macro all absent) must ABSTAIN even on a structurally valid ladder ("판단 불가면 add
    # 안 함"). The structural precondition alone is NOT sufficient; a the-moment judgment is required.
    facts = _classify(
        frame=_frame(mark_price=94.0),
        candles=(_LADDER_BAR_LONG,),
        favorability=None,
    )
    assert facts == ()


def test_unevaluable_composite_fail_closes_the_pyramid_too():
    # Fail-closed applies to BOTH triggers: a proven-winner pyramid with an unevaluable composite also
    # abstains (the dynamic judgment gate precedes both structural triggers).
    facts = _classify(
        frame=_frame(mark_price=110.0),
        favorable_r=1.2,
        max_favorable_r=1.5,
        momentum_value=0.5,
        candles=(_RESUME_BAR_LONG,),
        favorability=None,
    )
    assert facts == ()


# ============================ PYRAMID_PROOF_READY ============================


def _pyramid(**overrides):
    # mark 110 is OUTSIDE the ladder band (90, 95) so only the pyramid trigger is exercised.
    base = dict(
        frame=_frame(mark_price=110.0),
        favorable_r=1.2,
        max_favorable_r=1.5,
        momentum_value=0.5,
        candles=(_RESUME_BAR_LONG,),
    )
    base.update(overrides)
    return _classify(**base)


def test_pyramid_fires_on_proof_momentum_shallow_retrace_and_resume():
    facts = _pyramid()
    assert Situation.PYRAMID_PROOF_READY in _situations(facts)
    assert Situation.PLANNED_LADDER_READY not in _situations(facts)


def test_pyramid_loser_below_proof_never_fires():
    # favorable_r 0.3 < proof 1.0 -> a loser/unproven add never pyramids (마틴게일 금지).
    assert Situation.PYRAMID_PROOF_READY not in _situations(_pyramid(favorable_r=0.3))


def test_pyramid_abstains_on_retrace_too_deep():
    # peak 2.5, current 1.2 -> retrace 1.3 > max 1.0 (trend broken) -> no add.
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=1.2, max_favorable_r=2.5)
    )


def test_pyramid_abstains_on_retrace_too_shallow_new_high():
    # peak 1.3, current 1.2 -> retrace 0.1 < min 0.2 (no pullback / new high) -> do not chase.
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=1.2, max_favorable_r=1.3)
    )


# ============== PERMISSION-ONLY plan (2026-07-23 #1-body PYRAMID 부활) ==============

_PERMISSION = PlannedAddLeg(leg_id="pyramid:scn-1", band=None)  # PYRAMID-eligible, no ladder rung


def test_pyramid_fires_on_a_permission_only_plan_no_ladder_rung():
    # #1-body: a MOMENTUM/CONTINUATION winner with NO fee-covered ladder rung still PYRAMIDS — the plan
    # carries only the ADD permission (band None); the winner add anchors its own dynamic band at
    # assembly. This is the whole revival: pyramiding no longer requires the (fee-gated, adverse-selected)
    # ladder rung to be armed.
    facts = _pyramid(planned_add_leg=_PERMISSION)
    assert Situation.PYRAMID_PROOF_READY in _situations(facts)


def test_permission_only_plan_never_fires_planned_ladder():
    # A permission-only plan (band None) has NO fee-covered pullback band -> LADDER can never fire off it
    # (a pullback rung needs a real band; the ladder rung is adverse-selected 물타기, ladder.py:121-134).
    # Even with a mark AND a dip-hold-resume bar that WOULD satisfy a real band, band None -> no LADDER.
    facts = _classify(
        planned_add_leg=_PERMISSION,
        frame=_frame(mark_price=94.0),
        candles=(_LADDER_BAR_LONG,),
    )
    assert Situation.PLANNED_LADDER_READY not in _situations(facts)


def test_permission_only_still_gated_by_favorability_and_hard_facts():
    # The permission-only path does NOT relax the safety gates: an adverse dynamic composite (< floor)
    # or a blocking (<=P2) fact still abstains the pyramid (martingale/hard-fact guards intact).
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(planned_add_leg=_PERMISSION, favorability=-0.5)
    )
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(planned_add_leg=_PERMISSION, blocking_fact_present=True)
    )


def test_pyramid_abstains_without_peak():
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(max_favorable_r=None)
    )


def test_pyramid_abstains_without_aligned_momentum():
    assert Situation.PYRAMID_PROOF_READY not in _situations(_pyramid(momentum_value=-0.4))
    assert Situation.PYRAMID_PROOF_READY not in _situations(_pyramid(momentum_value=None))


def test_pyramid_abstains_without_resume_bar():
    bearish = _candle(open_=111.0, high=112.0, low=107.0, close=108.0)
    assert Situation.PYRAMID_PROOF_READY not in _situations(_pyramid(candles=(bearish,)))


def test_pyramid_retrace_at_exact_min_boundary_fires_float_safe():
    # S3: retrace exactly at min_r (1.2 - 1.0 = 0.19999… in IEEE float) must not be rejected by
    # rounding — the epsilon tolerance keeps the boundary inclusive.
    assert (1.2 - 1.0) < 0.2  # the float boundary the epsilon guards against
    facts = _pyramid(favorable_r=1.0, max_favorable_r=1.2)
    assert Situation.PYRAMID_PROOF_READY in _situations(facts)


# ===================== B1 structure-confirmed pyramid (끝물 필터 + continuation) =====================
# The pullback-resume mode still fires; B1 layers a 끝물 upper cap, exhaustion/barrier exclusion, a
# barrier-room gate, and a SECOND continuation-break fire mode — 대표님 2대 실패(끝물·즉시털림) 방지.
_BEARISH_BAR_LONG = _candle(open_=111.0, high=112.0, low=107.0, close=108.0)


def test_pyramid_abstains_above_the_kkeutmul_upper_cap():
    # favorable_r 2.1 > cap 2.0 (끝물, easy move spent) → no pyramid even with a valid shallow retrace.
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=2.1, max_favorable_r=2.3)
    )
    # and just BELOW the cap (1.9, retrace 0.2) still fires — the cap is an upper bound, not a floor.
    assert Situation.PYRAMID_PROOF_READY in _situations(
        _pyramid(favorable_r=1.9, max_favorable_r=2.1)
    )


def test_pyramid_abstains_when_blocked_by_adverse_context():
    # A P3 caution/adverse fact (EXHAUSTION_GIVEBACK / PROFIT_BARRIER_REJECTION / REGIME_TRANSITION /
    # TIME_BUDGET_EXHAUSTED / EVENT_WINDOW_APPROACHING — all P3, NOT caught by the ≤P2 blocking gate)
    # fired this tick → the caller flags it → a pyramid never adds into an exhausting / reversing /
    # regime-shifting / time-spent context (반전·끝물 신호).
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(pyramid_blocked_by_adverse_context=True)
    )


def test_pyramid_abstains_when_no_barrier_room():
    # The opposing barrier is within the ATR room floor → the add would stall immediately → no pyramid.
    assert Situation.PYRAMID_PROOF_READY not in _situations(_pyramid(barrier_room_ok=False))


def test_pyramid_fires_on_continuation_break_without_a_pullback():
    # New §3.3 mode: retrace 0.05 (< min 0.2 = "new high", pullback mode does NOT fire) but a decisive
    # continuation break + a resume 확인봉 + a forward objective fires the pyramid — the structural
    # confirmation the narrow pullback-resume window kept missing (PYRAMID 0회 근본 unlock).
    pullback_only = _pyramid(favorable_r=1.2, max_favorable_r=1.25)
    assert Situation.PYRAMID_PROOF_READY not in _situations(pullback_only)  # pullback mode: no fire
    with_break = _pyramid(favorable_r=1.2, max_favorable_r=1.25, continuation_break=True)
    assert Situation.PYRAMID_PROOF_READY in _situations(with_break)  # continuation mode: fires


def test_continuation_break_into_blue_sky_is_barred():
    # 2-lens 실패① fix: a continuation break with NO forward objective (forward_barrier False = broke the
    # top-most level into blue sky = a potential blow-off) does NOT fire, even with room + resume + momentum.
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=1.2, max_favorable_r=1.25, continuation_break=True, forward_barrier=False)
    )
    # ...while the pullback mode is UNAFFECTED by forward_barrier (an established trend may resume into
    # clear runway).
    assert Situation.PYRAMID_PROOF_READY in _situations(
        _pyramid(favorable_r=1.2, max_favorable_r=1.5, forward_barrier=False)  # pullback retrace 0.3
    )


def test_continuation_break_still_requires_a_resume_bar():
    # A continuation flag with a BEARISH last bar (no thesis-direction close) never fires — 확인봉 필수
    # (belt-and-suspenders: the service-computed break bar IS a resume bar, but the gate is independent).
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=1.2, max_favorable_r=1.25, continuation_break=True, candles=(_BEARISH_BAR_LONG,))
    )


def test_continuation_break_still_gated_by_cap_adverse_context_and_room():
    # The new fire mode does NOT bypass any 끝물 safety filter.
    base = dict(favorable_r=1.2, max_favorable_r=1.25, continuation_break=True)
    assert Situation.PYRAMID_PROOF_READY not in _situations(_pyramid(**base, barrier_room_ok=False))
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(**base, pyramid_blocked_by_adverse_context=True)
    )
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=2.1, max_favorable_r=2.1, continuation_break=True)  # above cap 2.0
    )


def test_continuation_break_short_symmetric():
    # SHORT mirror: a bearish resume bar (close < open) + continuation break fires; long-only bias 없음.
    short_frame = _frame(side=Side.SHORT, mark_price=90.0)
    short_resume = _candle(open_=92.0, high=93.0, low=88.0, close=89.0)  # bearish close = SHORT resume
    facts = _classify(
        frame=short_frame,
        planned_add_leg=_PERMISSION,
        favorable_r=1.2,
        max_favorable_r=1.25,
        momentum_value=0.5,
        candles=(short_resume,),
        continuation_break=True,
    )
    assert Situation.PYRAMID_PROOF_READY in _situations(facts)


def test_no_add_on_a_breakdown_bar_locks_provisional_break_add_block():
    # 3렌즈 §3-J lock: the B reclaim-hold defers STRUCTURAL_INVALIDATION one bar, so during a provisional
    # break the add-block must rest on the PRODUCER gates, not on that fact. A bearish breakdown bar closing
    # below the band with a LOSING R fires NO add — PYRAMID (fav<0 < proof) and LADDER (bearish close, not a
    # dip-hold-resume) both abstain. Prevents an add into a breaking structure (대표님 실패① 보존).
    breakdown = _candle(open_=94.0, high=94.5, low=88.0, close=89.0)  # bearish, closes below band floor 90
    assert _classify(
        planned_add_leg=_LADDER, frame=_frame(mark_price=89.0),
        favorable_r=-0.8, max_favorable_r=0.1, momentum_value=-0.5, candles=(breakdown,),
    ) == ()
    # even a (spurious) continuation flag cannot fire a permission-only PYRAMID while favorable_r is negative.
    assert _classify(
        planned_add_leg=_PERMISSION, frame=_frame(mark_price=89.0),
        favorable_r=-0.8, max_favorable_r=0.1, momentum_value=-0.5, candles=(breakdown,),
        continuation_break=True, forward_barrier=True,
    ) == ()


# ============================ pyramid_add_band ==============================


def _series_v_low():
    # A clear confirmed swing low at index 2 (k=2): lows 100, 98, 95, 98, 100.
    lows = [100.0, 98.0, 95.0, 98.0, 100.0]
    return tuple(
        _candle(open_=lo + 1, high=lo + 3, low=lo, close=lo + 1) for lo in lows
    )


def test_pyramid_add_band_long_anchors_on_swing_low():
    band = pyramid_add_band(_frame(mark_price=101.0), _series_v_low(), _CONFIG)
    assert band == (95.0, 101.0)  # (swing low below mark, mark)


def test_pyramid_add_band_abstains_without_a_protective_swing():
    # A monotone-up series has no confirmed swing low below the mark -> abstain (no fabricated band).
    up = tuple(
        _candle(open_=90 + i, high=92 + i, low=89 + i, close=91 + i) for i in range(5)
    )
    assert pyramid_add_band(_frame(mark_price=200.0), up, _CONFIG) is None


def test_pyramid_add_band_short_anchors_on_swing_high():
    highs = [95.0, 97.0, 100.0, 97.0, 95.0]
    series = tuple(
        _candle(open_=hi - 1, high=hi, low=hi - 3, close=hi - 1) for hi in highs
    )
    band = pyramid_add_band(_frame(side=Side.SHORT, mark_price=94.0), series, _CONFIG)
    assert band == (94.0, 100.0)  # (mark, swing high above mark)


# ============================ config / model validation =====================


def test_add_config_rejects_inverted_retrace_band():
    with pytest.raises(ValueError):
        AddConfig(rebound_retrace_min_r=1.0, rebound_retrace_max_r=0.5)


def test_planned_add_leg_rejects_inverted_band():
    with pytest.raises(ValueError):
        PlannedAddLeg(leg_id="x", band=(95.0, 90.0))


def test_planned_add_leg_rejects_empty_leg_id():
    with pytest.raises(ValueError):
        PlannedAddLeg(leg_id="  ", band=(90.0, 95.0))
