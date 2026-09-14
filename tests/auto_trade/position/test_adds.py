"""42i-f — pure P5 add-precondition classifier + dynamic pyramid band.

Drives ``classify_add_situations`` through each Goal §4.3 precondition and each trigger, asserting
the anti-martingale / not-price-move-alone discipline: no planned leg, a hard fact, unknown orders,
a bare touch, or a loser add can never produce a fact. LONG/SHORT symmetric.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.position.charter import MANAGE_TIMEFRAME
from tests.auto_trade.position.test_service_soft import _scenario_charter
from auto_trade.market_data.models import timeframe_seconds

from auto_trade.position.adds import (
    AddConfig,
    PlannedAddLeg,
    add_favorability,
    classify_add_situations,
    proof_preserving_add_quantity_cap,
    pyramid_add_band,
    pyramid_permission,
)
from auto_trade.position.lifecycle import _DEFAULT_GIVEBACK_CAP, _DEFAULT_PROOF_R
from auto_trade.position.models import Situation
from auto_trade.position.payoff import (
    STOP_ABSTAIN_BELOW_PROOF,
    PayoffConfig,
    noise_floored_stop_outcome,
)
from auto_trade.position.soft_facts import _giveback_exhausted
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.market_data.models import CandleBar
from auto_trade.strategies.models import Side

#: U9-c: 확인 창 다이얼은 **초**이고 봉 수는 관리 cadence 로 파생한다 — 구 테스트의
#: "1봉 창"은 이제 그 cadence 의 1봉치 초다(값 동일).
_ONE_MANAGE_BAR_SECONDS = timeframe_seconds(MANAGE_TIMEFRAME)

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
        charter=_scenario_charter(second_entry="BOTH"),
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
        trend_alive=True,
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


def test_ladder_confirms_a_reclaim_close_the_old_in_band_needle_rejected():
    # M2-1 (the retired S2-2 clause): a bar that dipped into the rung and CLOSED ABOVE it used to be
    # read as "a breakout, not a rung resume" and refused. That is the strongest possible hold on a
    # ~1-profile-bin band, and refusing it is what made the confirmation a needle. It now CONFIRMS —
    # while the live mark is still what pins the fill to the rung (see the mark-not-in-band test).
    reclaim = _candle(open_=92.0, high=97.0, low=90.5, close=96.0)  # close 96 > band high 95
    facts = _classify(frame=_frame(mark_price=94.0), candles=(reclaim,))
    assert Situation.PLANNED_LADDER_READY in _situations(facts)


def _win_bar(minutes_ago, *, open_, high, low, close) -> CandleBar:
    """A closed bar ``minutes_ago`` minutes back (M3 organ) — for multi-bar window fixtures."""
    return CandleBar(
        open_time=NOW - timedelta(minutes=minutes_ago + 3),
        close_time=NOW - timedelta(minutes=minutes_ago),
        open=open_, high=high, low=low, close=close, volume=5.0,
    )


def test_ladder_confirms_when_the_dip_happened_earlier_in_the_window():
    # M2-1 core: the dip and the 확인봉 no longer have to be the SAME bar. Bar 1 dips into the rung
    # (low 90.5) and closes RED; bar 2 never reaches the rung but closes GREEN above it. Neither bar
    # alone satisfies the old single-bar rule, and together they are the ordinary "눌림 → 재개" shape.
    dipped_red = _win_bar(3, open_=94.0, high=95.0, low=90.5, close=92.0)
    resumed = _win_bar(0, open_=95.2, high=96.5, low=95.1, close=96.2)
    facts = _classify(
        frame=_frame(mark_price=94.0), candles=(dipped_red, resumed)
    )
    assert Situation.PLANNED_LADDER_READY in _situations(facts)


def test_ladder_window_is_invalidated_by_an_adverse_close_past_the_rung():
    # The discipline that replaces the in-band-close needle: ANY bar in the window that CLOSED below
    # the rung (LONG) means the structure was LOST, not tested — the window is void even though a dip
    # and a green last bar are both present (이탈 ≠ 눌림).
    lost = _win_bar(3, open_=92.0, high=94.0, low=88.0, close=89.0)  # close 89 < band low 90
    resumed = _win_bar(0, open_=91.0, high=94.5, low=90.8, close=94.0)
    facts = _classify(frame=_frame(mark_price=94.0), candles=(lost, resumed))
    assert Situation.PLANNED_LADDER_READY not in _situations(facts)


def test_ladder_window_dial_bounds_how_far_back_a_dip_counts():
    # The window is a real recency bound, not decoration: the same three bars confirm at the default
    # (3) and abstain at window=1, because the only dip sits outside the 1-bar window.
    dipped = _win_bar(6, open_=94.0, high=95.0, low=90.5, close=92.5)
    drifted = _win_bar(3, open_=95.5, high=96.0, low=95.2, close=95.4)
    resumed = _win_bar(0, open_=95.6, high=97.0, low=95.5, close=96.8)
    bars = (dipped, drifted, resumed)
    assert Situation.PLANNED_LADDER_READY in _situations(
        _classify(frame=_frame(mark_price=94.0), candles=bars)
    )
    assert Situation.PLANNED_LADDER_READY not in _situations(
        _classify(
            frame=_frame(mark_price=94.0),
            candles=bars,
            config=AddConfig(add_confirm_window_seconds=_ONE_MANAGE_BAR_SECONDS),
        )
    )


def test_ladder_confirmation_window_must_be_a_positive_int():
    from auto_trade.position.adds import _ladder_dip_hold_resume

    for bad in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            _ladder_dip_hold_resume(
                Side.LONG, (90.0, 95.0), (_LADDER_BAR_LONG,), window=bad
            )
    # U9-c: 선언은 초다. 0/음수/bool 은 물론, 관리 봉 1개(180s)보다 짧은 초도 거절된다
    # (파생 봉 수가 0 = 확인 창이 조용히 꺼지는 것).
    for bad in (0, -1, True, 179):
        with pytest.raises(ValueError):
            AddConfig(add_confirm_window_seconds=bad)


def test_ladder_window_short_symmetry():
    # SHORT mirror of both halves: an earlier spike INTO the rung (105, 110) + a red last bar
    # confirms; a close ABOVE the rung anywhere in the window voids it.
    short_rung = PlannedAddLeg(leg_id="ladder-rung-1", band=(105.0, 110.0))
    spiked = _win_bar(3, open_=104.0, high=106.0, low=103.5, close=105.5)
    resumed = _win_bar(0, open_=105.0, high=105.4, low=103.0, close=104.0)
    assert Situation.PLANNED_LADDER_READY in _situations(
        _classify(
            frame=_frame(side=Side.SHORT, mark_price=107.0),
            planned_add_leg=short_rung,
            candles=(spiked, resumed),
        )
    )
    lost = _win_bar(3, open_=109.0, high=112.0, low=108.0, close=111.0)  # close 111 > hi 110
    assert Situation.PLANNED_LADDER_READY not in _situations(
        _classify(
            frame=_frame(side=Side.SHORT, mark_price=107.0),
            planned_add_leg=short_rung,
            candles=(lost, resumed),
        )
    )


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
    # favorable_r 0.3 < proof 0.5 -> a loser/unproven add never pyramids (마틴게일 금지).
    assert Situation.PYRAMID_PROOF_READY not in _situations(_pyramid(favorable_r=0.3))


def test_pyramid_proof_gate_is_the_system_proof_ssot_not_a_second_literal():
    # PYR-1: the proof gate is DERIVED from lifecycle._DEFAULT_PROOF_R (== payoff.min_proven_r), so a
    # winner is pyramid-eligible from 0.5R — the Turtle window (+0.25/+0.5/+0.75R under a 2N stop),
    # not the retired 1.0R literal that only allowed adds after the pyramid was already over.
    assert _CONFIG.pyramid_proof_r == _DEFAULT_PROOF_R == PayoffConfig().min_proven_r
    # 0.5R <= fav < 1.0R now PRODUCES a pyramid candidate (the old 1.0R gate produced nothing here).
    assert Situation.PYRAMID_PROOF_READY in _situations(
        _pyramid(favorable_r=0.6, max_favorable_r=0.9)  # retrace 0.3, inside the band
    )
    assert Situation.PYRAMID_PROOF_READY in _situations(
        _pyramid(favorable_r=0.5, max_favorable_r=0.8)  # exactly at the proof gate
    )
    # ...and just below it still abstains (the gate is a floor, not a formality).
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=0.49, max_favorable_r=0.79)
    )


def test_pyramid_has_no_r_distance_upper_cap_turtle_bounds_by_unit_count():
    # PYR-1: the retired ``pyramid_favorable_max_r`` (2.0R) had no documented basis and blocked exactly
    # the strong trends Turtle adds into. Turtle bounds pyramiding by UNIT COUNT (pyramid_max_adds,
    # enforced on the durable consumed-rung set), so a deep winner is NOT gated by an R ceiling here.
    assert not hasattr(_CONFIG, "pyramid_favorable_max_r")
    assert _CONFIG.pyramid_max_adds == 3  # LEG1 + 3 adds = the 4-unit Turtle maximum
    assert Situation.PYRAMID_PROOF_READY in _situations(
        _pyramid(favorable_r=3.0, max_favorable_r=3.25)  # charter spacing/cap, past the old 2R ceiling
    )


def test_pyramid_abstains_on_retrace_too_deep():
    # peak 2.5, current 1.2 -> retrace 1.3 > the effective max (trend broken) -> no add.
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=1.2, max_favorable_r=2.5)
    )


def test_retrace_band_declaration_equals_its_effective_reach_f4():
    from auto_trade.position.charter import effective_giveback_cap_r
    charter_cap = effective_giveback_cap_r(
        _frame().position.charter, _DEFAULT_GIVEBACK_CAP, favorable_r=1.0, max_favorable_r=1.5,
    )

    # F4 (PYR-1): the declared upper bound used to be 1.0 while any retrace ABOVE the lifecycle
    # giveback cap (0.5) fires EXHAUSTION_GIVEBACK, which the caller feeds back as
    # ``pyramid_blocked_by_adverse_context`` -> the (0.5, 1.0] slice was 사문. The bound is now derived
    # from that SSOT, so declaration == effective reach.
    assert _CONFIG.rebound_retrace_max_r == _DEFAULT_GIVEBACK_CAP
    assert _CONFIG.effective_retrace_max_r == _DEFAULT_GIVEBACK_CAP
    # A retrace exactly AT the cap is still a live runner for both SSOTs (giveback fact is strict >).
    assert (
        _giveback_exhausted(
            1.0, 1.5, proof_r=_DEFAULT_PROOF_R, giveback_cap=_DEFAULT_GIVEBACK_CAP
        )
        is False
    )
    assert Situation.PYRAMID_PROOF_READY in _situations(
        _pyramid(favorable_r=1.5 - charter_cap, max_favorable_r=1.5)
    )
    # A declaration ABOVE the cap cannot widen the reachable band (the old 사문 range stays closed).
    wide = AddConfig(rebound_retrace_max_r=1.0)
    assert wide.effective_retrace_max_r == _DEFAULT_GIVEBACK_CAP
    # retrace 0.8 -> EXHAUSTION -> caller blocks the add
    assert (
        _giveback_exhausted(
            1.0, 1.8, proof_r=_DEFAULT_PROOF_R, giveback_cap=_DEFAULT_GIVEBACK_CAP
        )
        is True
    )
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=1.0, max_favorable_r=1.8, config=wide)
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
    from auto_trade.position.adds import _pyramid_retrace_ok

    assert (1.2 - 1.0) < 0.2
    assert _pyramid_retrace_ok(1.0, 1.2, _CONFIG)
    # A charter's actual spacing is authoritative over the legacy 0.2R lower edge.
    spacing = _frame().position.charter.add_ladder.spacing_r
    facts = _pyramid(favorable_r=1.0, max_favorable_r=1.0 + spacing)
    assert Situation.PYRAMID_PROOF_READY in _situations(facts)


# ===================== B1 structure-confirmed pyramid (끝물 필터 + continuation) =====================
# The pullback-resume mode still fires; B1 layers a 끝물 upper cap, exhaustion/barrier exclusion, a
# barrier-room gate, and a SECOND continuation-break fire mode — 대표님 2대 실패(끝물·즉시털림) 방지.
_BEARISH_BAR_LONG = _candle(open_=111.0, high=112.0, low=107.0, close=108.0)


def test_kkeutmul_defence_is_structural_after_the_r_cap_retired():
    # PYR-1: with the R-distance cap gone, a DEEP winner (2.1R) fires on a valid shallow retrace...
    assert Situation.PYRAMID_PROOF_READY in _situations(
        _pyramid(favorable_r=2.1, max_favorable_r=2.35)
    )
    # ...but every STRUCTURAL 끝물 guard still bars it there (대표님 실패① unchanged): an adverse/
    # exhaustion context, no barrier room, or (continuation mode) no forward objective.
    deep = dict(favorable_r=2.1, max_favorable_r=2.35)
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(**deep, pyramid_blocked_by_adverse_context=True)
    )
    assert Situation.PYRAMID_PROOF_READY not in _situations(_pyramid(**deep, barrier_room_ok=False))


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


def test_continuation_break_still_gated_by_adverse_context_and_room():
    # The new fire mode does NOT bypass any (structural) 끝물 safety filter.
    base = dict(favorable_r=1.2, max_favorable_r=1.25, continuation_break=True)
    assert Situation.PYRAMID_PROOF_READY not in _situations(_pyramid(**base, barrier_room_ok=False))
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(**base, pyramid_blocked_by_adverse_context=True)
    )
    # ...and a below-proof runner never fires off a continuation break either (proof gate is absolute).
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(favorable_r=0.4, max_favorable_r=0.45, continuation_break=True)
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


# ================= PYR-1 Turtle unit cap (pyramid_permission) ================
# Turtle bounds pyramiding by UNIT COUNT (4 units per market), which replaces the retired R-distance
# cap. The counter is the DURABLE consumed-rung set the app already reads (filled_add_rung_ids) — no
# new state — and LADDER rungs are not counted against it.


def test_pyramid_permission_issues_sequenced_units_up_to_the_cap():
    consumed: set[str] = set()
    for unit in range(_CONFIG.pyramid_max_adds):
        plan = pyramid_permission("scn-1", frozenset(consumed), _CONFIG)
        assert plan is not None, f"unit {unit} must be permitted (cap {_CONFIG.pyramid_max_adds})"
        assert plan.band is None  # permission-only: the winner anchors its own dynamic band
        assert plan.leg_id == f"pyramid:scn-1:{unit}"
        consumed.add(plan.leg_id)  # a filled add durably consumes its rung
    # The 4th pyramid (LEG1 + 3 adds = 4 units already on) is REFUSED.
    assert pyramid_permission("scn-1", frozenset(consumed), _CONFIG) is None


def test_pyramid_permission_never_reissues_a_consumed_rung_id():
    # 06 idempotency (leg_already_consumed) keys on the rung id, so the next unit must carry a FRESH id
    # while a zero-fill (never consumed) add simply re-issues the same one (clean-cancel re-open).
    first = pyramid_permission("scn-1", frozenset(), _CONFIG)
    assert pyramid_permission("scn-1", frozenset(), _CONFIG).leg_id == first.leg_id
    second = pyramid_permission("scn-1", frozenset({first.leg_id}), _CONFIG)
    assert second.leg_id != first.leg_id


def test_pyramid_permission_counts_legacy_unsequenced_ids():
    # A position carrying a pre-PYR-1 ``pyramid:<scenario>`` fill resumes at unit 1 (never re-using the
    # consumed id) and still lands under the same cap.
    plan = pyramid_permission("scn-1", frozenset({"pyramid:scn-1"}), _CONFIG)
    assert plan.leg_id == "pyramid:scn-1:1"
    legacy_full = frozenset({"pyramid:scn-1", "pyramid:scn-1:1", "pyramid:scn-1:2"})
    assert pyramid_permission("scn-1", legacy_full, _CONFIG) is None


def test_pyramid_unit_cap_ignores_ladder_rungs_and_other_scenarios():
    # A LADDER rung (a scenario-planned leg id) is NOT a Turtle unit — it never consumes pyramid budget
    # (and is itself produced on the untouched ladder path, which this cap does not gate). Neither does
    # another scenario's pyramid.
    others = frozenset({"add-leg-2", "leg-1", "pyramid:scn-2:0", "pyramid:scn-2:1", "pyramid:scn-2:2"})
    plan = pyramid_permission("scn-1", others, _CONFIG)
    assert plan is not None and plan.leg_id == "pyramid:scn-1:0"


def test_pyramid_permission_rejects_a_bad_config_or_scenario_id():
    with pytest.raises(ValueError):
        pyramid_permission("scn-1", frozenset(), object())
    with pytest.raises(ValueError):
        pyramid_permission("  ", frozenset(), _CONFIG)


# ========== PYR-1 cushion bound (proof_preserving_add_quantity_cap, quant S1) ==========
# max_favorable_r is recomputed each tick off the BLENDED average entry, so an add shrinks the peak R
# to fav_pre·Q/(Q+q). Below min_proven_r the runner trail abstains (BELOW_PROOF) — an add would freeze
# the trail protecting it. The bound makes the unit size depend on the profit cushion that pays for it.


def _trail_frame() -> ManageFrame:
    """The worked case's live frame: entry 100, stop 99.80, mark at the 0.6R peak (100.60)."""
    position = PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
        current_stop=99.80,
    )
    return ManageFrame(
        frame_id="frame-trail",
        observed_at=NOW,
        mark_price=100.60,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position,
    )


