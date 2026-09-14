"""Slice 42i-e thesis-disqualifier evaluator: declared labels -> 0-or-1 P1 THESIS_DISQUALIFIER_FIRED.

Three layers:

* pure predicate fire/abstain boundaries (each registered label at threshold ±ε, missing-input
  abstain, side symmetry) — the P1-misfire guard: no fact is ever fabricated from a missing input;
* visible-skip contract — unknown labels annotate ``unknown_disqualifier:``, deferred labels
  annotate ``unevaluable:``, neither ever fires a fact on its own;
* vocabulary drift lock — every disqualifier declared across the weapon blueprints + geometry
  primitives is a member of ``known_disqualifier_labels()`` so a new weapon's unmapped label fails;
* service integration — the P1 disqualifier joins the hard/soft tuple and the resolver full-exits,
  suppressing a co-firing soft fact and ceding the alphabetical tie to STRUCTURAL_INVALIDATION.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import datetime, timezone

import auto_trade
from auto_trade.position.conviction import Conviction
from auto_trade.position.disqualifiers import (
    DisqualifierConfig,
    classify_disqualifier_situations,
    known_disqualifier_labels,
)
from auto_trade.position.intent import FlattenDirective
from auto_trade.position.models import ManageAction, Priority, Situation
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import run_manage_tick
from auto_trade.market_data.models import MarketRegime
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)
_CFG = DisqualifierConfig()


# ------------------------------------------------------------------- builders


def _frame(
    *,
    side: Side = Side.LONG,
    entry_price: float = 100.0,
    mark_price: float = 100.0,
    invalidation_price=None,
    current_stop=None,
) -> ManageFrame:
    # A valid liquidation guard on the loss side of entry keeps the hard classifier from firing the
    # P0 EXCHANGE_DEGRADED_WITH_POSITION fallback (an unguarded open position), so these tests
    # exercise the disqualifier lane rather than the safety fallback.
    guard = entry_price * 0.5 if side is Side.LONG else entry_price * 1.5
    position = PositionSnapshot(
        position_id="pos-1",
        position_version=1,
        symbol="BTCUSDT",
        side=side,
        entry_price=entry_price,
        open_quantity=1.0,
        scenario_id="scn-1",
        leg_id="leg-1",
        current_stop=current_stop,
        liquidation_guard_price=guard,
        invalidation_price=invalidation_price,
    )
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark_price,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position,
    )


def _classify(frame: ManageFrame, declared, **inputs):
    base = dict(
        current_regime=None,
        birth_regime=None,
        funding_rate=None,
        long_short_ratio=None,
        crowd_divergence_z=None,
        bars_held=5,  # >= min_dwell_bars(3) so positioning tests pass the dwell gate by default
        config=_CFG,
        h1_structure=None,
        h4_structure=None,
        h1_separation_atr=None,
    )
    base.update(inputs)
    return classify_disqualifier_situations(frame, tuple(declared), **base)


def _situations(facts):
    return {fact.situation for fact in facts}


def _refs(facts):
    return facts[0].evidence_refs if facts else ()


# --------------------------------------------------------------- regime family


def test_trend_regime_started_fires_when_current_is_trend() -> None:
    facts = _classify(
        _frame(), ("trend_regime_started",),
        current_regime=MarketRegime.TREND, birth_regime=MarketRegime.RANGE,
    )
    assert _situations(facts) == {Situation.THESIS_DISQUALIFIER_FIRED}


def test_trend_regime_started_abstains_when_current_not_trend() -> None:
    for regime in (MarketRegime.RANGE, MarketRegime.TRANSITION, MarketRegime.UNKNOWN, None):
        facts = _classify(
            _frame(), ("trend_regime_started",),
            current_regime=regime, birth_regime=MarketRegime.RANGE,
        )
        assert facts == ()


def test_trend_regime_started_abstains_when_birth_unresolvable_or_trend() -> None:
    # grok S1 fix: an unresolvable (None/UNKNOWN) birth cannot confirm the trend STARTED mid-trade,
    # and a birth already in TREND means it never started — both abstain (결측=발화 없음).
    for birth in (None, MarketRegime.UNKNOWN, MarketRegime.TREND):
        facts = _classify(
            _frame(), ("trend_regime_started",),
            current_regime=MarketRegime.TREND, birth_regime=birth,
        )
        assert facts == (), birth


def test_range_regime_ended_fires_only_when_current_is_definitively_trend() -> None:
    facts = _classify(
        _frame(), ("range_regime_ended",),
        current_regime=MarketRegime.TREND, birth_regime=MarketRegime.RANGE,
    )
    assert _situations(facts) == {Situation.THESIS_DISQUALIFIER_FIRED}


def test_range_regime_ended_abstains_on_transition_and_non_range_birth() -> None:
    # grok S1 fix: TRANSITION is a reversible intermediate -> a P1 waits (never fires on TRANSITION).
    assert _classify(
        _frame(), ("range_regime_ended",),
        current_regime=MarketRegime.TRANSITION, birth_regime=MarketRegime.RANGE,
    ) == ()
    # Not born in range / still range / unresolvable current -> abstain.
    for current, birth in (
        (MarketRegime.TREND, MarketRegime.TRANSITION),
        (MarketRegime.RANGE, MarketRegime.RANGE),
        (MarketRegime.UNKNOWN, MarketRegime.RANGE),
    ):
        assert _classify(
            _frame(), ("range_regime_ended",), current_regime=current, birth_regime=birth
        ) == ()


# ---------------------------------------------------- positioning-extreme-normalized
# (hysteresis fire band = 0.5 x entry complement; funding<0.00025, crowd|z|<1.0, lsr in (0.7,1.75))


def test_funding_extreme_normalized_fires_on_a_deep_normalization() -> None:
    facts = _classify(_frame(), ("funding_extreme_normalized",), funding_rate=0.0002)
    assert _situations(facts) == {Situation.THESIS_DISQUALIFIER_FIRED}
    # Negative funding is symmetric (abs).
    facts_neg = _classify(_frame(), ("funding_extreme_normalized",), funding_rate=-0.0002)
    assert _situations(facts_neg) == {Situation.THESIS_DISQUALIFIER_FIRED}


def test_funding_extreme_normalized_abstains_in_the_hysteresis_margin() -> None:
    # grok S1 fix: values between the deep band (0.00025) and the raw entry gate (0.0005) are still
    # too shallow -> no P1 (avoids a boundary hair-trigger). Above the entry gate also abstains.
    assert _classify(_frame(), ("funding_extreme_normalized",), funding_rate=0.00025) == ()
    assert _classify(_frame(), ("funding_extreme_normalized",), funding_rate=0.0003) == ()
    assert _classify(_frame(), ("funding_extreme_normalized",), funding_rate=0.0006) == ()
    # Missing input -> abstain (never fabricate a P1 from a None).
    assert _classify(_frame(), ("funding_extreme_normalized",), funding_rate=None) == ()


def test_funding_normalized_is_side_agnostic() -> None:
    long_facts = _classify(
        _frame(side=Side.LONG), ("funding_extreme_normalized",), funding_rate=0.0002
    )
    short_facts = _classify(
        _frame(side=Side.SHORT), ("funding_extreme_normalized",), funding_rate=0.0002
    )
    assert _situations(long_facts) == _situations(short_facts) == {
        Situation.THESIS_DISQUALIFIER_FIRED
    }


def test_lsr_extreme_normalized_fires_inside_the_shrunk_band_only() -> None:
    assert _situations(
        _classify(_frame(), ("lsr_extreme_normalized",), long_short_ratio=1.0)
    ) == {Situation.THESIS_DISQUALIFIER_FIRED}
    # The band is contracted to (0.7, 1.75); values inside the raw (0.4, 2.5) but outside the shrunk
    # band are too shallow -> abstain (hysteresis margin).
    assert _classify(_frame(), ("lsr_extreme_normalized",), long_short_ratio=2.0) == ()
    assert _classify(_frame(), ("lsr_extreme_normalized",), long_short_ratio=0.5) == ()
    assert _classify(_frame(), ("lsr_extreme_normalized",), long_short_ratio=2.5) == ()
    assert _classify(_frame(), ("lsr_extreme_normalized",), long_short_ratio=0.4) == ()
    # Degenerate (<= 0) / missing -> abstain.
    assert _classify(_frame(), ("lsr_extreme_normalized",), long_short_ratio=0.0) == ()
    assert _classify(_frame(), ("lsr_extreme_normalized",), long_short_ratio=None) == ()


def test_crowd_divergence_normalized_fires_below_the_shrunk_sigma() -> None:
    assert _situations(
        _classify(_frame(), ("crowd_divergence_normalized",), crowd_divergence_z=0.5)
    ) == {Situation.THESIS_DISQUALIFIER_FIRED}
    assert _situations(
        _classify(_frame(), ("crowd_divergence_normalized",), crowd_divergence_z=-0.5)
    ) == {Situation.THESIS_DISQUALIFIER_FIRED}
    # Between the shrunk (1.0) and raw (2.0) thresholds -> too shallow -> abstain (hysteresis).
    assert _classify(_frame(), ("crowd_divergence_normalized",), crowd_divergence_z=1.5) == ()
    assert _classify(_frame(), ("crowd_divergence_normalized",), crowd_divergence_z=1.0) == ()
    assert _classify(_frame(), ("crowd_divergence_normalized",), crowd_divergence_z=-2.5) == ()


def test_positioning_disqualifier_abstains_before_dwell() -> None:
    # grok S1 fix: a deep normalization in the first bars after entry is a post-entry flutter -> a
    # P1 waits until min_dwell_bars(3) confirmed bars. Missing bar count -> abstain (conservative).
    deep = dict(funding_rate=0.0002)
    assert _classify(_frame(), ("funding_extreme_normalized",), bars_held=2, **deep) == ()
    assert _classify(_frame(), ("funding_extreme_normalized",), bars_held=None, **deep) == ()
    # At the dwell threshold it fires.
    assert _situations(
        _classify(_frame(), ("funding_extreme_normalized",), bars_held=3, **deep)
    ) == {Situation.THESIS_DISQUALIFIER_FIRED}


# ------------------------------------------------ HTF-structure flipped (2026-09-05)
# The weapons' HTF premise (A5/BM1: 1h EMA20/50 order; A6: 4h EMA20/50 order) read off the frame's
# own trend facts via the market-view structure organ ("up" / "down" / None). Fires ONLY on the exact
# opposite of the side after the dwell gate; ambiguous/absent structure abstains (결측=발화 없음).


def test_h1_structure_flip_against_a_long_fires_the_a5_and_bm1_labels() -> None:
    for label in ("htf_trend_bias_flipped", "trend_alignment_ended"):
        facts = _classify(
            _frame(side=Side.LONG), (label,), h1_structure="down", h1_separation_atr=1.5
        )
        assert _situations(facts) == {Situation.THESIS_DISQUALIFIER_FIRED}, label
        assert any(f"disqualifier:{label}:h1_structure=down,side=long" in ref for ref in _refs(facts))


def test_a5_label_requires_its_own_separation_floor_but_bm1_does_not() -> None:
    """A5 ENTERED only with |EMA20-EMA50| >= 1.0 ATR(1h); its inverse needs the same magnitude
    (quant/safety REFUTE S1-2 / S2-3). BM1 entered on bare ordering, so its inverse is bare ordering."""
    from auto_trade.position.disqualifiers import evaluate_disqualifier_situations
    from auto_trade.position.evaluations import PredicateState

    # inside A5's own noise band -> no fire; at/above the floor -> fires
    assert _classify(_frame(), ("htf_trend_bias_flipped",), h1_structure="down", h1_separation_atr=0.5) == ()
    assert _situations(
        _classify(_frame(), ("htf_trend_bias_flipped",), h1_structure="down", h1_separation_atr=1.0)
    ) == {Situation.THESIS_DISQUALIFIER_FIRED}
    # BM1's label fires on the bare flipped order with no separation input at all
    assert _situations(
        _classify(_frame(), ("trend_alignment_ended",), h1_structure="down", h1_separation_atr=None)
    ) == {Situation.THESIS_DISQUALIFIER_FIRED}
    # A5 with the structure present but the separation unknown is UNEVALUABLE, never false
    batch = evaluate_disqualifier_situations(
        _frame(), ("htf_trend_bias_flipped",),
        current_regime=None, birth_regime=None, bars_held=5, config=_CFG, h1_structure="down",
    )
    row = {r.predicate_id: r for r in batch.evaluations}["label:htf_trend_bias_flipped"]
    assert row.state is PredicateState.UNEVALUABLE and row.reason == "h1_separation_unavailable"


def test_htf_disqualifier_inputs_stay_locked_to_the_weapons_entry_dials() -> None:
    """Drift lock (quant REFUTE S2-5): the exit judges EMA 20/50 (the market-view structure pair);
    every weapon whose label it evaluates must ENTER on the same pair, and A5's separation floor
    must equal A5's own dial — a re-tune of any of these must fail here, not silently fork."""
    from auto_trade.market_data.market_view import STRUCTURE_EMA_FAST, STRUCTURE_EMA_SLOW
    from auto_trade.strategies.trend_resume.A5_htf_day_pullback.manifest import SPEC as A5
    from auto_trade.strategies.trend_resume.A6_breakdown_short_swing.manifest import SPEC as A6
    from auto_trade.strategies.breakout.BM1_momentum_burst_scalp.manifest import SPEC as BM1

    assert (A5.parameters["a5_ema_fast_1h"], A5.parameters["a5_ema_slow_1h"]) == (
        STRUCTURE_EMA_FAST, STRUCTURE_EMA_SLOW,
    )
    assert (BM1.parameters["bm1_h1_ema_fast"], BM1.parameters["bm1_h1_ema_slow"]) == (
        STRUCTURE_EMA_FAST, STRUCTURE_EMA_SLOW,
    )
    assert (A6.parameters["a6_ema_fast_4h"], A6.parameters["a6_ema_slow_4h"]) == (
        STRUCTURE_EMA_FAST, STRUCTURE_EMA_SLOW,
    )
    assert A5.parameters["a5_htf_min_separation_atr"] == DisqualifierConfig().htf_flip_min_separation_atr


