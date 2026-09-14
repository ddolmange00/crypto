"""Slice 42i-d pure soft-fact classifier: ManageFrame + payoff/context reads -> SituationFact tuple.

Every test drives ``classify_soft_situations`` through ONE fact's fire/abstain boundary (threshold
±ε), the missing-input abstain (결측=발화 없음, mirroring the hard classifier's silence), the
P0/P1-never invariant, the TREND↔PULLBACK momentum mutual exclusion, and LONG/SHORT symmetry (the
favorable-R is already side-normalized, so only the BREAKEVEN stop comparison is side-aware).
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

import pytest

from auto_trade.position.models import Priority, Situation
from auto_trade.position.payoff import PayoffConfig, net_breakeven_price
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.priority import _POLICY
from auto_trade.position.soft_facts import SoftFactConfig, classify_soft_situations
from auto_trade.market_data.macro_calendar import resolve_event_context
from auto_trade.market_data.market_context import MacroField, MarketContext, UsMarketContext
from auto_trade.market_data.models import MarketRegime
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState
from auto_trade.strategies.models import Side


def _macro_context(spy_change_pct: float) -> MarketContext:
    """A MarketContext whose SPY change drives risk_score sign (>0 risk-on, <0 risk-off)."""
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

NOW = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)
_CONFIG = SoftFactConfig()
# F10: the BE fact reads the SAME net-BE line the BE stop producer places the stop at, so the
# classifier takes the PayoffConfig that owns the round-trip fee.
_PAYOFF = PayoffConfig()


def _position(
    *,
    side: Side = Side.LONG,
    entry_price: float = 100.0,
    current_stop=None,
) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=side,
        entry_price=entry_price,
        open_quantity=1.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
        current_stop=current_stop,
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


def _classify(frame: ManageFrame, **kwargs):
    base = dict(
        favorable_r=None,
        max_favorable_r=None,
        momentum_value=None,
        structure_value=None,
        current_regime=None,
        birth_regime=None,
        config=_CONFIG,
        payoff_config=_PAYOFF,
    )
    base.update(kwargs)
    return classify_soft_situations(frame, **base)


def _situations(facts):
    return {fact.situation for fact in facts}


# --------------------------------------------------------------- BREAKEVEN_EARNED


def test_breakeven_earned_fires_at_the_threshold_when_stop_below_entry() -> None:
    facts = _classify(_frame(_position(current_stop=98.0)), favorable_r=1.0, max_favorable_r=1.0)
    assert Situation.BREAKEVEN_EARNED in _situations(facts)


def test_breakeven_earned_boundary_below_threshold_abstains() -> None:
    # favorable_r just under be_earn_r (1.0) -> no BE.
    facts = _classify(
        _frame(_position(current_stop=98.0)), favorable_r=0.999, max_favorable_r=0.999
    )
    assert Situation.BREAKEVEN_EARNED not in _situations(facts)


def test_breakeven_earned_still_fires_when_the_long_stop_sits_at_raw_entry() -> None:
    # F10 (SL-1) — THE REGRESSION THIS FIX REMOVES. A LONG stop at RAW entry (100.0) is NOT breakeven:
    # exiting there still pays the round trip. The net-BE line is ~100.10 (entry x (1+f)/(1-f)), so
    # the fact must still fire and let the stop be upgraded to the fee-covering line. Before the fix
    # the comparison was against raw entry, so the fact abstained for as long as the stop stayed in
    # the [entry, net_BE) band (the trail could still lift it out — this path alone was blocked).
    facts = _classify(
        _frame(_position(current_stop=100.0)), favorable_r=2.0, max_favorable_r=2.0
    )
    assert Situation.BREAKEVEN_EARNED in _situations(facts)


def test_breakeven_earned_abstains_when_the_long_stop_reached_the_net_be_line() -> None:
    # AT the net-BE line (~100.10005) -> genuinely nothing to add -> abstain (the exact boundary).
    net_be = net_breakeven_price(Side.LONG, 100.0, _PAYOFF)
    assert net_be == pytest.approx(100.1000500250125, abs=1e-9)
    facts = _classify(
        _frame(_position(current_stop=net_be)), favorable_r=2.0, max_favorable_r=2.0
    )
    assert Situation.BREAKEVEN_EARNED not in _situations(facts)


def test_breakeven_earned_abstains_one_ulp_short_of_the_net_be_line() -> None:
    # S2 latent coupling: the fact and the producer share ``stop_at_or_beyond``, so a stop that is the
    # line to within float representation (a store round trip) reads as ALREADY breakeven on both
    # sides. Otherwise the fact fires, the producer answers "no improvement", and the pair proposes
    # and rejects the same level on every tick.
    net_be = net_breakeven_price(Side.LONG, 100.0, _PAYOFF)
    facts = _classify(
        _frame(_position(current_stop=math.nextafter(net_be, 0.0))),
        favorable_r=2.0,
        max_favorable_r=2.0,
    )
    assert Situation.BREAKEVEN_EARNED not in _situations(facts)


def test_breakeven_earned_fires_between_raw_entry_and_the_net_be_line() -> None:
    # Strictly INSIDE the fee band (100.04): the stop covers half the round trip, so the upgrade to
    # the full net-BE line is still owed -> fires.
    facts = _classify(
        _frame(_position(current_stop=100.04)), favorable_r=2.0, max_favorable_r=2.0
    )
    assert Situation.BREAKEVEN_EARNED in _situations(facts)


def test_breakeven_earned_abstains_on_missing_favorable_r() -> None:
    facts = _classify(_frame(_position(current_stop=98.0)), favorable_r=None)
    assert Situation.BREAKEVEN_EARNED not in _situations(facts)


# ------------------------------------------------------------ EXHAUSTION_GIVEBACK


def test_exhaustion_giveback_fires_when_a_proven_runner_gives_back_the_cap() -> None:
    # peak 1.2 >= proof 0.5, giveback 1.2 - 0.6 = 0.6 >= cap 0.5 -> exhaustion.
    facts = _classify(_frame(_position()), favorable_r=0.6, max_favorable_r=1.2)
    assert Situation.EXHAUSTION_GIVEBACK in _situations(facts)


def test_exhaustion_giveback_boundary_below_cap_abstains() -> None:
    # giveback 1.0 - 0.6 = 0.4 < cap 0.5 -> not exhausted.
    facts = _classify(_frame(_position()), favorable_r=0.6, max_favorable_r=1.0)
    assert Situation.EXHAUSTION_GIVEBACK not in _situations(facts)


def test_exhaustion_giveback_abstains_when_peak_never_proved() -> None:
    # peak 0.4 < proof 0.5 -> a big relative giveback but the runner never proved -> abstain.
    facts = _classify(_frame(_position()), favorable_r=-0.2, max_favorable_r=0.4)
    assert Situation.EXHAUSTION_GIVEBACK not in _situations(facts)


def test_exhaustion_giveback_at_exactly_the_cap_abstains_matching_lifecycle() -> None:
    # S1 boundary parity: giveback == cap EXACTLY. The lifecycle reducer keeps the runner ALIVE at
    # ``giveback <= cap``, so the soft fact must NOT call it exhausted (strict ``>``, not ``>=``).
    # peak 1.0 >= proof 0.5, giveback 1.0 - 0.5 = 0.5 == cap -> abstain (the two SSOTs agree here,
    # honoring the module docstring's "VERBATIM" lifecycle-threshold claim).
    facts = _classify(_frame(_position()), favorable_r=0.5, max_favorable_r=1.0)
    assert Situation.EXHAUSTION_GIVEBACK not in _situations(facts)


def test_trend_and_pullback_abstain_when_the_peak_is_missing() -> None:
    # S1 fail-closed: favorable_r finite + max_favorable_r None -> giveback UNEVALUABLE (exhausted
    # None). TREND_ALIVE / HEALTHY_PULLBACK must NOT fail open to a live-runner fact on an
    # unevaluable giveback (결측=발화 없음), even with aligned/weak momentum + holding structure.
    aligned = _classify(
        _frame(_position()),
        favorable_r=1.0,
        max_favorable_r=None,
        momentum_value=0.3,  # >= trend_align_min -> would be TREND_ALIVE if the peak were known
        structure_value=0.4,
    )
    assert Situation.TREND_ALIVE not in _situations(aligned)
    weakened = _classify(
        _frame(_position()),
        favorable_r=1.0,
        max_favorable_r=None,
        momentum_value=-0.3,  # < trend_align_min -> would be HEALTHY_PULLBACK if the peak were known
        structure_value=0.4,
    )
    assert Situation.HEALTHY_PULLBACK not in _situations(weakened)


def test_exhaustion_giveback_abstains_on_missing_peak() -> None:
    facts = _classify(_frame(_position()), favorable_r=0.6, max_favorable_r=None)
    assert Situation.EXHAUSTION_GIVEBACK not in _situations(facts)


# ------------------------------------------------------- TREND_ALIVE / HEALTHY_PULLBACK


def test_trend_alive_fires_when_favorable_and_momentum_aligned_without_giveback() -> None:
    facts = _classify(
        _frame(_position()), favorable_r=0.7, max_favorable_r=0.8, momentum_value=0.3
    )
    situations = _situations(facts)
    assert Situation.TREND_ALIVE in situations
    assert Situation.HEALTHY_PULLBACK not in situations


def test_healthy_pullback_fires_when_momentum_weak_but_structure_intact() -> None:
    facts = _classify(
        _frame(_position()),
        favorable_r=0.7,
        max_favorable_r=0.8,
        momentum_value=-0.2,
        structure_value=0.4,
    )
    situations = _situations(facts)
    assert Situation.HEALTHY_PULLBACK in situations
    assert Situation.TREND_ALIVE not in situations


def test_trend_and_pullback_are_mutually_exclusive_on_the_momentum_boundary() -> None:
    # momentum exactly at trend_align_min (0.0) -> TREND (>=), never PULLBACK (<).
    at_boundary = _classify(
        _frame(_position()),
        favorable_r=0.5,
        max_favorable_r=0.5,
        momentum_value=0.0,
        structure_value=0.4,
    )
    assert Situation.TREND_ALIVE in _situations(at_boundary)
    assert Situation.HEALTHY_PULLBACK not in _situations(at_boundary)
    # just below the boundary -> PULLBACK (structure intact), never TREND.
    below = _classify(
        _frame(_position()),
        favorable_r=0.5,
        max_favorable_r=0.5,
        momentum_value=-1e-9,
        structure_value=0.4,
    )
    assert Situation.HEALTHY_PULLBACK in _situations(below)
    assert Situation.TREND_ALIVE not in _situations(below)


def test_trend_alive_suppressed_once_the_runner_exhausts() -> None:
    # A proven runner that gave back the cap is EXHAUSTION, not TREND (even with aligned momentum).
    facts = _classify(
        _frame(_position()), favorable_r=0.6, max_favorable_r=1.2, momentum_value=0.3
    )
    situations = _situations(facts)
    assert Situation.EXHAUSTION_GIVEBACK in situations
    assert Situation.TREND_ALIVE not in situations


def test_healthy_pullback_abstains_when_structure_broken() -> None:
    facts = _classify(
        _frame(_position()),
        favorable_r=0.7,
        max_favorable_r=0.8,
        momentum_value=-0.2,
        structure_value=-0.1,
    )
    assert Situation.HEALTHY_PULLBACK not in _situations(facts)


def test_trend_and_pullback_abstain_when_not_yet_favorable() -> None:
    facts = _classify(
        _frame(_position()),
        favorable_r=0.0,
        max_favorable_r=0.0,
        momentum_value=0.3,
        structure_value=0.4,
    )
    situations = _situations(facts)
    assert Situation.TREND_ALIVE not in situations
    assert Situation.HEALTHY_PULLBACK not in situations


def test_trend_and_pullback_abstain_on_missing_momentum() -> None:
    facts = _classify(
        _frame(_position()), favorable_r=0.7, max_favorable_r=0.8, structure_value=0.4
    )
    situations = _situations(facts)
    assert Situation.TREND_ALIVE not in situations
    assert Situation.HEALTHY_PULLBACK not in situations


# ------------------------------------------------------------ REGIME_TRANSITION


def test_regime_transition_fires_on_a_changed_regime() -> None:
    facts = _classify(
        _frame(_position()),
        current_regime=MarketRegime.RANGE,
        birth_regime=MarketRegime.TREND,
    )
    assert Situation.REGIME_TRANSITION in _situations(facts)


def test_regime_transition_abstains_when_unchanged() -> None:
    facts = _classify(
        _frame(_position()),
        current_regime=MarketRegime.TREND,
        birth_regime=MarketRegime.TREND,
    )
    assert Situation.REGIME_TRANSITION not in _situations(facts)


def test_regime_transition_abstains_when_either_regime_is_unknown() -> None:
    unknown_birth = _classify(
        _frame(_position()),
        current_regime=MarketRegime.TREND,
        birth_regime=MarketRegime.UNKNOWN,
    )
    unknown_current = _classify(
        _frame(_position()),
        current_regime=MarketRegime.UNKNOWN,
        birth_regime=MarketRegime.TREND,
    )
    assert Situation.REGIME_TRANSITION not in _situations(unknown_birth)
    assert Situation.REGIME_TRANSITION not in _situations(unknown_current)


def test_regime_transition_abstains_on_missing_birth_regime() -> None:
    facts = _classify(_frame(_position()), current_regime=MarketRegime.RANGE, birth_regime=None)
    assert Situation.REGIME_TRANSITION not in _situations(facts)


# ------------------------------------------------------------------ invariants


def test_all_none_inputs_produce_no_soft_facts() -> None:
    assert classify_soft_situations(
        _frame(_position()),
        favorable_r=None,
        max_favorable_r=None,
        momentum_value=None,
        structure_value=None,
        current_regime=None,
        birth_regime=None,
        config=_CONFIG,
        payoff_config=_PAYOFF,
    ) == ()


def test_soft_facts_never_produce_a_p0_or_p1_situation() -> None:
    # Drive every soft situation to fire at once, then assert none maps to a hard band.
    facts = _classify(
        _frame(_position(current_stop=98.0)),
        favorable_r=1.0,
        max_favorable_r=2.0,
        momentum_value=0.3,
        structure_value=0.4,
        current_regime=MarketRegime.RANGE,
        birth_regime=MarketRegime.TREND,
    )
    assert facts  # something fired
    # Module contract (soft_facts.py): the five soft facts map to P3/P4 ONLY — a soft read must
    # never fabricate a P0/P1 safety/hard-invalidation OR a P2 forced-reduce fact.
    for fact in facts:
        assert _POLICY[fact.situation].priority >= Priority.P3_PROFIT_PROTECT


def test_evidence_refs_are_non_empty_for_every_fact() -> None:
    facts = _classify(
        _frame(_position(current_stop=98.0)),
        favorable_r=1.0,
        max_favorable_r=2.0,
        momentum_value=0.3,
        structure_value=0.4,
        current_regime=MarketRegime.RANGE,
        birth_regime=MarketRegime.TREND,
    )
    for fact in facts:
        assert fact.evidence_refs
        assert all(ref.strip() for ref in fact.evidence_refs)


def test_long_short_symmetry_of_the_side_normalized_facts() -> None:
    # favorable_r/momentum/structure are already side-normalized, so the payoff facts fire
    # identically for a SHORT; only the BREAKEVEN stop comparison is side-aware.
    long_facts = _classify(
        _frame(_position(side=Side.LONG, entry_price=100.0, current_stop=98.0)),
        favorable_r=1.0,
        max_favorable_r=1.1,
        momentum_value=0.3,
        structure_value=0.4,
    )
    short_facts = _classify(
        _frame(_position(side=Side.SHORT, entry_price=100.0, current_stop=102.0)),
        favorable_r=1.0,
        max_favorable_r=1.1,
        momentum_value=0.3,
        structure_value=0.4,
    )
    assert _situations(long_facts) == _situations(short_facts)


def test_short_breakeven_still_fires_when_the_stop_sits_at_raw_entry() -> None:
    # F10 mirror of the LONG case: SHORT net-BE is ~99.90 (entry x (1-f)/(1+f)); a stop at raw entry
    # (100.0) is still a fee-paying exit, so the fact must fire.
    facts = _classify(
        _frame(_position(side=Side.SHORT, entry_price=100.0, current_stop=100.0)),
        favorable_r=2.0,
        max_favorable_r=2.0,
    )
    assert Situation.BREAKEVEN_EARNED in _situations(facts)


def test_short_breakeven_abstains_at_the_net_be_line() -> None:
    net_be = net_breakeven_price(Side.SHORT, 100.0, _PAYOFF)
    assert net_be == pytest.approx(99.90004997501251, abs=1e-9)
    facts = _classify(
        _frame(_position(side=Side.SHORT, entry_price=100.0, current_stop=net_be)),
        favorable_r=2.0,
        max_favorable_r=2.0,
    )
    assert Situation.BREAKEVEN_EARNED not in _situations(facts)


# --------------------------------------------- 42j-c #8 post-ADD giveback invariance (matrix cell)


def test_add_blend_keeps_exhaustion_giveback_in_the_original_r_unit() -> None:
    # 42j-c #8 (matrix cell, lead judgment — NO code change, invariance lock): a pyramid ADD blends the
    # average entry, but EXHAUSTION_GIVEBACK is judged in the SAME original-R unit before and after. The
    # manage-side favorable_r = sign*(price - avg_entry)/original_stop_distance
    # (app/manage_execution._favorable_r, the 42i-f denominator lock: the ORIGINAL entry per-unit risk is
    # held constant across an ADD). So both favorable_r AND max_favorable_r shift by the SAME avg-entry
    # delta on a blend, and their DIFFERENCE (the giveback the fact keys on) is entry-INVARIANT — the
    # pyramid ADD's own blend can never reset a proven runner's exhaustion.
    stop_distance = 2.0  # ORIGINAL entry per-unit risk, held constant across the ADD
    peak_price, mark = 106.0, 104.0

    def _r(avg_entry: float, price: float) -> float:  # LONG sign +1, mirrors _favorable_r
        return (price - avg_entry) / stop_distance

    # Pre-ADD average entry 100 -> post-ADD blended entry 99 (added on a LONG pullback below the mark).
    for avg_entry in (100.0, 99.0):
        # current_stop above entry -> already-breakeven -> BREAKEVEN abstains, isolating EXHAUSTION.
        facts = _classify(
            _frame(_position(entry_price=avg_entry, current_stop=avg_entry + 5.0), mark_price=mark),
            favorable_r=_r(avg_entry, mark),
            max_favorable_r=_r(avg_entry, peak_price),
        )
        # giveback = (106-104)/2 = 1.0 > cap 0.5 and peak >= proof 0.5 -> EXHAUSTION fires in BOTH bases.
        assert Situation.EXHAUSTION_GIVEBACK in _situations(facts)

    # The giveback the fact keys on is byte-identical across the two average entries (avg_entry cancels).
    assert _r(100.0, peak_price) - _r(100.0, mark) == _r(99.0, peak_price) - _r(99.0, mark)


# --------------------------------------------------------- B4 MACRO_FAVORABLE_HOLD


def test_macro_favorable_hold_fires_on_three_condition_and_long() -> None:
    # (1) macro present (risk-on SPY), (2) in profit (favorable_r>0), (3) LONG aligned with risk-on.
    facts = _classify(
        _frame(_position(side=Side.LONG)),
        favorable_r=0.8,
        macro_context=_macro_context(2.0),
    )
    assert Situation.MACRO_FAVORABLE_HOLD in _situations(facts)


def test_macro_favorable_hold_fires_for_short_under_risk_off() -> None:
    # 대표님 example: SHORT + risk-off (SPY down) + in profit -> hold longer.
    facts = _classify(
        _frame(_position(side=Side.SHORT)),
        favorable_r=0.8,
        macro_context=_macro_context(-2.0),
    )
    assert Situation.MACRO_FAVORABLE_HOLD in _situations(facts)


def test_macro_favorable_hold_abstains_when_macro_absent() -> None:
    facts = _classify(_frame(_position(side=Side.LONG)), favorable_r=0.8, macro_context=None)
    assert Situation.MACRO_FAVORABLE_HOLD not in _situations(facts)


def test_macro_favorable_hold_abstains_when_not_in_profit() -> None:
    # favorable_r <= 0 -> the 수익권 gate blocks the fact even with a favorable macro read.
    facts = _classify(
        _frame(_position(side=Side.LONG)),
        favorable_r=-0.1,
        macro_context=_macro_context(2.0),
    )
    assert Situation.MACRO_FAVORABLE_HOLD not in _situations(facts)


def test_macro_favorable_hold_abstains_when_macro_adverse() -> None:
    # LONG in profit but risk-OFF (SPY down) = adverse -> no favorable hold fact (불리 = 미발화).
    facts = _classify(
        _frame(_position(side=Side.LONG)),
        favorable_r=0.8,
        macro_context=_macro_context(-2.0),
    )
    assert Situation.MACRO_FAVORABLE_HOLD not in _situations(facts)


def test_macro_favorable_hold_abstains_on_missing_favorable_r() -> None:
    facts = _classify(
        _frame(_position(side=Side.LONG)),
        favorable_r=None,
        macro_context=_macro_context(2.0),
    )
    assert Situation.MACRO_FAVORABLE_HOLD not in _situations(facts)