def _trail_candles():
    return tuple(
        _candle(open_=100.0 + i * 0.1, high=100.5 + i * 0.1, low=99.5 + i * 0.1, close=100.4 + i * 0.1)
        for i in range(20)
    )


def _peak_r_after_add(fav_pre: float, open_quantity: float, add_quantity: float) -> float:
    """peak_R after a fill of ``add_quantity`` at the peak price, in the fixed entry R unit.

    Mirrors app.manage_execution._favorable_r on the blended average entry:
    entry E=100, per-unit risk d=1 (stop 99.0), fill at the peak price P = E + fav_pre·d.
    """
    entry, risk_per_unit = 100.0, 1.0
    peak_price = entry + fav_pre * risk_per_unit
    blended_avg = (open_quantity * entry + add_quantity * peak_price) / (
        open_quantity + add_quantity
    )
    return (peak_price - blended_avg) / risk_per_unit


@pytest.mark.parametrize("fav", [0.5, 0.6, 0.75, 1.0, 1.5, 2.0, 3.7])
@pytest.mark.parametrize("open_quantity", [0.35, 1.0, 12.5])
def test_cushion_bound_keeps_a_proven_position_proven_property(fav, open_quantity):
    # THE INVARIANT: q <= q_max  =>  peak_R_post >= min_proven_r (equality at the boundary).
    cap = proof_preserving_add_quantity_cap(fav, open_quantity)
    assert cap is not None and cap >= 0.0
    if cap == 0.0:
        assert fav == pytest.approx(PayoffConfig().min_proven_r)
        return
    for quantity in (cap, cap * 0.5, cap * 0.01):
        peak_post = _peak_r_after_add(fav, open_quantity, quantity)
        # strict `<` is the trail's abstain test (payoff.noise_floored_stop_outcome), so equality passes
        assert not peak_post < PayoffConfig().min_proven_r, (fav, open_quantity, quantity)


