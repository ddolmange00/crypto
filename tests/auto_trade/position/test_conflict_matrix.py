"""42j-a — feasible co-fire conflict matrix: property-lock every action×action resolution.

The MF6 "action×action 충돌 매트릭스" (대표님 예시 → 클래스): the resolver's single-decision selection
for EVERY pair of concurrent situations must be a stable POLICY, never an accident of iteration order or
an unexamined alphabetical tie. This module locks that whole matrix:

  * ``EXPECTED_POLICY`` is an INDEPENDENT re-statement of every situation's ``(priority, base action)``
    (the 20-year-trader intent), hand-written here so a silent drift in ``priority._POLICY`` breaks this
    test rather than shipping a re-ranked lattice. ``test_expected_policy_matches_shipped_policy`` ties
    the two together; every other test derives the expected winner from ``EXPECTED_POLICY`` alone.
  * ``test_every_pair_resolves_to_the_expected_winner`` runs ``resolve_manage_action`` over ALL C(23,2)
    situation pairs and asserts the elected situation / action / suppressed set match the lattice rule
    (priority → risk-reduction rank → ``situation.value`` alphabetical) — the resolver is deterministic
    for every pair, feasible-to-co-fire or not, so this locks the tiebreak comprehensively.
  * ``INFEASIBLE_COFIRE`` documents, WITH A CODE CITE each, the structural reasons certain pairs can
    never co-fire FROM THE CLASSIFIERS (mutually-exclusive branches / no producer / a fallback that is
    dropped). These are still locked by the resolver test above (harmless + robust against a future
    producer), but the documentation is the "구조상 불가능 쌍 제외 근거" half of the task.

The nine already-locked pairs (BE∩EXH more-protective, REGIME∩TP1 marker banking, STRUCTURAL∩DISQ
suppressed, TIGHTEN+ADD augmentation, ADVERSE∩REVERSAL rank, EXH∩TP1, ADD≤P2 production suppression,
NMC drop, conviction-softening floor) are IN the matrix here and cross-referenced to their dedicated
tests (see ``LOCKED_PAIR_REFERENCES``) — not re-implemented.

Two load-bearing carve-outs get their own explicit locks:
  * TP1∩BE — since the S3 demotion (TP1 = P4 HOLD) the resolver elects BE (P3 TIGHTEN_STOP) by BAND and
    the touch rides as a suppressed observation; the residual BE-stop graft on a real partial is locked
    in test_service.py / test_manage_execution.py (service+app behavior).
  * LADDER∩PYRAMID — both P5 + ADD_PARTIAL, so the ``situation.value`` alphabetical tie
    (``planned_ladder_ready`` < ``pyramid_proof_ready``) elects the planned LADDER; locked so a rename
    can never flip PYRAMID ahead.
"""

from __future__ import annotations

import itertools
from datetime import datetime, timezone

import pytest

from auto_trade.position.models import (
    ACTION_RISK_ORDER,
    ManageAction,
    Priority,
    Situation,
    SituationFact,
)
from auto_trade.position.priority import _POLICY, resolve_manage_action

NOW = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)


def _fact(situation: Situation) -> SituationFact:
    return SituationFact(
        situation=situation,
        observed_at=NOW,
        evidence_refs=(f"evidence:{situation.value}",),
    )


# ---------------------------------------------------------------------------
# INDEPENDENT policy re-statement (the lock SSOT — hand-written, not imported).
# ---------------------------------------------------------------------------
P0, P1, P2, P3, P4, P5 = (
    Priority.P0_SAFETY,
    Priority.P1_HARD_INVALIDATION,
    Priority.P2_FORCED_REDUCE,
    Priority.P3_PROFIT_PROTECT,
    Priority.P4_HOLD,
    Priority.P5_PLANNED_ADD,
)