def test_h4_structure_flip_fires_the_a6_labels_side_symmetrically() -> None:
    # SHORT dies when the 4h stack turns UP; LONG dies when it turns DOWN. The label a weapon declares
    # for one side is judged by SIDE, so the mirrored pair cannot fire on the wrong side.
    short_fires = _classify(_frame(side=Side.SHORT), ("downtrend_bias_flipped",), h4_structure="up")
    assert _situations(short_fires) == {Situation.THESIS_DISQUALIFIER_FIRED}
    long_fires = _classify(_frame(side=Side.LONG), ("uptrend_bias_flipped",), h4_structure="down")
    assert _situations(long_fires) == {Situation.THESIS_DISQUALIFIER_FIRED}
    # aligned structure (the premise still holds) -> nothing
    assert _classify(_frame(side=Side.SHORT), ("downtrend_bias_flipped",), h4_structure="down") == ()
    assert _classify(_frame(side=Side.LONG), ("uptrend_bias_flipped",), h4_structure="up") == ()


def test_htf_flip_abstains_on_absent_or_ambiguous_structure_and_before_dwell() -> None:
    # absent organ / ambiguous stack (structure_direction returned None) -> abstain, never a P1
    assert _classify(_frame(), ("htf_trend_bias_flipped",), h1_structure=None) == ()
    # the H1 label never reads the H4 input (and vice versa)
    assert _classify(_frame(), ("htf_trend_bias_flipped",), h4_structure="down") == ()
    assert _classify(_frame(), ("uptrend_bias_flipped",), h1_structure="down") == ()
    # post-entry flutter guard — the same dwell the positioning family uses (A5's separation floor
    # is satisfied here so the dwell is the only thing under test)
    flipped = dict(h1_structure="down", h1_separation_atr=1.5)
    assert _classify(_frame(), ("htf_trend_bias_flipped",), bars_held=2, **flipped) == ()
    assert _classify(_frame(), ("htf_trend_bias_flipped",), bars_held=None, **flipped) == ()
    assert _situations(
        _classify(_frame(), ("htf_trend_bias_flipped",), bars_held=3, **flipped)
    ) == {Situation.THESIS_DISQUALIFIER_FIRED}