def test_cushion_bound_worked_case_trail_stays_alive_where_a_full_unit_freezes_it():
    # Worked case (quant REFUTE): E=100, d=1, stop 99.80, fav 0.6, Q=1.0.
    cap = proof_preserving_add_quantity_cap(0.6, 1.0)
    assert cap == pytest.approx(0.2, rel=1e-6)  # 0.2Q, not the 1.0Q a min-combine could otherwise give
    bounded_peak = _peak_r_after_add(0.6, 1.0, cap)
    unbounded_peak = _peak_r_after_add(0.6, 1.0, 1.0)  # the 1:1 unit the S1 reproduced
    assert bounded_peak >= PayoffConfig().min_proven_r
    assert unbounded_peak == pytest.approx(0.3)  # < 0.5 -> the trail freezes

    # ...and the bound is still what keeps the position PROVEN on the shared bar, which is what the
    # pyramid's own gate (``pyramid_proof_r``) reads for the NEXT unit.
    #
    # M1-1 (2026-09-03) 정직화: the cushion no longer coincides with the TRAIL's gate. The trail now
    # arms at ``trail_proof_r`` (0.2 — a risk-REDUCING bar), so the unbounded 0.3 peak this case was
    # written around does NOT freeze the trail any more. The cushion therefore became STRICTER than
    # the trail requires — deliberately left that way in this slice: relaxing it would enlarge ADDs,
    # a risk-INCREASING change with no mandate. What is locked here is the direction: the cushion
    # preserves the shared bar, and the trail's own (lower) bar is cleared by BOTH peaks.
    frame = _trail_frame()
    candles = _trail_candles()
    cfg = PayoffConfig()
    assert cfg.trail_proof_r < cfg.min_proven_r
    accepted = noise_floored_stop_outcome(frame, candles, cfg, 100.0, bounded_peak)
    assert accepted.stop is not None and accepted.reason != STOP_ABSTAIN_BELOW_PROOF
    still_trailing = noise_floored_stop_outcome(frame, candles, cfg, 100.0, unbounded_peak)
    assert still_trailing.reason != STOP_ABSTAIN_BELOW_PROOF
    # The bar an unbounded 1:1 unit DOES break is the shared one the pyramid gate re-reads.
    assert unbounded_peak < cfg.min_proven_r <= bounded_peak
    frozen = noise_floored_stop_outcome(
        frame, candles, cfg, 100.0, cfg.trail_proof_r - 0.01
    )
    assert frozen.stop is None and frozen.reason == STOP_ABSTAIN_BELOW_PROOF