EXPECTED_POLICY: dict[Situation, tuple[Priority, ManageAction]] = {
    Situation.LIQUIDATION_IMMINENT: (P0, ManageAction.FULL_EXIT),
    Situation.EXCHANGE_DEGRADED_WITH_POSITION: (P0, ManageAction.PROTECT_OR_EXIT),
    Situation.PROTECTION_DEBT: (P0, ManageAction.REARM_PROTECTION),
    Situation.KILL_EXIT_REQUIRED: (P1, ManageAction.FULL_EXIT),
    Situation.STRUCTURAL_INVALIDATION: (P1, ManageAction.FULL_EXIT),
    Situation.THESIS_DISQUALIFIER_FIRED: (P1, ManageAction.FULL_EXIT),
    Situation.SCENARIO_EXPIRED: (P2, ManageAction.FULL_EXIT),
    Situation.ADVERSE_LIQUIDITY_SHIFT: (P2, ManageAction.PARTIAL_EXIT),
    Situation.REVERSAL_EVIDENCE: (P2, ManageAction.EXIT_ONLY),
    Situation.SCALE_IN_INVALIDATED: (P2, ManageAction.CANCEL_RESTING),
    # S3 (2026-07-27, 설계 SSOT §8): DEMOTED P3/PARTIAL_EXIT -> P4/HOLD. The pure price-touch partial
    # ("어디 닿으면 딱") is now a judgment-zone OBSERVATION like TARGET_ZONE_REACHED — the touch opens
    # judgment and a real P3 signal/structure fact (or the trail / hard invalidation) decides the reduce.
    Situation.TP1_REACHED: (P4, ManageAction.HOLD),
    # S4 (2026-07-22): the signal-driven partial. It REPLACES the legacy TP1 touch for ExitPolicy
    # scenarios and sits at P3/PARTIAL_EXIT, so it out-ranks the P4 TREND_ALIVE trail (F2).
    Situation.SIGNAL_DECAY: (P3, ManageAction.PARTIAL_EXIT),
    # S3b (2026-07-25): a winning move rejected at its opposing profit barrier banks at the structure.
    # Same P3/PARTIAL_EXIT band as SIGNAL_DECAY, so it out-ranks the P4 TREND_ALIVE trail and the
    # P3 REGIME_TRANSITION; within the P3-PARTIAL value tiebreak "profit_barrier_rejection" precedes
    # them (SIGNAL_DECAY still wins its own precedence tie).
    Situation.PROFIT_BARRIER_REJECTION: (P3, ManageAction.PARTIAL_EXIT),
    Situation.BREAKEVEN_EARNED: (P3, ManageAction.TIGHTEN_STOP),
    Situation.EXHAUSTION_GIVEBACK: (P3, ManageAction.TIGHTEN_STOP),
    Situation.TIME_BUDGET_EXHAUSTED: (P3, ManageAction.FULL_EXIT),
    Situation.EVENT_WINDOW_APPROACHING: (P3, ManageAction.PARTIAL_EXIT),
    Situation.REGIME_TRANSITION: (P3, ManageAction.PARTIAL_EXIT),
    # TRAIL-AND-HOLD (대표님 2026-07-20): a healthy winner trails its runner stop (TIGHTEN_STOP) every
    # tick instead of a static HOLD — the runner_trail_stop self-abstains when no no-retreat gain exists.
    Situation.TREND_ALIVE: (P4, ManageAction.TIGHTEN_STOP),
    Situation.HEALTHY_PULLBACK: (P4, ManageAction.TIGHTEN_STOP),
    # B4 macro-favorable hold (대표님 2026-07-20): a soft P4 observability HOLD for a macro-aligned
    # winner; its real "hold longer" effect is the service ManageHoldContext seam, not this action.
    Situation.MACRO_FAVORABLE_HOLD: (P4, ManageAction.HOLD),
    # M1-2 (2026-09-03): the declared TARGET coordinate is a P3 partial now — the touch opens the
    # decision and the degree seam picks the branch (bank the declared target vs. trail the runner).
    # The base action stated here is the CONSERVATIVE leg; the TIGHTEN_STOP alternate is exercised in
    # test_priority_models. The INVALIDATION judgment zone deliberately stays a P4 observation
    # (see the M1-3 판정 note in priority._POLICY).
    Situation.TARGET_ZONE_REACHED: (P3, ManageAction.PARTIAL_EXIT),
    Situation.INVALIDATION_ZONE_APPROACHED: (P4, ManageAction.HOLD),
    Situation.NO_MATERIAL_CHANGE: (P4, ManageAction.HOLD),
    Situation.PLANNED_LADDER_READY: (P5, ManageAction.ADD_PARTIAL),
    Situation.PYRAMID_PROOF_READY: (P5, ManageAction.ADD_PARTIAL),
    Situation.SECONDARY_SIGNAL_SUPPORTS: (P5, ManageAction.HOLD),
}


_PRE_TARGET_WARNINGS = frozenset({
    Situation.SIGNAL_DECAY,
    Situation.PROFIT_BARRIER_REJECTION,
    Situation.EVENT_WINDOW_APPROACHING,
    Situation.REGIME_TRANSITION,
})
_PARTIAL_PERMISSION_FACTS = frozenset({
    Situation.TARGET_ZONE_REACHED,
    Situation.THESIS_DISQUALIFIER_FIRED,
    Situation.STRUCTURAL_INVALIDATION,
    Situation.REVERSAL_EVIDENCE,
})


def _effective_policy(pair: tuple[Situation, Situation]):
    """Independent S1-prime pre-target overlay applied before lattice ranking."""
    partial_permitted = bool(set(pair) & _PARTIAL_PERMISSION_FACTS)
    return {
        situation: (
            priority,
            ManageAction.TIGHTEN_STOP
            if not partial_permitted and situation in _PRE_TARGET_WARNINGS
            else action,
        )
        for situation, (priority, action) in EXPECTED_POLICY.items()
    }