def test_htf_flip_missing_inputs_are_reported_as_unevaluable_not_false() -> None:
    from auto_trade.position.disqualifiers import evaluate_disqualifier_situations
    from auto_trade.position.evaluations import PredicateState

    batch = evaluate_disqualifier_situations(
        _frame(), ("htf_trend_bias_flipped", "downtrend_bias_flipped"),
        current_regime=None, birth_regime=None, bars_held=None, config=_CFG,
    )
    rows = {row.predicate_id: row for row in batch.evaluations}
    assert rows["label:htf_trend_bias_flipped"].state is PredicateState.UNEVALUABLE
    assert rows["label:htf_trend_bias_flipped"].reason == "h1_structure_unavailable"
    assert rows["label:downtrend_bias_flipped"].reason == "h4_structure_unavailable"
    # structure present but bars unknown -> the dwell input is what is missing
    batch = evaluate_disqualifier_situations(
        _frame(side=Side.SHORT), ("downtrend_bias_flipped",),
        current_regime=None, birth_regime=None, bars_held=None, config=_CFG, h4_structure="up",
    )
    rows = {row.predicate_id: row for row in batch.evaluations}
    assert rows["label:downtrend_bias_flipped"].reason == "bars_held_unavailable"


def test_the_a6_conditional_labels_are_now_visible_to_the_drift_lock() -> None:
    declared = _declared_labels_in_source()
    assert {"uptrend_bias_flipped", "pullback_lost_ema20"} <= declared
    assert {"uptrend_bias_flipped", "pullback_lost_ema20"} <= known_disqualifier_labels()