def test_cushion_bound_scales_continuously_with_the_cushion():
    # Turtle "이익이 커질수록 더 크게", continuous: the proof gate re-emerges as sizing at 0.5R.
    assert proof_preserving_add_quantity_cap(0.5, 1.0) == 0.0  # no unit is affordable
    assert proof_preserving_add_quantity_cap(0.75, 1.0) == pytest.approx(0.5, rel=1e-6)
    assert proof_preserving_add_quantity_cap(1.0, 1.0) == pytest.approx(1.0, rel=1e-6)
    assert proof_preserving_add_quantity_cap(2.0, 1.0) == pytest.approx(3.0, rel=1e-6)


def test_cushion_bound_absent_for_an_unproven_position_or_unusable_reads():
    # An unproven position (the LADDER lane's normal state) gets NO bound — an add cannot cost proof
    # that was never earned, and that lane's trail is already BELOW_PROOF.
    assert proof_preserving_add_quantity_cap(-0.8, 1.0) is None
    assert proof_preserving_add_quantity_cap(0.49, 1.0) is None
    # Unusable reads yield no bound either (the add's own gates abstain upstream).
    assert proof_preserving_add_quantity_cap(None, 1.0) is None
    assert proof_preserving_add_quantity_cap(float("nan"), 1.0) is None
    assert proof_preserving_add_quantity_cap(1.0, 0.0) is None