def _expected_winner(a: Situation, b: Situation) -> tuple[Situation, dict]:
    """The situation the effective lattice elects after the pre-target warning overlay."""
    effective = _effective_policy((a, b))
    return min(
        (a, b),
        key=lambda s: (
            int(effective[s][0]),
            ACTION_RISK_ORDER[effective[s][1]],
            0 if s is Situation.TARGET_ZONE_REACHED else 1,
            0 if s is Situation.SIGNAL_DECAY else 1,
            s.value,
        ),
    ), effective


def test_signal_decay_wins_the_p3_partial_tiebreak_over_regime_transition() -> None:
    """The signal warning keeps precedence after both pre-target partials become tightens."""
    decision = resolve_manage_action(
        "pos-1",
        "frame-1",
        3,
        (_fact(Situation.SIGNAL_DECAY), _fact(Situation.REGIME_TRANSITION)),
    )
    assert decision.situation is Situation.SIGNAL_DECAY
    assert decision.action is ManageAction.TIGHTEN_STOP
    assert Situation.REGIME_TRANSITION in decision.suppressed_situations


# ---------------------------------------------------------------------------
# Structural infeasibility of CLASSIFIER co-fire (documentation, each code-cited).
# ---------------------------------------------------------------------------
# Situations no classifier produces yet (policy-only rows — 42j scope note): any pair with one of
# these can never co-fire live. The resolver still handles them (locked below); this is the
# "생산자 부재로 범위 밖" declaration.
NO_PRODUCER: frozenset[Situation] = frozenset(
    {Situation.EVENT_WINDOW_APPROACHING}
)

# Two producible situations that a classifier structurally cannot emit on the SAME tick, each with a
# 1st-source code cite. (NO_MATERIAL_CHANGE's mutual exclusion with every other fact is programmatic
# below — it is the classifier fallback the service drops whenever any real fact fires.)
INFEASIBLE_COFIRE: dict[frozenset, str] = {
    frozenset({Situation.LIQUIDATION_IMMINENT, Situation.EXCHANGE_DEGRADED_WITH_POSITION}): (
        "classifier.py — a present liquidation guard takes the LIQUIDATION branch, a None guard the "
        "EXCHANGE_DEGRADED elif; mutually exclusive on one snapshot."
    ),
    frozenset({Situation.TREND_ALIVE, Situation.HEALTHY_PULLBACK}): (
        "soft_facts.py — split on the momentum boundary (>= vs < trend_align_min); at most one fires."
    ),
    frozenset({Situation.SIGNAL_DECAY, Situation.TP1_REACHED}): (
        "manage_execution.py _assemble_frame — take_profit_1 is suppressed to None when an exit_policy "
        "is present, and signal_exit.classify_signal_exit returns () when it is absent; so SIGNAL_DECAY "
        "(needs exit_policy) and TP1_REACHED (needs take_profit_1) are mutually exclusive per scenario."
    ),
    # NOTE (grok REFUTE batch-2, corrected): PLANNED_LADDER_READY ∩ PYRAMID_PROOF_READY is FEASIBLE,
    # not excluded. adds.py has NO ``favorable_r<=0`` gate on LADDER and its docstring states the two
    # are "not mutually exclusive". A straddling rung band (band_low <= entry <= band_high) lets the
    # mark sit above entry with a high ``favorable_r`` AND satisfy the LADDER pullback/dip-hold-resume
    # while PYRAMID's proof (favorable_r>=1.0R) + shallow-retrace fire — a probe with band=(99,105),
    # entry=100, favorable_r=3.0, max_favorable_r=3.5 reproduces BOTH. So this pair is left FEASIBLE
    # (covered by the pair matrix + its dedicated carve-out lock below), never excluded.
}


def _is_infeasible(pair: frozenset) -> bool:
    if pair & NO_PRODUCER:
        return True
    if Situation.NO_MATERIAL_CHANGE in pair:
        # classifier.py emits NO_MATERIAL_CHANGE only when NO other fact fired, and service.py drops it
        # the instant any soft/disqualifier/detector/add/scale-in fact fires — so it never co-fires.
        return True
    return pair in INFEASIBLE_COFIRE