# ---------------------------------------------------- execution-cost consumed (deferred)


def test_all_four_cost_labels_are_deferred_and_never_fire() -> None:
    # The cost family is UNEVALUABLE this slice: a "remaining distance to targets[0] < round-trip
    # fee" check would preempt the designed TP1 partial+runner and cap winners (Goal §6). Each cost
    # label is known (drift-lock passes) but never fires; it is a visible ``unevaluable`` skip.
    for label in (
        "target_distance_consumed_by_execution_cost",
        "mean_distance_consumed_by_execution_cost",
        "fade_distance_consumed_by_execution_cost",
        "execution_cost_consumed_measured_move",
    ):
        assert _classify(_frame(side=Side.LONG, mark_price=105.0), (label,)) == (), label
    # Co-declared with a firing label -> a visible ``unevaluable`` annotation, still no cost fire.
    facts = _classify(
        _frame(), ("funding_extreme_normalized", "target_distance_consumed_by_execution_cost"),
        funding_rate=0.0002,
    )
    assert "unevaluable:target_distance_consumed_by_execution_cost" in _refs(facts)


# ---------------------------------------------------------- visible skip / no-fabrication


def test_unknown_label_never_fires_and_is_annotated_when_a_real_one_fires() -> None:
    # A made-up label alone -> no fact (never fabricate a P1 from an unknown label).
    assert _classify(_frame(), ("totally_made_up_label",)) == ()
    # Co-declared with a firing label -> visible ``unknown_disqualifier`` annotation on the fact.
    facts = _classify(
        _frame(), ("funding_extreme_normalized", "totally_made_up_label"), funding_rate=0.0002
    )
    assert _situations(facts) == {Situation.THESIS_DISQUALIFIER_FIRED}
    assert "unknown_disqualifier:totally_made_up_label" in _refs(facts)