# ================= PYR-1 Turtle unit cap (pyramid_permission) ================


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


def test_add_config_rejects_a_band_whose_effective_reach_is_empty():
    # F4: a min at/above the giveback cap leaves NO reachable band even though the DECLARED max is
    # above it — rejected loudly instead of abstaining forever (사문 파라미터 재발 방지).
    with pytest.raises(ValueError, match="effective retrace max"):
        AddConfig(rebound_retrace_min_r=0.6, rebound_retrace_max_r=1.0)


@pytest.mark.parametrize("bad", [0, -1, 2.5, True])
def test_add_config_rejects_a_non_positive_int_unit_cap(bad):
    with pytest.raises(ValueError, match="pyramid_max_adds"):
        AddConfig(pyramid_max_adds=bad)


def test_planned_add_leg_rejects_inverted_band():
    with pytest.raises(ValueError):
        PlannedAddLeg(leg_id="x", band=(95.0, 90.0))


def test_planned_add_leg_rejects_empty_leg_id():
    with pytest.raises(ValueError):
        PlannedAddLeg(leg_id="  ", band=(90.0, 95.0))


# ==================== S5 — 통합 유닛 예산 · ATR 간격 · fav ceiling ====================


def test_s5_family_units_on_counts_both_namespaces_and_ignores_ladder():
    from auto_trade.position.adds import family_units_on

    consumed = frozenset(
        {
            "pyramid:scn-1:0",
            "pyramid:scn-1:1",
            "secondary:scn-9",
            "ladder-leg-uuid",  # scenario-planned ladder rung: NOT a unit
        }
    )
    assert family_units_on(consumed) == 3


def test_s5_unified_budget_caps_pyramid_across_families():
    from auto_trade.position.adds import family_units_on, pyramid_permission

    cfg = AddConfig()
    mixed = frozenset({"pyramid:scn-1:0", "secondary:a", "secondary:b"})
    assert family_units_on(mixed) == 3
    # Chartered budget 3: the pool is spent (1 pyramid + 2 secondary) -> no further pyramid.
    assert pyramid_permission("scn-1", mixed, cfg, unit_budget=3) is None
    # Legacy (no charter): the per-family cap sees only 1 pyramid unit -> permission granted.
    granted = pyramid_permission("scn-1", mixed, cfg, unit_budget=None)
    assert granted is not None and granted.leg_id == "pyramid:scn-1:1"
    # A budget with headroom grants, and the synthetic id still sequences on the PYRAMID count.
    roomy = pyramid_permission("scn-1", mixed, cfg, unit_budget=4)
    assert roomy is not None and roomy.leg_id == "pyramid:scn-1:1"


def test_s5_cushion_giveback_bound_caps_the_dilution_not_just_the_unit():
    # ⑧-1 (grok REFUTE 정정): the invariant is on the DILUTION — the leg-1 excursion a post-add
    # stop-out hands back, fav·q/(Q+q) — which must never exceed the charter giveback allowance
    # g = ceiling − proof (0.5R at the defaults). A mere input clamp bounds only the unit (1Q)
    # and leaves the dilution linear (fav/2); the q <= Q·g/(fav−g) bound makes the design's
    # "최대 반납 = giveback_cap" claim actually true, continuously (at fav == ceiling both caps
    # coincide at 1Q).
    from auto_trade.position.adds import proof_preserving_add_quantity_cap

    # Unbounded (legacy): fav 2.0 / proof 0.5 -> 3Q (linear in fav).
    assert proof_preserving_add_quantity_cap(2.0, 1.0, proof_r=0.5) == pytest.approx(
        3.0, rel=1e-6
    )
    for fav, expected_q in ((1.0, 1.0), (1.5, 0.5), (2.0, 1.0 / 3.0), (3.0, 0.2)):
        q = proof_preserving_add_quantity_cap(
            fav, 1.0, proof_r=0.5, giveback_bound_r=0.5
        )
        assert q == pytest.approx(expected_q, rel=1e-5), fav
        dilution = fav - fav * 1.0 / (1.0 + q)
        assert dilution <= 0.5 + 1e-9, fav  # hand-back never exceeds the giveback allowance
    # Below the binding point the proof-preserving cap governs unchanged (byte-identical).
    assert proof_preserving_add_quantity_cap(
        0.8, 1.0, proof_r=0.5, giveback_bound_r=0.5
    ) == pytest.approx(proof_preserving_add_quantity_cap(0.8, 1.0, proof_r=0.5))


def test_s5_retrace_min_override_is_the_charter_spacing():
    from auto_trade.position.adds import _pyramid_retrace_ok

    cfg = AddConfig()  # book min 0.2
    # retrace 0.3: inside the book band...
    assert _pyramid_retrace_ok(0.7, 1.0, cfg) is True
    # ...but BELOW a tight-stop charter's ATR spacing (0.5/kappa, e.g. kappa 0.5 -> 1.0R min):
    # 0.08-ATR noise is no longer a "pullback" for that position.
    assert _pyramid_retrace_ok(0.7, 1.0, cfg, retrace_min_r=1.0) is False
    # None = book dial, byte-identical.
    assert _pyramid_retrace_ok(0.7, 1.0, cfg, retrace_min_r=None) is True


def test_s5_zero_budget_blocks_both_families_outright():
    # RANGE-born MR charter: units = 1 - 1(range penalty) = 0 -> the pool affords nothing.
    from auto_trade.position.adds import pyramid_permission
    from auto_trade.position.secondary import secondary_add_cap_reached

    cfg = AddConfig()
    assert pyramid_permission("scn-1", frozenset(), cfg, unit_budget=0) is None
    assert secondary_add_cap_reached(frozenset(), cfg, unit_budget=0) is True