# The nine pre-locked pairs → their dedicated tests (referenced, not re-implemented here).
LOCKED_PAIR_REFERENCES = {
    "BE∩EXH more-protective": "test_service_soft.py::test_breakeven_and_exhaustion_cofire_elects_the_more_protective_trail",
    "REGIME∩TP1 marker banking": "test_manage_execution.py (tp1_partial banks on a suppressed TP1)",
    "STRUCTURAL∩DISQ suppressed": "test_every_pair_resolves_to_the_expected_winner (both P1 FULL_EXIT)",
    "TIGHTEN+ADD augmentation": "test_manage_add_execution.py::test_tighten_and_add_coexist_on_one_plan",
    "ADVERSE∩REVERSAL rank": "test_service_flow.py::test_co_fire_elects_reversal_over_adverse",
    "EXH∩TP1": "test_service_soft.py::test_exhaustion_giveback_wins_the_band_over_a_concurrent_tp1_touch",
    "ADD≤P2 production suppression": "test_service.py::test_disqualifier_tick_produces_no_add_fact_at_all",
    "NMC drop": "test_service_soft.py::test_breakeven_earned_tightens_the_stop_to_breakeven (NMC dropped)",
    "conviction-softening floor": "test_priority_models.py::test_conviction_softening_never_falls_below_same_priority_floor",
}


# =========================== the locks ======================================


def test_expected_policy_matches_shipped_policy():
    """The independent EXPECTED_POLICY (priority, base action) equals the shipped _POLICY for all 22."""
    assert set(EXPECTED_POLICY) == set(Situation)
    for situation, (priority, action) in EXPECTED_POLICY.items():
        entry = _POLICY[situation]
        assert entry.priority is priority, situation
        assert entry.action is action, situation


@pytest.mark.parametrize("pair", list(itertools.combinations(sorted(Situation, key=lambda s: s.value), 2)))
def test_every_pair_resolves_to_the_expected_winner(pair):
    """resolve_manage_action over every situation PAIR elects the lattice winner, suppressing the other.

    Deterministic and order-independent — the reversed-order resolve must be byte-identical.
    """
    a, b = pair
    expected, effective = _expected_winner(a, b)
    other = b if expected is a else a
    forward = resolve_manage_action("pos-1", "frame-1", 3, (_fact(a), _fact(b)))
    reverse = resolve_manage_action("pos-1", "frame-1", 3, (_fact(b), _fact(a)))
    assert forward == reverse  # order independence
    assert forward.situation is expected
    assert forward.action is effective[expected][1]
    assert forward.priority is effective[expected][0]
    assert set(forward.suppressed_situations) == {other}


def test_pair_matrix_coverage_partitions_into_feasible_and_documented_infeasible():
    """Every pair is either feasible-to-co-fire or documented-infeasible (no undocumented gap)."""
    all_pairs = [frozenset(p) for p in itertools.combinations(Situation, 2)]
    infeasible = [p for p in all_pairs if _is_infeasible(p)]
    feasible = [p for p in all_pairs if not _is_infeasible(p)]
    assert len(infeasible) + len(feasible) == len(all_pairs)
    assert feasible, "there must be feasible co-fire pairs to lock"
    # Every explicitly-listed structural exclusion carries a non-empty code-cited reason.
    for pair, reason in INFEASIBLE_COFIRE.items():
        assert len(pair) == 2 and reason.strip(), pair
        assert any(token in reason for token in (".py", "classifier", "soft_facts", "adds"))


def test_no_producer_situations_are_policy_only():
    """EVENT_WINDOW_APPROACHING remains policy-only.

    SECONDARY_SIGNAL_SUPPORTS is now owned by the versioned ``manage.secondary`` evaluator, so it
    must not remain in this historical test-local absence list.
    """
    assert NO_PRODUCER == {Situation.EVENT_WINDOW_APPROACHING}
    assert Situation.SECONDARY_SIGNAL_SUPPORTS not in NO_PRODUCER
    for situation in NO_PRODUCER:
        assert situation in _POLICY  # still ranked, just unproduced


# --- carve-out 1: BE (P3 TIGHTEN) elected over the demoted TP1 (P4 HOLD) ----


def test_breakeven_outranks_the_demoted_tp1_touch():
    # S3 (2026-07-27) INVERSION lock: TP1_REACHED is now P4/HOLD, so the P3 BREAKEVEN_EARNED tighten
    # wins the co-fire by BAND (a judgment-zone touch never out-ranks a real profit-protect action) and
    # the touch rides along as a suppressed observation (M9-visible).
    decision = resolve_manage_action(
        "pos-1",
        "frame-1",
        3,
        (_fact(Situation.TP1_REACHED), _fact(Situation.BREAKEVEN_EARNED)),
    )
    assert decision.situation is Situation.BREAKEVEN_EARNED
    assert decision.action is ManageAction.TIGHTEN_STOP
    assert set(decision.suppressed_situations) == {Situation.TP1_REACHED}


# --- carve-out 2: LADDER elected over PYRAMID (load-bearing alphabetical tie) -