def test_unevaluable_label_never_fires_and_is_annotated_when_a_real_one_fires() -> None:
    # A known-but-deferred (unevaluable) label never fires on its own.
    assert _classify(_frame(), ("band_extreme_failed",)) == ()
    facts = _classify(
        _frame(), ("funding_extreme_normalized", "band_extreme_failed"), funding_rate=0.0002
    )
    assert "unevaluable:band_extreme_failed" in _refs(facts)


def test_no_p1_fabricated_from_missing_inputs() -> None:
    # Every registered label declared, but ALL evaluation inputs missing -> no P1 fact at all.
    facts = _classify(_frame(), tuple(sorted(known_disqualifier_labels())))
    assert facts == ()


def test_multiple_fired_labels_produce_one_fact_with_both_in_evidence() -> None:
    facts = _classify(
        _frame(), ("funding_extreme_normalized", "crowd_divergence_normalized"),
        funding_rate=0.0002, crowd_divergence_z=0.5,
    )
    assert len(facts) == 1
    refs = " ".join(facts[0].evidence_refs)
    assert "disqualifier:funding_extreme_normalized" in refs
    assert "disqualifier:crowd_divergence_normalized" in refs


def test_empty_declared_labels_is_a_silent_no_op() -> None:
    assert _classify(_frame(), ()) == ()