def test_s5_chartered_pullback_band_is_never_empty_across_the_kappa_sweep():
    # safety REFUTE F2: with the book-R declared ceiling min'ed in, every kappa < 1 charter had an
    # EMPTY band (spacing 0.5/k > 0.5R book max) — the 71% policy-floor cohort lost the pullback
    # 불타기 mode silently. Chartered upper = the position-normalized giveback cap, and S2's
    # per-rung ATR noise floor guarantees cap >= spacing, so a retrace AT the spacing edge is
    # always eligible.
    from auto_trade.position.adds import _pyramid_retrace_ok
    from auto_trade.position.charter import (
        effective_giveback_cap_r,
        effective_rebound_retrace_min_r,
    )
    from tests.auto_trade.position.test_charter_thresholds import _charter

    cfg = AddConfig()
    for stop, atr in ((1.25, 2.5), (2.0, 2.5), (2.5, 2.5), (5.0, 2.5), (12.5, 2.5)):
        charter = _charter(stop=stop, atr=atr)
        spacing = effective_rebound_retrace_min_r(
            charter, cfg.rebound_retrace_min_r, book_default=AddConfig().rebound_retrace_min_r
        )
        cap = effective_giveback_cap_r(charter, 0.5, favorable_r=0.0, max_favorable_r=0.0)
        assert cap + 1e-9 >= spacing, (stop / atr, spacing, cap)
        # a retrace exactly at the spacing edge fires (band non-empty end to end)
        assert _pyramid_retrace_ok(
            1.0, 1.0 + spacing, cfg, giveback_cap=cap, retrace_min_r=spacing
        ) is True, stop / atr


def test_s5_tightened_operator_dial_still_binds_a_chartered_position():
    # quant REFUTE S2-3 (FIX-1): an operator who TIGHTENS the registered per-family cap must keep
    # steering chartered positions — the unified budget rides ON TOP of the dials, never replaces
    # them (the kill add-rate ceiling derives from the same dial; decoupling would trip freq-kill
    # on normal activity).
    from auto_trade.position.adds import pyramid_permission
    from auto_trade.position.secondary import secondary_add_cap_reached

    tight = AddConfig(pyramid_max_adds=1, secondary_max_adds_per_position=1)
    one_pyramid = frozenset({"pyramid:scn-1:0"})
    assert pyramid_permission("scn-1", one_pyramid, tight, unit_budget=3) is None
    one_secondary = frozenset({"secondary:a"})
    assert secondary_add_cap_reached(one_secondary, tight, unit_budget=3) is True


def test_s6_structural_retest_hold_is_the_two_bar_break_retest_shape():
    # F5-D (owner P3 row): 돌파→되돌림→구조 홀드 확인→추가, judged on TWO closed bars. The strong
    # confirmation = the last bar dips INTO the band and closes back ABOVE it (S3b rejection
    # mirror); an in-band close = a level still being FOUGHT (the band is ~1 profile bin ≪ fee
    # floor — quant); a bar that never reached the band is a bare ride, not a retest.
    from datetime import timedelta

    from auto_trade.position.adds import _structural_retest_hold
    from tests.auto_trade.position.test_payoff import WM

    band = (100.0, 104.0)

    def bar(open_, high, low, close, minutes_ago=3):
        return CandleBar(
            open_time=WM - timedelta(minutes=minutes_ago + 3),
            close_time=WM - timedelta(minutes=minutes_ago),
            open=open_, high=high, low=low, close=close, volume=10.0,
        )

    prior_clear = bar(104.5, 106.0, 104.2, 105.0, minutes_ago=6)  # closed ABOVE the band
    hold = bar(103.2, 105.5, 103.0, 104.8, minutes_ago=3)  # dipped in, closed back above, green
    assert _structural_retest_hold(Side.LONG, band, (prior_clear, hold)) is True
    fought = bar(101.5, 105.5, 101.0, 103.0, minutes_ago=3)  # closed INSIDE the band = fought
    assert _structural_retest_hold(Side.LONG, band, (prior_clear, fought)) is False
    no_dip = bar(105.0, 106.5, 104.5, 106.0, minutes_ago=3)  # never reached the band
    assert _structural_retest_hold(Side.LONG, band, (prior_clear, no_dip)) is False
    no_prior_clear = bar(103.0, 105.5, 102.0, 103.5, minutes_ago=6)  # prior closed inside
    assert _structural_retest_hold(Side.LONG, band, (no_prior_clear, hold)) is False
    assert _structural_retest_hold(Side.LONG, band, (hold,)) is False  # needs two closed bars
    # SHORT mirror.
    s_band = (96.0, 100.0)
    s_prior = bar(95.5, 95.8, 94.0, 95.0, minutes_ago=6)  # closed BELOW the band
    s_hold = bar(95.0, 97.0, 94.5, 95.2, minutes_ago=3)  # wick into the band, closed back below, red
    assert _structural_retest_hold(Side.SHORT, s_band, (s_prior, s_hold)) is False  # close 95.2 > open 95.0 → not red
    s_hold_red = bar(95.5, 97.0, 94.5, 95.2, minutes_ago=3)
    assert _structural_retest_hold(Side.SHORT, s_band, (s_prior, s_hold_red)) is True