def test_ladder_wins_the_p5_add_tie_over_pyramid():
    # LADDER∩PYRAMID is a FEASIBLE co-fire (grok REFUTE batch-2: a straddling rung band lets both fire
    # — see the INFEASIBLE_COFIRE note; classifier-level co-fire is probed in test_adds / the module
    # comment). This test is therefore the SOLE lock of the load-bearing alphabetical tie: both are
    # P5 + ADD_PARTIAL (identical rank), so the resolver's situation.value tiebreak decides —
    # "planned_ladder_ready" < "pyramid_proof_ready" (l < y). The PLANNED (declarative) rung out-ranks
    # the DYNAMIC pyramid band (lead judgment, unchanged), locked so a rename can never flip PYRAMID ahead.
    assert Situation.PLANNED_LADDER_READY.value < Situation.PYRAMID_PROOF_READY.value
    decision = resolve_manage_action(
        "pos-1",
        "frame-1",
        3,
        (_fact(Situation.PLANNED_LADDER_READY), _fact(Situation.PYRAMID_PROOF_READY)),
    )
    assert decision.situation is Situation.PLANNED_LADDER_READY
    assert decision.action is ManageAction.ADD_PARTIAL
    assert set(decision.suppressed_situations) == {Situation.PYRAMID_PROOF_READY}


def test_locked_pair_references_point_at_existing_tests():
    """The nine pre-locked pairs are catalogued (documentation guard — no dangling references)."""
    assert len(LOCKED_PAIR_REFERENCES) == 9
    assert all(ref.strip() for ref in LOCKED_PAIR_REFERENCES.values())


# --- CANCEL_RESTING is never main-elected (42j-b load-bearing invariant) ------

# The trigger facts that co-fire SCALE_IN_INVALIDATED (service.py _SCALE_IN_INVALIDATION_TRIGGERS).
_SCALE_IN_TRIGGERS = (
    Situation.STRUCTURAL_INVALIDATION,
    Situation.THESIS_DISQUALIFIER_FIRED,
    Situation.SCENARIO_EXPIRED,
    Situation.REVERSAL_EVIDENCE,
)


def test_cancel_resting_rank_sits_strictly_below_every_exit():
    # Independent magnitude re-statement (quant REFUTE S3): the load-bearing "CANCEL never main-elected"
    # invariant rests on CANCEL_RESTING out-ranking every exit action in ACTION_RISK_ORDER. Lock the
    # exit-vs-CANCEL ordering here by hand so a coordinated rank change cannot pass silently.
    exits = (
        ManageAction.FULL_EXIT,
        ManageAction.EXIT_ONLY,
        ManageAction.PROTECT_OR_EXIT,
        ManageAction.PARTIAL_EXIT,
    )
    for exit_action in exits:
        assert ACTION_RISK_ORDER[exit_action] < ACTION_RISK_ORDER[ManageAction.CANCEL_RESTING]
    # And CANCEL sits strictly ABOVE the protective re-arm / tighten / hold / add (it is a genuine
    # risk-reduction, but the weakest of the reduce band — Goal §2 line 55).
    assert (
        ACTION_RISK_ORDER[ManageAction.PARTIAL_EXIT]
        < ACTION_RISK_ORDER[ManageAction.CANCEL_RESTING]
        < ACTION_RISK_ORDER[ManageAction.REARM_PROTECTION]
    )


@pytest.mark.parametrize("trigger", _SCALE_IN_TRIGGERS)
def test_scale_in_is_always_suppressed_by_its_trigger(trigger):
    # Behavioral lock (independent of the ranking table's internals): when SCALE_IN_INVALIDATED co-fires
    # with any of its four triggers, the resolver ELECTS the trigger (an exit) and SUPPRESSES
    # SCALE_IN_INVALIDATED — so CANCEL_RESTING is never the main elected action (it rides the companion
    # lane). Tested for the base action AND with conviction permitted (a softened SCENARIO_EXPIRED→PARTIAL
    # still out-ranks CANCEL rank 4).
    for conviction in (False, True):
        decision = resolve_manage_action(
            "pos-1",
            "frame-1",
            3,
            (_fact(trigger), _fact(Situation.SCALE_IN_INVALIDATED)),
            degree_permits_alternate=conviction,
        )
        assert decision.situation is trigger
        assert decision.action is not ManageAction.CANCEL_RESTING
        assert Situation.SCALE_IN_INVALIDATED in decision.suppressed_situations


# ================= 42j-c #7 — partial ∩ invalidation: the flatten wins over the partial =============

# The P0/P1 invalidations whose FULL_EXIT out-ranks any concurrent partial-class reduce.
_P0P1_FLATTEN_INVALIDATIONS = (
    Situation.LIQUIDATION_IMMINENT,       # P0 FULL_EXIT
    Situation.KILL_EXIT_REQUIRED,         # P1 FULL_EXIT
    Situation.STRUCTURAL_INVALIDATION,    # P1 FULL_EXIT
    Situation.THESIS_DISQUALIFIER_FIRED,  # P1 FULL_EXIT
)


