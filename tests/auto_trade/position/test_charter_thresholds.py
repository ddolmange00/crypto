"""S2 — the charter's thresholds are the ones the manage lane actually uses.

S1 produced and journalled the charter and nothing read it. This locks the wiring, in the three forms
the design demands of itself (§7.1-3 · §8.3-4):

1. **DEGENERACY** — at the Turtle anchor (``kappa == 2``) with a thesis judged on the manage cadence,
   every resolved threshold IS the book constant, and a tick carrying that charter is byte-identical to
   a tick with none. This is the mechanical form of "the UNIT changed, not the value": if a normalizer
   were a new degree of freedom this test could not pass.
2. **LEGACY FALLBACK** — ``charter is None`` (a pre-slice row, a weapon with no declared thesis, an
   uncomputable birth ATR) resolves to the book constant at every consumer. It is the same code path as
   (1) on purpose, and the rest of the suite — every other test in this tree runs charter-free — is the
   breadth half of that proof.
3. **DIRECTION** — one test per rewired consumer: a TIGHT stop (kappa small) must demand MORE proof and
   a WIDE stop less, because "0.5R" of a 0.4-ATR policy-floor stop is noise while "0.5R" of a 2-ATR
   Turtle stop is the 1N the constant was calibrated on.

Plus the two mechanisms that are deliberately NOT normalizations and therefore have their own tests:
the F2 profit-milestone giveback ladder (a declared behaviour change) and the F7 conviction-weight seam
(wired at identity).
"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.position.adds import (
    PYRAMID_PROOF_R_KEY,
    AddConfig,
    PlannedAddLeg,
    classify_add_situations,
    proof_preserving_add_quantity_cap,
)
from auto_trade.position.charter import (
    CHARTER_VERSION,
    SUPPORTED_CHARTER_VERSIONS,
    CharterBook,
    charter_payload,
    effective_be_earn_r,
    effective_giveback_cap_r,
    effective_min_bars,
    effective_proof_r,
    load_charter,
    resolve_management_charter,
    serialize_charter,
    validate_charter,
)
from auto_trade.position.conviction import (
    DEFAULT_GROUP_WEIGHTS,
    Conviction,
    ConvictionGroup,
    GroupEvidence,
    synthesize_conviction,
    thesis_group_weights,
)
from auto_trade.position.lifecycle import (
    _DEFAULT_GIVEBACK_CAP,
    _DEFAULT_PROOF_R,
    LifecycleState,
)
from auto_trade.position.models import ManageAction, Situation
from auto_trade.position.payoff import (
    STOP_ABSTAIN_BELOW_PROOF,
    STOP_CANDIDATE_ACCEPTED,
    PayoffConfig,
    breakeven_stop_outcome,
    noise_floored_stop_outcome,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import (
    ManageTickPlan,
    _runner_slack_mult,
    _tighten_stop_candidate,
    run_manage_tick,
)
from auto_trade.position.signal_exit import SignalExitConfig, classify_signal_exit
from auto_trade.market_data.models import CandleBar, MarketRegime
from auto_trade.setup.edge import CellKey
from auto_trade.setup.models import ExitPolicy, ExitStyle, ManagementCharterSpec, ThesisKind
from auto_trade.strategies.models import Side

from tests.auto_trade.position.test_service_soft import (
    NOW,
    _book,
    _hvn_support,
    _unusable_book,
)

_PAYOFF = PayoffConfig()
_SIGNAL_EXIT = SignalExitConfig()
_ADD = AddConfig()
_NEUTRAL = Conviction(delta=0.0, n_groups=0)
_TTL = 300.0

# The live book values, so every assertion below is about the real thresholds (mirrors test_charter).
_BOOK = CharterBook(
    proof_r=_PAYOFF.min_proven_r,
    giveback_cap_r=_DEFAULT_GIVEBACK_CAP,
    be_earn_r=1.0,
    min_bars_before_breakeven=_PAYOFF.min_bars_before_breakeven,
    noise_floor_atr_mult=_PAYOFF.min_stop_atr_mult,
    noise_floor_fee_mult=_PAYOFF.min_stop_fee_mult,
    round_trip_cost_fraction=_PAYOFF.round_trip_cost(),
    manage_timeframe_seconds=180,
)


def _charter(
    *,
    stop: float = 5.0,
    atr: float = 2.5,
    timeframe: str = "3m",
    kind: ThesisKind = ThesisKind.MOMENTUM,
    units: int = 2,
    breakeven_min_r: float = 1.0,
    second_entry: str = "NONE",
):
    """A resolved charter whose ``kappa`` is ``stop / atr`` (the only normalizer that moves the R
    thresholds) and whose bar thresholds are converted from ``timeframe``."""
    spec = ManagementCharterSpec(
        thesis_kind=kind,
        exit_style=ExitStyle.SWING,
        kind_giveback_mult=1.0,
        add_units=units,
        add_size_ratios=(1.0, 0.5, 0.25)[:units],
        thesis_timeframe=timeframe,
        thesis_atr=atr,
        atr_period=14,
        birth_regime="trend",
        max_holding_seconds=14_400,
        breakeven_min_r=breakeven_min_r,
        second_entry=second_entry,
    )
    charter = resolve_management_charter(
        spec, _BOOK, entry_price=100.0, stop_distance=stop, invalidation_boundary=95.0
    )
    assert charter is not None
    return charter


def _anchored():
    """kappa == 2 (the Turtle 2N anchor) and a thesis judged on the manage cadence = the book."""
    return _charter(stop=5.0, atr=2.5, timeframe="3m")


def _tight():
    """kappa == 0.5 — a policy-floor stop: MORE proof required (g saturates at 1.6)."""
    return _charter(stop=1.25, atr=2.5)


def _wide():
    """kappa == 5 — a structural stop: LESS proof required (g saturates at 0.6)."""
    return _charter(stop=12.5, atr=2.5)


def _position(
    *,
    charter=None,
    side: Side = Side.LONG,
    entry_price: float = 100.0,
    current_stop=None,
    open_quantity: float = 1.0,
    initial_quantity=None,
    exit_policy=None,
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
        liquidation_guard_price=70.0,
        initial_quantity=initial_quantity,
        exit_policy=exit_policy,
        charter=charter,
    )


def _frame(position: PositionSnapshot, *, mark_price: float = 100.0) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark_price,
        kill_exit_required=False,
        protected_quantity=position.open_quantity,
        position=position,
    )


def _run(frame: ManageFrame, **soft) -> ManageTickPlan:
    return run_manage_tick(
        frame,
        candles=soft.pop("candles", ()),
        level_book=soft.pop("level_book", _unusable_book()),
        conviction=_NEUTRAL,
        config=soft.pop("config", _PAYOFF),
        now=NOW,
        directive_ttl_sec=_TTL,
        has_unknown_orders=False,
        **soft,
    )


# ── 1. degeneracy — the anchor charter IS the book ────────────────────────────────────────────────


def test_at_the_turtle_anchor_every_rewired_threshold_equals_its_book_value() -> None:
    charter = _anchored()

    assert effective_proof_r(charter, _PAYOFF.min_proven_r) == pytest.approx(_DEFAULT_PROOF_R)
    assert effective_giveback_cap_r(charter, _DEFAULT_GIVEBACK_CAP) == pytest.approx(
        _DEFAULT_GIVEBACK_CAP
    )
    assert effective_be_earn_r(charter, 1.0) == pytest.approx(1.0)
    assert effective_min_bars(charter, _PAYOFF.min_bars_before_breakeven) == (
        _PAYOFF.min_bars_before_breakeven
    )
    # and the constant every consumer used to read directly is still that same number
    assert _PAYOFF.min_proven_r == _DEFAULT_PROOF_R == _ADD.pyramid_proof_r
    assert _SIGNAL_EXIT.min_scale_favorable_r == _DEFAULT_PROOF_R


@pytest.mark.parametrize(
    "soft",
    [
        # a proven live runner (trail + slack + lifecycle), a pre-proof position (every gate closed),
        # and a runner giving back INSIDE the first ladder rung (the cap is the book cap there).
        {"favorable_r": 0.8, "max_favorable_r": 0.9, "momentum_value": 0.5},
        {"favorable_r": 0.3, "max_favorable_r": 0.4, "momentum_value": 0.5},
    ],
)
def test_a_degenerate_charter_leaves_the_whole_tick_byte_identical(soft) -> None:
    bare = _position(current_stop=98.0)
    chartered = dataclasses.replace(bare, charter=_anchored())

    without = _run(_frame(bare), bars_held=5, **soft)
    with_charter = _run(_frame(chartered), bars_held=5, **soft)

    assert with_charter.decision == without.decision
    assert with_charter.directive == without.directive
    assert with_charter.reason == without.reason
    assert with_charter.add_intent == without.add_intent


# ── 2. legacy fallback — no charter means the book, at every consumer ─────────────────────────────


def test_a_position_without_a_charter_resolves_every_threshold_to_the_book() -> None:
    assert effective_proof_r(None, _PAYOFF.min_proven_r) == _PAYOFF.min_proven_r
    assert effective_proof_r(None, _ADD.pyramid_proof_r) == _ADD.pyramid_proof_r
    assert effective_proof_r(None, _SIGNAL_EXIT.min_scale_favorable_r) == (
        _SIGNAL_EXIT.min_scale_favorable_r
    )
    assert effective_be_earn_r(None, 1.0) == 1.0
    assert effective_min_bars(None, 3) == 3
    # the ladder cannot engage without a charter, whatever the peak
    assert effective_giveback_cap_r(
        None, _DEFAULT_GIVEBACK_CAP, favorable_r=0.5, max_favorable_r=9.0
    ) == _DEFAULT_GIVEBACK_CAP


def test_the_add_cushion_defaults_to_the_book_proof_bar() -> None:
    # The keyword default is the fallback: an offline caller that omits it is pre-S2 identical.
    assert proof_preserving_add_quantity_cap(1.0, 1.0) == pytest.approx(
        proof_preserving_add_quantity_cap(1.0, 1.0, proof_r=_DEFAULT_PROOF_R)
    )


# ── 3. direction — one test per rewired consumer ──────────────────────────────────────────────────


def test_the_trail_proof_gate_follows_the_positions_own_stop_width() -> None:
    # F1 consumer: payoff.noise_floored_stop_outcome (the earned-progress gate).
    #
    # M1-1 (2026-09-03): the BOOK value this consumer hands the normalizer is now its OWN
    # ``trail_proof_r`` (0.2), not the shared ``min_proven_r`` (0.5). Two consequences are locked
    # here, and the second is the honest limit of the split:
    #   * the kappa normalizer still DEMANDS MORE from a policy-floor (tight) stop — 0.2 x 1.6 = 0.32.
    #   * it can no longer demand LESS than the book value, because ``effective_proof_r`` clamps into
    #     ``[min(0.25, book), ...]`` = ``[0.2, ...]`` once the book drops below 0.25. A structural
    #     (wide) charter therefore lands ON the book bar rather than under it — the clamp band exists
    #     precisely so the normalizer never crosses the caller's own number in the direction it does
    #     not point, and here that direction is "lower". Conservative, and deliberate.
    peak = 0.25  # above the book bar (0.2) and the wide charter's clamped bar, below the tight 0.32

    def _outcome(charter):
        frame = _frame(_position(charter=charter, current_stop=90.0))
        return noise_floored_stop_outcome(frame, (), _PAYOFF, 95.0, peak)

    assert _outcome(_tight()).reason == STOP_ABSTAIN_BELOW_PROOF  # 0.25 < 0.32: MORE proof demanded
    assert effective_proof_r(_tight(), _PAYOFF.trail_proof_r) == pytest.approx(0.32)
    accepted = _outcome(None)
    assert accepted.reason == STOP_CANDIDATE_ACCEPTED  # 0.25 >= 0.2: the book bar arms
    assert accepted.stop == pytest.approx(95.0)
    assert _outcome(_wide()).reason == STOP_CANDIDATE_ACCEPTED
    assert effective_proof_r(_wide(), _PAYOFF.trail_proof_r) == pytest.approx(
        _PAYOFF.trail_proof_r
    )
    # A peak under the book bar still abstains for every charter — the gate moved, it did not vanish.
    frame = _frame(_position(charter=None, current_stop=90.0))
    below = noise_floored_stop_outcome(
        frame, (), _PAYOFF, 95.0, _PAYOFF.trail_proof_r - 0.01
    )
    assert below.reason == STOP_ABSTAIN_BELOW_PROOF


def test_the_runner_slack_tier_uses_the_positions_proof_bar() -> None:
    # F1 consumer: service._runner_slack_mult (the confirmed-runner tier).
    firing = frozenset({Situation.TREND_ALIVE})

    tight_tier = _runner_slack_mult(firing, 0.4, _PAYOFF, proof_r=_tight().proof_r)
    book_tier = _runner_slack_mult(firing, 0.4, _PAYOFF)
    wide_tier = _runner_slack_mult(firing, 0.4, _PAYOFF, proof_r=_wide().proof_r)

    assert tight_tier == 1.0  # not proven at 0.8 -> tight trail
    assert book_tier == 1.0  # not proven at 0.5 either
    assert wide_tier == pytest.approx(_PAYOFF.trail_runner_slack)  # proven at 0.3 -> mid tier


def test_the_exit_substitute_floor_uses_the_same_bar_as_the_gate_it_bypasses() -> None:
    # F1 consumer: service._tighten_stop_candidate's exit-substitute carve-out. A time-axis flatten
    # softened into a trail must not be re-blocked by the proof gate, so the floor it substitutes has to
    # be the POSITION's bar: pinning it to the book's 0.5 while the charter demands 0.8 would silently
    # degrade the softened flatten to a plain HOLD (neither exit nor ratchet).
    position = _position(charter=_tight(), current_stop=90.0)
    outcome = _tighten_stop_candidate(
        Situation.SCENARIO_EXPIRED,
        _frame(position, mark_price=100.0),
        level_book=_book(supports=(_hvn_support(93.0, 94.0, 95.0),)),
        candles=_rising_bars(),
        conviction=_NEUTRAL,
        config=PayoffConfig(atr_period=2, swing_pivot_k=1),
        bars_held=5,
        max_favorable_r=None,
    )

    assert outcome.reason == STOP_CANDIDATE_ACCEPTED
    assert outcome.stop is not None


def test_the_signal_exit_ratchet_proof_gate_follows_the_charter() -> None:
    # F1 consumer: signal_exit.classify_signal_exit. fav 0.6 with a full price giveback fires the
    # ratchet under the book bar; a policy-floor stop's 0.6R is not yet proof, so it must not.
    policy = ExitPolicy(
        thesis_kind=ThesisKind.MOMENTUM, style=ExitStyle.SWING, runner_fraction=0.5
    )

    def _facts(charter):
        position = _position(
            charter=charter, exit_policy=policy, initial_quantity=1.0, current_stop=98.0
        )
        return classify_signal_exit(
            _frame(position),
            health=0.0,
            favorable_r=0.6,
            max_favorable_r=1.5,
            config=_SIGNAL_EXIT,
        )

    assert {fact.situation for fact in _facts(None)} == {Situation.SIGNAL_DECAY}
    assert {fact.situation for fact in _facts(_wide())} == {Situation.SIGNAL_DECAY}
    assert _facts(_tight()) == ()  # 0.6 < 0.8 -> the ratchet stays out


def _pyramid_situations(charter, *, favorable_r: float, max_favorable_r: float, config=_ADD):
    if charter is not None:
        charter = dataclasses.replace(charter, second_entry="PYRAMID_ADD")
    position = _position(charter=charter)
    facts = classify_add_situations(
        _frame(position, mark_price=110.0),
        planned_add_leg=PlannedAddLeg(leg_id="pyramid:scn-1:1", band=None),
        has_unknown_orders=False,
        blocking_fact_present=False,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        momentum_value=0.5,
        candles=(_resume_bar(),),
        config=config,
        favorability=0.0,
        barrier_room_ok=True,
        forward_barrier=True,
        trend_alive=True,
    )
    return {fact.situation for fact in facts}


def test_the_pyramid_proof_gate_follows_the_charter() -> None:
    # F1 consumer: adds.classify_add_situations (PYRAMID_PROOF_READY).
    # A policy-floor stop must EARN more before a unit goes on (0.6R is 0.15 ATR there)...
    assert Situation.PYRAMID_PROOF_READY in _pyramid_situations(
        _anchored(), favorable_r=0.6, max_favorable_r=0.9
    )
    assert Situation.PYRAMID_PROOF_READY not in _pyramid_situations(
        _tight(), favorable_r=0.6, max_favorable_r=0.9
    )  # 0.6 < its 0.8 bar
    # ...and a structural (wide) stop is proven earlier, so its Turtle window opens sooner.
    assert Situation.PYRAMID_PROOF_READY not in _pyramid_situations(
        _anchored(), favorable_r=0.30, max_favorable_r=0.55
    )  # 0.30 < the book's 0.5
    assert Situation.PYRAMID_PROOF_READY in _pyramid_situations(
        _wide(), favorable_r=0.30, max_favorable_r=0.55
    )  # 0.30 >= its 0.3 bar, retrace 0.25 inside its band


def test_the_pyramid_retrace_band_follows_the_giveback_ladder() -> None:
    # F2 consumer: the pullback band's upper bound IS the giveback cap (a retrace above it fires
    # EXHAUSTION_GIVEBACK, which blocks the add anyway), so the ladder moves the band with it. At a
    # deep peak the chartered band collapses below the declared 0.2 minimum, and that is coherent:
    # every qualifying retrace is exhaustion by then, so the remaining add mode is the continuation
    # break — not a pullback.
    flat = dataclasses.replace(
        _anchored(),
        giveback_ladder=((0.5, 0.5), (1.0, 0.5), (2.0, 0.5)),
    )
    assert Situation.PYRAMID_PROOF_READY in _pyramid_situations(
        flat, favorable_r=1.9, max_favorable_r=2.2
    )  # retrace 0.3 <= the flat book cap 0.5
    assert Situation.PYRAMID_PROOF_READY not in _pyramid_situations(
        _anchored(), favorable_r=1.9, max_favorable_r=2.2
    )  # peak past 4x proof -> cap 0.165 -> the same retrace is exhaustion


def test_the_proof_preserving_add_cushion_follows_the_charter() -> None:
    # F1 consumer: adds.proof_preserving_add_quantity_cap (position_sizing). The bound keeps the
    # BLENDED peak above the bar the trail needs, so a tighter bar must buy a SMALLER unit.
    tight = proof_preserving_add_quantity_cap(1.6, 1.0, proof_r=_tight().proof_r)
    book = proof_preserving_add_quantity_cap(1.6, 1.0, proof_r=_DEFAULT_PROOF_R)
    wide = proof_preserving_add_quantity_cap(1.6, 1.0, proof_r=_wide().proof_r)

    assert tight is not None and book is not None and wide is not None
    assert tight < book < wide
    assert tight == pytest.approx(1.0 * (1.6 / 0.8 - 1.0), rel=1e-6)
    # and below its own bar the cushion refuses the add entirely
    assert proof_preserving_add_quantity_cap(0.6, 1.0, proof_r=_tight().proof_r) is None
    assert proof_preserving_add_quantity_cap(0.6, 1.0, proof_r=_DEFAULT_PROOF_R) is not None


def test_the_assembled_add_intent_carries_the_charter_sized_cushion() -> None:
    # The SERVICE wiring of the same bound (position_sizing): the elected ADD's ``max_add_quantity`` —
    # the number 06 min-combines against every other budget — must be computed from THIS position's
    # proof bar. Asserting the pure function alone would not catch the caller reverting to the book.
    rung = (98.0, 98.6)

    def _intent(charter):
        charter = dataclasses.replace(charter, second_entry="PULLBACK_ADD")
        position = dataclasses.replace(
            _position(charter=charter, current_stop=94.0, initial_quantity=1.0),
            invalidation_price=96.0,
        )
        plan = _run(
            _frame(position, mark_price=98.4),
            candles=(_ladder_resume_bar(),),
            # 0.9R is past both proof bars (book 0.5, policy-floor 0.8) and short of both BE bars
            # (book 1.0, policy-floor 1.6), so the SAME tick elects the planned rung either way and the
            # only thing that can move the assembled bound is the proof bar.
            favorable_r=0.9,
            max_favorable_r=0.9,
            bars_held=5,
            planned_add_leg=PlannedAddLeg(leg_id="add1", band=rung),
            cell_key=CellKey(
                strategy_id="C1", regime="trend", side=Side.LONG, style="swing"
            ),
            # a resolvable regime makes the add lane's dynamic composite EVALUABLE (it fails closed on
            # no read at all — 판단 불가 = add 안 함), exactly as the live caller supplies it
            current_regime=MarketRegime.RANGE,
        )
        assert plan.decision.situation is Situation.PLANNED_LADDER_READY
        assert plan.add_intent is not None
        return plan.add_intent.max_add_quantity

    book_cap, tight_cap = _intent(_anchored()), _intent(_tight())

    assert book_cap == pytest.approx(1.0 * (0.9 / _DEFAULT_PROOF_R - 1.0), rel=1e-6)
    assert tight_cap == pytest.approx(1.0 * (0.9 / 0.8 - 1.0), rel=1e-6)
    assert tight_cap < book_cap  # a tighter proof bar buys a SMALLER unit


def test_the_lifecycle_payoff_core_follows_the_charter() -> None:
    # F1 consumer: lifecycle.classify_lifecycle_transition through the service (one reducer).
    def _state(charter):
        plan = _run(
            _frame(_position(charter=charter, current_stop=98.0)),
            favorable_r=0.4,
            max_favorable_r=0.4,
            momentum_value=0.5,
        )
        return plan.decision.lifecycle_after

    assert _state(None) is LifecycleState.PROOF  # 0.4 < 0.5 -> not yet proven
    assert _state(_tight()) is LifecycleState.PROOF  # 0.4 < 0.8
    assert _state(_wide()) is LifecycleState.TREND_ALIVE  # 0.4 >= 0.3, aligned, no giveback


def test_the_breakeven_threshold_follows_the_charter() -> None:
    # S1-prime: the scenario-declared R threshold is frozen at birth; kappa no longer rewrites it.
    def _situations(charter, favorable_r):
        plan = _run(
            _frame(_position(charter=charter, current_stop=98.0)),
            favorable_r=favorable_r,
            max_favorable_r=favorable_r,
            momentum_value=0.5,
            bars_held=5,
        )
        # the FULL firing set (elected + suppressed), so a co-firing fact is not hidden by the lattice
        return {plan.decision.situation, *plan.decision.suppressed_situations}

    early = _charter(breakeven_min_r=0.6)
    late = _charter(breakeven_min_r=1.6)
    # 0.7R: under the book's 1.0 nothing is earned; an explicit 0.6R declaration arms.
    assert Situation.BREAKEVEN_EARNED not in _situations(None, 0.7)
    assert Situation.BREAKEVEN_EARNED in _situations(early, 0.7)
    # 1.2R: the book arms, an explicit 1.6R declaration does not.
    assert Situation.BREAKEVEN_EARNED in _situations(None, 1.2)
    assert Situation.BREAKEVEN_EARNED not in _situations(late, 1.2)


def test_the_breakeven_bar_delay_is_counted_in_the_thesis_timeframe() -> None:
    # S1-prime retired elapsed-bar authorization. The historical field remains durable census, but
    # once the declared R gate fires, any non-negative count produces the same net-BE candidate.
    hourly = _charter(stop=5.0, atr=2.5, timeframe="1h")
    assert hourly.min_bars == 60

    def _outcome(charter):
        position = _position(charter=charter, current_stop=98.0)
        return breakeven_stop_outcome(_frame(position, mark_price=101.0), 5, _PAYOFF)

    assert _outcome(None).reason == STOP_CANDIDATE_ACCEPTED
    assert _outcome(_anchored()).reason == STOP_CANDIDATE_ACCEPTED
    assert _outcome(hourly).reason == STOP_CANDIDATE_ACCEPTED


# ── F2 — the giveback ladder is a declared behaviour change, not a normalization ──────────────────


def test_the_giveback_ladder_tightens_the_cap_as_profit_accrues() -> None:
    charter = _anchored()  # every threshold == book, so ONLY the ladder can move the cap

    def _cap(peak):
        return effective_giveback_cap_r(
            charter, _DEFAULT_GIVEBACK_CAP, favorable_r=0.1, max_favorable_r=peak
        )

    # kappa == 2 -> the ATR noise floor of the cap is 0.5/2 = 0.25R, so rungs 1-2 are unfloored and
    # rung 3 (0.165R raw) is lifted to it.
    noise_floor_r = _PAYOFF.min_stop_atr_mult / charter.kappa
    assert _cap(0.4) == pytest.approx(_DEFAULT_GIVEBACK_CAP)  # below the first rung -> birth cap
    assert _cap(0.6) == pytest.approx(_DEFAULT_GIVEBACK_CAP)  # rung 1 (>= 1x proof) -> x1.0
    assert _cap(1.1) == pytest.approx(_DEFAULT_GIVEBACK_CAP * 0.6)  # rung 2 (>= 2x proof)
    assert _cap(2.5) == pytest.approx(noise_floor_r)  # rung 3 raw 0.165R -> floored to 0.25R
    assert _cap(2.5) > _DEFAULT_GIVEBACK_CAP * 0.33
    # monotone non-increasing all the way down (the floor may flatten rungs, never invert them)
    caps = [_cap(peak) for peak in (0.4, 0.6, 0.9, 1.1, 1.9, 2.5, 4.0)]
    assert all(later <= earlier for earlier, later in zip(caps, caps[1:]))
    # an unevaluable peak keeps the birth cap (the ladder only ever tightens — never on a guess)
    assert effective_giveback_cap_r(charter, _DEFAULT_GIVEBACK_CAP) == pytest.approx(
        charter.giveback_cap_r
    )
    # a stale recorded max below a fresh new high cannot step the ladder DOWN a rung
    assert effective_giveback_cap_r(
        charter, _DEFAULT_GIVEBACK_CAP, favorable_r=2.5, max_favorable_r=0.1
    ) == pytest.approx(noise_floor_r)


def test_no_cap_the_ladder_can_produce_sits_inside_the_trails_own_noise_buffer() -> None:
    # THE R-vs-ATR COHERENCE CONSTRAINT (2026-07-27). The cap is denominated in R, the noise it must
    # clear in ATR, and the two coincide only at the Turtle anchor: unfloored, rung 3 lands at 0.33 ATR
    # for an anchor stop and 0.13 ATR for a policy-floor stop — inside the band the system itself calls
    # noise, so a NOISE-SIZED retreat would be classified EXHAUSTION and cost the runner its wide slack
    # tier. Asserted in ATR units, for every kappa across both clamp saturations.
    buffer_atr = _PAYOFF.min_stop_atr_mult  # the trail's own noise buffer (== trail_atr_buffer_mult)
    for stop in (1.25, 2.0, 3.0, 5.0, 7.5, 12.5, 25.0):
        charter = _charter(stop=stop, atr=2.5)
        # R -> ATR: one R is ``kappa`` ATR.
        assert charter.giveback_cap_r * charter.kappa >= buffer_atr - 1e-12, charter.kappa
        for _, cap in charter.giveback_ladder:
            assert cap * charter.kappa >= buffer_atr - 1e-12, (charter.kappa, cap)


def test_the_worst_case_policy_floor_stop_is_the_case_the_floor_exists_for() -> None:
    # kappa 0.5 (a stop HALF an ATR wide — the measured policy-floor cohort): raw rung 3 would be
    # 0.264R = 0.13 ATR. The floor lifts every cap to 1.0R = exactly 0.5 ATR.
    charter = _tight()
    assert charter.kappa == pytest.approx(0.5)
    expected = _PAYOFF.min_stop_atr_mult / charter.kappa
    assert expected == pytest.approx(1.0)
    assert charter.giveback_cap_r == pytest.approx(expected)
    assert [cap for _, cap in charter.giveback_ladder] == [
        pytest.approx(expected) for _ in charter.giveback_ladder
    ]
    # 0.8R was the unfloored birth cap (0.5 x g=1.6); the floor is what binds, not the ladder.
    assert charter.giveback_cap_r > 0.8


def test_at_the_turtle_anchor_the_noise_floor_is_inactive() -> None:
    # The floor must not disturb the degenerate identity: at kappa == 2 the birth cap is 1.0 ATR, twice
    # the 0.5 ATR buffer, so it is the BOOK value that stands.
    charter = _anchored()
    assert charter.giveback_cap_r == pytest.approx(_DEFAULT_GIVEBACK_CAP)
    assert charter.giveback_cap_r * charter.kappa == pytest.approx(1.0)  # exactly one ATR
    assert charter.giveback_cap_r > _PAYOFF.min_stop_atr_mult / charter.kappa


def test_the_ladder_fires_exhaustion_where_the_book_cap_would_hold() -> None:
    # peak 1.25 (>= 2x proof) tightens the cap to 0.30, so a 0.35R giveback is exhaustion for a
    # chartered runner and still a live runner under the flat book cap.
    def _plan(charter):
        return _run(
            _frame(_position(charter=charter, current_stop=98.0)),
            favorable_r=0.9,
            max_favorable_r=1.25,
            momentum_value=0.5,
        )

    bare, chartered = _plan(None), _plan(_anchored())

    assert bare.decision.situation is Situation.TREND_ALIVE
    assert bare.decision.lifecycle_after is LifecycleState.TREND_ALIVE
    assert chartered.decision.situation is Situation.EXHAUSTION_GIVEBACK
    assert chartered.decision.action is ManageAction.PARTIAL_EXIT


def test_the_reducer_and_the_giveback_fact_never_contradict_under_the_ladder() -> None:
    # The reducer's alive test (``giveback <= cap``) and the fact's exhaustion test (``giveback >
    # cap``) are exact complements, and the ladder makes the cap PEAK-DEPENDENT — two independent
    # resolutions could disagree at a rung boundary and produce a tick that is simultaneously
    # TREND_ALIVE and exhausted. One resolution in the service is what forbids that.
    charter = _anchored()
    seen_exhaustion = seen_alive = False
    for peak in (0.6, 0.95, 1.0, 1.2, 1.8, 2.0, 2.4, 3.0):
        for giveback in (0.0, 0.14, 0.16, 0.29, 0.31, 0.49, 0.51):
            favorable = peak - giveback
            if favorable < charter.proof_r:
                continue  # the reducer's own proof gate reads CURRENT fav, not the peak
            plan = _run(
                _frame(_position(charter=charter, current_stop=98.0)),
                favorable_r=favorable,
                max_favorable_r=peak,
                momentum_value=0.5,
            )
            firing = {plan.decision.situation, *plan.decision.suppressed_situations}
            exhausted = Situation.EXHAUSTION_GIVEBACK in firing
            alive = plan.decision.lifecycle_after is LifecycleState.TREND_ALIVE
            assert exhausted is not alive, (peak, giveback, firing, plan.decision.lifecycle_after)
            if exhausted:
                assert plan.decision.lifecycle_after is LifecycleState.EXHAUSTION
                assert Situation.TREND_ALIVE not in firing
            seen_exhaustion = seen_exhaustion or exhausted
            seen_alive = seen_alive or alive
    assert seen_exhaustion and seen_alive  # the grid actually exercised both sides


# ── FIX-1 — the charter NORMALIZES the caller's book value, it does not replace it ────────────────


def test_the_stored_proof_bar_is_exactly_the_normalized_default_book() -> None:
    # The equality that makes the per-consumer normalization safe: for the default book (every consumer
    # whose proof value is not dialled) the resolver reproduces the STORED number bit for bit, so there
    # is no second source of truth — same factor, same clamps.
    for charter in (_anchored(), _tight(), _wide(), _charter(stop=3.0), _charter(stop=25.0)):
        assert effective_proof_r(charter, _DEFAULT_PROOF_R) == charter.proof_r


def test_an_operator_dial_on_the_pyramid_gate_reaches_a_chartered_position() -> None:
    # THE DEFECT (codex FIX-1): a runtime dial raising the pyramid gate was IGNORED by chartered
    # positions, so the same geometry fired an ADD earlier with a charter than without — the wrong
    # direction for a risk INCREASE. The dial is the AddConfig's own book value, so it must be what gets
    # normalized.
    dialled = AddConfig.from_tuning({PYRAMID_PROOF_R_KEY: 0.8})
    assert dialled.pyramid_proof_r == pytest.approx(0.8)

    for charter in (_anchored(), _tight(), _wide()):
        effective = effective_proof_r(charter, dialled.pyramid_proof_r)
        # the operator's raise is honoured: never LOWER than the book they asked for when the
        # normalizer points up, and never below the default-family band otherwise
        assert effective >= min(0.8, 0.8 * charter.kappa_scale) - 1e-12
        assert effective > effective_proof_r(charter, _DEFAULT_PROOF_R)

    # and end to end: a position that fires the pyramid at the default bar stops firing when the
    # operator raises the dial (the charter no longer swallows it).
    fired = _pyramid_situations(_wide(), favorable_r=0.30, max_favorable_r=0.55)
    assert Situation.PYRAMID_PROOF_READY in fired
    with_dial = _pyramid_situations(
        _wide(), favorable_r=0.30, max_favorable_r=0.55, config=dialled
    )
    assert Situation.PYRAMID_PROOF_READY not in with_dial


def test_a_dialled_book_value_widens_the_clamp_band_instead_of_capping_intent() -> None:
    # The absolute band [0.25, 1.0] is the DEFAULT family's coherence guard, not a ceiling on operator
    # intent: a dial above it must not come back LOWER than what was asked (that would permit an earlier
    # risk increase than the operator configured).
    for book in (0.8, 1.0, 1.5, 3.0):
        for charter in (_tight(), _anchored(), _wide()):
            effective = effective_proof_r(charter, book)
            if charter.kappa_scale >= 1.0:
                assert effective >= book - 1e-12
            else:
                assert effective <= book + 1e-12
            assert effective > 0


def test_the_frozen_thresholds_stay_frozen_because_they_have_one_consumer_each() -> None:
    # be_earn_r / min_bars have exactly ONE consumer, so their book value cannot diverge from the one the
    # charter was resolved from — they stay birth-frozen (§4.5) and a dial change reaches only positions
    # born after it. Asserted so the FIX-1 asymmetry is deliberate and locked, not an oversight.
    charter = _anchored()
    assert effective_be_earn_r(charter, 1.0) == charter.be_earn_r
    assert effective_be_earn_r(charter, 1.7) == charter.be_earn_r  # a later dial does NOT rewrite it
    assert effective_min_bars(charter, 3) == charter.min_bars
    assert effective_min_bars(charter, 9) == charter.min_bars


# ── FIX-2 — a parseable charter is not yet a trusted charter ──────────────────────────────────────


def _document(charter, **overrides) -> str:
    """The durable document of ``charter`` with raw payload keys overridden (tamper simulation)."""
    payload = charter_payload(charter)
    payload.update(overrides)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


_ATR_MULT = _PAYOFF.min_stop_atr_mult


def test_a_wellformed_charter_passes_the_reader_gate_unchanged() -> None:
    for charter in (_anchored(), _tight(), _wide(), _charter(timeframe="1h", units=0)):
        loaded, reason = load_charter(
            serialize_charter(charter), noise_floor_atr_mult=_ATR_MULT
        )
        assert reason is None
        assert loaded == charter
    # the ordinary absence is not a rejection
    assert load_charter(None, noise_floor_atr_mult=_ATR_MULT) == (None, None)


@pytest.mark.parametrize(
    "overrides, expected_reason",
    [
        # a version this build does not know: its fields may not mean what they say
        ({"version": 99}, "unsupported_version:99"),
        # a giveback tolerance of 999R — the runner would never be called exhausted again
        ({"be_earn_r": 1.0, "giveback_cap_r": 999.0}, "add_favorable_ceiling_not_derived"),
        # tolerance that GROWS with profit — the ladder's whole point inverted
        (
            {"giveback_ladder": [[0.5, 0.3], [1.0, 0.6], [2.0, 0.9]]},
            "ladder_caps_increase_with_profit",
        ),
        # a cap inside the trail's own noise buffer (the v2 coherence constraint)
        (
            {"giveback_ladder": [[0.5, 0.01], [1.0, 0.01], [2.0, 0.01]]},
            "ladder_cap_inside_noise_buffer:0.01",
        ),
        # thresholds outside the bands the writer clamps to
        ({"proof_r": 4.0}, "proof_r_out_of_band:4.0"),
        ({"kappa_scale": 9.0}, "kappa_scale_out_of_band:9.0"),
        # census tampered so kappa no longer matches the geometry it is derived from
        ({"stop_distance": 7.0}, "kappa_inconsistent_with_geometry"),
        # derived add-plan fields no longer derived
        ({"add_spacing_atr_mult": 0.9}, "add_spacing_not_turtle:0.9"),
        ({"add_total_risk_r": 5.0}, "add_risk_budget_not_derived_from_units:5.0"),
    ],
)
def test_a_tampered_charter_is_refused_and_falls_back_to_the_book(
    overrides, expected_reason
) -> None:
    document = _document(_anchored(), **overrides)

    charter, reason = load_charter(document, noise_floor_atr_mult=_ATR_MULT)

    assert charter is None
    assert reason == expected_reason


def test_an_undecodable_document_is_refused_with_a_named_reason() -> None:
    charter, reason = load_charter("{not json", noise_floor_atr_mult=_ATR_MULT)
    assert charter is None and reason is not None and reason.startswith("undecodable:")
    # a payload whose FIELD validators reject it (dataclass contract) is the same class
    charter, reason = load_charter(
        _document(_anchored(), proof_r=-1.0), noise_floor_atr_mult=_ATR_MULT
    )
    assert charter is None and reason is not None and reason.startswith("undecodable:")


def test_a_refused_charter_leaves_the_position_on_book_thresholds() -> None:
    # The consequence of the refusal, at a consumer: the book bar governs, exactly like a legacy row.
    charter, reason = load_charter(
        _document(_wide(), version=99), noise_floor_atr_mult=_ATR_MULT
    )
    assert reason is not None
    assert effective_proof_r(charter, _DEFAULT_PROOF_R) == _DEFAULT_PROOF_R
    assert effective_giveback_cap_r(
        charter, _DEFAULT_GIVEBACK_CAP, favorable_r=0.5, max_favorable_r=9.0
    ) == _DEFAULT_GIVEBACK_CAP


def test_the_v1_ladder_is_held_to_what_its_own_writer_promised() -> None:
    # The ATR floor arrived in v2, so a v1 document is NOT refused for lacking it (an anachronistic
    # check would demote a coherent S1 row to a book fallback that is no less sub-noise). Every OTHER
    # invariant still binds on a v1 document.
    sub_noise = [[0.5, 0.05], [1.0, 0.05], [2.0, 0.05]]
    _, reason = load_charter(
        _document(_anchored(), version=1, giveback_ladder=sub_noise),
        noise_floor_atr_mult=_ATR_MULT,
    )
    assert reason is None
    _, reason = load_charter(
        _document(_anchored(), version=1, be_earn_r=0.01), noise_floor_atr_mult=_ATR_MULT
    )
    assert reason == "be_earn_r_below_proof_ratio:0.01"


def test_the_validator_shares_the_writers_constants_rather_than_copying_them() -> None:
    # Every rule mirrors a writer clamp: sweeping kappa produces documents that all pass, and the
    # supported-version set is derived from the writer's own CHARTER_VERSION.
    assert SUPPORTED_CHARTER_VERSIONS == frozenset(range(1, CHARTER_VERSION + 1))
    for stop in (1.25, 2.0, 3.0, 5.0, 12.5, 25.0, 100.0):
        charter = _charter(stop=stop)
        assert validate_charter(charter, noise_floor_atr_mult=_ATR_MULT) is None


# ── F7 — the conviction weight seam, wired at identity ────────────────────────────────────────────


@pytest.mark.parametrize("kind", list(ThesisKind))
def test_the_thesis_weight_profile_is_the_book_until_a_multiplier_is_measured(kind) -> None:
    assert thesis_group_weights(kind) == DEFAULT_GROUP_WEIGHTS
    assert thesis_group_weights(None) == DEFAULT_GROUP_WEIGHTS


def test_passing_the_thesis_profile_leaves_the_blend_byte_identical() -> None:
    evidence = {
        ConvictionGroup.MOMENTUM: GroupEvidence(value=0.6),
        ConvictionGroup.STRUCTURE: GroupEvidence(value=-0.2, age_sec=60.0, half_life_sec=300.0),
    }

    assert synthesize_conviction(
        evidence, thesis_group_weights(ThesisKind.MEAN_REVERSION)
    ) == synthesize_conviction(evidence)


# ── local bar builders ────────────────────────────────────────────────────────────────────────────


def _rising_bars(width: float = 3.0):
    """Five closed 1h bars with rising lows (no confirmed pivot) — the trail rests on the VPVR
    anchor, and the last bar closes exactly at the coherent watermark."""
    lows = [90.0, 91.0, 92.0, 93.0, 94.0]
    bars = []
    for index, low in enumerate(lows):
        mid = low + width / 2.0
        bars.append(
            CandleBar(
                open_time=NOW - timedelta(hours=5 - index),
                close_time=NOW - timedelta(hours=4 - index),
                open=mid,
                high=low + width,
                low=low,
                close=mid,
                volume=10.0,
            )
        )
    return tuple(bars)


def _ladder_resume_bar() -> CandleBar:
    """A LONG dip-hold-resume bar for the planned rung (98.0, 98.6): wicked into the band, closed
    inside it, closed bullish (the ladder trigger's confirmation contract)."""
    return CandleBar(
        open_time=NOW - timedelta(minutes=15),
        close_time=NOW,
        open=98.2,
        high=98.7,
        low=97.9,
        close=98.5,
        volume=10.0,
    )


def _resume_bar() -> CandleBar:
    """A bullish LONG resume bar (thesis-direction close) for the pyramid trigger."""
    return CandleBar(
        open_time=NOW - timedelta(minutes=3),
        close_time=NOW,
        open=108.0,
        high=112.0,
        low=107.0,
        close=111.0,
        volume=5.0,
    )
