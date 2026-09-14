"""Slice 42i-d service integration: soft facts flow into ``run_manage_tick`` end to end.

These assert the *composed* behavior the hard-fact ``test_service.py`` does not cover: the soft
classifier's facts join the hard tuple, the resolver ranks them in the shared lattice, and the
service injects the profit-protect geometry (breakeven move / structure trail) the selected TIGHTEN
needs — or journals a visible skip when no stop candidate improves. A hard fact always outranks a
concurrent soft fact (lattice no-regression).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.position.conviction import Conviction
from auto_trade.position.intent import FlattenDirective, ReduceDirective, TightenDirective
from auto_trade.position.models import (
    ManageAction,
    ProposedGeometry,
    Situation,
    SituationFact,
)
from auto_trade.position.priority import resolve_manage_action
from auto_trade.position.payoff import (
    STOP_ABSTAIN_BELOW_PROOF,
    STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT,
    STOP_ABSTAIN_FLOOR_UNUSABLE,
    STOP_ABSTAIN_NO_ANCHOR,
    STOP_ABSTAIN_NO_IMPROVEMENT,
    STOP_ABSTAIN_PEAK_UNAVAILABLE,
    STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE,
    STOP_ABSTAIN_RUNG_PRESERVED,
    STOP_CANDIDATE_ACCEPTED,
    PayoffConfig,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import (
    REASON_NO_STOP_CANDIDATE,
    REASON_STOP_CANDIDATE_REJECTED,
    ManageTickPlan,
    _assemble_directive,
    _tighten_stop_candidate,
    no_stop_candidate_reason,
    run_manage_tick,
)
from auto_trade.market_data.models import CandleBar, MarketRegime
from auto_trade.strategies.models import Side

BASE = datetime(2026, 7, 1, tzinfo=timezone.utc)
NOW = datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc)
_TRAIL_CFG = PayoffConfig(atr_period=2, swing_pivot_k=1)
_NEUTRAL = Conviction(delta=0.0, n_groups=0)
_TTL = 300.0


# ---------------------------------------------------------------- builders


def _bar(index: int, low: float, high: float) -> CandleBar:
    mid = (low + high) / 2.0
    return CandleBar(
        open_time=BASE + timedelta(hours=index),
        close_time=BASE + timedelta(hours=index + 1),
        open=mid,
        high=high,
        low=low,
        close=mid,
        volume=10.0,
    )


def _flat_rising_candles(width: float = 30.0):
    # Strictly rising lows -> no confirmed swing pivots; wide range -> ATR == width (parity with
    # test_payoff::_flat_rising_candles), so the trail rests on the VPVR anchor alone.
    lows = [100.0, 101.0, 102.0, 103.0, 104.0]
    # Truncate to the coherent watermark: the last close_time must be <= NOW (5h). Index 4 closes at
    # BASE+5h == NOW, so the series is closed-bar-valid for the service's lookahead guard.
    return tuple(_bar(i, low, low + width) for i, low in enumerate(lows))


def _hvn_support(lo: float, mid: float, hi: float) -> Level:
    return Level(
        id=f"lvl-support-{lo}",
        symbol="BTCUSDT",
        role=LevelRole.SUPPORT,
        kind=LevelKind.VPVR_HVN,
        lo=lo,
        mid=mid,
        hi=hi,
        base_strength=0.8,
        uncertainty=0.1,
        evidence=LevelEvidence(),
        provenance=(
            LevelProvenance(
                source="vpvr",
                timeframe="1h",
                observed_at=NOW,
                confirmed_at=NOW,
                input_frame_id="frame-lvl",
            ),
        ),
    )


def _book(*, supports=(), quality=LevelBookQuality.VALID, abstained=()) -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-lvl",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="fp",
        supports=tuple(supports),
        resistances=(),
        nodes=(),
        quality=quality,
        structure_abstained_timeframes=tuple(abstained),
    )


def _unusable_book() -> LevelBook:
    return _book(quality=LevelBookQuality.UNUSABLE)


def _position(
    *,
    side: Side = Side.LONG,
    entry_price: float = 100.0,
    open_quantity: float = 1.0,
    current_stop=None,
    liquidation_guard_price=70.0,
    take_profit_1=None,
    initial_quantity=None,
) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=1,
        symbol="BTCUSDT",
        side=side,
        entry_price=entry_price,
        open_quantity=open_quantity,
        scenario_id="scn-1",
        leg_id="leg-1",
        current_stop=current_stop,
        liquidation_guard_price=liquidation_guard_price,
        take_profit_1=take_profit_1,
        initial_quantity=initial_quantity,
    )


def _frame(position: PositionSnapshot, *, mark_price: float, kill: bool = False) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark_price,
        kill_exit_required=kill,
        protected_quantity=position.open_quantity,
        position=position,
    )


def _run(frame: ManageFrame, *, candles=(), level_book=None, conviction=_NEUTRAL, config=None, **soft) -> ManageTickPlan:
    return run_manage_tick(
        frame,
        candles=candles,
        level_book=level_book if level_book is not None else _unusable_book(),
        conviction=conviction,
        config=config or PayoffConfig(),
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=soft.pop("has_unknown_orders", False),
        **soft,
    )


# ---------------------------------------------------- BREAKEVEN_EARNED -> BE tighten


def test_breakeven_earned_tightens_the_stop_to_breakeven() -> None:
    # favorable_r 1.0 >= be_earn_r, stop below entry, survived enough bars -> BE move to entry.
    position = _position(current_stop=98.0)
    plan = _run(
        _frame(position, mark_price=105.0),
        favorable_r=1.0,
        max_favorable_r=1.0,
        bars_held=5,
    )
    assert plan.decision.situation is Situation.BREAKEVEN_EARNED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert isinstance(plan.directive, TightenDirective)
    # The BE move is to NET-BE (entry 100 x (1+f)/(1-f) = 100.10005, #3 + FEE-1), CAS-improved from
    # recorded 98.
    assert plan.directive.approval.stop_price == pytest.approx(100.1000500250125, abs=1e-9)
    assert plan.reason == "accepted"


def test_breakeven_elect_falls_back_to_the_trail_when_the_be_producer_abstains() -> None:
    # R earned the BE candidate even without an elapsed-bar count. The existing ATR
    # floor clamps that candidate at 95, above the weaker structure-only trail at 85.
    position = _position(current_stop=80.0)
    plan = _run(
        _frame(position, mark_price=110.0),
        candles=_flat_rising_candles(),
        level_book=_book(supports=(_hvn_support(100.0, 102.0, 104.0),)),
        config=_TRAIL_CFG,
        favorable_r=1.0,
        max_favorable_r=1.2,  # giveback 0.2 < cap -> EXHAUSTION does NOT fire (the old gate's miss)
    )
    assert plan.decision.situation is Situation.BREAKEVEN_EARNED
    assert Situation.EXHAUSTION_GIVEBACK not in plan.decision.suppressed_situations
    assert isinstance(plan.directive, TightenDirective)
    assert plan.directive.approval.stop_price == pytest.approx(95.0)


def test_breakeven_elect_keeps_the_more_protective_of_be_and_trail() -> None:
    # Both producers available: net-BE (~100.10) vs the structure trail (anchor 130 - buffer 15 = 115).
    # The LONG-more-protective (higher) level wins — installing the BE floor here would have thrown
    # away 15 points of locked profit.
    position = _position(current_stop=80.0)
    plan = _run(
        _frame(position, mark_price=150.0),
        candles=_flat_rising_candles(),
        level_book=_book(supports=(_hvn_support(130.0, 132.0, 134.0),)),
        config=_TRAIL_CFG,
        favorable_r=1.0,
        max_favorable_r=1.2,
        bars_held=5,
    )
    assert plan.decision.situation is Situation.BREAKEVEN_EARNED
    assert isinstance(plan.directive, TightenDirective)
    assert plan.directive.approval.stop_price == pytest.approx(115.0)


def test_breakeven_earned_without_a_bar_count_still_protects() -> None:
    position = _position(current_stop=98.0)
    plan = _run(_frame(position, mark_price=105.0), favorable_r=1.0, max_favorable_r=1.0)
    assert plan.decision.situation is Situation.BREAKEVEN_EARNED
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert isinstance(plan.directive, TightenDirective)
    assert plan.reason == "accepted"


def test_a_double_abstain_with_identical_codes_collapses_to_one() -> None:
    # A duplicated code carries no information and would split the census bucket, so equal reasons
    # collapse. Driven through the candidate lane directly: a stop at 105 is already beyond net-BE
    # (100.08 -> BE ``no_improvement``) AND tighter than the trail level (85 -> trail
    # ``no_improvement``), which the fact lane cannot elect (a stop past net-BE suppresses the fact).
    position = _position(current_stop=105.0)
    outcome = _tighten_stop_candidate(
        Situation.BREAKEVEN_EARNED,
        _frame(position, mark_price=110.0),
        level_book=_book(supports=(_hvn_support(100.0, 102.0, 104.0),)),
        candles=_flat_rising_candles(),
        conviction=_NEUTRAL,
        config=_TRAIL_CFG,
        bars_held=5,
        max_favorable_r=1.2,
    )
    assert outcome.stop is None
    assert outcome.reason == STOP_ABSTAIN_NO_IMPROVEMENT
    assert no_stop_candidate_reason(outcome.reason) == (
        f"{REASON_NO_STOP_CANDIDATE}:{STOP_ABSTAIN_NO_IMPROVEMENT}"
    )


# ------------------------------------------------ EXHAUSTION_GIVEBACK -> structure trail


def test_exhaustion_giveback_tightens_to_the_structure_trail() -> None:
    # peak 1.2 >= proof, giveback 0.6 >= cap -> EXHAUSTION -> the structure-anchored trail.
    position = _position(current_stop=80.0)
    plan = _run(
        _frame(position, mark_price=110.0),
        candles=_flat_rising_candles(),
        level_book=_book(supports=(_hvn_support(100.0, 102.0, 104.0),)),
        config=_TRAIL_CFG,
        favorable_r=0.6,
        max_favorable_r=1.2,
    )
    assert plan.decision.situation is Situation.EXHAUSTION_GIVEBACK
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert isinstance(plan.directive, TightenDirective)
    # Anchor 100 (HVN lo) minus a 15 ATR buffer (ATR 30 * 0.5 * conviction-scale 1.0) = 85.
    assert plan.directive.approval.stop_price == pytest.approx(85.0)


def test_exhaustion_giveback_without_a_structural_anchor_journals_a_skip() -> None:
    # EXHAUSTION fires but the book is unusable and there are no candles -> the trail abstains ->
    # a visible journaled skip, never a crash.
    position = _position(current_stop=80.0)
    plan = _run(
        _frame(position, mark_price=110.0),
        favorable_r=0.6,
        max_favorable_r=1.2,
    )
    assert plan.decision.situation is Situation.EXHAUSTION_GIVEBACK
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert plan.directive is None
    assert plan.reason == no_stop_candidate_reason(STOP_ABSTAIN_NO_ANCHOR)


def test_tighten_skip_reports_no_improvement_when_the_stop_is_already_tighter() -> None:
    # F8 code 3/4: the trail DID compute a level (anchor 100 - buffer 15 = 85) but the recorded stop
    # (90) is already tighter, so no-retreat blocks it. Journaling this as the same string as
    # "no anchor existed" is what made the 63% bucket unattributable.
    position = _position(current_stop=90.0)
    plan = _run(
        _frame(position, mark_price=110.0),
        candles=_flat_rising_candles(),
        level_book=_book(supports=(_hvn_support(100.0, 102.0, 104.0),)),
        config=_TRAIL_CFG,
        favorable_r=0.6,
        max_favorable_r=1.2,
    )
    assert plan.decision.situation is Situation.EXHAUSTION_GIVEBACK
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert plan.directive is None
    assert plan.reason == no_stop_candidate_reason(STOP_ABSTAIN_NO_IMPROVEMENT)


def test_tighten_skip_reports_the_cap_as_unprovable_without_an_invalidation() -> None:
    # The trail level (85) improves on the recorded stop (80) and clears the noise floor, but the
    # position is LARGER than it opened and not yet safely in profit at the new average, so the
    # scaling cap is active. RUN-1: with NO invalidation price the cap cannot be COMPUTED, so the
    # withheld stop is a data state (``rung_cap_unavailable``) that never resolves on its own — not
    # the self-resolving policy hold (``rung_preserved``) the F8 cut lumped it with.
    position = _position(current_stop=80.0, open_quantity=2.0, initial_quantity=1.0)
    plan = _run(
        _frame(position, mark_price=110.0),
        candles=_flat_rising_candles(),
        level_book=_book(supports=(_hvn_support(100.0, 102.0, 104.0),)),
        config=_TRAIL_CFG,
        favorable_r=0.6,
        max_favorable_r=1.2,
    )
    assert plan.decision.situation is Situation.EXHAUSTION_GIVEBACK
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert plan.directive is None
    assert plan.reason == no_stop_candidate_reason(STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE)


def test_the_tighten_candidate_lane_separates_the_floor_from_the_producer() -> None:
    # RUN-1, the 25%-of-the-census collision. SAME lane, SAME code name, TWO stages:
    #  (1) the trail's own level does not beat the recorded stop -> the STRUCTURE never advanced;
    #  (2) the trail's level DOES beat it, and the noise-floor clamp takes it back inside -> the
    #      FLOOR is the binding constraint.
    # A tightened conviction buffer (delta=-1 -> 0.6x, so buffer 9 < the 15 floor) is what lets the
    # producer accept a level the floor then clamps away.
    book = _book(supports=(_hvn_support(108.0, 109.0, 109.5),))
    tight_conviction = Conviction(delta=-1.0, n_groups=2)
    floor_bound = _tighten_stop_candidate(
        Situation.EXHAUSTION_GIVEBACK,
        _frame(_position(current_stop=97.0), mark_price=110.0),
        level_book=book,
        candles=_flat_rising_candles(),
        conviction=tight_conviction,
        config=_TRAIL_CFG,
        bars_held=5,
        max_favorable_r=1.2,
    )
    assert floor_bound.stop is None
    assert floor_bound.reason == STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT
    producer_bound = _tighten_stop_candidate(
        Situation.EXHAUSTION_GIVEBACK,
        # recorded stop 99.5 is already tighter than the trail level (108 - 9 = 99).
        # U15: entry 115 puts the net-BE line (~115.07) ABOVE the 108 anchor, so the
        # structure-proven-breakeven floor is inert and the PRODUCER is honestly the binding stage.
        # (With an anchor above break-even the candidate is lifted to the line and the FLOOR becomes
        # the binding stage instead — locked by the case below.)
        _frame(_position(entry_price=115.0, current_stop=99.5), mark_price=110.0),
        level_book=book,
        candles=_flat_rising_candles(),
        conviction=tight_conviction,
        config=_TRAIL_CFG,
        bars_held=5,
        max_favorable_r=1.2,
    )
    assert producer_bound.stop is None
    assert producer_bound.reason == STOP_ABSTAIN_NO_IMPROVEMENT

    # U15: the mirror case — the SAME book/stop with an anchor ABOVE the net-BE line. The producer
    # now lifts its candidate to that line (structure certifies a risk-free stop), so the stage that
    # blocks is the FLOOR, not the structure. Census attribution stays a 1:1 read of which stage bound.
    breakeven_bound = _tighten_stop_candidate(
        Situation.EXHAUSTION_GIVEBACK,
        _frame(_position(entry_price=100.0, current_stop=99.5), mark_price=110.0),
        level_book=book,
        candles=_flat_rising_candles(),
        conviction=tight_conviction,
        config=_TRAIL_CFG,
        bars_held=5,
        max_favorable_r=1.2,
    )
    assert breakeven_bound.stop is None
    assert breakeven_bound.reason == STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT
    # Two states, two journal strings — the census can now name which stage blocked the advance.
    assert no_stop_candidate_reason(floor_bound.reason) != no_stop_candidate_reason(
        producer_bound.reason
    )


def test_an_accepted_candidate_rejected_downstream_is_its_own_class() -> None:
    # The other half of the attribution hole: the candidate lane ACCEPTED a level and the directive
    # assembler's version CAS refused it. Journaling the gate's bare name (``stale_version``) put it
    # in NEITHER census bucket — no ``no_stop_candidate`` prefix, and identical to the candidate
    # lane's own vocabulary. It is now its own class, carrying the gate that refused it.
    position = _position(current_stop=80.0)
    frame = _frame(position, mark_price=110.0)
    decision = resolve_manage_action(
        position.position_id,
        frame.frame_id,
        position.position_version + 1,  # a stale manager: the CAS must refuse the write
        (
            SituationFact(
                situation=Situation.EXHAUSTION_GIVEBACK,
                observed_at=NOW,
                evidence_refs=("ev-1",),
            ),
        ),
        proposed_geometry=ProposedGeometry(stop_price=85.0),
    )
    assert decision.action is ManageAction.TIGHTEN_STOP
    directive, reason = _assemble_directive(decision, frame, now=NOW, directive_ttl_sec=_TTL)
    assert directive is None
    assert reason == f"{REASON_STOP_CANDIDATE_REJECTED}:stale_version"
    assert not reason.startswith(REASON_NO_STOP_CANDIDATE)


def test_the_tighten_skip_codes_are_distinct_and_prefix_compatible() -> None:
    # The whole point of F8 (+ the RUN-1 stage split): distinct states, distinct strings, one stable
    # prefix for consumers.
    codes = [
        STOP_ABSTAIN_BELOW_PROOF,
        STOP_ABSTAIN_PEAK_UNAVAILABLE,
        STOP_ABSTAIN_NO_ANCHOR,
        STOP_ABSTAIN_NO_IMPROVEMENT,
        STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT,
        STOP_ABSTAIN_FLOOR_UNUSABLE,
        STOP_ABSTAIN_RUNG_PRESERVED,
        STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE,
    ]
    reasons = [no_stop_candidate_reason(code) for code in codes]
    assert len(set(reasons)) == len(codes)
    assert all(reason.startswith(f"{REASON_NO_STOP_CANDIDATE}:") for reason in reasons)
    # Only a MISSING code folds to the bare legacy string. An ``accepted`` code must NOT: an accepted
    # candidate that produced no directive is a downstream REJECTION, and burying it in the bare
    # bucket is the information deletion this lane exists to remove (it cannot occur today — the
    # StopCandidateOutcome invariant forbids it — so this only keeps the fold from ever re-appearing).
    assert no_stop_candidate_reason(None) == REASON_NO_STOP_CANDIDATE
    assert no_stop_candidate_reason(STOP_CANDIDATE_ACCEPTED) != REASON_NO_STOP_CANDIDATE


def test_exhaustion_giveback_wins_the_band_over_a_concurrent_tp1_touch() -> None:
    # S3 (2026-07-27) INVERSION lock: TP1_REACHED is DEMOTED to P4/HOLD (a judgment-zone observation),
    # so the P3 EXHAUSTION_GIVEBACK trail now wins the co-fire by BAND and the touch is suppressed —
    # a bare price touch no longer pre-empts the real profit-protect action.
    position = _position(take_profit_1=105.0)
    plan = _run(
        _frame(position, mark_price=106.0),
        favorable_r=0.6,
        max_favorable_r=1.2,
    )
    assert plan.decision.situation is Situation.EXHAUSTION_GIVEBACK
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert Situation.TP1_REACHED in plan.decision.suppressed_situations


# ------------------------------------------------------- REGIME_TRANSITION -> _POLICY action


def test_proven_btc_giveback_locks_the_peak_or_banks_half() -> None:
    from dataclasses import replace

    from auto_trade.position.charter import (
        CharterBook, ExitStyle, ManagementCharterSpec, ThesisKind,
        effective_giveback_cap_r, resolve_management_charter,
    )
    from auto_trade.position.lifecycle import _DEFAULT_GIVEBACK_CAP
    from auto_trade.position.payoff import noise_floored_stop_outcome, runner_trail_stop_outcome

    entry, stop, favorable, peak, kappa, phi = 77364.2, 77250.2, 1.604, 3.081, 0.907, 0.316
    # Reconstruction assumptions: 12bp total cost; current ATR expanded to 3R.
    # The reported charter floor (birth ATR) cannot identify the failing tick's ATR.
    config = PayoffConfig(round_trip_cost_fraction=0.0012)
    risk_distance = entry * config.round_trip_cost() / phi
    charter = resolve_management_charter(
        ManagementCharterSpec(
            ThesisKind.MEAN_REVERSION, ExitStyle.SWING, 1.0, 0, (), "1h",
            risk_distance / kappa, config.atr_period, "trend", 3600,
        ),
        CharterBook(
            config.min_proven_r, _DEFAULT_GIVEBACK_CAP, 1.0,
            config.min_bars_before_breakeven, config.min_stop_atr_mult,
            config.min_stop_fee_mult, config.round_trip_cost(), 180,
        ),
        entry_price=entry, stop_distance=risk_distance,
        invalidation_boundary=entry + risk_distance,
    )
    assert charter is not None
    assert charter.floor_r == pytest.approx(0.958, abs=0.001)
    cap = effective_giveback_cap_r(
        charter, _DEFAULT_GIVEBACK_CAP, favorable_r=favorable, max_favorable_r=peak,
    )
    conviction = Conviction(delta=-1.0, n_groups=2)
    for side, direction in ((Side.SHORT, -1), (Side.LONG, 1)):
        mark = entry + direction * favorable * risk_distance
        position = replace(
            _position(
                side=side, entry_price=entry, open_quantity=0.02595,
                initial_quantity=0.02595, current_stop=entry + direction * (entry - stop),
                liquidation_guard_price=entry - direction * 2 * risk_distance,
            ),
            charter=charter,
        )
        frame = _frame(position, mark_price=mark)
        candles = tuple(
            replace(
                _bar(0, mark - 1.5 * risk_distance, mark + 1.5 * risk_distance),
                open_time=BASE + timedelta(minutes=i),
                close_time=BASE + timedelta(minutes=i + 1),
            )
            for i in range(20)
        )
        anchor = mark - direction * 10
        level = replace(
            _hvn_support(anchor - 1, anchor, anchor + 1),
            role=LevelRole.SUPPORT if side is Side.LONG else LevelRole.RESISTANCE,
        )
        book = replace(
            _book(), supports=(level,) if side is Side.LONG else (),
            resistances=(level,) if side is Side.SHORT else (),
        )
        raw = runner_trail_stop_outcome(frame, book, candles, conviction, config)
        assert raw.stop is not None
        assert noise_floored_stop_outcome(
            frame, candles, config, raw.stop, peak,
        ).reason == STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT
        plan = _run(
            frame, candles=candles, level_book=book, conviction=conviction, config=config,
            favorable_r=favorable, max_favorable_r=peak,
        )
        assert plan.decision.situation is Situation.EXHAUSTION_GIVEBACK
        assert plan.decision.action is ManageAction.PARTIAL_EXIT
        assert isinstance(plan.directive, ReduceDirective)
        assert plan.directive.approval.quantity == pytest.approx(0.02595 / 2)
        assert plan.decision.proposed_geometry.exit_fraction == config.tp1_scaleout_base
        assert _run(
            frame, candles=candles, level_book=book, conviction=conviction, config=config,
            favorable_r=favorable, max_favorable_r=peak,
        ).decision.idempotency_key == plan.decision.idempotency_key

        # Candidate seam: an as-yet uncrossed lock exempts both floor halves only to the lock.
        lock = entry + direction * (peak - cap) * risk_distance
        safe_frame = replace(frame, mark_price=lock + direction * 10)
        outcome = _tighten_stop_candidate(
            Situation.EXHAUSTION_GIVEBACK, safe_frame, level_book=book, candles=candles,
            conviction=conviction, config=config, bars_held=None,
            max_favorable_r=peak, giveback_cap_r=cap,
        )
        assert outcome.stop == pytest.approx(lock)
        saturated = replace(safe_frame, position=replace(position, current_stop=lock))
        assert _tighten_stop_candidate(
            Situation.EXHAUSTION_GIVEBACK, saturated, level_book=book, candles=candles,
            conviction=conviction, config=config, bars_held=None,
            max_favorable_r=peak, giveback_cap_r=cap,
        ).stop is None


def test_regime_transition_before_target_does_not_realize_profit() -> None:
    # A neutral conviction (n_groups 0) keeps the conservative base action (PARTIAL_EXIT).
    plan = _run(
        _frame(_position(), mark_price=100.0),
        current_regime=MarketRegime.RANGE,
        birth_regime=MarketRegime.TREND,
    )
    assert plan.decision.situation is Situation.REGIME_TRANSITION
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert plan.directive is None


def test_regime_transition_softens_to_trail_when_conviction_permits() -> None:
    # TRAIL-AND-HOLD (대표님 2026-07-20): a live conviction (n_groups>0, delta>=0) now takes
    # REGIME_TRANSITION's conviction_action TIGHTEN_STOP (was HOLD) — a still-supported runner through a
    # regime shift trails its stop instead of freezing the SL. With no structural anchor here the trail
    # self-abstains (runner_trail_stop → None), so the directive is a visible no_stop_candidate skip
    # (HOLD-equivalent) rather than a fabricated stop — proving the trail never loosens protection.
    plan = _run(
        _frame(_position(), mark_price=100.0),
        conviction=Conviction(delta=0.3, n_groups=2),
        current_regime=MarketRegime.RANGE,
        birth_regime=MarketRegime.TREND,
    )
    assert plan.decision.situation is Situation.REGIME_TRANSITION
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert plan.directive is None
    assert plan.reason == no_stop_candidate_reason(STOP_ABSTAIN_NO_ANCHOR)


# ------------------------------------------------------------ hard beats soft (no regression)


def test_a_hard_kill_fact_outranks_a_concurrent_soft_breakeven() -> None:
    # KILL_EXIT_REQUIRED (P1) co-fires with BREAKEVEN_EARNED (P3); the hard fact wins and the soft
    # fact is recorded as suppressed.
    position = _position(current_stop=98.0)
    plan = _run(
        _frame(position, mark_price=105.0, kill=True),
        favorable_r=1.0,
        max_favorable_r=1.0,
        bars_held=5,
    )
    assert plan.decision.situation is Situation.KILL_EXIT_REQUIRED
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert isinstance(plan.directive, FlattenDirective)
    assert Situation.BREAKEVEN_EARNED in plan.decision.suppressed_situations


def test_trend_alive_trails_the_runner_stop() -> None:
    # TRAIL-AND-HOLD (대표님 2026-07-20): the P4 trail seam is authorized — TREND_ALIVE now elects
    # TIGHTEN_STOP and rides the structure-anchored runner trail (with an HVN anchor below mark a
    # concrete tighter stop is produced), so a healthy winner ratchets its SL up instead of holding it
    # static. S2 (2026-07-24): TREND_ALIVE fires only on a PROVEN runner (max_favorable_r 0.8 >=
    # min_proven_r 0.5), so the runner slack (1.5x) LOOSENS the trail to give the winner room. Anchor
    # 100, ATR 30, scale(0.3)=1.12: pre-S2 buffer 30*0.5*1.12=16.8 -> stop 83.2; S2 buffer *1.5=25.2
    # -> stop 74.8 (looser). Prior stop 70.0 so the looser 74.8 still ratchets strictly UP (no-retreat
    # holds if a wider slack ever fell below the prior stop — that is the intended "give room").
    position = _position(current_stop=70.0)
    plan = _run(
        _frame(position, mark_price=110.0),
        candles=_flat_rising_candles(),
        level_book=_book(supports=(_hvn_support(100.0, 102.0, 104.0),)),
        config=_TRAIL_CFG,
        conviction=Conviction(delta=0.3, n_groups=2),
        favorable_r=0.7,
        max_favorable_r=0.8,
        momentum_value=0.3,
    )
    assert plan.decision.situation is Situation.TREND_ALIVE
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert isinstance(plan.directive, TightenDirective)
    # The S2-slacked trail ratchets the LONG stop strictly UP from the prior 70.0 (locks profit) yet
    # sits LOOSER than the pre-S2 83.2 (74.8) — the winner-runner room — and never above mark.
    assert plan.directive.approval.stop_price == pytest.approx(74.8)
    assert 70.0 < plan.directive.approval.stop_price < 83.2


def test_an_abstained_micro_window_never_tightens_a_readable_runners_trail() -> None:
    """LV-1 배선 잠금 (quant REFUTE S2): 미판정 구조가 **보호** 레인을 조이면 안 된다.

    불타기(리스크 증가)는 미판정 활주로에서 fail-close 가 맞지만, 같은 불리언을 러너 트레일이
    빌려 쓰면 M3 한 윈도의 abstain 이 버퍼를 절반(3.0 -> 1.5)으로 줄여 승자를 잘라낸다 —
    포획률 목표와 정반대. 그래서 service 는 ``continuation_caution``(측정된 근접만)을 읽는다.
    같은 tick 을 abstain 있는 책 / 없는 책으로 두 번 돌려 **스톱이 동일**해야 한다.
    """
    def _trail_stop(abstained) -> float:
        plan = _run(
            _frame(_position(current_stop=40.0), mark_price=110.0),
            candles=_flat_rising_candles(),
            level_book=_book(
                supports=(_hvn_support(100.0, 102.0, 104.0),), abstained=abstained
            ),
            config=_TRAIL_CFG,
            conviction=Conviction(delta=0.3, n_groups=2),
            favorable_r=0.7,
            max_favorable_r=0.8,
            momentum_value=0.3,
            current_regime=MarketRegime.TREND,
        )
        assert plan.decision.situation is Situation.TREND_ALIVE
        assert isinstance(plan.directive, TightenDirective)
        return plan.directive.approval.stop_price

    judged = _trail_stop(())
    abstained = _trail_stop(("3m",))
    assert abstained == pytest.approx(judged)
    # 그리고 그 값은 WIDE(3.0) 티어다 — MID(1.5) 로 떨어졌다면 74.8 이 나온다(회귀 감지 지점).
    assert judged == pytest.approx(49.6)


def test_trend_alive_reduces_the_lifecycle_out_of_a_false_exhaustion() -> None:
    # 42i-d 보완: ``trend_aligned`` is derived from the SAME momentum evidence the TREND_ALIVE soft
    # fact splits on, so a proven runner (favorable_r >= proof_r 0.5, giveback within cap) with
    # thesis-aligned momentum reduces to the TREND_ALIVE lifecycle — NOT the EXHAUSTION a hard-coded
    # ``trend_aligned=None`` used to force while the same tick's soft fact narrated TREND_ALIVE.
    # Dropping the momentum reverts to the conservative EXHAUSTION fallback, proving the momentum is
    # what drives the state (load-bearing, not cosmetic).
    from auto_trade.position.lifecycle import LifecycleState

    aligned = _run(
        _frame(_position(current_stop=80.0), mark_price=110.0),
        conviction=Conviction(delta=0.3, n_groups=2),
        favorable_r=0.7,
        max_favorable_r=0.8,
        momentum_value=0.3,
    )
    assert aligned.decision.situation is Situation.TREND_ALIVE
    assert aligned.decision.lifecycle_after is LifecycleState.TREND_ALIVE

    no_momentum = _run(
        _frame(_position(current_stop=80.0), mark_price=110.0),
        favorable_r=0.7,
        max_favorable_r=0.8,
    )
    assert no_momentum.decision.lifecycle_after is LifecycleState.EXHAUSTION


def test_breakeven_and_exhaustion_cofire_elects_the_more_protective_trail() -> None:
    # grok repro (S1): BREAKEVEN_EARNED and EXHAUSTION_GIVEBACK share P3 + TIGHTEN_STOP, so the
    # resolver's alphabetical ``situation.value`` tiebreak ELECTS BREAKEVEN_EARNED. For this
    # giving-back LONG runner the BE-to-entry stop (100) is LOOSER than the exhaustion structure
    # trail (106); electing BE's geometry alone would install the weaker protection. The service now
    # computes BOTH candidates and keeps the more protective (LONG = higher) stop.
    position = _position(entry_price=100.0, current_stop=80.0)
    plan = _run(
        _frame(position, mark_price=110.0),
        candles=_flat_rising_candles(4.0),
        level_book=_book(supports=(_hvn_support(108.0, 108.5, 109.0),)),
        config=_TRAIL_CFG,
        favorable_r=1.0,  # >= be_earn_r 1.0 -> BREAKEVEN_EARNED (stop 80 < entry 100)
        max_favorable_r=1.6,  # peak 1.6, giveback 0.6 > cap 0.5 -> EXHAUSTION_GIVEBACK co-fires
        bars_held=5,
    )
    # BREAKEVEN_EARNED is the elected situation (alphabetical), EXHAUSTION_GIVEBACK is suppressed.
    assert plan.decision.situation is Situation.BREAKEVEN_EARNED
    assert Situation.EXHAUSTION_GIVEBACK in plan.decision.suppressed_situations
    assert plan.decision.action is ManageAction.TIGHTEN_STOP
    assert isinstance(plan.directive, TightenDirective)
    # Anchor 108 (HVN lo) - buffer (ATR 4 * 0.5 * conviction-scale 1.0 = 2) = 106, the exhaustion
    # trail — NOT the looser breakeven-to-entry (100).
    assert plan.directive.approval.stop_price == pytest.approx(106.0)


def _scenario_charter(*, target=None, breakeven_min_r=1.0, second_entry="NONE"):
    from auto_trade.position.charter import CharterBook, resolve_management_charter
    from auto_trade.setup.models import ManagementCharterSpec, ThesisKind, ExitStyle

    spec = ManagementCharterSpec(
        ThesisKind.CONTINUATION, ExitStyle.SWING, 1.0, 1, (1.0,),
        "3m", 2.5, 14, "trend", 3600, second_entry=second_entry,
        breakeven_min_r=breakeven_min_r, tp1_target=target,
        runner_policy="structure_trail",
    )
    return resolve_management_charter(
        spec, CharterBook(0.5, 0.5, 9.0, 3, 0.5, 1.0 / 0.33, 0.001, 180),
        entry_price=100.0, stop_distance=5.0, invalidation_boundary=95.0,
    )


def test_s1x_spent_runner_keeps_valid_trail_when_peak_lock_is_crossed() -> None:
    from dataclasses import replace
    from auto_trade.position.payoff import runner_trail_stop_outcome, noise_floored_stop_outcome
    from auto_trade.setup.models import PriceBand, TargetSpec

    target = TargetSpec("tp1", "entry-target", PriceBand(110.0, 110.0, 110.0), 0.60)
    position = replace(
        _position(current_stop=100.2, open_quantity=0.4, initial_quantity=1.0),
        charter=_scenario_charter(target=target), partial_episode_consumed=True,
        partial_budget_exhausted=True, partial_residual_floor=0.4,
    )
    frame = _frame(position, mark_price=108.0)
    candles = _flat_rising_candles(4.0)
    book = _book(supports=(_hvn_support(106.0, 106.5, 107.0),))
    raw = runner_trail_stop_outcome(frame, book, candles, _NEUTRAL, _TRAIL_CFG)
    assert raw.stop == pytest.approx(104.0)
    assert noise_floored_stop_outcome(frame, candles, _TRAIL_CFG, raw.stop, 4.0).stop == pytest.approx(104.0)
    # The floor itself must protect the runner even before its spent flag is persisted.
    for exhausted in (True, False):
        plan = _run(
            replace(frame, position=replace(position, partial_budget_exhausted=exhausted)),
            candles=candles, level_book=book, config=_TRAIL_CFG,
            favorable_r=(108.0 - 100.0) / 5.0, max_favorable_r=4.0, bars_held=5,
        )
        assert plan.decision.action is ManageAction.TIGHTEN_STOP
        assert isinstance(plan.directive, TightenDirective)
        assert plan.directive.approval.stop_price == pytest.approx(104.0)

    facts = tuple(SituationFact(situation=item, evidence_refs=("a9",), observed_at=NOW)
                  for item in (Situation.EXHAUSTION_GIVEBACK, Situation.TREND_ALIVE))
    released = resolve_manage_action(
        position.position_id, frame.frame_id, position.position_version, facts,
        partial_budget_exhausted=True, proposed_geometry=ProposedGeometry(exit_fraction=0.5),
    )
    assert released.action is ManageAction.TIGHTEN_STOP
    assert Situation.EXHAUSTION_GIVEBACK in released.suppressed_situations


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_scenario_target_banks_birth_fraction_and_releases_runner(side) -> None:
    from dataclasses import replace
    from auto_trade.position.charter import load_charter, serialize_charter
    from auto_trade.setup.models import ExitPolicy, ExitStyle, PriceBand, TargetSpec, ThesisKind

    direction = 1 if side is Side.LONG else -1
    target_price = 100.0 + direction * 10.0
    target = TargetSpec("tp1", "entry-target", PriceBand(target_price, target_price, target_price), 0.60)
    charter = _scenario_charter(target=target)
    charter, reason = load_charter(serialize_charter(charter), noise_floor_atr_mult=0.5)
    assert reason is None and charter.tp1_target == target
    position = replace(
        _position(side=side, current_stop=100.0 - direction * 5.0, initial_quantity=1.0,
                  liquidation_guard_price=100.0 - direction * 30.0),
        charter=charter,
        # A stale active-scenario ceiling/fraction must not override the birth target.
        exit_policy=ExitPolicy(ThesisKind.CONTINUATION, ExitStyle.SWING, 0.1,
                               PriceBand(150.0, 150.0, 150.0)),
    )
    frame = _frame(position, mark_price=target_price)
    kwargs = dict(favorable_r=2.0, max_favorable_r=2.0, momentum_value=0.5,
                  conviction=Conviction(delta=0.9, n_groups=2), bars_held=0)
    plan = _run(frame, **kwargs)
    assert plan.decision.situation is Situation.TARGET_ZONE_REACHED
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    assert plan.decision.proposed_geometry.exit_fraction == 0.60
    assert isinstance(plan.directive, ReduceDirective)
    assert plan.directive.approval.quantity == pytest.approx(0.60)
    assert plan.directive.supersede.residual_quantity == pytest.approx(0.40)
    assert _run(frame, **kwargs).decision.idempotency_key == plan.decision.idempotency_key
    residual = replace(position, open_quantity=0.4, partial_episode_consumed=True,
                       partial_budget_exhausted=True, partial_residual_floor=0.4,
                       current_stop=100.0 + direction * 0.2)
    runner = _run(_frame(residual, mark_price=target_price), **kwargs)
    assert runner.decision.action is ManageAction.TIGHTEN_STOP
    assert Situation.TARGET_ZONE_REACHED in runner.decision.suppressed_situations


@pytest.mark.parametrize("bars_held", [None, 0, 1000])
def test_breakeven_uses_declared_r_regardless_of_elapsed_bars(bars_held) -> None:
    from dataclasses import replace
    from auto_trade.position.soft_facts import classify_soft_situations, SoftFactConfig

    charter = _scenario_charter(breakeven_min_r=1.5)
    position = replace(_position(current_stop=95.0), charter=charter)
    for favorable in (1.49, 1.5):
        frame = _frame(position, mark_price=100.0 + 5.0 * favorable)
        plan = _run(frame, favorable_r=favorable, max_favorable_r=favorable,
                    bars_held=bars_held, config=PayoffConfig(breakeven_min_r=9.0))
        assert (plan.decision.situation is Situation.BREAKEVEN_EARNED) == (favorable >= 1.5)
        if favorable >= 1.5:
            assert isinstance(plan.directive, TightenDirective)
    # Only charter-less positions use the PayoffConfig fallback; not the old soft global dial.
    frame = _frame(_position(current_stop=95.0), mark_price=106.0)
    facts = classify_soft_situations(
        frame, favorable_r=1.2, max_favorable_r=1.2, momentum_value=None,
        structure_value=None, current_regime=None, birth_regime=None,
        config=SoftFactConfig(be_earn_r=9.0), payoff_config=PayoffConfig(breakeven_min_r=1.2),
    )
    assert Situation.BREAKEVEN_EARNED in {fact.situation for fact in facts}