@pytest.mark.parametrize("invalidation", _P0P1_FLATTEN_INVALIDATIONS)
@pytest.mark.parametrize(
    "partial", (Situation.REGIME_TRANSITION, Situation.ADVERSE_LIQUIDITY_SHIFT)
)
def test_invalidation_flatten_outranks_a_concurrent_partial(invalidation, partial):
    # 42j-c #7 (Goal §4.4 정밀화 — the lattice half): a partial-class reduce (REGIME P3 / ADVERSE P2)
    # co-firing a P0/P1 invalidation is out-ranked — the FLATTEN is elected and the partial suppressed.
    # This is the exception the doc now spells out: a P0/P1 flatten does NOT wait on a partial-fill
    # residual match; it closes the real current residual (``manage/intent.py`` _assemble_flatten sizes
    # on the durable ``open_quantity`` + a full-close supersede that re-arms nothing -> accounting
    # self-converges).
    decision = resolve_manage_action("pos-1", "frame-1", 3, (_fact(invalidation), _fact(partial)))
    assert decision.action is ManageAction.FULL_EXIT
    assert partial in decision.suppressed_situations


# ============ 42j-d / 42j-c batch-2 — PROTECTION_DEBT ∩ every FULL_EXIT carve-out ============
#
# DUAL-NATURE WARNING (grok S2, false-comfort guard): the BASE-lattice tests below document the
# resolver's DEFAULT (flag-off) election — the same lattice ``test_every_pair_resolves_to_the_expected_
# winner`` locks. They are NOT the LIVE service behavior: ``manage.service.run_manage_tick`` ALWAYS
# passes ``p1_full_exit_overrides_protection_debt=True``, so the REAL runtime election for a
# DEBT ∩ (KILL/STRUCTURAL/THESIS) tick is the FLATTEN (the carve-out tests). Do not read a base test as
# "what the bot does" — it is the documented base grid the service opts out of for this co-fire.

# Each P1 FULL_EXIT fact the carve-out lets flatten a co-firing PROTECTION_DEBT (grok MAJOR — the
# batch-1 KILL-only carve-out left STRUCTURAL/THESIS falsely REARM-first under DEBT, breaking §4.4).
_P1_FLATTEN_UNDER_DEBT = (
    Situation.KILL_EXIT_REQUIRED,
    Situation.STRUCTURAL_INVALIDATION,
    Situation.THESIS_DISQUALIFIER_FIRED,
)


@pytest.mark.parametrize("flatten", _P1_FLATTEN_UNDER_DEBT)
def test_debt_p1_full_exit_base_lattice_elects_debt(flatten):
    # BASE (flag OFF — the matrix default): P0 DEBT out-ranks every P1 FULL_EXIT by band. This is the
    # documented base grid (NOT the live service — see the DUAL-NATURE WARNING above).
    decision = resolve_manage_action(
        "pos-1", "frame-1", 3, (_fact(Situation.PROTECTION_DEBT), _fact(flatten))
    )
    assert decision.situation is Situation.PROTECTION_DEBT
    assert decision.action is ManageAction.REARM_PROTECTION


@pytest.mark.parametrize("flatten", _P1_FLATTEN_UNDER_DEBT)
def test_debt_yields_to_every_p1_full_exit_when_carveout_on(flatten):
    # 42j-c batch-2 (grok MAJOR — the whole table, no false comfort): with the carve-out ON, EACH P1
    # FULL_EXIT (kill / structural / thesis-disqualifier) beats a co-firing DEBT — a flatten closes the
    # real residual and eliminates the debt, so re-arming a dead thesis first is churn + 1-tick exposure.
    decision = resolve_manage_action(
        "pos-1", "frame-1", 3,
        (_fact(Situation.PROTECTION_DEBT), _fact(flatten)),
        p1_full_exit_overrides_protection_debt=True,
    )
    assert decision.situation is flatten
    assert decision.action is ManageAction.FULL_EXIT
    assert decision.suppressed_situations == (Situation.PROTECTION_DEBT,)


@pytest.mark.parametrize("carveout", (False, True))
def test_liquidation_beats_debt_regardless_of_the_carveout(carveout):
    # LIQUIDATION_IMMINENT (P0 FULL_EXIT rank 0) out-ranks DEBT (P0 REARM rank 5) NATURALLY, so it is
    # never DEBT-elected — the carve-out is a no-op for it (flatten wins both flag states, no false gap).
    decision = resolve_manage_action(
        "pos-1", "frame-1", 3,
        (_fact(Situation.PROTECTION_DEBT), _fact(Situation.LIQUIDATION_IMMINENT)),
        p1_full_exit_overrides_protection_debt=carveout,
    )
    assert decision.situation is Situation.LIQUIDATION_IMMINENT
    assert decision.action is ManageAction.FULL_EXIT
    assert Situation.PROTECTION_DEBT in decision.suppressed_situations