def test_config_rejects_a_non_straddling_lsr_band() -> None:
    import pytest

    with pytest.raises(ValueError):
        DisqualifierConfig(lsr_extreme_low=1.2)  # low must be below the 1.0 neutral


def test_config_rejects_a_mass_flatten_wide_threshold() -> None:
    # Upper bounds so a reweight/operator error cannot silently turn the P1 lane into a mass-flatten.
    import pytest

    with pytest.raises(ValueError):
        DisqualifierConfig(funding_extreme=0.1)  # would normalize almost every tick
    with pytest.raises(ValueError):
        DisqualifierConfig(crowd_z_extreme=50.0)
    with pytest.raises(ValueError):
        DisqualifierConfig(lsr_extreme_high=100.0)


# --------------------------------------------------------- vocabulary drift lock


def _declared_labels_in_source() -> set[str]:
    """AST-collect every ``disqualifiers=(...)`` string literal across the weapon blueprints and the
    geometry primitives (the runtime declaration sites). Deterministic, no market data needed — a
    NEW weapon that declares a fresh label is caught the moment its source lands."""
    src = pathlib.Path(auto_trade.__file__).parent
    files = list((src / "strategies").glob("*/*/blueprint.py"))  # R1: <family>/<weapon>/
    files += list((src / "setup" / "geometry_primitives").glob("*.py"))
    labels: set[str] = set()
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "disqualifiers":
                if isinstance(node.value, (ast.Tuple, ast.List)):
                    # Walk INTO each element: a label declared through a conditional expression
                    # (``"x" if is_short else "y"`` — A6's side-mirrored pair) is a declaration too.
                    # The pre-2026-09-05 collector only saw top-level constants, so those two labels
                    # ran live as ``unknown_disqualifier`` annotations without the lock ever firing.
                    for elt in node.value.elts:
                        for inner in ast.walk(elt):
                            if isinstance(inner, ast.Constant) and isinstance(inner.value, str):
                                labels.add(inner.value)
    return labels