def test_s6_trigger_label_names_the_branch_that_actually_passed():
    # grok S2: continuation_break WITHOUT a forward barrier does not pass the continuation branch —
    # when only the retest branch passes, the evidence must say broken_level_retest, never steal
    # the continuation label (저널/학습 귀인).
    from datetime import timedelta

    from tests.auto_trade.position.test_payoff import WM, _frame, _position

    band = (100.0, 104.0)
    prior_clear = CandleBar(
        open_time=WM - timedelta(minutes=9), close_time=WM - timedelta(minutes=6),
        open=104.5, high=106.0, low=104.2, close=105.0, volume=10.0,
    )
    hold = CandleBar(
        open_time=WM - timedelta(minutes=6), close_time=WM - timedelta(minutes=3),
        open=103.2, high=105.5, low=103.0, close=104.8, volume=10.0,
    )
    facts = classify_add_situations(
        _frame(mark_price=105.0, position=replace(
            _position(side=Side.LONG, entry_price=98.0),
            charter=_scenario_charter(second_entry="PYRAMID_ADD"),
        )),
        planned_add_leg=PlannedAddLeg(leg_id="pyramid:scn-1:0", band=None),
        has_unknown_orders=False,
        blocking_fact_present=False,
        trend_alive=True,
        favorable_r=0.8,
        max_favorable_r=0.85,  # retrace 0.05 < spacing 0.2 -> pullback branch does NOT pass
        momentum_value=0.5,
        candles=(prior_clear, hold),
        config=AddConfig(),
        favorability=0.5,
        continuation_break=True,   # break flag up but...
        forward_barrier=False,     # ...no forward objective -> continuation branch FAILS
        barrier_room_ok=True,
        retest_level_band=band,    # retest branch PASSES (2-bar hold shape)
    )
    assert facts and facts[0].situation is Situation.PYRAMID_PROOF_READY
    assert any("trigger:broken_level_retest" in ref for ref in facts[0].evidence_refs)


def test_s6_band_prefers_structure_and_clips_above_the_stop():
    # quant F2: an unclipped band.lo below a ratcheted stop would trip 06 F3 every tick. The
    # structure-first band clips its far edge to the protective side of current_stop.
    from datetime import timedelta

    from auto_trade.position.adds import pyramid_add_band
    from tests.auto_trade.position.test_payoff import WM, _frame, _position

    band = (100.0, 104.0)
    plain = _frame(mark_price=110.0, position=_position(side=Side.LONG, entry_price=98.0))
    resume = CandleBar(
        open_time=WM - timedelta(minutes=3), close_time=WM,
        open=108.0, high=110.5, low=107.5, close=110.0, volume=10.0,
    )
    assert pyramid_add_band(plain, (resume,), AddConfig(), retest_level_band=band) == (100.0, 110.0)
    ratcheted = _frame(
        mark_price=110.0,
        position=_position(side=Side.LONG, entry_price=98.0, current_stop=102.0),
    )
    lo, hi = pyramid_add_band(ratcheted, (resume,), AddConfig(), retest_level_band=band)
    assert lo > 102.0 and hi == 110.0  # clipped just above the stop (nextafter)


# ── B5 F-2 + safety S1-1 합성 바운드 단위 잠금 (2026-07-27) ─────────────────────────────
# 판정축 = 트레일이 읽는 peak. 합성: fav ≥ proof 는 레거시 fav-only 해(완화 0 잠금),
# peak ≥ proof > fav 만 정확 peak해(구 None-무제한 구멍 봉합).


def test_composite_cap_never_loosens_the_proven_runner_arm():
    """safety S1-1 잠금: fav ≥ proof 이면 peak 가 아무리 높아도 레거시 해와 정확히 같다 —
    정확 peak해(이 예에선 2.33Q)로의 순완화를 금지하는 등가 핀."""
    legacy = proof_preserving_add_quantity_cap(1.0, 1.0, proof_r=0.5)
    with_peak = proof_preserving_add_quantity_cap(
        1.0, 1.0, proof_r=0.5, max_favorable_r=1.2
    )
    assert legacy == with_peak == pytest.approx(1.0, rel=1e-6)


def test_composite_cap_bounds_the_proven_pullback_arm():
    """B5 F-2 잠금: peak 0.8 ≥ proof 0.5 > fav 0.4 — 구 판정은 None(무제한, 트레일은 peak 로
    무장돼 있는데 캡만 빠지는 S1). 정확해 q ≤ Q(0.8−0.5)/(0.5+0.4−0.8) = 3.0."""
    cap = proof_preserving_add_quantity_cap(0.4, 1.0, proof_r=0.5, max_favorable_r=0.8)
    assert cap == pytest.approx(3.0, rel=1e-6)


def test_composite_cap_deep_pullback_needs_no_finite_bound():
    """분모 ≤ 0 (체결이 peak 보다 ≥proof 아래): 유닛마다 proof 이상 헤드룸을 실어 희석 불가 —
    이 팔에서는 유한 바운드가 불필요(None)."""
    assert (
        proof_preserving_add_quantity_cap(0.1, 1.0, proof_r=0.5, max_favorable_r=0.8)
        is None
    )


def test_composite_cap_unproven_on_the_peak_axis_is_none():
    """peak < proof — 트레일 자신이 BELOW_PROOF 인 진짜 미증명: 잃을 proof 가 없어 None."""
    assert (
        proof_preserving_add_quantity_cap(0.2, 1.0, proof_r=0.5, max_favorable_r=0.4)
        is None
    )


def test_composite_cap_missing_peak_keeps_legacy_judgment():
    """peak 결측(레거시 행) = fav-only 판정 그대로 — byte-identical 레거시 거동."""
    assert proof_preserving_add_quantity_cap(0.4, 1.0, proof_r=0.5) is None
    assert proof_preserving_add_quantity_cap(
        0.8, 1.0, proof_r=0.5
    ) == pytest.approx(0.6, rel=1e-6)


def test_composite_cap_stale_peak_below_fav_clamps_to_fav():
    """단조 store 계약상 peak < fav 는 읽기 아티팩트 — fav 로 클램프(실현가능 최소 peak =
    가장 보수적 앵커). fav ≥ proof 라 레거시 팔과 동일해진다."""
    assert proof_preserving_add_quantity_cap(
        0.8, 1.0, proof_r=0.5, max_favorable_r=0.3
    ) == pytest.approx(0.6, rel=1e-6)