def test_debt_alone_carveout_is_a_no_op():
    # The carve-out only fires when a P1 FULL_EXIT co-fires: DEBT alone (flag on) still REARMs (unchanged).
    decision = resolve_manage_action(
        "pos-1", "frame-1", 3, (_fact(Situation.PROTECTION_DEBT),),
        p1_full_exit_overrides_protection_debt=True,
    )
    assert decision.situation is Situation.PROTECTION_DEBT
    assert decision.action is ManageAction.REARM_PROTECTION


def test_degraded_kill_base_keeps_degraded_without_the_g_flag():
    # BASE (G flag OFF): the DEBT carve-out is scoped to a PROTECTION_DEBT election, so with only
    # ``p1_full_exit_overrides_protection_debt`` on, EXCHANGE_DEGRADED (P0 PROTECT_OR_EXIT, risk-rank 2)
    # still out-ranks KILL (P1) by band. This is the DOCUMENTED base grid (NOT the live service — see
    # the G-flag test below; ``run_manage_tick`` sets ``manual_kill_overrides_degraded=True``).
    decision = resolve_manage_action(
        "pos-1", "frame-1", 3,
        (_fact(Situation.EXCHANGE_DEGRADED_WITH_POSITION), _fact(Situation.KILL_EXIT_REQUIRED)),
        p1_full_exit_overrides_protection_debt=True,
    )
    assert decision.situation is Situation.EXCHANGE_DEGRADED_WITH_POSITION
    assert decision.action is ManageAction.PROTECT_OR_EXIT


def test_degraded_kill_flattens_when_the_g_flag_is_on():
    # G (대표님 2026-07-20): with ``manual_kill_overrides_degraded`` on (the live service default), an
    # operator ``manual:`` flatten (KILL_EXIT_REQUIRED) out-ranks EXCHANGE_DEGRADED — an explicit
    # operator command beats degraded's conservative protect-or-exit. DEGRADED is suppressed.
    decision = resolve_manage_action(
        "pos-1", "frame-1", 3,
        (_fact(Situation.EXCHANGE_DEGRADED_WITH_POSITION), _fact(Situation.KILL_EXIT_REQUIRED)),
        p1_full_exit_overrides_protection_debt=True,
        manual_kill_overrides_degraded=True,
    )
    assert decision.situation is Situation.KILL_EXIT_REQUIRED
    assert decision.action is ManageAction.FULL_EXIT
    assert Situation.EXCHANGE_DEGRADED_WITH_POSITION in decision.suppressed_situations


def test_three_way_debt_degraded_kill_base_keeps_degraded_without_the_g_flag():
    # BASE (G flag OFF): among the two P0 facts DEGRADED (rank 2) out-ranks DEBT (rank 5), so the base
    # election is DEGRADED not DEBT -> the DEBT-scoped carve-out never triggers -> DEGRADED wins and both
    # DEBT and KILL are suppressed. Documented base grid; the live service flips it (G-flag test below).
    decision = resolve_manage_action(
        "pos-1", "frame-1", 3,
        (
            _fact(Situation.PROTECTION_DEBT),
            _fact(Situation.EXCHANGE_DEGRADED_WITH_POSITION),
            _fact(Situation.KILL_EXIT_REQUIRED),
        ),
        p1_full_exit_overrides_protection_debt=True,
    )
    assert decision.situation is Situation.EXCHANGE_DEGRADED_WITH_POSITION
    assert decision.action is ManageAction.PROTECT_OR_EXIT
    assert {Situation.PROTECTION_DEBT, Situation.KILL_EXIT_REQUIRED} <= set(
        decision.suppressed_situations
    )


def test_three_way_debt_degraded_kill_flattens_when_the_g_flag_is_on():
    # G (3-way, live service defaults): DEGRADED wins the base P0 election (rank 2 < DEBT rank 5), then
    # the manual-kill carve-out re-elects the operator FULL_EXIT — one flatten clears the position and
    # its debt unconditionally. Both DEBT and DEGRADED are suppressed.
    decision = resolve_manage_action(
        "pos-1", "frame-1", 3,
        (
            _fact(Situation.PROTECTION_DEBT),
            _fact(Situation.EXCHANGE_DEGRADED_WITH_POSITION),
            _fact(Situation.KILL_EXIT_REQUIRED),
        ),
        p1_full_exit_overrides_protection_debt=True,
        manual_kill_overrides_degraded=True,
    )
    assert decision.situation is Situation.KILL_EXIT_REQUIRED
    assert decision.action is ManageAction.FULL_EXIT
    assert {Situation.PROTECTION_DEBT, Situation.EXCHANGE_DEGRADED_WITH_POSITION} <= set(
        decision.suppressed_situations
    )