def test_every_declared_disqualifier_label_is_known() -> None:
    declared = _declared_labels_in_source()
    # Sanity: the AST collector actually found the vocabulary (guards a silent empty-glob regression).
    assert len(declared) >= 25, f"collected too few labels: {sorted(declared)}"
    unmapped = declared - known_disqualifier_labels()
    assert not unmapped, (
        f"weapon-declared disqualifier(s) missing from the registry/unevaluable list: "
        f"{sorted(unmapped)} — add each to _REGISTERED (with a faithful predicate) or _UNEVALUABLE "
        f"(with a reason) in manage/disqualifiers.py"
    )


def test_registered_and_unevaluable_are_disjoint_and_both_populated() -> None:
    from auto_trade.position.disqualifiers import _REGISTERED, _UNEVALUABLE

    assert set(_REGISTERED) & set(_UNEVALUABLE) == set()
    # Spot-check the split reflects the design decisions.
    assert "funding_extreme_normalized" in _REGISTERED
    assert "band_extreme_failed" in _UNEVALUABLE
    assert "taker_flow_left_fade_side" in _UNEVALUABLE  # hair-trigger, deferred
    assert "target_distance_consumed_by_execution_cost" in _UNEVALUABLE  # TP1-preempt, deferred


# ------------------------------------------------------------- service integration


def _neutral_conviction() -> Conviction:
    return Conviction(delta=0.0, n_groups=0)


def _run(frame, declared, **inputs):
    return run_manage_tick(
        frame,
        candles=(),
        level_book=_book(),
        conviction=_neutral_conviction(),
        config=PayoffConfig(),
        now=NOW,
        directive_ttl_sec=300.0,
        has_unknown_orders=inputs.pop("has_unknown_orders", False),
        declared_disqualifiers=tuple(declared),
        **inputs,
    )


def _book():
    from auto_trade.structure.models import LevelBook, LevelBookQuality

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


def test_p1_disqualifier_full_exits_and_suppresses_a_soft_fact() -> None:
    # A profitable, trend-aligned runner would emit TREND_ALIVE (P4 HOLD); a normalized funding
    # disqualifier is P1 FULL_EXIT and must win, suppressing TREND_ALIVE (un-overridable by soft).
    frame = _frame(side=Side.LONG, entry_price=100.0, mark_price=105.0, current_stop=100.0)
    plan = _run(
        frame,
        ("funding_extreme_normalized",),
        favorable_r=1.0,
        max_favorable_r=1.0,
        momentum_value=0.5,
        funding_rate=0.0002,
        bars_held=5,  # dwell gate met
    )
    assert plan.decision.situation is Situation.THESIS_DISQUALIFIER_FIRED
    assert plan.decision.priority is Priority.P1_HARD_INVALIDATION
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert Situation.TREND_ALIVE in plan.decision.suppressed_situations
    assert isinstance(plan.directive, FlattenDirective)


def test_structural_invalidation_wins_the_tie_and_suppresses_the_disqualifier() -> None:
    # Both STRUCTURAL_INVALIDATION and THESIS_DISQUALIFIER_FIRED are P1 + FULL_EXIT; the resolver's
    # situation.value tiebreak elects "structural_invalidation" (< "thesis_disqualifier_fired") and
    # preserves the disqualifier in suppressed_situations (M9 reads it; the action is identical).
    frame = _frame(side=Side.LONG, entry_price=100.0, mark_price=94.0, invalidation_price=95.0)
    plan = _run(frame, ("funding_extreme_normalized",), funding_rate=0.0002, bars_held=5)
    assert plan.decision.situation is Situation.STRUCTURAL_INVALIDATION
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert Situation.THESIS_DISQUALIFIER_FIRED in plan.decision.suppressed_situations


def test_no_declared_disqualifier_keeps_the_pre_42ie_hold_path() -> None:
    # No labels -> byte-identical to the pre-42i-e hard-only path (NO_MATERIAL_CHANGE -> HOLD).
    frame = _frame(side=Side.LONG, entry_price=100.0, mark_price=100.0)
    plan = _run(frame, ())
    assert plan.decision.situation is Situation.NO_MATERIAL_CHANGE
    assert plan.decision.action is ManageAction.HOLD