# ── B6 F-1: 트레일 바(0.2R)까지 함께 잠그는 2-bar min (2026-09-03) ──────────────────────
# M1-1 이 트레일 무장 바를 0.5R -> 0.2R 로 분리한 뒤, 캡만 0.5R 로 판정하면
# peak ∈ [0.2, 0.5) 구간에서 "트레일은 무장됐는데 캡은 꺼짐"이 된다.


def test_cap_binds_on_the_trail_bar_while_the_pyramid_bar_is_unproven():
    """peak 0.35R: 피라미드 바(0.5)로는 미증명(None)이지만 트레일(0.2)은 이미 무장 —
    캡은 트레일 바 기준으로 물려 체결 후 peak_R_post 가 그 바 아래로 안 내려간다."""
    single_bar = proof_preserving_add_quantity_cap(0.35, 1.0, proof_r=0.5)
    assert single_bar is None  # 구 거동 = 무제한
    cap = proof_preserving_add_quantity_cap(0.35, 1.0, proof_r=0.5, trail_proof_r=0.2)
    assert cap == pytest.approx(0.75, rel=1e-6)
    # 체결이 mark(=peak)에서 나면 peak_R_post = fav·Q/(Q+q) — 트레일 바 이상이어야 한다.
    peak_post = 0.35 * 1.0 / (1.0 + cap)
    assert peak_post >= 0.2


def test_cap_is_none_below_every_bar():
    """peak 0.15R: 트레일 바(0.2)에도 못 미치면 잃을 proof 자체가 없다 — 종전대로 None."""
    assert (
        proof_preserving_add_quantity_cap(0.15, 1.0, proof_r=0.5, trail_proof_r=0.2)
        is None
    )


def test_the_pyramid_bar_still_governs_once_the_position_is_proven_on_it():
    """peak 0.7R: 피라미드 바에서 이미 증명된 포지션은 그 바의 판정이 트레일 불변식을 함의한다
    (peak_post ≥ 0.5 > 0.2). 트레일 바를 더해도 값은 종전 그대로여야 한다."""
    legacy = proof_preserving_add_quantity_cap(0.7, 1.0, proof_r=0.5)
    both = proof_preserving_add_quantity_cap(0.7, 1.0, proof_r=0.5, trail_proof_r=0.2)
    assert legacy == both == pytest.approx(0.4, rel=1e-6)


def test_the_trail_bar_does_not_tighten_the_proven_runner_pullback_arm():
    """B5 F-2 코호트 무변경 잠금: peak 0.8 ≥ proof 0.5 > fav 0.4 는 피라미드 바가 이미
    유한 바운드(3.0Q, 착지 peak_post = 0.5)를 싣는다. 여기에 트레일 바의 ARM-1(비관적
    fill-at-peak) 모델을 겹치면 1.0Q 로 3배 조여지는데, 그 조임 뒤엔 지켜야 할 불변식이
    없다 — 이전 슬라이스가 의도적으로 연 코호트를 조용히 되돌리지 않는다."""
    governed = proof_preserving_add_quantity_cap(
        0.4, 1.0, proof_r=0.5, max_favorable_r=0.8, trail_proof_r=0.2
    )
    assert governed == pytest.approx(3.0, rel=1e-6)


def test_cap_rejects_a_degenerate_trail_bar():
    """트레일 바도 proof_r 과 같은 계약(유한·양수) — 조용한 무시 금지."""
    with pytest.raises(ValueError):
        proof_preserving_add_quantity_cap(0.7, 1.0, proof_r=0.5, trail_proof_r=0.0)


@pytest.mark.parametrize("second_entry", ["NONE", "PULLBACK_ADD", "PYRAMID_ADD", "BOTH"])
def test_second_entry_declaration_gates_each_producer(second_entry):
    frame = _frame(mark_price=94.0)
    frame = replace(frame, position=replace(frame.position, charter=replace(
        frame.position.charter, second_entry=second_entry,
    )))
    assert (Situation.PLANNED_LADDER_READY in _situations(_classify(frame=frame))) == (
        second_entry in {"PULLBACK_ADD", "BOTH"}
    )
    pyramid = replace(frame, mark_price=111.0)
    kwargs = dict(frame=pyramid, candles=(_RESUME_BAR_LONG,), favorable_r=1.0,
                  max_favorable_r=1.0, momentum_value=0.5, continuation_break=True)
    assert (Situation.PYRAMID_PROOF_READY in _situations(_classify(**kwargs))) == (
        second_entry in {"PYRAMID_ADD", "BOTH"}
    )
    assert _classify(frame=frame, blocking_fact_present=True) == ()
    assert _classify(**kwargs, blocking_fact_present=True) == ()
    assert Situation.PYRAMID_PROOF_READY not in _situations(_classify(**kwargs, trend_alive=False))
    assert _classify(frame=replace(frame, position=replace(frame.position, charter=None))) == ()


def test_pyramid_only_policy_reaches_proof_without_a_ladder_rung():
    frame = _frame(mark_price=111.0)
    frame = replace(frame, position=replace(frame.position, charter=replace(
        frame.position.charter, second_entry="PYRAMID_ADD",
    )))
    kwargs = dict(frame=frame, planned_add_leg=PlannedAddLeg("pyramid-permission", None),
                  candles=(_RESUME_BAR_LONG,), favorable_r=1.0, max_favorable_r=1.0,
                  momentum_value=0.5, continuation_break=True)
    facts = _situations(_classify(**kwargs))
    assert Situation.PYRAMID_PROOF_READY in facts
    assert Situation.PLANNED_LADDER_READY not in facts
    assert _classify(**kwargs, blocking_fact_present=True) == ()