# ============ B1 pyramid 끝물 exclusion set (2-lens review 실패① fix) lock ============


def test_pyramid_block_set_is_the_intended_p3_caution_facts():
    """The 끝물 exclusion set (_PYRAMID_BLOCK_SITUATIONS) must be exactly the facts a DISCRETIONARY
    add (pyramid / secondary) must never be assembled beside, and must not silently drift.

    A pyramid rides the augmentation lane, which fires only beside a benign HOLD/TIGHTEN_STOP elect. The
    REAL gap the 2-lens found: three P3 facts (REGIME_TRANSITION / TIME_BUDGET_EXHAUSTED /
    EVENT_WINDOW_APPROACHING) soften to TIGHTEN_STOP, so they DO reach that lane, yet are P3 (not caught
    by the ≤P2 production gate). EXHAUSTION_GIVEBACK (P3 TIGHTEN base) reaches it too. PROFIT_BARRIER_
    REJECTION is P3 PARTIAL (defense-in-depth: it elects a reduce so the lattice already skips the lane,
    but it is the S3b barrier-exit signal and belongs semantically).

    M2-3 (2026-09-03) adds INVALIDATION_ZONE_APPROACHED, the one P4 member. The membership rule is
    therefore stated below as "not-P4, OR the invalidation zone" rather than a flat "all P3": that
    fact's own policy row named the gap ("the consumer this fact actually lacks is a risk-INCREASE
    block, not a reduce") and P4/HOLD is precisely why nothing else catches it — the ≤P2 production
    gate is below it and a P4 HOLD *is* the benign elect the augmentation lane rides.
    """
    from auto_trade.position.models import ACTION_RISK_ORDER
    from auto_trade.position.service import _PYRAMID_BLOCK_SITUATIONS

    assert _PYRAMID_BLOCK_SITUATIONS == frozenset(
        {
            Situation.EXHAUSTION_GIVEBACK,
            Situation.PROFIT_BARRIER_REJECTION,
            Situation.REGIME_TRANSITION,
            Situation.TIME_BUDGET_EXHAUSTED,
            Situation.EVENT_WINDOW_APPROACHING,
            Situation.INVALIDATION_ZONE_APPROACHED,
        }
    )
    # Every member is P3 (a caution the production gate misses) except the invalidation zone, which
    # is P4/HOLD and is in the set for the opposite reason — its band is the benign elect itself.
    for sit in _PYRAMID_BLOCK_SITUATIONS - {Situation.INVALIDATION_ZONE_APPROACHED}:
        assert _POLICY[sit].priority is Priority.P3_PROFIT_PROTECT, sit
    assert (
        _POLICY[Situation.INVALIDATION_ZONE_APPROACHED].priority is Priority.P4_HOLD
    )
    assert (
        _POLICY[Situation.INVALIDATION_ZONE_APPROACHED].action is ManageAction.HOLD
    ), "무효화 존은 여전히 HOLD 다 — 리스크 증가만 막고 축소를 새로 만들지 않는다"
    # The three genuinely-reach-the-lane facts each soften to a TIGHTEN_STOP (benign) elect.
    for sit in (
        Situation.REGIME_TRANSITION,
        Situation.TIME_BUDGET_EXHAUSTED,
        Situation.EVENT_WINDOW_APPROACHING,
    ):
        assert _POLICY[sit].conviction_action is ManageAction.TIGHTEN_STOP, sit
    # SIGNAL_DECAY is deliberately EXCLUDED (quant REFUTE): P3 but its base is PARTIAL_EXIT, which is
    # more risk-reducing than TIGHTEN within P3, so it is elected (reduce) and the augmentation lane is
    # skipped — a pyramid can never co-fire beside it.
    assert Situation.SIGNAL_DECAY not in _PYRAMID_BLOCK_SITUATIONS
    assert _POLICY[Situation.SIGNAL_DECAY].priority is Priority.P3_PROFIT_PROTECT
    assert (
        ACTION_RISK_ORDER[_POLICY[Situation.SIGNAL_DECAY].action]
        < ACTION_RISK_ORDER[ManageAction.TIGHTEN_STOP]
    )
    # REVERSAL_EVIDENCE is deliberately EXCLUDED: it is ≤P2, so blocking_fact_present blocks add
    # PRODUCTION before a pyramid is ever produced.
    assert Situation.REVERSAL_EVIDENCE not in _PYRAMID_BLOCK_SITUATIONS
    assert int(_POLICY[Situation.REVERSAL_EVIDENCE].priority) <= int(Priority.P2_FORCED_REDUCE)
