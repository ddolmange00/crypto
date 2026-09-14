"""Pure one-tick management orchestration: ``ManageFrame`` -> ``ManageTickPlan`` (Goal.md §8).

This is the first consumer of the 08 judgment spine (42a-42g). It composes, with **zero I/O**,
the already-built pure pieces into a single per-position tick plan:

    classify_hard_situations   (42b hard-fact subset: safety/invalidation/forced-reduce/profit)
      -> classify_lifecycle    (42a 7-state reducer, from the frame-derivable inputs)
      -> resolve_manage_action (42c/42f lattice: one action + MF5 route/geometry/idempotency)
      -> intent lane assembler (42f: the typed downstream directive, or a deferred ADD)

The output :class:`ManageTickPlan` is a frozen record the app-layer manage tick (a later slice)
executes: the resolved :class:`~auto_trade.position.models.ManageDecision`, the assembled
risk-reducing directive (flatten / reduce / tighten / rearm), a structured journal line for
EVERY outcome (HOLD and a deferred ADD included — never a silent no-op), and the
``add_lane_deferred`` flag.

Scope (slice 42i-d soft facts + 42i-e thesis disqualifiers):

* The **five 42i-d soft facts** (BREAKEVEN_EARNED / EXHAUSTION_GIVEBACK / TREND_ALIVE /
  HEALTHY_PULLBACK / REGIME_TRANSITION) are classified from the caller-supplied payoff/context
  reads and concatenated onto the hard subset before the single-action resolve. A caller that
  supplies no soft data keeps the pre-42i-d hard-only path byte-identical (every soft fact
  abstains).
* The **42i-e thesis disqualifiers** (``declared_disqualifiers`` + the positioning/regime
  reads) are evaluated into a single P1 ``THESIS_DISQUALIFIER_FIRED`` (a hard invalidation the
  resolver maps to FULL_EXIT) and concatenated after the soft facts. An empty
  ``declared_disqualifiers`` (an existing caller) yields no disqualifier fact, so that path is
  byte-identical too. When a disqualifier co-fires with STRUCTURAL_INVALIDATION the resolver's
  ``situation.value`` tiebreak elects structural and preserves the disqualifier in
  ``suppressed_situations`` (both are P1 FULL_EXIT, so the action is invariant; M9 reads suppressed).
* Conviction is **consumed from the real 42i-c group-evidence producer** the caller synthesizes
  (no longer a hard neutral default): a live conviction (``n_groups > 0`` and alive) permits the
  resolver's 42d soft alternate; a neutral/absent one (``n_groups == 0``) keeps the conservative
  base action. The flag is derived from the passed ``conviction`` so the seam needs no further
  wiring.
* ``trend_aligned`` for the lifecycle reducer is **derived from the same momentum evidence** the
  TREND_ALIVE soft fact splits on (``momentum_value >= trend_align_min`` — one source, so a proven
  runner with aligned momentum reduces to ``TREND_ALIVE`` instead of a false ``EXHAUSTION``; a
  missing/non-finite momentum leaves it ``None`` and the reducer keeps its conservative fallback).
* The **ADD lane (RISK_INCREASE)** is now ASSEMBLED (42i-f), not executed. The P5 planned-ladder /
  pyramid fact producers (:mod:`auto_trade.position.adds`) are wired; when one resolves to
  ``ADD_PARTIAL`` this module stamps the add-band geometry and assembles the quantity-free
  :class:`ManageIntent` (exposed as ``ManageTickPlan.add_intent``, journaled ``add_intent_assembled``)
  for the 42i-g execution slice to re-approve at 06 + submit at 07. When the intent cannot assemble
  (no cell_key / planned leg / add-band / quantity) it journals the typed
  ``add_lane_deferred_42i:<cause>`` skip — a
  visible no-op, never a dead branch or a crash. ``SECONDARY_SIGNAL_SUPPORTS`` (#20) stays for M6.
* ``candles`` must already be sliced to confirmed (closed) bars by the caller (42e contract);
  the service only VALIDATES that (last ``close_time <= frame.observed_at``) and fails closed on
  a violation — feeding an unclosed bar into the payoff/trail math would be a lookahead-class
  error. ``candles`` / ``level_book`` feed the payoff-stop (breakeven / structure-trail) routes
  the soft profit-protect facts reach.

The position ``leg_id`` is owned by the frame (``frame.position.leg_id`` — 42h moved it onto
:class:`~auto_trade.position.ports.PositionSnapshot` so every downstream builder and journal reads
one identity SSOT). The directive TTL is the only value the frame does not carry (the management
protection window), so it is a required keyword the app-layer tick threads from its protection
expiry.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Mapping, Optional, Tuple

from auto_trade.structure.models import LevelBook, LevelBookQuality
from auto_trade.position.adds import (
    AddConfig,
    PlannedAddLeg,
    add_favorability,
    evaluate_add_situations,
    proof_preserving_add_quantity_cap,
    pyramid_add_band,
)
from auto_trade.position.barrier_facts import (
    ProfitBarrierConfig,
    classify_profit_barrier_read,
    pyramid_structure_reads,
)
from auto_trade.position.charter import (
    effective_add_unit_budget,
    effective_barrier_bank_min_favorable_r,
    effective_giveback_cap_r,
    effective_proof_r,
)
from auto_trade.position.classifier import evaluate_hard_situations
from auto_trade.position.conviction import Conviction
from auto_trade.position.disqualifiers import (
    DisqualifierConfig,
    evaluate_disqualifier_situations,
)
from auto_trade.position.flow_facts import (
    AdverseFlowConfig,
    FactorEvaluationState,
    FlowFactorEvaluation,
    FlowReads,
    ReversalConfig,
    evaluate_adverse_situation,
    evaluate_flow_factors,
    evaluate_reversal_categories,
    evaluate_reversal_situation,
)
from auto_trade.position.evaluations import (
    PredicateState,
    ProducerEvaluationBatchV1,
    ResolverReplayInputsV1,
    build_producer_batch,
    replay_payload_json,
)
from auto_trade.position.intent import (
    REASON_ACCEPTED,
    CancelRestingDirective,
    FlattenDirective,
    ManageIntent,
    ManageProtectiveDirective,
    ReduceDirective,
    TightenDirective,
    build_add_intent,
    build_cancel_resting_directive,
    build_flatten_directive,
    build_protect_or_exit_directive,
    build_rearm_directive,
    build_reduce_directive,
    build_tighten_directive,
)
from auto_trade.position.lifecycle import (
    _DEFAULT_GIVEBACK_CAP,
    LifecyclePendingFacts,
    LifecycleTransition,
    classify_lifecycle_transition,
)
from auto_trade.position.models import (
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    ManageMode,
    Priority,
    ProposedGeometry,
    Situation,
    SituationFact,
)
from auto_trade.position.payoff import (
    STOP_ABSTAIN_BELOW_PROOF,
    STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT,
    STOP_ABSTAIN_NO_IMPROVEMENT,
    STOP_CANDIDATE_ACCEPTED,
    PayoffConfig,
    StopCandidateOutcome,
    breakeven_stop,
    breakeven_stop_outcome,
    net_breakeven_price,
    noise_floored_stop,
    noise_floored_stop_outcome,
    rung_preserving_stop_outcome,
    runner_trail_stop_outcome,
    scaling_cap_active,
    stop_at_or_beyond,
    tp1_scaleout_fraction,
)
from auto_trade.position.ports import ManageFrame
from auto_trade.position.secondary import (
    FreshScenarioRead,
    elect_secondary_read,
    evaluate_secondary_situations,
    secondary_add_band,
    secondary_add_cap_reached,
    secondary_chase_beyond_band,
    secondary_permission,
    secondary_support_fact,
)
from auto_trade.position.priority import (
    is_exit_substitute_tighten,
    is_manual_only_suppressed,
    resolve_manage_action,
    situation_priority,
    suppress_manual_only_decision,
)
from auto_trade.position.outlook import PositionOutlook, compose_position_outlook
from auto_trade.position.signal_flow import SignalFlowExcess
from auto_trade.position.signal_exit import (
    SignalExitConfig,
    evaluate_signal_exit,
    hold_full_health_for,
    ratchet_base_quantity,
    signal_exit_fraction,
    style_gamma,
)
from auto_trade.position.zone_facts import evaluate_judgment_zone_situations
from auto_trade.position.signal_health import signal_health
from auto_trade.position.soft_facts import SoftFactConfig, _finite, evaluate_soft_situations
from auto_trade.market_data.market_context import MarketContext
from auto_trade.market_data.models import CandleBar, MarketRegime
from auto_trade.market_data.risk_score import (
    RiskScoreConfig,
    macro_side_bias,
    synthesize_risk_score,
)
from auto_trade.setup.edge import CellKey
from auto_trade.setup.models import ExitPolicy, ThesisKind
from auto_trade.strategies.models import Side
from auto_trade.strategies.pattern_primitives import classify_approach_character

logger = logging.getLogger(__name__)

# A RISK_INCREASE (ADD) route resolved but its intent could NOT be assembled this tick — a visible
# typed skip, never a crash. 07 submission is 42i-g; this lane only ASSEMBLES the intent.
#
# M2-4 (2026-09-03): this is now a PREFIX, always suffixed with the CAUSE
# (``add_lane_deferred_42i:<cause>``), following the ``no_stop_candidate:<code>`` precedent in this
# same file. Five structurally different refusals shared this one string, so the live census could
# not tell them apart: 366 rows in the manage journal (2026-09-03) with no way to know whether the
# lane was missing a learning cell, a permission, a band, or a quantity — three of which have
# opposite remedies. Prefix-matching consumers keep working; the bare string is now unreachable.
REASON_ADD_LANE_DEFERRED = "add_lane_deferred_42i"
# The elected ADD had no learning cell key (09 attribution cell unresolved for this tick).
ADD_DEFER_NO_CELL_KEY = "no_cell_key"
# The cell key resolved to the OPPOSITE side of the live position — a coherence break, not a plain
# absence, so it is named apart from ``no_cell_key`` (they would need different investigations).
ADD_DEFER_CELL_KEY_SIDE_MISMATCH = "cell_key_side_mismatch"
# No add PERMISSION for the elected mode (no unconsumed ladder rung / pyramid unit / secondary rung).
ADD_DEFER_NO_PERMISSION = "no_permission"
# The elected decision carried no add-band geometry to fill against.
ADD_DEFER_NO_ADD_BAND = "no_add_band"
# The proof-preserving cushion affords no unit (``max_add_quantity <= 0``) — a deliberate deferral,
# never an intent whose only possible 06 outcome is a denial.
ADD_DEFER_NO_QUANTITY = "no_quantity"
# A RISK_INCREASE (ADD) route resolved AND its quantity-free ManageIntent was assembled (exposed on
# the tick plan, pending 06 re-approval + 07 submission in 42i-g).
REASON_ADD_INTENT_ASSEMBLED = "add_intent_assembled"
# A HOLD / DEFER decision produces no order effect — journaled with this reason.
REASON_HOLD = "hold"
# PLAYBOOK_ONLY 채점 모드가 격자의 재량 액션을 집행하지 않고 HOLD 로 강등했다 (Goal.md §1-B [확정]).
# 실제 저널·원장 사유는 항상 이 접두 + 억제된 액션(``manual_only_suppressed:tighten_stop``)이므로,
# "격자가 무엇을 하려 했는가"가 09 원장에서 그대로 세어진다 — 조용한 소멸 금지(구조확정 5 deny-with-reason).
REASON_MANUAL_ONLY_SUPPRESSED = "manual_only_suppressed"
# 매뉴얼-only 모드에서 증강 ADD 레인 자체를 닫은 틱 (P5 add 사실은 발화했다). 위 억제 사유와 **다른
# 어휘인 이유**(재검수 채택): 이것은 "격자가 ADD 를 조립했을 것"이라는 주장이 아니라 "레인을 닫아서
# 조립을 시도조차 하지 않았다"는 사실이다 — 격자 모드였다면 favorability·밴드·06 재승인에서 걸려
# 어차피 안 나왔을 수 있으므로, 같은 이름을 쓰면 09 원장이 막힌 ADD 수를 **과대계상**한다.
REASON_MANUAL_ONLY_ADD_LANE_CLOSED = "manual_only_add_lane_closed"
# A profit-protect TIGHTEN_STOP fired but no protective stop candidate could be computed / improved:
# a visible journaled skip, never a crash or a silent no-op. F8 (SL-1) SUFFIXES this base reason with
# the producing STAGE's abstain code (``:below_proof`` / ``:no_anchor`` / ``:no_improvement`` /
# ``:floor_no_improvement`` / ``:rung_preserved`` / ... — payoff.STOP_ABSTAIN_*) so the most frequent
# manage outcome is attributable instead of one opaque bucket. The base string stays the PREFIX, so
# any prefix-matching consumer (log/journal readers) keeps working; the bare reason survives only for
# the (unreachable-today) case where the elected TIGHTEN never ran the candidate lane.
#
# LIVE STATUS (measured 2026-07-27, logs/v3_runtime.log): the bare form is 100% PRE-F8. All 153,964
# bare lines sit before the ``crypto_ctl start 2026-07-26T09:45:41+09:00`` restart that deployed F8
# (ec29a619, committed 09:45:20 — 21s earlier); after it there are 0 bare lines in 24,668 tighten
# decisions, every one subtyped. So the elected-TIGHTEN lane is fully attributed and the bare string
# is a legacy-log artifact, NOT a live hole — the remaining ambiguity was WITHIN the codes (two
# stages sharing one string), closed by the stage split in payoff.py.
REASON_NO_STOP_CANDIDATE = "no_stop_candidate"
# A stop candidate WAS produced and accepted by the candidate lane, and the directive assembler then
# rejected it (the version CAS / no-retreat funnel in ``intent.build_tighten_directive``). A DIFFERENT
# class from "no candidate": there was a level, and a downstream GATE refused it. Suffixed with that
# gate's own name (``:stale_version`` / ``:no_improvement`` — manage.stops.StopUpdateOutcome) so the
# census can name it. Unreachable on today's wiring (the candidate lane already enforces no-retreat
# against the same ``current_stop``, and the decision's version is the frame's own), which is exactly
# why it must be journaled distinctly if it ever does fire: returning the gate's bare reason made it
# indistinguishable from the candidate lane's identically-named abstain and invisible to a
# ``no_stop_candidate``-prefixed census.
REASON_STOP_CANDIDATE_REJECTED = "stop_candidate_rejected"
# A companion CANCEL_RESTING (42j-b) was assembled beside the elected exit: a planned add rung is
# retired durably because the thesis was invalidated this tick (the position is NOT being fully
# flattened — a full flatten reaps the scenario, so no companion is produced there).
REASON_CANCEL_RESTING_ASSEMBLED = "cancel_resting_assembled"
# An augmentation ADD (42i-g Turtle tighten+add) was ASSEMBLED but then SUPPRESSED (42j-c #1) because
# the same tick's elected TIGHTEN raised the protective stop INTO the add band (side-aware): filling the
# add there would place the rung already past the just-tightened stop, exactly the geometry 06's F3
# ``add_band_crosses_stop`` re-check would deny. The pure layer suppresses the assembly (1st defense,
# no churn / honest journal); the 06 F3 deny remains the crash-window backstop (2nd defense).
REASON_ADD_SUPPRESSED_BY_TIGHTEN_GEOMETRY = "add_suppressed_by_tighten_geometry"
# M10 S0-1: a PARTIAL_EXIT was elected while a FRESH in-flight exit effect for this position is still
# unsettled, so the partial is NOT assembled this tick — issuing it would be a DUPLICATE reduce.
# MEASURED defect (not theoretical): two 50% partial intents from consecutive frames each mint their own
# ``mng-reduce:<idempotency_key>`` effect, both claim (the store's residual check compares against the
# CURRENT open, which the unfilled first reduce has not moved yet), and both fill — flattening a position
# that was only ever asked to scale out twice by half
# (tests/auto_trade/storage/test_manage_pending_restart.py::test_a_second_frames_partial_reduce_duplicates_the_exit).
#
# DELIBERATELY NARROW — this suppresses ONE thing and nothing else:
#   * only ``PARTIAL_EXIT`` (the quantity-partial reduce, the only action that can duplicate silently);
#   * NEVER a FULL_EXIT / EXIT_ONLY / PROTECT_OR_EXIT flatten, a kill exit, a TIGHTEN_STOP / REARM
#     protective move, a CANCEL_RESTING, or an ADD. Sealing an exit or a stop move would be far worse
#     than a duplicate partial, and the store's own ``position_not_open`` / full-equality guards already
#     bound a duplicate flatten;
#   * only while the in-flight effect is PROVABLY fresh (``exit_pending_fresh`` — see
#     :class:`LifecyclePendingFacts`). An ageless or expired pending effect never suppresses, so a
#     re-issue is always possible and no position can be frozen out of exiting.
REASON_EXIT_ALREADY_IN_FLIGHT = "exit_already_in_flight"
REASON_PARTIAL_BUDGET_EXHAUSTED = "partial_budget_exhausted"
# P2-M6 #4 support-lane observability (§3-N① — a wired lane whose firing rate is unmeasurable is
# not finished). One of these is journalled on EVERY tick a SECONDARY support fact fires without
# producing an add, so "how often does support actually add" is answerable from the journal alone.
REASON_SECONDARY_ADD_NOT_ASSEMBLED = "secondary_add_not_assembled"
REASON_SECONDARY_ADD_NO_PERMISSION = "secondary_add_no_permission"
REASON_SECONDARY_ADD_BLOCKED_BY_CONTEXT = "secondary_add_blocked_by_adverse_context"
# ADD-1: the position spent its per-position secondary unit budget. Distinct from the generic
# "no permission" so the cap is VISIBLE in the journal — a silent cap reads exactly like a missing
# band, which is how the 15-add DOGE position looked normal for hours.
REASON_SECONDARY_ADD_CAP_REACHED = "secondary_add_cap_reached"
REASON_SECONDARY_ADD_NO_BARRIER_ROOM = "secondary_add_no_barrier_room"
# B6 F-2: the rung is a pullback zone but the mark already ran more than the permitted band widths
# PAST it — this family fills at the market mark, so that is a chase. Named apart from the generic
# "no permission" because the pin is a new refusal class whose rate is the dial's own evidence
# (forward-reweight input: how often the pin binds vs how often those adds would have been drift-denied).
REASON_SECONDARY_ADD_CHASE_BEYOND_BAND = "secondary_add_chase_beyond_band"
# ADD-1 S1: this (position, frame) already issued its secondary unit — the next one needs a NEW
# observation window. Named separately from the cap so "one window, many units" and "position budget
# spent" stay measurable apart.
REASON_SECONDARY_ADD_FRAME_LATCHED = "secondary_add_frame_latched"


def add_lane_deferred_reason(cause: str) -> str:
    """``add_lane_deferred_42i:<cause>`` — the typed ADD deferral (M2-4).

    One constructor so the prefix and the separator cannot drift between the five call sites, exactly
    as :func:`no_stop_candidate_reason` does for the tighten census. A blank cause is a programming
    error (it would resurrect the opaque bucket), so it raises rather than silently folding back to
    the bare prefix.
    """
    cause = cause.strip()
    if not cause:
        raise ValueError("cause must be non-empty")
    return f"{REASON_ADD_LANE_DEFERRED}:{cause}"


def no_stop_candidate_reason(abstain: Optional[str]) -> str:
    """``no_stop_candidate`` (+ ``:<abstain code>`` when the producer supplied one) — F8.

    Only a MISSING code (``None``) folds to the bare string. ``accepted`` used to fold too, which
    DELETED information: an accepted candidate that produced no directive is a downstream REJECTION
    (:data:`REASON_STOP_CANDIDATE_REJECTED`), not an absent candidate, and burying it in the bare
    bucket is precisely the attribution hole this lane exists to close. It cannot occur today
    (:class:`~auto_trade.position.payoff.StopCandidateOutcome` forbids an absent stop carrying
    ``accepted``, and the caller only passes a code when ``stop is None``), so surfacing it as a
    visible ``no_stop_candidate:accepted`` anomaly costs nothing and hides nothing.
    """
    if not abstain:
        return REASON_NO_STOP_CANDIDATE
    return f"{REASON_NO_STOP_CANDIDATE}:{abstain}"


# 42j-b CANCEL_RESTING trigger set: the P1/P2 thesis-invalidation facts that, when co-firing with an
# unconsumed planned add rung, retire that rung (SCALE_IN_INVALIDATED). Every one of these out-ranks
# CANCEL_RESTING in the lattice (P1 FULL_EXIT, or P2 FULL_EXIT/EXIT_ONLY), so SCALE_IN_INVALIDATED is
# always suppressed and rides the companion lane — it never becomes the main elected action.
#
# INTENDED ASYMMETRY (lead policy, grok REFUTE batch-2 S2-2 — NOT a gap): only these four THESIS-DEATH
# facts permanently retire a planned rung. A transient P2 such as ADVERSE_LIQUIDITY_SHIFT (a flow
# deterioration that trims, not a thesis invalidation) is DELIBERATELY excluded: it already blocks a
# fresh add at PRODUCTION time (adds.py ``blocking_fact_present``, the <=P2 gate), so the planned rung
# is inactive while the adverse condition holds but is NOT permanently destroyed — permanently killing a
# planned scale-in on a temporary flow wobble is over-reach. The two layers are complementary: transient
# P2 = pause add production (reversible), thesis-death P2/P1 = retire the rung (permanent). LIQUIDATION /
# KILL / DEBT are not here either — they flatten or protect the whole position, and a full flatten reaps
# the rung via the scenario, so no per-rung retirement is needed.
_SCALE_IN_INVALIDATION_TRIGGERS = frozenset(
    {
        Situation.STRUCTURAL_INVALIDATION,
        Situation.THESIS_DISQUALIFIER_FIRED,
        Situation.SCENARIO_EXPIRED,
        Situation.REVERSAL_EVIDENCE,
    }
)
# Full-flatten actions on whose election the scenario reap retires the rung, so NO companion
# CANCEL_RESTING is produced (avoids double processing — item 4b).
_FULL_FLATTEN_ACTIONS = frozenset({ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY})


# S3 (2026-07-25) thesis-state exit — the ONLY situations that mean the thesis is DEAD (or a hard
# safety event). Structural invalidation (S1 decisive closed-bar break), a confirmed reversal,
# liquidation, kill, a fired disqualifier, or an exchange-degraded position. Time, regime transition,
# and pullback are deliberately NOT here: they do not kill a thesis (대표님 A — 무효화선이 진짜
# 손절선). While NONE of these fire, the thesis is structurally alive and a SOFT time/regime exit is
# incoherent (scan would re-enter the same setup — live: SOFT-exit→same-side re-entry 36 vs HARD 6).
_THESIS_DEATH_SITUATIONS = frozenset(
    {
        Situation.LIQUIDATION_IMMINENT,
        Situation.EXCHANGE_DEGRADED_WITH_POSITION,
        Situation.KILL_EXIT_REQUIRED,
        Situation.STRUCTURAL_INVALIDATION,
        Situation.THESIS_DISQUALIFIER_FIRED,
        Situation.REVERSAL_EVIDENCE,
    }
)
# The hold floor for a thesis-alive but LOSING runner: hold past the time/regime exit down to the
# structural invalidation, which for a 1R-sized position is ≈ −1R (the mechanical stop lives there
# too). Bounded by ManageHoldContext to [-1, 0]; −1.0 = "the invalidation line is the stop" (대표님 A).
# Beyond it the mechanical resting SL / decisive invalidation exits (separate lanes, unchanged).
_THESIS_ALIVE_HOLD_FLOOR_R = -1.0

# B1 끝물 배제집합 (2-lens review): the P3 caution/adverse situations a pyramid must NOT be assembled
# beside. All are P3 — so the ≤P2 ``blocking_fact_present`` gate does NOT catch them — yet each can
# soften to a benign TIGHTEN_STOP elect (EXHAUSTION_GIVEBACK/PROFIT_BARRIER_REJECTION are P3 TIGHTEN/
# PARTIAL; REGIME_TRANSITION/EVENT_WINDOW_APPROACHING soften PARTIAL→TIGHTEN under conviction; TIME_
# BUDGET_EXHAUSTED softens FULL_EXIT→TIGHTEN on favorable_r>0 alone), so a firing one would let the
# augmentation lane add a pyramid into an exhausting / reversing / regime-shifting / time-spent /
# event-approaching context (대표님 실패① 끝물 불타기). SIGNAL_DECAY/REVERSAL_EVIDENCE are deliberately
# EXCLUDED (quant REFUTE): SIGNAL_DECAY elects PARTIAL_EXIT (rank 3 < TIGHTEN 6) so the benign gate
# skips the pyramid; REVERSAL_EVIDENCE is P2 so blocking_fact_present already blocks add production.
#
# M2-3 (2026-09-03) — the set is a RISK-INCREASE block set, not a "P3 caution" set. That is why
# INVALIDATION_ZONE_APPROACHED joins it despite being P4/HOLD: price sitting inside the thesis's own
# invalidation judgment zone is the single worst moment to ENLARGE, and its P4 rank means neither the
# <=P2 production gate nor the benign-elect gate (a P4 HOLD *is* the benign elect) can catch it. The
# gap was named by the fact's own policy row (``priority.py`` — "The consumer this fact actually lacks
# is a risk-INCREASE block, not a reduce"), which deliberately left the fix to this file's owner.
#
# SCOPE — this blocks the two DISCRETIONARY families only: PYRAMID (the flag is threaded into
# ``adds._classify_add_facts``, which gates the pyramid trigger and leaves LADDER untouched) and
# SECONDARY (the ``secondary_attempted`` guard below). The PLANNED LADDER rung is deliberately NOT
# blocked: a declared ladder BUYS exactly this pullback, its rung is a pre-approved split of one
# scenario's risk (not a new unit), and blocking it would re-open the very contradiction
# ``priority.py`` refuses — a tick that both sells and buys the same coordinate. Repro of the case
# that must stay green: ``test_ladder_fires_end_to_end.py::
# test_invalidation_judgment_zone_can_hold_and_still_assemble_confirmed_second_entry``.
_PYRAMID_BLOCK_SITUATIONS = frozenset(
    {
        Situation.EXHAUSTION_GIVEBACK,
        Situation.PROFIT_BARRIER_REJECTION,
        Situation.REGIME_TRANSITION,
        Situation.TIME_BUDGET_EXHAUSTED,
        Situation.EVENT_WINDOW_APPROACHING,
        Situation.INVALIDATION_ZONE_APPROACHED,
    }
)


def _thesis_alive(firing_situations: frozenset[Situation]) -> bool:
    """True when no thesis-death / hard-safety fact is firing → the thesis is structurally alive."""
    return not (firing_situations & _THESIS_DEATH_SITUATIONS)


@dataclass(frozen=True)
class ManageHoldContext:
    """Injection seam for external (index/news/macro) context into the trail-and-hold decision
    (대표님 2026-07-20: '포지션 보유 중 지수/뉴스가 유리하고 수익권이면 타임청산 전에 좀 더 홀드').

    Consumed at exactly ONE point — :func:`_time_axis_hold_permitted`, the profit gate that decides
    whether a LATCHING time-axis flatten (SCENARIO_EXPIRED / TIME_BUDGET_EXHAUSTED) converts to a
    trail-and-hold. Default (no context, or ``favor_extends_hold=False``) == the pure profit gate: only
    a still-winning runner (``favorable_r > 0``) trail-holds. A future slice that wires a real external
    favorable read (index tailwind / bullish news oriented to the position side) sets
    ``favor_extends_hold=True`` to ALSO permit holding a runner whose ``favorable_r`` sits at/below the
    profit line past its clock. Nothing else reads this today; the app layer injects it (or leaves it
    ``None``), so the pure resolver stays context-free until the consumer slice lands.

    B4 CONSUMER (2026-07-21 — the reserved contract is now OWNED): the macro consumer (run_manage_tick
    ``macro_context``) sets ``favor_extends_hold=True`` when the US-macro read (observe/risk_score) is
    FAVORABLE to the position side, and supplies the ``hold_floor_r`` magnitude bound (대표님: '외부
    컨텍스트가 얼마나 더 태울지 조절') from ``RiskScoreConfig.hold_floor_r``. The extension is BOUNDED:
    a macro-favorable runner may hold past its time-stop only down to ``hold_floor_r`` (an at/below-
    breakeven R in [-1, 0]), NEVER an unbounded negative — a deep loser is still flattened. With no
    context (``None``) or an adverse/neutral read the caller passes ``None``/``favor_extends_hold=False``,
    so behavior is byte-identical to the pure profit gate (미장 부재/불리 = 연장 없음 = 상대적 단축).
    ``hold_floor_r`` defaults to 0.0 so a bare ``ManageHoldContext(favor_extends_hold=True)`` (a direct
    seam test) permits holding only down to exactly breakeven — no unbounded negative even by default."""

    favor_extends_hold: bool = False
    hold_floor_r: float = 0.0

    def __post_init__(self) -> None:
        fl = self.hold_floor_r
        if isinstance(fl, bool) or not isinstance(fl, (int, float)) or not math.isfinite(fl):
            raise ValueError("hold_floor_r must be finite")
        if not -1.0 <= float(fl) <= 0.0:
            # An at/below-breakeven floor only: > 0 would be a no-op (fav>0 already holds) and
            # < -1 would hold a full-R loser past its time-stop (the defect the contract bans).
            raise ValueError("hold_floor_r must be in [-1, 0]")


def _time_axis_hold_permitted(
    favorable_r: Optional[float], hold_context: Optional["ManageHoldContext"]
) -> bool:
    """Whether a time-axis flatten (SCENARIO_EXPIRED / TIME_BUDGET_EXHAUSTED) may trail-and-hold.

    Pure profit gate by default: a still-winning runner (finite ``favorable_r > 0``) holds; a losing
    or unevaluable (``None``/non-finite) one does NOT — it keeps the conservative FULL_EXIT base. The
    ManageHoldContext seam may extend the hold past the profit line when an external index/news read is
    favorable, but NEVER on a missing denominator (``favorable_r`` None) and NEVER below the BOUNDED
    ``hold_floor_r`` (B4 magnitude bound): holding on an unevaluable R is a blind spot, and holding a
    position that has lost more than the floor is the unbounded-negative defect the contract bans. This
    is the single consumption point of the seam (대표님 2026-07-20/21)."""
    fav = _finite(favorable_r)
    if fav is not None and fav > 0:
        return True
    if hold_context is not None and hold_context.favor_extends_hold:
        return fav is not None and fav >= hold_context.hold_floor_r
    return False


def _flow_extended_hold_context(
    hold_context: Optional["ManageHoldContext"],
    signal_flow_excess: Optional[SignalFlowExcess],
) -> Optional["ManageHoldContext"]:
    """S8 3rd grant axis folded INTO the single hold gate — never around it (3채널 검수 S1).

    The strategy layer re-firing this side above its measured base rate extends the hold EXACTLY like
    the macro/thesis-alive grants do: as ``favor_extends_hold`` evaluated by
    :func:`_time_axis_hold_permitted`, so both of that gate's bans stay binding for every axis —
    NEVER on a missing denominator (``favorable_r`` None) and NEVER below the bounded
    ``hold_floor_r``. The floor is the effective context's own (0.0 = breakeven when nothing supplied
    one) — a deeper flow-specific floor is an UNCONFIRMED prior, so it stays census-pending, the
    same discipline as z_ref: today the axis widens the strict ``fav > 0`` profit gate only to
    ``fav >= floor``, and a future measured floor activates through this same seam without a wiring
    change. A context that already extends is returned untouched (deepest floor wins upstream).
    """
    if signal_flow_excess is None or signal_flow_excess.same_excess is not True:
        return hold_context
    if hold_context is not None and hold_context.favor_extends_hold:
        return hold_context
    return ManageHoldContext(
        favor_extends_hold=True,
        hold_floor_r=0.0 if hold_context is None else hold_context.hold_floor_r,
    )


def _degree_judgment(
    outlook: Optional["PositionOutlook"], conviction_permits: bool
) -> tuple[Optional[float], bool]:
    """S10 (§6.4): the single derivation of the manage degree + the alternate permit.

    A COMPOSED outlook judges: ``conformance >= 0.0`` REUSES the replaced boolean's cut
    (``is_alive`` = delta >= 0) — same neutral line, but a DIFFERENT statistic (quant A, 정직
    표기): conformance is a 7-axis narrative with its own support and bias (thesis-axis saturation,
    measured-0 quadrants), so the alternate rate WILL shift; the 0.0 cut stays an UNMEASURED
    threshold until the S9 journal cohort sizes P(conformance >= 0) and its disagreement rate with
    the old gate (0-A — 측정 후 확정 대상). The degree scalar feeds the P3 fraction and the P5
    favorability blend; a RISK-INCREASING alternate additionally keeps live conviction
    (``risk_increase_conviction_permits`` — the resolver's structural route key). A charter-less or
    no-evidence tick returns ``(None, conviction_permits)`` — byte-identical fallback where no
    picture exists.
    """
    composed = outlook is not None and outlook.reason == "composed"
    if not composed:
        return None, conviction_permits
    return outlook.conformance, outlook.conformance >= 0.0


def _flow_alignment(
    signal_flow_excess: Optional[SignalFlowExcess],
) -> Optional[float]:
    """Present-only: BOTH directions measured, or no factor at all (검수 S2).

    A half-measured pair must not enter the weighted mean — coercing a ``None`` verdict to "no flow
    on that side" turns missingness into a directional add signal, the exact contract the module
    bans (결측=판정 없음). Every other consumer (flow classifiers, hold grant) already keys on
    ``is True``; this keeps the favorability factor at the same discipline.
    """
    if signal_flow_excess is None:
        return None
    same = signal_flow_excess.same_excess
    opposite = signal_flow_excess.opposite_excess
    if same is None or opposite is None:
        return None
    return (1.0 if same else 0.0) - (1.0 if opposite else 0.0)


@dataclass(frozen=True)
class ManageJournalEntry:
    """One structured journal line for a manage decision (HOLD / deferred ADD included).

    Every tick emits exactly one so the closed loop is observable end-to-end: a HOLD carries
    ``reason == "hold"``, a deferred ADD ``reason == "add_lane_deferred_42i:<cause>"``, and a
    risk-reducing directive its assembler reason (``accepted`` / ``no_stop_source`` / ...).
    """

    position_id: str
    decision_id: str
    situation: str
    action: str
    route: str
    reason: str

    def __post_init__(self) -> None:
        for name in ("position_id", "decision_id", "situation", "action", "route", "reason"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")


@dataclass(frozen=True)
class ManageTickPlan:
    """The frozen plan the app-layer manage tick executes for one position on one tick.

    ``directive`` is the assembled risk-reducing directive (flatten / reduce / tighten / rearm)
    or ``None`` — for a HOLD, a deferred ADD, or a soft (CAS/routing) builder that abstained
    (``reason`` then carries WHY, e.g. ``stale_version`` / ``no_stop_source``). The 42c/42f
    resolver already guarantees exactly one decision per position per tick, so a plan is a
    single-position unit and ``position_id`` names it.

    ``add_intent`` (42i-f) is the assembled quantity-free :class:`ManageIntent` when a RISK_INCREASE
    (ADD_PARTIAL) decision resolved AND a cell_key + planned add leg + add-band geometry were all
    present; ``None`` otherwise. It is the 06 re-approval input the 42i-g execution slice submits — a
    ``directive`` and an ``add_intent`` are mutually exclusive (an ADD produces no protective
    directive, a risk-reducing action produces no intent). ``add_lane_deferred`` stays True only when
    an ADD route resolved but the intent could NOT be assembled.

    ``cancel_resting`` (42j-b) is the assembled :class:`CancelRestingDirective` COMPANION — a durable
    planned-rung retirement produced beside the elected exit when SCALE_IN_INVALIDATED fired
    (suppressed) and the position is NOT being fully flattened (a full flatten reaps the rung, so no
    companion there). It is mutually exclusive with ``add_intent`` (a compromised thesis blocks any
    add) but CAN co-exist with a risk-reducing ``directive`` (the elected partial/rearm), which the
    app executes first.
    """

    position_id: str
    decision: ManageDecision
    directive: Optional[ManageProtectiveDirective]
    reason: str
    add_lane_deferred: bool
    journal_entries: Tuple[ManageJournalEntry, ...]
    # Original lattice action when PLAYBOOK_ONLY demotes a discretionary decision to HOLD.
    # None for every unsuppressed plan; this is attribution only and never an execution route.
    suppressed_action: Optional[ManageAction] = None
    add_intent: Optional[ManageIntent] = None
    cancel_resting: Optional[CancelRestingDirective] = None
    # M10: the reduced lifecycle ``before -> after`` + ``transition_reason`` for this tick. The app
    # layer persists it (with the pending provenance it supplied) on the durable decision record, so a
    # restart's ``prior`` has a durable source and "why was this tick EXIT_PENDING / SEED" is
    # answerable. ``None`` only for a plan built without the lifecycle seam (a direct fixture).
    lifecycle_transition: Optional[LifecycleTransition] = None
    # S3: the barrier-bank suppression audit trail (``"<character>|<predicts>|<approaching>|
    # <barrier_id>"``) when the H1 approach judgment withheld the PROFIT_BARRIER_REJECTION bank this
    # tick; ``None`` otherwise. The app journals it as a sparse decision key — without it the
    # suppressed cohort (설계 §9의 검증 코호트) would leave no durable trace at all (3채널 REFUTE 합류
    # finding: sensor-off).
    barrier_bank_suppressed: Optional[str] = None
    # S9 (계측 전용): this tick's composed PositionOutlook — journalled (3 sparse keys) and
    # trough-folded by the app, read by NOTHING until S10. ``None`` when the position carries no
    # charter (conformance is defined against it — ②가 ③의 선행조건, §6.2).
    outlook: Optional[PositionOutlook] = None
    # P2-D0/DC1: the complete fact lattice and exact three-state flow evaluations used by this plan.
    # Additive defaults preserve direct fixtures and old callers; production always supplies both.
    firing_facts: Tuple[SituationFact, ...] = ()
    flow_factor_evaluations: Tuple[FlowFactorEvaluation, ...] = ()
    producer_evaluations: Tuple[ProducerEvaluationBatchV1, ...] = ()
    resolver_replay_inputs: Optional[ResolverReplayInputsV1] = None
    semantic_replay_input_json: Optional[str] = None
    semantic_replay_code_digest: Optional[str] = None
    semantic_replay_overlay_kind: str = "none"
    semantic_replay_overlay_input_json: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.decision, ManageDecision):
            raise ValueError("decision must be a ManageDecision")
        if not self.journal_entries:
            raise ValueError("a manage tick plan must carry at least one journal entry")
        if self.suppressed_action is not None:
            if not isinstance(self.suppressed_action, ManageAction):
                raise ValueError("suppressed_action must be a ManageAction or None")
            if self.suppressed_action is ManageAction.HOLD:
                raise ValueError("suppressed_action must name the original non-HOLD action")
            if self.decision.action is not ManageAction.HOLD:
                raise ValueError("a suppressed action requires a final HOLD decision")
            expected = f"{REASON_MANUAL_ONLY_SUPPRESSED}:{self.suppressed_action.value}"
            if self.reason != expected:
                raise ValueError("suppressed_action and reason must describe the same action")
        if not all(isinstance(fact, SituationFact) for fact in self.firing_facts):
            raise ValueError("firing_facts must contain SituationFact values")
        if not all(
            isinstance(item, FlowFactorEvaluation)
            for item in self.flow_factor_evaluations
        ):
            raise ValueError(
                "flow_factor_evaluations must contain FlowFactorEvaluation values"
            )
        if not all(
            isinstance(item, ProducerEvaluationBatchV1)
            for item in self.producer_evaluations
        ):
            raise ValueError(
                "producer_evaluations must contain ProducerEvaluationBatchV1 values"
            )
        if self.resolver_replay_inputs is not None and not isinstance(
            self.resolver_replay_inputs, ResolverReplayInputsV1
        ):
            raise ValueError("resolver_replay_inputs must be ResolverReplayInputsV1 or None")
        if (self.semantic_replay_input_json is None) != (
            self.semantic_replay_code_digest is None
        ):
            raise ValueError("semantic replay input and code digest must be paired")
        if self.semantic_replay_overlay_kind not in {"none", "playbook", "llm_clamp"}:
            raise ValueError("unsupported semantic replay overlay kind")
        if self.semantic_replay_overlay_kind == "none":
            if self.semantic_replay_overlay_input_json is not None:
                raise ValueError("none overlay cannot carry replay input")
        elif self.semantic_replay_overlay_input_json is None:
            raise ValueError("semantic replay overlay input is required")
        if self.directive is not None and self.add_intent is not None:
            # AUGMENTATION exception (42i-g): a Turtle tighten+add tick carries BOTH a protective
            # TIGHTEN and an ADD intent (raise stop + grow on one tick). Every OTHER directive
            # (flatten / reduce / rearm / protect-or-exit) is a risk REDUCE that never co-fires with
            # an ADD (the augmentation gate only assembles on a HOLD / TIGHTEN elect), so a non-tighten
            # directive beside an add intent is a wiring defect — fail closed.
            if not isinstance(self.directive, TightenDirective):
                raise ValueError(
                    "an add intent may accompany a TIGHTEN directive only (augmentation lane)"
                )
        if self.cancel_resting is not None:
            if not isinstance(self.cancel_resting, CancelRestingDirective):
                raise ValueError("cancel_resting must be a CancelRestingDirective")
            if self.add_intent is not None:
                # A retired rung (thesis invalidated) can never co-fire with an ADD (the <=P2 gate
                # blocks add production when a trigger fact fired) — fail closed on the impossible pair.
                raise ValueError(
                    "cancel_resting (thesis invalidated) cannot accompany an add intent"
                )


def _validate_closed_bars(candles: Sequence[CandleBar], observed_at: datetime) -> None:
    """Fail closed if the caller passed an unclosed bar (42e closed-bar contract).

    The service does not slice the series (the caller owns the coherent watermark); it only
    verifies the last bar has closed at or before the frame's observation instant, so a partial
    (repainting) bar can never reach the payoff/trail math downstream (a lookahead-class error).
    """
    if not candles:
        return
    last = candles[-1]
    if last.close_time > observed_at:
        raise ValueError(
            "candles must be sliced to closed bars: last close_time follows the frame "
            "observation instant"
        )


def _regime_alignment(
    current_regime: Optional[MarketRegime], thesis_momentum: Optional[float]
) -> Optional[float]:
    """Map the live regime to a THESIS-ALIGNED ADD trend-context score ∈ {-1, 0, +1}, or None.

    The regime axis (ADX+Hurst, observe/conditions.py) measures whether the market is TRENDING, not
    its DIRECTION — so a bare TREND cannot tell whether the trend helps or hurts THIS position
    (grok+quant S3). The continuation boost is therefore GATED on the side-normalized
    ``thesis_momentum`` (soft_facts: +1 = strong thesis-aligned momentum, -1 = against): a TREND is
    favorable (+1) ONLY when momentum still runs in the thesis direction (``> 0``); a trend whose
    momentum has turned against the position — or whose direction is unknown (momentum missing) —
    earns NO boost (0), never the unconditional +1 a counter-trend position used to receive (역행이면
    부스트 없음). TRANSITION (the trend breaking down / rotating) stays adverse (-1); RANGE
    neutral-present (0); UNKNOWN / absent -> None (dropped from the composite, not fabricated). This is
    a soft continuation-context read layered on top of the already thesis-relative conviction (double
    alignment), never a direction veto (risk_score docstring: coin setup is primary).
    """
    if current_regime is MarketRegime.TREND:
        momentum = _finite(thesis_momentum)
        if momentum is not None and momentum > 0:
            return 1.0  # trending AND momentum still thesis-aligned -> continuation favor
        return 0.0  # trending but momentum against / flat / unknown -> no unearned boost
    if current_regime is MarketRegime.TRANSITION:
        return -1.0
    if current_regime is MarketRegime.RANGE:
        return 0.0
    return None  # UNKNOWN / None -> unevaluable


def run_manage_tick(
    frame: ManageFrame,
    *,
    candles: Sequence[CandleBar],
    level_book: LevelBook,
    conviction: Conviction,
    config: PayoffConfig,
    now: datetime,
    directive_ttl_sec: float,
    favorable_r: Optional[float] = None,
    max_favorable_r: Optional[float] = None,
    momentum_value: Optional[float] = None,
    structure_value: Optional[float] = None,
    current_regime: Optional[MarketRegime] = None,
    birth_regime: Optional[MarketRegime] = None,
    bars_held: Optional[int] = None,
    soft_config: Optional[SoftFactConfig] = None,
    declared_disqualifiers: Tuple[str, ...] = (),
    funding_rate: Optional[float] = None,
    long_short_ratio: Optional[float] = None,
    crowd_divergence_z: Optional[float] = None,
    # 2026-09-05: the symbol's own HTF structural directions (``observe/market_view.
    # structure_direction`` over the frame's H1 / H4 trend facts — "up" / "down" / None). Consumed by
    # the HTF-structure-flipped thesis disqualifiers (A5 / A6 / BM1 declared labels). None = the family
    # stays UNEVALUABLE = byte-identical to the pre-slice tick.
    h1_structure: Optional[str] = None,
    h4_structure: Optional[str] = None,
    # ``|EMA20-EMA50| / ATR14(1h)`` at the frame — the A5-label separation floor input. None = that
    # label stays UNEVALUABLE.
    h1_separation_atr: Optional[float] = None,
    disqualifier_config: Optional[DisqualifierConfig] = None,
    htf_candles: Sequence[CandleBar] = (),
    flow_reads: Optional[FlowReads] = None,
    reversal_config: Optional[ReversalConfig] = None,
    adverse_flow_config: Optional[AdverseFlowConfig] = None,
    has_unknown_orders: bool,
    lifecycle_pending: Optional[LifecyclePendingFacts] = None,
    planned_add_leg: Optional[PlannedAddLeg] = None,
    cell_key: Optional[CellKey] = None,
    add_config: Optional[AddConfig] = None,
    hold_context: Optional[ManageHoldContext] = None,
    macro_context: Optional[MarketContext] = None,
    risk_score_config: Optional[RiskScoreConfig] = None,
    signal_exit_config: Optional[SignalExitConfig] = None,
    profit_barrier_config: Optional[ProfitBarrierConfig] = None,
    # P2-M6 ①② — the fresh-scenario reads for this position's symbol (app assembles them from the
    # SAME active-scenario map the manage tick already reads), the cluster map the relation
    # resolver needs, and the durable consumed-rung set. All default to empty, so a caller that
    # supplies none is byte-identical to the pre-M6 tick (every secondary read abstains).
    secondary_reads: Sequence[FreshScenarioRead] = (),
    correlation_clusters: Optional[Mapping[str, str]] = None,
    consumed_secondary_ids: frozenset = frozenset(),
    # ADD-1 S1 — the app's per-(position, frame) SECONDARY add latch (the app owns the in-process
    # state; this pure tick only consumes the verdict). ``True`` refuses the PERMISSION while leaving
    # the support fact intact, so one observation window can issue at most one secondary unit.
    # Defaults False = byte-identical to a caller that does not latch.
    secondary_add_latched: bool = False,
    # S8: the S7 arrival plane judged against its own measured base rate (signal_flow.flow_excess —
    # parameter-free excess; the z-score form stays census-pending by §5.3's own contract). None =
    # unmeasurable = every consumer keeps its pre-S8 shape (결측=발화 없음).
    signal_flow_excess: Optional[SignalFlowExcess] = None,
    outlook_prior_revision: Optional[int] = None,
    # Replay Lab 채점 seam (11_replay A4-b): 이 틱을 어떤 관리 권한으로 판정하는가.
    # ``LATTICE``(기본 · 라이브 유일값) = 이 인자가 없던 때와 바이트 동일. ``PLAYBOOK_ONLY`` =
    # 선언 좌표·선언 매뉴얼만 집행하고 격자의 재량 액션은 기록만 한다(아래 억제 seam).
    manage_mode: ManageMode = ManageMode.LATTICE,
    # Build/bootstrap identity is injected by the application.  The pure reducer never reads source
    # files or imports modules in order to discover its own version.
    semantic_replay_code_digest: Optional[str] = None,
) -> ManageTickPlan:
    """Compose one position's management decision + downstream directive for this tick (pure).

    Flow: classify the hard facts AND the soft facts (42i-d), concatenate them, reduce the lifecycle
    from the frame-derivable inputs, resolve the single action, stamp the geometry the selected
    action needs (TP1 scale-out fraction for a partial; a protective stop for a profit-protect
    TIGHTEN — the entry-price breakeven for BREAKEVEN_EARNED, the structure-anchored trail otherwise),
    then assemble the typed downstream directive on the decision's route. A HOLD, a deferred ADD, or
    a TIGHTEN with no improvable stop candidate produces no directive but always a journal line.
    Raises ``ValueError`` on an unclosed bar or an unexpected risk-reducing action (fail-closed).

    ``macro_context`` (B4, optional) is the symbol-agnostic O6 US-macro read. When present it (a)
    lets classify_soft emit the MACRO_FAVORABLE_HOLD observability fact and (b) — for a side ALIGNED
    with a favorable macro read — extends the trail-and-hold seam past the profit line down to the
    ``risk_score_config.hold_floor_r`` bound. Absent (None, every current caller) OR adverse/neutral =
    byte-identical to the pre-B4 pure profit gate (미장 부재/불리 = 발화 없음, 연장 없음). Both derive
    from the SAME resolved RiskScoreConfig, so the fact and the seam can never disagree.

    The soft inputs are the already-computed 42i-a R/MFE reads (``favorable_r`` / ``max_favorable_r``)
    and 42i-c group evidence (``momentum_value`` / ``structure_value`` — the SAME evidence the caller
    feeds the conviction synthesizer, never recomputed here) plus the regime pair and the survived
    ``bars_held``. All default to ``None`` so a caller with no soft data (an existing hard-fact-only
    caller) keeps the pre-42i-d behavior: every soft fact abstains and only the hard subset resolves.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if not isinstance(conviction, Conviction):
        raise ValueError("conviction must be a Conviction")
    if not isinstance(config, PayoffConfig):
        raise ValueError("config must be a PayoffConfig")
    if not isinstance(level_book, LevelBook):
        raise ValueError("level_book must be a LevelBook")
    if not isinstance(manage_mode, ManageMode):
        # 문자열 ``"playbook_only"`` 는 ``is`` 비교에서 조용히 LATTICE 로 떨어진다(=억제 없는 채점).
        # 조용한 강등 대신 크게 실패한다.
        raise ValueError("manage_mode must be a ManageMode")
    _validate_closed_bars(candles, frame.observed_at)
    # 42i-h: the REVERSAL detector reads the LAST htf bar as the reversal trigger, so an unclosed
    # (repainting) HTF bar would be a lookahead-class error — fail closed on it too (same 42e contract).
    _validate_closed_bars(htf_candles, frame.observed_at)

    # Resolve every optional input before capturing the replay packet.  Persisting ``None`` and
    # replaying through whatever defaults happen to exist in a future binary would silently change
    # the decision.  The exact same resolved objects are consumed below and serialized here.
    resolved_soft_config = soft_config or SoftFactConfig()
    resolved_add_config = add_config or AddConfig()
    resolved_risk_config = risk_score_config or RiskScoreConfig()
    resolved_signal_exit_config = signal_exit_config or SignalExitConfig()
    resolved_disqualifier_config = disqualifier_config or DisqualifierConfig()
    resolved_flow_reads = flow_reads or FlowReads()
    resolved_reversal_config = reversal_config or ReversalConfig()
    resolved_adverse_flow_config = adverse_flow_config or AdverseFlowConfig()
    resolved_barrier_config = profit_barrier_config or ProfitBarrierConfig()
    pending = lifecycle_pending if lifecycle_pending is not None else LifecyclePendingFacts()
    resolved_correlation_clusters = correlation_clusters if correlation_clusters is not None else {}

    semantic_replay_input_json = (
        None
        if semantic_replay_code_digest is None
        else replay_payload_json({
            "frame": frame,
            "candles": tuple(candles),
            "level_book": level_book,
            "conviction": conviction,
            "config": config,
            "now": now,
            "directive_ttl_sec": directive_ttl_sec,
            "favorable_r": favorable_r,
            "max_favorable_r": max_favorable_r,
            "momentum_value": momentum_value,
            "structure_value": structure_value,
            "current_regime": current_regime,
            "birth_regime": birth_regime,
            "bars_held": bars_held,
            "soft_config": resolved_soft_config,
            "declared_disqualifiers": declared_disqualifiers,
            "funding_rate": funding_rate,
            "long_short_ratio": long_short_ratio,
            "crowd_divergence_z": crowd_divergence_z,
            "h1_structure": h1_structure,
            "h4_structure": h4_structure,
            "h1_separation_atr": h1_separation_atr,
            "disqualifier_config": resolved_disqualifier_config,
            "htf_candles": tuple(htf_candles),
            "flow_reads": resolved_flow_reads,
            "reversal_config": resolved_reversal_config,
            "adverse_flow_config": resolved_adverse_flow_config,
            "has_unknown_orders": has_unknown_orders,
            "lifecycle_pending": pending,
            "planned_add_leg": planned_add_leg,
            "cell_key": cell_key,
            "add_config": resolved_add_config,
            "hold_context": hold_context,
            "macro_context": macro_context,
            "risk_score_config": resolved_risk_config,
            "signal_exit_config": resolved_signal_exit_config,
            "profit_barrier_config": resolved_barrier_config,
            "secondary_reads": tuple(secondary_reads),
            "correlation_clusters": resolved_correlation_clusters,
            "consumed_secondary_ids": consumed_secondary_ids,
            "secondary_add_latched": secondary_add_latched,
            "signal_flow_excess": signal_flow_excess,
            "outlook_prior_revision": outlook_prior_revision,
            # 채점 모드는 이 틱의 최종 액션을 바꾸는 입력이므로 패킷 안에 있어야 한다 —
            # 없으면 의미 리플레이가 매뉴얼-only 틱을 격자 모드로 재실행해 DIVERGED 로 오판한다.
            "manage_mode": manage_mode,
        })
    )

    position = frame.position
    charter = position.charter
    if charter is not None and charter.tp1_target is not None:
        # The birth payoff is authoritative even if the active scenario has since changed.
        policy = position.exit_policy
        policy = (
            ExitPolicy(charter.thesis_kind, charter.exit_style, 1.0 - charter.tp1_target.exit_frac)
            if policy is None else replace(policy, runner_fraction=1.0 - charter.tp1_target.exit_frac)
        )
        position = replace(position, exit_policy=replace(
            policy, structural_ceiling=charter.tp1_target.band,
        ))
        frame = replace(frame, position=position)
    # Concatenate the hard subset with the 42i-d soft facts (disjoint situation namespaces, so no
    # duplicate-situation conflict). classify_hard emits its NO_MATERIAL_CHANGE fallback ONLY when
    # no hard fact fired; when a soft fact then fires, "no material change" is no longer true, so the
    # fallback is dropped — otherwise it would tie a P4-HOLD soft fact (TREND_ALIVE / HEALTHY_PULLBACK)
    # and win the alphabetical tiebreak, mislabeling the journal as an empty tick. With no soft data
    # supplied, classify_soft returns () and the tuple is byte-identical to the pre-42i-d hard path.
    hard_evaluation = evaluate_hard_situations(frame)
    hard_facts = hard_evaluation.facts
    # S2 (2026-07-27) PER-POSITION PAYOFF-CORE THRESHOLDS — resolved ONCE here and injected, the same
    # "classified once, injected" discipline the lifecycle itself follows (Goal §5). The charter is the
    # book's thresholds re-expressed in the units of the geometry THIS position was born with; a
    # position without one (legacy row / no declared thesis / uncomputable birth ATR) resolves to the
    # book constants, so that path is byte-identical to the pre-S2 tick.
    #
    # WHY HERE AND NOT AT EACH CONSUMER: the reducer's alive test (``giveback <= cap``) and the soft
    # fact's exhaustion test (``giveback > cap``) are exact complements, and the giveback cap is now a
    # function of the achieved peak (the profit-milestone ladder), so two independent resolutions could
    # disagree at the boundary and produce a tick that is simultaneously TREND_ALIVE and exhausted. One
    # resolution, two consumers. (The consumers that own their own threshold end-to-end — the trail's
    # proof bar, the BE bar count, the signal-exit and pyramid proof gates — read the charter off the
    # frame themselves; there is no second reader to keep in step there.)
    charter = position.charter
    tick_proof_r = effective_proof_r(charter, config.min_proven_r)
    # B6 F-1: the TRAIL's own (lower) bar, resolved through the SAME function+book value the trail
    # itself reads (``payoff.noise_floored_stop_outcome`` -> ``effective_proof_r(charter,
    # config.trail_proof_r)``). It feeds the add cushion cap below so an ADD can never dilute the peak
    # back under the bar the runner stop is ALREADY armed on — resolving it from a second source here
    # would fork the constant M1-1 deliberately split.
    tick_trail_proof_r = effective_proof_r(charter, config.trail_proof_r)
    tick_giveback_cap_r = effective_giveback_cap_r(
        charter,
        _DEFAULT_GIVEBACK_CAP,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
    )
    # B4 macro read SSOT: resolve the RiskScoreConfig ONCE and use the SAME instance for BOTH the
    # observability fact (classify_soft_situations) and the trail-and-hold seam derivation below, so
    # the two can never diverge on a different weight/floor config (§3-J dualization guard).
    soft_evaluation = evaluate_soft_situations(
        frame,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        momentum_value=momentum_value,
        structure_value=structure_value,
        current_regime=current_regime,
        birth_regime=birth_regime,
        config=resolved_soft_config,
        # F10: the SAME PayoffConfig the BE stop producer uses below, so "already at breakeven"
        # and "move the stop to breakeven" read ONE net-BE line (payoff.net_breakeven_price).
        payoff_config=config,
        macro_context=macro_context,
        risk_score_config=resolved_risk_config,
        # S2: the position's own payoff-core thresholds (see the resolution block above).
        proof_r=tick_proof_r,
        giveback_cap_r=tick_giveback_cap_r,
    )
    # S4 (2026-07-22): signal-driven scale-out. Compute signal_health ONCE from the birth ExitPolicy
    # + the SAME momentum/structure evidence and mark the soft facts read (no second, drifting
    # computation), then emit SIGNAL_DECAY when a WINNER's declared signal has decayed enough to
    # ratchet the position down toward its runner. ``signal_health`` is called ONLY when an exit_policy
    # is declared (contract 2 — the calculator raises on a None policy); an undeclared scenario leaves
    # health None -> classify_signal_exit returns () and the tick is byte-identical. The elected exit
    # fraction is recomputed from THIS SAME ``signal_health_value`` in the geometry lane below.
    exit_policy = position.exit_policy
    signal_health_value = (
        signal_health(
            exit_policy,
            momentum_value=momentum_value,
            structure_value=structure_value,
            mark_price=frame.mark_price,
            entry_price=position.entry_price,
            side=position.side,
        )
        if exit_policy is not None
        else None
    )
    signal_evaluation = evaluate_signal_exit(
        frame,
        health=signal_health_value,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        config=resolved_signal_exit_config,
    )
    signal_exit_facts = signal_evaluation.facts
    # 42i-e: the scenario's declared thesis disqualifiers -> 0-or-1 P1 THESIS_DISQUALIFIER_FIRED
    # (a hard invalidation the resolver maps to FULL_EXIT, un-overridable by conviction). An empty
    # ``declared_disqualifiers`` (an existing caller) yields () so the pre-42i-e path is unchanged.
    disqualifier_evaluation = evaluate_disqualifier_situations(
        frame,
        declared_disqualifiers,
        current_regime=current_regime,
        birth_regime=birth_regime,
        funding_rate=funding_rate,
        long_short_ratio=long_short_ratio,
        crowd_divergence_z=crowd_divergence_z,
        bars_held=bars_held,
        config=resolved_disqualifier_config,
        h1_structure=h1_structure,
        h4_structure=h4_structure,
        h1_separation_atr=h1_separation_atr,
    )
    disqualifier_facts = disqualifier_evaluation.facts
    # 42i-h: the two P2 forced-reduce detector facts (ADVERSE_LIQUIDITY_SHIFT PARTIAL_EXIT /
    # REVERSAL_EVIDENCE EXIT_ONLY). Both read the caller-supplied flow SSOT — LIVE at the app layer:
    # ``app/bootstrap.py:602`` injects the FlowObservationReader over the durable flow-observation
    # history, and each of its five statistics self-gates on its own min-n (a None read = that statistic
    # is thin on this frame, NOT an unwired seam). Live journal 실측 (lead, 2026-07-26): ADVERSE fired
    # 102x, REVERSAL 0x (REVERSAL also needs the HTF pattern + momentum-collapse categories to
    # co-occur). REVERSAL additionally reads the HTF candles and the SAME momentum evidence the soft
    # classifier splits on. An absent flow_reads / empty htf_candles (an offline caller) yields () for
    # both, so a caller that supplies neither is byte-identical to the pre-42i-h path. Classified BEFORE
    # the P5 add-suppression gate so a firing P2 detector blocks an ADD (thesis compromised).
    opposite_flow_excess = (
        signal_flow_excess.opposite_excess if signal_flow_excess is not None else None
    )
    soft_facts = soft_evaluation.facts
    flow_factor_evaluations = evaluate_flow_factors(
        frame, resolved_flow_reads, resolved_adverse_flow_config
    )
    adverse_evaluation = evaluate_adverse_situation(
        frame,
        flow_reads=resolved_flow_reads,
        config=resolved_adverse_flow_config,
        opposite_flow_excess=opposite_flow_excess,
        factor_evaluations=flow_factor_evaluations,
    )
    reversal_category_evaluations = evaluate_reversal_categories(
        frame,
        htf_candles=htf_candles,
        momentum_value=momentum_value,
        flow_reads=resolved_flow_reads,
        reversal_config=resolved_reversal_config,
        flow_config=resolved_adverse_flow_config,
        opposite_flow_excess=opposite_flow_excess,
        factor_evaluations=flow_factor_evaluations,
    )
    reversal_category_batch = build_producer_batch(
        producer_id="manage.reversal_categories",
        producer_version="reversal_categories.v1",
        observed_at=frame.observed_at,
        input_payload={
            "frame_id": frame.frame_id,
            "categories": reversal_category_evaluations,
        },
        rows=tuple(
            (
                f"reversal_category.{item.category_id}",
                None,
                {
                    FactorEvaluationState.FIRED: PredicateState.FIRED,
                    FactorEvaluationState.NOT_FIRED: PredicateState.NOT_FIRED,
                    FactorEvaluationState.UNEVALUABLE: PredicateState.UNEVALUABLE,
                }[item.state],
                f"reversal_category_{item.state.value}",
                item.evidence_refs,
            )
            for item in reversal_category_evaluations
        ),
    )
    adverse_facts = adverse_evaluation.facts
    reversal_evaluation = evaluate_reversal_situation(
        frame,
        htf_candles=htf_candles,
        momentum_value=momentum_value,
        flow_reads=resolved_flow_reads,
        reversal_config=resolved_reversal_config,
        flow_config=resolved_adverse_flow_config,
        opposite_flow_excess=opposite_flow_excess,
        factor_evaluations=flow_factor_evaluations,
        category_evaluations=reversal_category_evaluations,
    )
    reversal_facts = reversal_evaluation.facts
    # S3b (2026-07-25 대표님 goal): a WINNER rejected at its opposing profit barrier (short's support
    # held / long's resistance held on a closed bar) banks profit AT the structure — the 4h-reversal-
    # in-the-making that would otherwise ride back to the stop. P3 PARTIAL_EXIT, symmetric long/short;
    # abstains on a non-winner / unusable book / no major barrier / a decisive break-through.
    # ONE barrier config for BOTH faces of the structure engine (the S3b rejection gate here and the
    # B1 pyramid continuation/room reads below), resolved once: an exit-on-rejection and a
    # pyramid-on-break can never disagree about what "the structure" is. Injected by the composition
    # root (C6 — 다이얼 주입); ``None`` keeps the consumer defaults (byte-identical).
    # S4 (F6 barrier_bank — 설계 §4.2): the bank's winner floor moves into the CHARTER's unit system
    # via the charter resolver (single source — quant REFUTE S2 killed the parallel formula this
    # slice first shipped): a tight-stop birth (kappa_scale 1.6) needs 0.48R before a "winner" banks
    # at structure, a wide structural stop (0.6) already banks at 0.18R — the SAME fraction of each
    # position's own proof bar, preserving the book ratio (0.3 = 0.6 x proof 0.5, F6 "기존 비율을
    # 보존"). charter=None -> byte-identical book floor; the C6 dial keeps scaling. Applied to a
    # REJECTION-face copy only: the shared config object also feeds pyramid_structure_reads below,
    # and leaking a per-position floor into the pyramid face would couple the two faces in a way
    # neither slice designed (quant REFUTE §3-J).
    rejection_face_config = resolved_barrier_config
    charter_floor = effective_barrier_bank_min_favorable_r(
        charter, resolved_barrier_config.min_favorable_r
    )
    if charter_floor != resolved_barrier_config.min_favorable_r:
        rejection_face_config = replace(
            resolved_barrier_config, min_favorable_r=charter_floor
        )
    # S3 (레벨-터치 판단층): the H1 approach-character read judges the barrier touch. 🔴 TF lock —
    # ``htf_candles`` (H1) ONLY, never ``candles`` (M3): the support/resistance study measured 1h/daily
    # discrimination at 69% vs ~31-35% intraday, so an M3-fed organ runs but carries zero information
    # (설계 SSOT §3.4). Pure call on already-closed-bar-validated bars — no I/O, no ports change.
    # Fewer than the fixed recursive-indicator warm-up window (or an offline caller passing none)
    # -> None -> missing, and the barrier
    # fact fires exactly as before S3 (판단 결측은 현행 거동이지 판단이 아니다).
    approach_read = (
        classify_approach_character(htf_candles, position.side)
        if htf_candles
        else None
    )
    # The read splits OBSERVATION (a rejection happened) from JUDGMENT (bank it now?) — 2-lens
    # REFUTE: the trail's structure caution, the pyramid/secondary 끝물 exclusion, and the journal
    # key on the OBSERVATION, so an approach-suppressed bank never relaxes the protective tier or
    # opens a risk-increase gate on the very bar structure rejected price.
    barrier_read = classify_profit_barrier_read(
        frame,
        level_book,
        candles,
        favorable_r=favorable_r,
        config=rejection_face_config,
        approach=approach_read,
    )
    barrier_facts = barrier_read.facts
    # Strategy coordinates begin judgment; they are not direct action triggers. Both facts are P4
    # HOLD observations, so P0/P1 safety and P3 signal/structure exits still win, while a separately
    # confirmed P5 add can use the existing augmentation lane after its fresh 06 approval.
    zone_evaluation = evaluate_judgment_zone_situations(frame)
    zone_facts = zone_evaluation.facts
    # P2-M6 ① SECONDARY support. Elected ONCE here (elect_secondary_read is the election SSOT) and
    # reused below for the add geometry / leg permission, so the fact and its geometry can never
    # disagree about WHICH secondary signal fired (§3-J). SAME relation only — OPPOSITE 는 별도
    # 신규 진입 판단(자동 reverse 는 2026-07-29 기각·철거)이고 CORRELATED 는 06 클러스터 예산
    # (manage/secondary.py). The fact's
    # base action is HOLD, so on its own it changes nothing; it becomes an ADD only when conviction
    # permits the P5 alternate AND the geometry/permission below resolve.
    secondary_read = elect_secondary_read(
        frame,
        secondary_reads,
        correlation_clusters=resolved_correlation_clusters,
        consumed_secondary_ids=consumed_secondary_ids,
    )
    secondary_facts = (
        (secondary_support_fact(frame, secondary_read),)
        if secondary_read is not None
        else ()
    )
    # ``secondary_reads`` is the complete projection of the already-read active-scenario map.
    # Empty therefore means measured absence, not a source failure.  The app never performs a
    # second fallible read for this producer; source failures are owned by the scenario-map plane.
    secondary_evaluation = evaluate_secondary_situations(
        frame,
        reads=secondary_reads,
        correlation_clusters=resolved_correlation_clusters,
        consumed_secondary_ids=consumed_secondary_ids,
    )
    # Thesis-intact gate (grok S1-2, generalized): an add is not even PRODUCED when ANY fact of
    # priority <= P2 (forced-reduce-and-above — a hard fact OR a P1 thesis disqualifier OR any future
    # adverse producer) fired this tick, so an ADD fact never sits beside a compromised thesis in the
    # journal / attribution. Enumerating the whole firing set (not just classify_hard_situations)
    # closes the gap where a THESIS_DISQUALIFIER_FIRED (P1, produced separately) left the add
    # unblocked. P3+ facts (TP1 / exhaustion / hold) do not block production — the lattice ranks them
    # ahead at resolve time. Computed over the ORIGINAL hard facts (before the NO_MATERIAL_CHANGE
    # fallback drop below); NO_MATERIAL_CHANGE is P4 so it never trips the <=P2 test.
    blocking_fact_present = any(
        situation_priority(fact.situation) <= Priority.P2_FORCED_REDUCE
        for fact in (
            *hard_facts,
            *soft_facts,
            *disqualifier_facts,
            *adverse_facts,
            *reversal_facts,
            *zone_facts,
        )
    )
    # P2-M6 ①: a SECONDARY support fact is DROPPED beside a compromised thesis, the same discipline
    # adds.py applies to its P5 producers. The lattice would suppress it anyway (any <=P2 fact
    # out-ranks P5), but dropping it at PRODUCTION keeps a support fact out of the journal/attribution
    # next to a forced exit, and — load-bearing — makes it impossible for the conviction alternate to
    # upgrade to ADD_PARTIAL on a tick whose thesis is already invalidated.
    if blocking_fact_present:
        secondary_read = None
        secondary_facts = ()
        # The raw secondary relation was evaluated above. The producer batch must represent the
        # final fact producer, including the thesis-compromised suppression, rather than preserve a
        # fact that was deliberately removed before the resolver.
        secondary_evaluation = build_producer_batch(
            producer_id="manage.secondary",
            producer_version="secondary.v2",
            observed_at=frame.observed_at,
            input_payload={
                "frame": frame,
                "reads": tuple(secondary_reads),
                "blocked_by_thesis": True,
                "clusters": resolved_correlation_clusters,
                "consumed": consumed_secondary_ids,
            },
            rows=((
                "secondary_signal_supports",
                Situation.SECONDARY_SIGNAL_SUPPORTS,
                PredicateState.NOT_FIRED,
                "blocked_by_compromised_thesis",
                (),
            ),),
        )
    # B1 structure-confirmed pyramid inputs (the OPPOSITE FACE of the S3b barrier fact, same major-VPVR
    # SSOT — barrier_facts.pyramid_structure_reads). ``continuation_break`` = a decisive thesis-direction
    # close through a major level (a 2nd fire mode beside pullback-resume, §3.3); ``barrier_room_ok`` =
    # runway to the next opposing barrier (fail-closed on an unusable book, §3.2). Read once here and
    # passed to the pure add producer so adds.py stays free of the LevelBook.
    pyramid_reads = pyramid_structure_reads(
        frame, level_book, candles, config=resolved_barrier_config
    )
    momentum = _finite(momentum_value)
    trend_aligned = (
        None if momentum is None else momentum >= resolved_soft_config.trend_align_min
    )
    lifecycle = classify_lifecycle_transition(
        pending=pending,
        is_closed=position.open_quantity <= 0,
        has_unknown_orders=has_unknown_orders,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        trend_aligned=trend_aligned,
        # S2: the SAME two numbers the soft giveback fact was judged against (one resolution above), so
        # the reducer's ``giveback <= cap`` and the fact's ``giveback > cap`` stay exact complements.
        proof_r=tick_proof_r,
        giveback_cap=tick_giveback_cap_r,
    )
    lifecycle_after = lifecycle.after

    # A neutral conviction (n_groups == 0) never permits the 42d soft alternate. Since S10 this
    # boolean is the FALLBACK judge only — the charter-less / no-evidence cohort where no picture
    # exists to judge by.
    # S10 (§6.4): the outlook is composed BEFORE the resolve — it is now the degree judge for the
    # P2/P3 alternates, the P3 fraction, and the P5 favorability blend (S9's "computed after, read
    # by nothing" staging ends here). Inputs are all pre-decision locals; no charter -> no outlook.
    outlook: Optional[PositionOutlook] = None
    if charter is not None:
        try:
            outlook = compose_position_outlook(
                stage=lifecycle.after.value,
                signal_health=signal_health_value,
                hold_full_health=(
                    None
                    if exit_policy is None
                    else hold_full_health_for(
                        exit_policy.thesis_kind, resolved_signal_exit_config
                    )
                ),
                favorable_r=favorable_r,
                max_favorable_r=max_favorable_r,
                proof_r=tick_proof_r,
                giveback_cap_r=tick_giveback_cap_r,
                birth_regime=None if birth_regime is None else birth_regime.value,
                current_regime=None if current_regime is None else current_regime.value,
                barrier_room_ok=pyramid_reads.barrier_room_ok,
                barrier_room_unjudged=pyramid_reads.barrier_room_unjudged,
                continuation_caution=pyramid_reads.continuation_caution,
                forward_barrier=pyramid_reads.forward_barrier,
                barrier_room_atr=pyramid_reads.barrier_room_atr,
                min_room_atr=resolved_barrier_config.continuation_min_room_atr,
                flow_alignment=_flow_alignment(signal_flow_excess),
                approach_predicts=None if approach_read is None else approach_read.predicts,
                approach_thesis_aligned=(
                    None if approach_read is None else approach_read.thesis_aligned
                ),
                bell_tick=barrier_read.rejection_observed,
                prior_revision=outlook_prior_revision,
            )
        except Exception:  # 검수 (계측 계약): an instrument never aborts a protective tick —
            # compose included, not only the fold. Unreachable today (every input is guarded),
            # kept because a future axis edit must degrade to "no outlook", never kill the tick.
            logger.warning("outlook compose failed (fail-soft)", exc_info=True)
            outlook = None
    conviction_permits = conviction.n_groups > 0 and conviction.is_alive()
    if manage_mode is ManageMode.PLAYBOOK_ONLY:
        # 매뉴얼-only 게이트 ①-a (생산 지점 즉시 재바인딩 — 재검수 S2): conviction 은 런타임 판정이라
        # 이 모드에서 어떤 대안도 열지 못한다. 생산 지점에서 바로 닫으므로, 이 값과 아래 degree 를
        # 읽는 **모든** 소비자(add favorability·증강 레인·resolver)가 예외 없이 닫힌 값을 본다.
        conviction_permits = False
    # S10 (§6.4 — "여기가 '그림대로 관리'가 들어갈 단 하나의 자리다"): the tick boolean is replaced
    # by the outlook-derived degree. Judge swap only — the seam, the lattice, the alternate map and
    # the mitigation floor are all unchanged. conformance >= 0.0 mirrors the boolean it replaces
    # (``is_alive`` = delta >= 0 — the same neutral line, no invented threshold). A charter-less or
    # no-evidence tick falls back to the conviction boolean, so the pre-S10 path stays
    # byte-identical exactly where no picture exists.
    manage_degree, degree_permits_alternate = _degree_judgment(outlook, conviction_permits)
    if manage_mode is ManageMode.PLAYBOOK_ONLY:
        # 게이트 ①-b: degree 판정은 계측으로 남기되(``manage_degree`` 는 그대로 기록·저널된다),
        # **대안을 여는 권한**만 닫는다. 격자는 자기 보수 기저 액션만 뽑는다.
        degree_permits_alternate = False
    # Dynamic composite add-favorability (대표님 2026-07-21: "실제 트레이더처럼 ... 진짜 동적으로").
    # Band-reach is only the "consider this add" trigger; whether to actually add is a CONTINUOUS
    # composite of the-moment reads — the strategy's own conviction (signal strength), the trend
    # regime (continuation context), and the US-macro nudge — blended in adds.add_favorability and
    # gated against ``favorability_floor``. Each read reuses an EXISTING live producer (no fabricated
    # signal): conviction from build_group_evidence, current_regime from the coherent snapshot (its
    # continuation boost gated on the side-normalized momentum so a COUNTER-trend position is never
    # boosted, grok+quant S3), macro from the O6 read via the SAME resolved_risk_config the hold seam
    # uses. A missing read is dropped (present-only); all-missing -> None -> the dynamic gate
    # FAIL-CLOSES the add (판단 불가면 add 안 함), never a permissive fall-through.
    add_conviction_delta = conviction.delta if conviction.n_groups > 0 else None
    add_regime_alignment = _regime_alignment(current_regime, momentum_value)
    add_macro_bias: Optional[float] = None
    if macro_context is not None:
        add_risk_score = synthesize_risk_score(macro_context.us_market, resolved_risk_config)
        if add_risk_score is not None:
            add_macro_bias = float(
                macro_side_bias(add_risk_score, position.side is Side.LONG, resolved_risk_config)
            )
    add_favorability_score = add_favorability(
        add_conviction_delta,
        add_regime_alignment,
        add_macro_bias,
        resolved_add_config,
        flow_alignment=_flow_alignment(signal_flow_excess),
        conformance=manage_degree,
    )
    # §3.2 끝물/반전 배제 (대표님 실패①): a caution/adverse fact (:data:`_PYRAMID_BLOCK_SITUATIONS` —
    # five P3 rows plus the P4_HOLD ``INVALIDATION_ZONE_APPROACHED``; the set's defining property is
    # "reaches the augmentation lane", NOT one priority band) does NOT trip the ≤P2
    # ``blocking_fact_present`` gate — yet a pyramid must not be assembled beside it. Computed over ALL pre-add fact sets (incl.
    # ``hard_facts`` — TIME_BUDGET_EXHAUSTED is a hard fact) so every producer of a block situation is
    # covered.
    # S3: keyed on the barrier OBSERVATION, not the fact — an approach-suppressed bank still means
    # structure rejected price this bar (설계 §834: panic 접근 위의 증량은 소진 위험이라 보수), so the
    # 끝물 exclusion must hold for PYRAMID and SECONDARY alike even while the P3 bank is withheld.
    pyramid_blocked_by_adverse_context = barrier_read.rejection_observed or any(
        fact.situation in _PYRAMID_BLOCK_SITUATIONS
        for fact in (
            *hard_facts,
            *soft_facts,
            *disqualifier_facts,
            *adverse_facts,
            *reversal_facts,
            *barrier_facts,
            *zone_facts,
        )
    )
    # 42i-f: the P5 planned-add facts. Abstains unless an unconsumed planned add leg exists, the
    # thesis is intact (no <=P2 fact), no unknown orders, an EVALUABLE non-adverse dynamic composite
    # (unevaluable = 판단 불가 = fail-closed), and a trigger confirms with a resume bar (never a bare
    # level touch / a loser add — see adds.py). An absent ``planned_add_leg`` (an existing caller)
    # yields () so the pre-42i-f path is byte-identical.
    add_evaluation = evaluate_add_situations(
        frame,
        planned_add_leg=planned_add_leg,
        has_unknown_orders=has_unknown_orders,
        blocking_fact_present=blocking_fact_present,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        momentum_value=momentum_value,
        candles=candles,
        config=resolved_add_config,
        favorability=add_favorability_score,
        continuation_break=pyramid_reads.continuation_break,
        barrier_room_ok=pyramid_reads.barrier_room_ok,
        forward_barrier=pyramid_reads.forward_barrier,
        pyramid_blocked_by_adverse_context=pyramid_blocked_by_adverse_context,
        trend_alive=any(fact.situation is Situation.TREND_ALIVE for fact in soft_facts),
        retest_level_band=pyramid_reads.retest_level_band,
    )
    add_facts = add_evaluation.facts
    # P2-M6 ②: the SECONDARY add's OWN leg permission (``secondary:<scenario_id>`` namespace) and
    # band, derived from the elected read. Distinct from ``planned_add_leg`` (the ladder rung /
    # pyramid unit): the two permissions may coexist and the add-lane helpers below select by the
    # ELECTED situation, so a secondary add can never consume a ladder rung or vice versa.
    # ``None`` when the read is absent or its band cannot be proven against the parent stop.
    # ADD-1: the SECONDARY permission is now held to the same discipline profile the other two add
    # families already satisfy — a per-position unit cap (the count bound it lacked), the
    # dip-hold-resume 확인봉 + pullback-zone trigger quality (``candles``, so a bare "a fresh
    # same-side scenario exists" can no longer fire an add), and the per-(position, frame) latch
    # (``secondary_add_latched``) that stops a chain of units inside ONE frozen observation window.
    secondary_add_leg = (
        secondary_permission(
            frame,
            secondary_read,
            consumed_rung_ids=consumed_secondary_ids,
            config=resolved_add_config,
            candles=candles,
        )
        if secondary_read is not None
        and not has_unknown_orders
        and not secondary_add_latched
        else None
    )
    # 42j-b: SCALE_IN_INVALIDATED — an unconsumed planned add rung whose thesis was invalidated this
    # tick (a co-firing P1/P2 trigger). Computed over the trigger-bearing facts (NOT add_facts — the
    # <=P2 gate above already blocked add production when any trigger fired, so the two never co-exist).
    # It is P2/CANCEL_RESTING and always suppressed by its own trigger; the companion lane below retires
    # the rung durably. An absent planned_add_leg / intact thesis yields () (byte-identical old path).
    scale_in_present = _plan_has_ladder_rung(planned_add_leg)
    scale_in_triggering = frozenset(
        fact.situation
        for fact in (*hard_facts, *soft_facts, *disqualifier_facts, *adverse_facts, *reversal_facts)
    )
    scale_in_facts = _scale_in_invalidation_facts(
        # a REAL fee-covered ladder rung, NOT a permission-only PYRAMID plan — a permission has no resting
        # rung to retire, so SCALE_IN_INVALIDATED must not fire a phantom CANCEL_RESTING no-op.
        planned_add_leg_present=scale_in_present,
        firing_situations=scale_in_triggering,
        observed_at=frame.observed_at,
        frame_id=frame.frame_id,
    )
    scale_in_evaluation = build_producer_batch(
        producer_id="manage.scale_in_invalidation",
        producer_version="scale_in_invalidation.v2",
        observed_at=frame.observed_at,
        input_payload={
            "frame_id": frame.frame_id,
            "planned_add_leg": planned_add_leg,
            "firing_situations": tuple(sorted(item.value for item in scale_in_triggering)),
        },
        rows=((
            "scale_in_invalidated",
            Situation.SCALE_IN_INVALIDATED,
            PredicateState.FIRED if scale_in_facts else (
                PredicateState.NOT_FIRED
            ),
            "planned_rung_invalidated" if scale_in_facts else (
                "no_planned_ladder_rung" if not scale_in_present else "no_invalidation_trigger"
            ),
            () if not scale_in_facts else scale_in_facts[0].evidence_refs,
        ),),
    )
    if (
        soft_facts
        or signal_exit_facts
        or disqualifier_facts
        or adverse_facts
        or reversal_facts
        or add_facts
        or scale_in_facts
        or zone_facts
        or secondary_facts
    ):
        # Any soft / disqualifier / detector / add / scale-in fact firing means the tick is NOT "no
        # material change", so the hard classifier's fallback is dropped (else it would tie a P4-HOLD
        # soft fact or, worse, sit beside a real fact and mislabel the journal as an empty tick). A P5
        # add fact left beside NO_MATERIAL_CHANGE (P4) would also be suppressed by the P4>P5 lattice.
        hard_facts = tuple(
            fact for fact in hard_facts if fact.situation is not Situation.NO_MATERIAL_CHANGE
        )
    facts = (
        hard_facts
        + soft_facts
        + signal_exit_facts
        + disqualifier_facts
        + adverse_facts
        + reversal_facts
        + barrier_facts
        + zone_facts
        + add_facts
        + secondary_facts
        + scale_in_facts
    )

    # Lifecycle from the frame-derivable inputs (Goal §5 "classified once, injected"): 42i-a
    # wires the real favorable-R / peak (from the R/MFE ledger), so a proven runner
    # (``favorable_r >= proof_r``) reduces past PROOF instead of being pinned there. 42i-d also
    # derives ``trend_aligned`` from the SAME momentum evidence the TREND_ALIVE soft fact splits on
    # (``momentum_value >= trend_align_min`` via the shared soft config) — a single source so the
    # lifecycle and the soft fact can never disagree: a proven runner with aligned momentum reduces
    # to TREND_ALIVE, not a false EXHAUSTION. A missing/non-finite momentum leaves ``trend_aligned``
    # ``None`` (unevaluable — the ``_finite`` SSOT the soft classifier uses), so the reducer keeps
    # its conservative EXHAUSTION fallback. ``has_unknown_orders`` is now the caller's real durable
    # read (42i-f — the app tick's per-position UNKNOWN_RECONCILE count > 0; the SAME signal that
    # gates the P5 add), so an open position with a pending reconcile reduces to UNKNOWN_RECONCILE
    # instead of a false PROOF. ``favorable_r`` / ``max_favorable_r`` are ``None`` when the risk
    # denominator is unavailable (the reducer then abstains to the pre-proof states). Stamped on the
    # decision downstream.
    #
    # M10 (2026-07-26): the last three process inputs — ``prior`` / ``exit_pending`` / ``within_grace``
    # — were LITERALS here (None/False/False), so a process restart forgot every pending state and no
    # tick could say which durable effect its state came from. They now arrive as
    # :class:`LifecyclePendingFacts` restored from durable state by the app layer (last journaled
    # ``lifecycle_after``; the position's unsettled REDUCE effect; the fill-grace bar count). Omitting
    # them (``None``) rebuilds the exact pre-M10 literals, so an offline caller is byte-identical.
    # DECISION-NEUTRAL by construction: ``prior`` only gates transition legality (never the target),
    # and the two booleans feed the same reducer they always did — what changes is that the state is
    # now TRUE across a restart and its provenance is journaled.
    # S4: the SECOND gate for the two realized forced-reduce softens (ADVERSE / REVERSAL — resolver
    # _REALIZED_REDUCE_SOFTEN_SITUATIONS): only a PROVEN winner may trade its forced reduce for the
    # trail, judged on the SAME charter proof bar the trail's own earned-progress gate uses — so a
    # permitted soften has a live ratchet path by construction and can never degrade a forced
    # reduce into a no-op HOLD on an unproven/losing position (safety REFUTE S1).
    realized_reduce_soften_permitted = (
        max_favorable_r is not None
        and math.isfinite(max_favorable_r)
        and max_favorable_r >= tick_proof_r
        # 게이트 ①-c: 매뉴얼-only 에서는 강제축소의 트레일 완화(런타임 판정)를 생산 지점에서 닫는다.
        and manage_mode is ManageMode.LATTICE
    )
    # B4 trail-and-hold seam derivation (대표님 2026-07-20/21): a macro-FAVORABLE read for THIS
    # position's side extends the time-axis hold past the profit line, bounded by the RiskScoreConfig
    # ``hold_floor_r``. Derived from the SAME resolved_risk_config the observability fact used (SSOT).
    # When macro is absent / adverse / neutral the macro read yields no extension and the pre-existing
    # ``hold_context`` (default None from every live caller) is used unchanged — so the pure profit gate
    # (favorable_r>0) is byte-identical to before, and 미장 부재/불리 grants NO extra rope (상대적 단축).
    # Trail-and-hold EXTENSION seam (ManageHoldContext): whether a losing runner may hold past a
    # LATCHING time-axis flatten. Two independent grantors, OR-combined, deepest (most-negative) floor:
    #   • B4 macro (대표님 2026-07-20/21): a macro-FAVORABLE read for this side, floor = hold_floor_r.
    #   • S3 thesis-state (대표님 2026-07-25 A): while the thesis is structurally ALIVE (no death fact),
    #     a time exit is incoherent (scan re-enters) — hold to the invalidation (floor −1R). This is the
    #     coherent-exit core: 시간/regime 은 thesis 를 안 죽이니 청산 권한이 없다.
    firing = frozenset(fact.situation for fact in facts)
    thesis_alive = _thesis_alive(firing)
    _hold_extends = hold_context is not None and hold_context.favor_extends_hold
    _hold_floor = hold_context.hold_floor_r if _hold_extends else 0.0
    if macro_context is not None:
        macro_risk_score = synthesize_risk_score(macro_context.us_market, resolved_risk_config)
        if macro_side_bias(macro_risk_score, position.side is Side.LONG, resolved_risk_config) == 1:
            _hold_extends = True
            _hold_floor = min(_hold_floor, resolved_risk_config.hold_floor_r)
    if thesis_alive:
        _hold_extends = True
        _hold_floor = min(_hold_floor, _THESIS_ALIVE_HOLD_FLOOR_R)
    effective_hold_context = (
        ManageHoldContext(favor_extends_hold=True, hold_floor_r=_hold_floor)
        if _hold_extends
        else hold_context
    )
    # TRAIL-AND-HOLD profit gate (대표님 2026-07-20): a LATCHING time-axis flatten (SCENARIO_EXPIRED /
    # TIME_BUDGET_EXHAUSTED) converts to the TIGHTEN_STOP runner trail for a still-winning runner
    # (favorable_r>0) OR when the ManageHoldContext seam extends the hold (macro / thesis-alive) down to
    # its bounded floor. A dead thesis (death fact fires → out-ranks anyway) keeps the conservative
    # FULL_EXIT. Scoped to those two situations inside the resolver (:data:`priority._TIME_AXIS_HOLD_SITUATIONS`).
    # S8 (설계 §6.4 P4 hold grant 3번째 축): the same-side flow excess extends the hold THROUGH the
    # single gate (:func:`_flow_extended_hold_context`) — it can only soften a time-axis flatten into
    # the risk-reducing TIGHTEN trail for a measurable ``favorable_r`` at/above the bounded floor;
    # a losing-beyond-floor or unevaluable runner still flattens (검수 S1 봉합 — the direct
    # ``= True`` form bypassed both bans the gate exists to enforce).
    time_axis_hold_permitted = _time_axis_hold_permitted(
        favorable_r,
        _flow_extended_hold_context(effective_hold_context, signal_flow_excess),
    )
    if manage_mode is ManageMode.PLAYBOOK_ONLY:
        # 게이트 ①-d (마지막 생산 지점): 시간축 flatten 의 trail-and-hold 완화도 런타임 판정이다.
        # 만료된 시나리오는 트레일이 아니라 **선언대로 종결**된다.
        #
        # 게이트 ① 전체 범위(4개 생산 지점: conviction_permits · degree_permits_alternate ·
        # realized_reduce_soften_permitted · 이 값)는 conviction/흐름이 여는 **대안 액션**만 닫는다.
        # 재량 액션 자체의 억제는 게이트 ②(선출 뒤), 증강 ADD 레인 차단은 게이트 ③이 맡는다 —
        # 셋은 서로를 대체하지 않는다. 네 값 모두 생산 지점에서 닫히므로 아래 두 resolve ·
        # resolver_evaluation · ResolverReplayInputsV1 · 중간 소비자 전부가 같은 값을 본다.
        time_axis_hold_permitted = False

    # First resolve (no geometry) to learn the selected action, then compute the geometry that
    # action needs and re-resolve so it is folded into the idempotency key. decision_id is invariant
    # across the two (it excludes geometry), so this never duplicates the lattice ranking logic.
    prelim = resolve_manage_action(
        position.position_id,
        frame.frame_id,
        position.position_version,
        facts,
        degree_permits_alternate=degree_permits_alternate,
        risk_increase_conviction_permits=conviction_permits,
        time_axis_hold_permitted=time_axis_hold_permitted,
        realized_reduce_soften_permitted=realized_reduce_soften_permitted,
        p1_full_exit_overrides_protection_debt=True,
        # Slice-9 (S2): the degraded co-fire carve-out fires ONLY for an operator MANUAL-origin flatten
        # (frame threads the axis origin). A metric-origin flatten (an operator-allowlisted metric
        # prefix) now yields to EXCHANGE_DEGRADED's conservative protect-or-exit. Under the default
        # flatten allowlist ({``manual:``}) every KILL_EXIT is manual-origin, so this is byte-identical.
        manual_kill_overrides_degraded=frame.kill_exit_manual_origin,
        # SPENT-PARTIAL ELECTION RELEASE (2026-08-11): once the capped partial budget is SPENT, the
        # fact can no longer reduce anything, and an un-released election starves the P4 trail — the
        # runner's SL then freezes for the rest of the position's life (c527 class).
        # This is deliberately the SPENT signal, not ``partial_episode_consumed`` (= episode merely
        # OPEN, which is what barrier_facts self-latches on). Releasing on merely-open cancels a
        # legitimate re-fire when the first partial under-filled its approval — caught by
        # ``test_partial_refire_never_over_closes_past_the_target`` (0.0528 left against a 0.033
        # target).
        partial_budget_exhausted=position.partial_budget_exhausted,
        proposed_geometry=None,
        lifecycle_before=lifecycle.before,
        lifecycle_after=lifecycle_after,
    )
    # 매뉴얼-only 채점 모드 ② — 억제 (분류 SSOT = ``priority.is_manual_only_suppressed``, 상황 기준).
    # 위치가 계약이다: **분류·판정(격자 선출) 다음, 기하·지시 조립 앞.** 그래서 (a) 사실 분류·저널·
    # producer 증거는 격자 모드와 100% 동일하게 남고(무엇이 발화했는지 잃지 않는다), (b) 억제된
    # 액션의 기하(스톱 좌표·분수)는 애초에 계산되지 않아 집행될 수 있는 지시가 존재하지 않는다.
    # 안전 불변식(P0 청산임박·degraded·보호부채 / P1 kill·구조 무효화·기각조건)과 선언된 시계
    # 좌표(만료·시간예산)는 KEEP 집합이라 이 seam 이 손대지 않는다.
    suppressed_by_mode: Optional[ManageDecision] = None
    if manage_mode is ManageMode.PLAYBOOK_ONLY and is_manual_only_suppressed(
        prelim.situation, prelim.action
    ):
        suppressed_by_mode = prelim
        prelim = suppress_manual_only_decision(prelim)
    firing_situations = frozenset(fact.situation for fact in facts)
    proposed_geometry: Optional[ProposedGeometry] = None
    # F8: WHY the elected TIGHTEN produced no stop (None when the tighten lane did not run or the
    # candidate was accepted) — journaled as ``no_stop_candidate:<code>`` by the assembler.
    tighten_abstain: Optional[str] = None
    if prelim.action is ManageAction.PARTIAL_EXIT:
        # PARTIAL∩BE carve-out (42j-a, lead judgment = graft; born as TP1∩BE — TP1_REACHED is P4 HOLD
        # since S3, and the code was always gated on the ELECTED action, so it now serves every
        # elected partial): when a PARTIAL_EXIT elect
        # co-fires with BREAKEVEN_EARNED (TIGHTEN_STOP, suppressed), also compute the breakeven stop
        # (``breakeven_stop`` = the NET-BE line ``payoff.net_breakeven_price`` = entry ± the round-trip
        # fee, since 2026-07-23 #3) and ride it on the geometry's stop_price slot. The exit
        # quantity still derives
        # from exit_fraction alone; the app re-arms the residual at the MORE-protective of {recorded
        # stop, this BE candidate}, so the partial banks AND the runner stop ratchets to breakeven on
        # one tick (no 1-tick protection lag). None (no bar count / not yet earned) leaves it unset.
        # The noise floor applies HERE TOO (2-lens review finding #5): this residual is a real
        # protective stop that gets armed on the position, so leaving it outside the floor would fix
        # the incident at one call site while the same defect survived at another. TP1 may legally
        # sit within ~0.24% of entry, in which case an unfloored breakeven residual lands inside the
        # fee band — precisely the failure this slice exists to remove.
        be_residual_stop = (
            noise_floored_stop(
                frame,
                candles,
                config,
                breakeven_stop(frame, bars_held, config),
                max_favorable_r,
            )
            if Situation.BREAKEVEN_EARNED in firing_situations
            else None
        )
        if (
            prelim.situation is Situation.TARGET_ZONE_REACHED
            and charter is not None and charter.tp1_target is not None
        ):
            proposed_geometry = ProposedGeometry(
                exit_fraction=charter.tp1_target.exit_frac,
                stop_price=be_residual_stop,
            )
        elif prelim.situation is Situation.SIGNAL_DECAY:
            # S4 signal-driven partial: the fraction is the health-implied ratchet
            # (signal_exit_fraction), NOT the conviction-based tp1_scaleout. Recomputed from the SAME
            # signal_health_value + frame the classifier fired on, so the fired fact and the elected
            # fraction can never drift. Deterministic: SIGNAL_DECAY fires ONLY when classify_signal_exit
            # got a non-None fraction, so this recompute is non-None too (exit_policy is likewise
            # non-None — the fact requires it). The ternaries are defensive belts, not live None paths.
            # Same guard FORM as classify_signal_exit (initial is not None and > 0) so the fire
            # decision and the fraction recompute can never desync on the open_fraction domain
            # (quant REFUTE D). SIGNAL_DECAY only fired because classify passed this, so it is non-None.
            # S5-b: the SAME base helper the classifier's gate used (initial + planned add fills)
            # — the fire decision and the elected fraction can never disagree about the base.
            _ratchet_base = ratchet_base_quantity(position)
            open_fraction = (
                position.open_quantity / _ratchet_base
                if _ratchet_base is not None
                else None
            )
            signal_fraction = signal_exit_fraction(
                signal_health_value,
                open_fraction,
                exit_policy.runner_fraction if exit_policy is not None else 0.0,
                resolved_signal_exit_config,
                # S5: same ExitStyle gamma the classifier used (deterministic; no drift).
                gamma=(
                    style_gamma(exit_policy.style, resolved_signal_exit_config)
                    if exit_policy is not None
                    else 1.0
                ),
                hold_full_health=(
                    hold_full_health_for(exit_policy.thesis_kind, resolved_signal_exit_config)
                    if exit_policy is not None
                    else None
                ),
                # SAME price-peak inputs + gate the classifier fired on (deterministic; no drift).
                favorable_r=favorable_r,
                max_favorable_r=max_favorable_r,
                peak_gated=(
                    exit_policy.thesis_kind is not ThesisKind.MEAN_REVERSION
                    if exit_policy is not None
                    else False
                ),
            )
            proposed_geometry = ProposedGeometry(
                exit_fraction=signal_fraction,
                stop_price=be_residual_stop,
            )
        else:
            proposed_geometry = ProposedGeometry(
                exit_fraction=tp1_scaleout_fraction(
                    manage_degree if manage_degree is not None else conviction.delta,
                    config,
                ),
                stop_price=be_residual_stop,
            )
    elif prelim.action is ManageAction.TIGHTEN_STOP:
        # A profit-protect TIGHTEN needs a concrete stop level. BREAKEVEN_EARNED moves to the NET-BE
        # line (``breakeven_stop`` = entry ± the round-trip fee); every other TIGHTEN elect rides the
        # structure-anchored runner trail — EXHAUSTION_GIVEBACK, the now-authorized TREND_ALIVE /
        # HEALTHY_PULLBACK trail (대표님 2026-07-20), the REGIME_TRANSITION conviction trail, and the
        # SCENARIO_EXPIRED / TIME_BUDGET trail-and-hold. A ``None`` candidate (no bar count / no anchor /
        # no no-retreat gain / rung cap) leaves the geometry unset and the assembler journals a visible
        # skip carrying WHICH of those four blocked it (F8), never a fabricated stop.
        tighten_outcome = _tighten_stop_candidate(
            prelim.situation,
            frame,
            level_book=level_book,
            candles=candles,
            conviction=conviction,
            config=config,
            bars_held=bars_held,
            max_favorable_r=max_favorable_r,
            planned_add_leg=planned_add_leg,
            firing_situations=firing_situations,
            # missed_runner fix (2026-07-25): the runner trail widens (survives normal pullbacks) only in
            # a TREND regime with continuation structure intact — reuse the coherent regime read + the
            # already-computed B1 structure reads (same major-VPVR SSOT), no new I/O. The PROTECTIVE
            # lane reads ``continuation_caution`` (MEASURED proximity), NOT ``barrier_room_ok``: the
            # pyramid's read fails closed on an UNJUDGED structure, and borrowing that here would
            # TIGHTEN a readable runner's trail on an absence of information (quant REFUTE S2 — the
            # two lanes fail safe in opposite directions).
            current_regime=current_regime,
            continuation_intact=not pyramid_reads.continuation_caution,
            barrier_rejection_observed=barrier_read.rejection_observed,
            # U15: the rung cap's liveness test reads this tick's own giveback tolerance rather than
            # a new constant (``_planned_rung_is_live``).
            giveback_cap_r=tick_giveback_cap_r,
        )
        if tighten_outcome.stop is not None:
            proposed_geometry = ProposedGeometry(stop_price=tighten_outcome.stop)
        elif (
            prelim.situation is Situation.EXHAUSTION_GIVEBACK
            and charter is not None
            and _finite(max_favorable_r) is not None
            and max_favorable_r >= tick_proof_r
            and (
                charter.tp1_target is None
                or (
                    charter.entry_price + max_favorable_r * charter.stop_distance >= charter.tp1_target.band.low
                    if position.side is Side.LONG else
                    charter.entry_price - max_favorable_r * charter.stop_distance <= charter.tp1_target.band.high
                )
            )
            and tighten_outcome.reason in (
                "peak_lock_crossed", STOP_ABSTAIN_NO_IMPROVEMENT,
                STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT,
            )
        ):
            # Re-resolve through the existing geometry seam: bank the base half when the
            # proven runner cannot lock its peak. Pending-exit and runner-budget caps still apply.
            proposed_geometry = ProposedGeometry(exit_fraction=config.tp1_scaleout_base)
        else:
            tighten_abstain = tighten_outcome.reason
    elif prelim.action is ManageAction.ADD_PARTIAL:
        # A P5 ADD needs a concrete add band. LADDER re-uses the planned rung's band (single source);
        # PYRAMID computes a structure-anchored dynamic pullback band. A ``None`` candidate (no
        # planned leg / no structural anchor) leaves the geometry unset and the intent lane journals a
        # visible skip rather than fabricating a band.
        add_band = _add_band_candidate(
            prelim.situation,
            frame,
            planned_add_leg,
            candles,
            resolved_add_config,
            secondary_read=secondary_read,
            retest_level_band=pyramid_reads.retest_level_band,
        )
        if add_band is not None:
            proposed_geometry = ProposedGeometry(
                add_band=add_band,
                take_profit_price=_add_target_candidate(
                    prelim.situation,
                    # The ELECTED mode's own permission (ADD-1 S3) — a SECONDARY election carries its
                    # objective on the secondary rung, not on the ladder/pyramid plan.
                    _elected_add_permission(
                        prelim.situation, planned_add_leg, secondary_add_leg
                    ),
                    pyramid_reads.forward_barrier_near_edge,
                ),
            )
    decision = (
        prelim
        if proposed_geometry is None
        else resolve_manage_action(
            position.position_id,
            frame.frame_id,
            position.position_version,
            facts,
            degree_permits_alternate=degree_permits_alternate,
            risk_increase_conviction_permits=conviction_permits,
            time_axis_hold_permitted=time_axis_hold_permitted,
            realized_reduce_soften_permitted=realized_reduce_soften_permitted,
            p1_full_exit_overrides_protection_debt=True,
            manual_kill_overrides_degraded=frame.kill_exit_manual_origin,
            # Must match the prelim resolve verbatim — the two differ only by geometry.
            partial_budget_exhausted=position.partial_budget_exhausted,
            proposed_geometry=proposed_geometry,
            lifecycle_before=lifecycle.before,
            lifecycle_after=lifecycle_after,
        )
    )
    # 매뉴얼-only 게이트 ②-b — 2차 resolve 위에서 **멱등 재적용** (재검수 S1 채택).
    # 위 재선출은 격자를 다시 돌린다. 오늘은 억제된 prelim 이 HOLD 라 기하가 없고(=재선출 자체가
    # 일어나지 않아) 이 블록이 no-op 이지만, 모드의 안전성이 **레인 순서라는 우연**에 기대면 안 된다:
    # 미래에 기하 계산이 HOLD 로 확장되거나 순서가 바뀌면 억제가 조용히 뚫린다. 여기서 최종 결정을
    # 한 번 더 같은 분류표로 검사한다(이미 강등된 HOLD 는 조건에서 제외되어 멱등).
    if (
        manage_mode is ManageMode.PLAYBOOK_ONLY
        and decision.action is not ManageAction.HOLD
        and is_manual_only_suppressed(decision.situation, decision.action)
    ):
        suppressed_by_mode = decision if suppressed_by_mode is None else suppressed_by_mode
        decision = suppress_manual_only_decision(decision)

    # PYR-1 cushion bound (quant REFUTE S1): the largest add quantity that leaves this position PROVEN
    # after the blended fill. Computed ONCE here (one SSOT for both add assemblers) from the SAME
    # ``favorable_r`` the facts were judged on. ``None`` = the bound does not apply (an unproven
    # position — the LADDER lane's normal state); ``0.0`` = the cushion affords no unit, so the
    # assemblers abstain rather than emit an intent 06 could only deny.
    # S2 + B6 F-1: bounded against the proof bar that GOVERNS this position — the risk-INCREASE bar
    # (``min_proven_r``) once the position is proven on it, otherwise the lower bar the runner TRAIL
    # actually arms on (``trail_proof_r``, split out by M1-1). The cap selects ONE governing bar and
    # solves ONE bound (``adds.proof_preserving_add_quantity_cap``); on a position proven on both bars
    # the pyramid bar's bound is always the tighter, so the selection is equivalent to the min of the
    # two — it is a selection, not a literal ``min(...)`` (big-pickle REFUTE S2 wording fix). The
    # trail bar is what makes the cap bite on ``peak ∈ [0.2R, 0.5R)``: there the stop is already
    # trailing while the single-bar cap was OFF, so an ADD could dilute the peak back below the bar and
    # freeze the runner SL at its original wide stop (the exact S1 the cap exists to prevent).
    # S5 (⑧-1, F-4 주석 정정): the excursion is NOT clamped before sizing (the S5 review retired the
    # clamp — it bounded the unit but left dilution linear in fav); the giveback allowance is passed
    # through and the cap solves the dilution bound directly (None = legacy unbounded cushion).
    add_quantity_cap = proof_preserving_add_quantity_cap(
        favorable_r,
        position.open_quantity,
        proof_r=tick_proof_r,
        # quant REFUTE S2-2: the dilution allowance is the SAME tick-resolved giveback cap the
        # exhaustion axis and the retrace band use (milestone ladder applied) — "the two must be
        # the same number for the same tick" (F4). Legacy (no charter) keeps the unbounded cushion.
        giveback_bound_r=tick_giveback_cap_r if charter is not None else None,
        # B5 감사 F-2: proven-ness judged on the SAME axis the trail reads (peak). A proven runner
        # mid-pullback (peak ≥ proof > fav) previously escaped the cap entirely (None = unbounded)
        # exactly where a SECONDARY/LADDER add could dilute the peak below proof and freeze the trail.
        max_favorable_r=max_favorable_r,
        # B6 F-1: the trail's own bar (resolved above through the trail's own function+book value).
        trail_proof_r=tick_trail_proof_r,
    )
    directive: Optional[ManageProtectiveDirective] = None
    add_intent: Optional[ManageIntent] = None
    add_lane_deferred = False
    journal_entries: Tuple[ManageJournalEntry, ...]
    if decision.required_downstream_route is DownstreamRoute.RISK_INCREASE:
        # ADD_PARTIAL was ELECTED (P5 is the highest firing fact — reachable only when nothing above
        # P5 fires, e.g. an underwater LADDER rung). The base ADD path (no protective directive).
        add_intent, reason = _assemble_add_intent(
            decision,
            frame,
            cell_key=cell_key,
            planned_add_leg=_elected_add_permission(
                decision.situation, planned_add_leg, secondary_add_leg
            ),
            now=now,
            directive_ttl_sec=directive_ttl_sec,
            max_add_quantity=add_quantity_cap,
        )
        add_lane_deferred = add_intent is None
        journal_entries = (_decision_journal(decision, reason),)
    elif (
        decision.action is ManageAction.PARTIAL_EXIT
        and pending.exit_pending
        and pending.exit_pending_fresh
    ):
        # M10 S0-1 duplicate-exit guard: a FRESH in-flight exit for this position is still unsettled,
        # so this partial is not assembled (see REASON_EXIT_ALREADY_IN_FLIGHT for the measured defect
        # and the exact scope). A visible typed journal line, never a silent drop — and never applied
        # to a flatten / kill / protective move, so no exit or stop can be sealed by this branch.
        reason = REASON_EXIT_ALREADY_IN_FLIGHT
        journal_entries = (_decision_journal(decision, reason),)
    else:
        directive, reason = _assemble_directive(
            decision,
            frame,
            now=now,
            directive_ttl_sec=directive_ttl_sec,
            tighten_abstain=tighten_abstain,
        )
        # Zeno-캡의 단일 소유 지점 (2렌즈 REFUTE 채택, 2026-09-02): pinned floor 를 넘는 요청은
        # **여기 순수 lane 에서** 캡한다 — 저널·semantic replay digest·expected topology 전부가
        # 이 plan 에서 나오므로, app 집행기가 수량을 처음 바꾸면 그 셋이 전부 집행과 어긋난다
        # (실측: 캡 재시도마다 topology 가드 fail-closed + replay DIVERGED 오염). 게이트는
        # 격자 partial 전체이고 예외는 SIGNAL_DECAY 하나(절대-목표 래칫 — 캡이 진행형 스케일아웃을
        # 얼림, priority.py 집합 주석)다. 플레이북 reduce 는 plan 이후 overlay 로 붙어 여기 안
        # 온다. **선출-해제 집합(_PARTIAL_BUDGET_CAPPED_SITUATIONS)은 별개 관심사로 불변** —
        # 그것은 "스텝 재시도 없이 latch 하는 3종의 선출 양보"지 캡 적용 범위가 아니다.
        # 집행기의 ``_cap_partial_reduce`` 는 백스톱(+floor 영속·exhausted 소유)으로 남고,
        # 캡된 approval 재적용은 no-op 이라 두 지점이 어긋날 수 없다.
        if (
            isinstance(directive, ReduceDirective)
            and decision.situation is not Situation.SIGNAL_DECAY
        ):
            directive, reason = _cap_partial_directive_to_runner_floor(
                directive,
                frame,
            )
        if suppressed_by_mode is not None:
            # 억제는 무발화가 아니라 **사유가 있는 무행동**이다: 격자가 하려던 액션을 사유에 실어
            # 저널·durable 원장(ManageDecisionRecord.reason)에 남긴다. 이 문자열이 없으면 채점된
            # 런에서 "격자가 무엇을 하려 했는가"가 사라진다(§3-O 조용한 폴백).
            reason = f"{REASON_MANUAL_ONLY_SUPPRESSED}:{suppressed_by_mode.action.value}"
        journal_entries = (_decision_journal(decision, reason),)
        # AUGMENTATION lane (lead policy 42i-g — PYRAMID격자 = ADD 증강 레인): the elected lattice
        # decision (protective, unchanged) is a benign HOLD / TIGHTEN_STOP AND a P5 add fact fired
        # this tick (elected or suppressed) — so ASSEMBLE the ADD too, alongside the protective
        # directive (Turtle 계보: 스탑 인상+증량 동시). The ≤P2 gate is already enforced at add-fact
        # PRODUCTION (adds.py blocking_fact_present), so a firing P5 fact means the thesis is intact.
        # A PARTIAL_EXIT / FULL_EXIT / reduce elect never reaches here with an ADD (action not in the
        # benign set). Pair-wise refinement (add-stop @ tightened price, F3 vs tightened stop) = 42j.
        # 매뉴얼-only 채점 모드 ③ — 증강 ADD 레인 차단. 선출된 액션이 HOLD/TIGHTEN 인 틱에 P5 add
        # 사실이 함께 발화하면 격자는 지시와 **나란히** ADD 를 조립한다(Turtle 증강). 이 레인은 선출
        # 액션을 거치지 않으므로 ②의 억제만으로는 닫히지 않는다 — 여기서 명시적으로 닫고, 발화한
        # add 사실은 사유와 함께 저널에 남긴다(침묵 금지). 사유 어휘는 억제(②)와 구분된
        # ``manual_only_add_lane_closed`` 다: 조립을 **시도조차 하지 않았다**는 사실만 말하고,
        # "격자였다면 ADD 가 나왔을 것"이라고 주장하지 않는다(원장 과대계상 방지).
        # 격자가 이 틱에 증강 레인을 **실제로 돌았을** 조건 = 억제 전 선출 액션이 HOLD/TIGHTEN.
        lattice_action = (
            decision.action if suppressed_by_mode is None else suppressed_by_mode.action
        )
        augmentation_reachable = lattice_action in (
            ManageAction.HOLD,
            ManageAction.TIGHTEN_STOP,
        )
        augmentation_permitted = manage_mode is ManageMode.LATTICE
        if augmentation_reachable and not augmentation_permitted and (
            add_facts or secondary_facts
        ):
            journal_entries = (
                *journal_entries,
                ManageJournalEntry(
                    position_id=decision.position_id,
                    decision_id=decision.decision_id,
                    situation=_augmentation_situation(
                        add_facts if add_facts else secondary_facts
                    ).value,
                    action=ManageAction.ADD_PARTIAL.value,
                    route=DownstreamRoute.RISK_INCREASE.value,
                    reason=REASON_MANUAL_ONLY_ADD_LANE_CLOSED,
                ),
            )
        if augmentation_permitted and decision.action in (
            ManageAction.HOLD,
            ManageAction.TIGHTEN_STOP,
        ):
            add_intent = _assemble_augmentation_add_intent(
                add_facts,
                frame,
                position,
                lifecycle,
                cell_key=cell_key,
                planned_add_leg=planned_add_leg,
                candles=candles,
                config=resolved_add_config,
                pyramid_target_near_edge=pyramid_reads.forward_barrier_near_edge,
                now=now,
                directive_ttl_sec=directive_ttl_sec,
                max_add_quantity=add_quantity_cap,
                retest_level_band=pyramid_reads.retest_level_band,
            )
            augmentation_facts = add_facts
            # P2-M6 #4 — SECONDARY rides the SAME augmentation lane (lead 승인: this is the existing
            # design applied to a new P5 family, not a new policy). It is attempted only when the
            # primary (LADDER/PYRAMID) attempt produced nothing, so the pyramid path is untouched, and
            # it reuses the pyramid's 끝물 exclusion verdict VERBATIM
            # (``pyramid_blocked_by_adverse_context`` over ``_PYRAMID_BLOCK_SITUATIONS``) — no new
            # exclusion set and no new dial. Live conviction is still required — S10 keeps it as the
            # risk-increase co-judge (``risk_increase_conviction_permits``) beside the degree (the ADD is that fact's
            # conviction ALTERNATE, not its base).
            # S5 (P4 갭) required a structure read for SECONDARY too — a risk increase into a
            # 꼭대기 is the thing the P4 hard precondition forbids whichever family sizes it — and
            # M2-2 (2026-09-03) FIXES WHICH read. It was ``barrier_room_ok``, the CONTINUATION
            # lane's forward runway (>= 1 ATR to the next opposing barrier). SECONDARY is a PULLBACK
            # scale-in: its structural precondition is a floor BEHIND the retreat, not room ahead to
            # travel — and a rung that still has a full ATR of forward runway is one price has not
            # pulled back to yet. Measured cost of the mismatch: 531 ``secondary_add_no_barrier_room``
            # refusals in the manage journal (2026-09-03), the second-largest bucket in this lane.
            # ``pullback_room_ok`` is the same producer's structure-BEHIND read (one SSOT with the
            # retest band and the trail anchor) and fails closed identically — an unjudged structure
            # still denies the risk increase.
            secondary_attempted = (
                add_intent is None
                and bool(secondary_facts)
                and secondary_add_leg is not None
                and not pyramid_blocked_by_adverse_context
                and pyramid_reads.pullback_room_ok
            )
            if secondary_attempted:
                add_intent = _assemble_augmentation_add_intent(
                    secondary_facts,
                    frame,
                    position,
                    lifecycle,
                    cell_key=cell_key,
                    planned_add_leg=secondary_add_leg,
                    candles=candles,
                    config=resolved_add_config,
                    # NOT the pyramid's forward barrier — that objective belongs to a different
                    # thesis. The secondary add's own objective rides its permission
                    # (``secondary_add_leg.target_near_edge``, ADD-1 S3) and is read from there by
                    # ``_add_target_candidate``, so this argument is genuinely inapplicable here.
                    pyramid_target_near_edge=None,
                    now=now,
                    directive_ttl_sec=directive_ttl_sec,
                    max_add_quantity=add_quantity_cap,
                    degree_permits_alternate=degree_permits_alternate,
                    risk_increase_conviction_permits=conviction_permits,
                    secondary_read=secondary_read,
                )
                if add_intent is not None:
                    augmentation_facts = secondary_facts
                else:
                    # §3-N①: journal the NON-firing attempt too, so the support lane's firing RATE is
                    # measurable after the fact instead of being invisible ("배선했다"로 끝내지 않기).
                    journal_entries = (
                        *journal_entries,
                        ManageJournalEntry(
                            position_id=position.position_id,
                            decision_id=decision.decision_id,
                            situation=Situation.SECONDARY_SIGNAL_SUPPORTS.value,
                            action=ManageAction.ADD_PARTIAL.value,
                            route=DownstreamRoute.RISK_INCREASE.value,
                            reason=REASON_SECONDARY_ADD_NOT_ASSEMBLED,
                        ),
                    )
            elif secondary_facts and add_intent is None:
                # A support fact fired but the lane did not even attempt (no permission / blocked
                # context). Also journalled — the denominator must include it.
                journal_entries = (
                    *journal_entries,
                    ManageJournalEntry(
                        position_id=position.position_id,
                        decision_id=decision.decision_id,
                        situation=Situation.SECONDARY_SIGNAL_SUPPORTS.value,
                        action=ManageAction.HOLD.value,
                        route=DownstreamRoute.NONE.value,
                        reason="second_entry_not_permitted"
                        if charter is not None and charter.second_entry == "NONE"
                        else _secondary_no_attempt_reason(
                            pyramid_blocked_by_adverse_context,
                            secondary_add_latched,
                            consumed_secondary_ids,
                            resolved_add_config,
                            unit_budget=effective_add_unit_budget(position.charter),
                            pullback_room_ok=pyramid_reads.pullback_room_ok,
                            # B6 F-2: ask the permission's OWN pin (one predicate, two readers) so
                            # the journal names the chase refusal instead of hiding it inside the
                            # generic "no permission" bucket.
                            chase_beyond_band=(
                                secondary_read is not None
                                and secondary_add_leg is None
                                and secondary_chase_beyond_band(
                                    frame, secondary_read, config=resolved_add_config
                                )
                            ),
                        ),
                    ),
                )
            if add_intent is not None:
                # F3-stale suppression (42j-c #1, lead judgment — 1st defense): when the ELECTED
                # action is a TIGHTEN_STOP whose stop was raised INTO the just-assembled add band
                # (side-aware, mirroring 06 F3 ``add_band_crosses_stop`` exactly), suppress the add
                # assembly rather than let a rung fill already past the tightened stop (churn + a stop
                # that would fire on the add). A HOLD elect raises no stop, so it never triggers this.
                # The 06 F3 deny stays the crash-window backstop (2nd defense) — this is the 1st.
                tighten_stop = (
                    decision.proposed_geometry.stop_price
                    if decision.action is ManageAction.TIGHTEN_STOP
                    and decision.proposed_geometry is not None
                    else None
                )
                add_suppressed = tighten_stop is not None and _tighten_invades_add_band(
                    position.side, tighten_stop, add_intent.add_band
                )
                journal_entries = (
                    *journal_entries,
                    ManageJournalEntry(
                        position_id=add_intent.position_id,
                        decision_id=add_intent.decision_id,
                        situation=_augmentation_situation(augmentation_facts).value,
                        action=ManageAction.ADD_PARTIAL.value,
                        route=DownstreamRoute.RISK_INCREASE.value,
                        reason=(
                            REASON_ADD_SUPPRESSED_BY_TIGHTEN_GEOMETRY
                            if add_suppressed
                            else REASON_ADD_INTENT_ASSEMBLED
                        ),
                    ),
                )
                if add_suppressed:
                    add_intent = None

    # COMPANION CANCEL_RESTING lane (42j-b — parallel to the augmentation add): when
    # SCALE_IN_INVALIDATED fired (suppressed by the elected exit) AND the position is NOT being fully
    # flattened this tick, retire the planned rung durably. A full flatten (FULL_EXIT/EXIT_ONLY, or a
    # stop-less PROTECT_OR_EXIT that assembled a FlattenDirective) reaps the whole scenario, so the
    # rung is cleaned there — no companion (avoids double processing, item 4b). The companion resolves
    # an ADD-free decision over the lone SCALE_IN_INVALIDATED fact (electing CANCEL_RESTING) and builds
    # the declarative retirement directive; add_intent is never present here (the <=P2 gate blocked it).
    cancel_resting: Optional[CancelRestingDirective] = None
    if (
        scale_in_facts
        and planned_add_leg is not None
        and decision.action not in _FULL_FLATTEN_ACTIONS
        and not isinstance(directive, FlattenDirective)
    ):
        cancel_resting = _assemble_cancel_resting_directive(
            scale_in_facts,
            frame,
            position,
            lifecycle,
            planned_add_leg=planned_add_leg,
        )
        if cancel_resting is not None:
            journal_entries = (
                *journal_entries,
                ManageJournalEntry(
                    position_id=cancel_resting.position_id,
                    decision_id=cancel_resting.decision_id,
                    situation=Situation.SCALE_IN_INVALIDATED.value,
                    action=ManageAction.CANCEL_RESTING.value,
                    route=DownstreamRoute.RISK_REDUCE.value,
                    reason=REASON_CANCEL_RESTING_ASSEMBLED,
                ),
            )

    # P2-D0: remaining producers below are still being migrated from post-hoc fact projection.
    barrier_state = (
        PredicateState.FIRED
        if barrier_facts
        else PredicateState.UNEVALUABLE
        if (
            not candles
            or _finite(favorable_r) is None
            or level_book.quality is LevelBookQuality.UNUSABLE
            or bool(level_book.structure_abstained_timeframes)
        )
        else PredicateState.NOT_FIRED
    )
    barrier_evaluation = build_producer_batch(
        producer_id="manage.profit_barrier",
        producer_version="profit_barrier.v2",
        observed_at=frame.observed_at,
        input_payload={
            "frame": frame,
            "level_book": level_book,
            "candles": candles,
            "favorable_r": favorable_r,
            "config": rejection_face_config,
            "approach": approach_read,
            "read": barrier_read,
        },
        rows=((
            "profit_barrier_rejection",
            Situation.PROFIT_BARRIER_REJECTION,
            barrier_state,
            "barrier_rejection_fired" if barrier_state is PredicateState.FIRED else (
                "barrier_inputs_unavailable" if barrier_state is PredicateState.UNEVALUABLE
                else "barrier_rejection_not_fired"
            ),
            () if not barrier_facts else barrier_facts[0].evidence_refs,
        ),),
    )
    lifecycle_evaluation = build_producer_batch(
        producer_id="manage.lifecycle",
        producer_version="lifecycle.v1",
        observed_at=frame.observed_at,
        input_payload={
            "pending": pending,
            "is_closed": position.open_quantity <= 0,
            "has_unknown_orders": has_unknown_orders,
            "favorable_r": favorable_r,
            "max_favorable_r": max_favorable_r,
            "trend_aligned": trend_aligned,
            "proof_r": tick_proof_r,
            "giveback_cap": tick_giveback_cap_r,
        },
        rows=((
            "lifecycle_transition",
            None,
            (
                PredicateState.NOT_FIRED
                if lifecycle.transition_reason == "unchanged"
                else PredicateState.FIRED
            ),
            lifecycle.transition_reason,
            (() if lifecycle.transition_reason == "unchanged" else (
                f"lifecycle_before:{'none' if lifecycle.before is None else lifecycle.before.value}",
                f"lifecycle_after:{lifecycle.after.value}",
            )),
        ),),
    )
    outlook_evaluation = build_producer_batch(
        producer_id="manage.outlook",
        producer_version="outlook.v1",
        observed_at=frame.observed_at,
        input_payload={
            "charter": charter,
            "outlook": outlook,
            "prior_revision": outlook_prior_revision,
        },
        rows=((
            "position_outlook",
            None,
            PredicateState.FIRED if outlook is not None else PredicateState.UNEVALUABLE,
            "composed" if outlook is not None else "charter_or_input_unavailable",
            () if outlook is None else (f"outlook_revision:{outlook.revision}",),
        ),),
    )
    resolver_evaluation = build_producer_batch(
        producer_id="manage.resolver",
        producer_version="resolver.v1",
        observed_at=frame.observed_at,
        input_payload={
            "facts": facts,
            "lifecycle": lifecycle,
            # 채점 모드는 이 producer 의 **출력을 바꾸는 입력**이다(재검수 채택): 넣지 않으면 같은
            # input_digest 아래 다른 결정이 나올 수 있어 계측 평면이 거짓말한다.
            "manage_mode": manage_mode,
            "manage_degree": manage_degree,
            "degree_permits_alternate": degree_permits_alternate,
            "risk_increase_conviction_permits": conviction_permits,
            "time_axis_hold_permitted": time_axis_hold_permitted,
            "realized_reduce_soften_permitted": realized_reduce_soften_permitted,
            "p1_full_exit_overrides_protection_debt": True,
            "manual_kill_overrides_degraded": frame.kill_exit_manual_origin,
            "proposed_geometry": proposed_geometry,
            "lifecycle_before": lifecycle.before,
            "lifecycle_after": lifecycle_after,
        },
        rows=((
            "single_action_resolution",
            None,
            PredicateState.FIRED,
            "resolved",
            (
                f"decision:{decision.decision_id}",
                f"action:{decision.action.value}",
                f"route:{decision.required_downstream_route.value}",
            ),
        ),),
    )

    return ManageTickPlan(
        position_id=decision.position_id,
        decision=decision,
        directive=directive,
        reason=reason,
        add_lane_deferred=add_lane_deferred,
        journal_entries=journal_entries,
        suppressed_action=(
            None if suppressed_by_mode is None else suppressed_by_mode.action
        ),
        add_intent=add_intent,
        cancel_resting=cancel_resting,
        lifecycle_transition=lifecycle,
        barrier_bank_suppressed=barrier_read.bank_suppressed_by,
        outlook=outlook,
        firing_facts=facts,
        flow_factor_evaluations=flow_factor_evaluations,
        producer_evaluations=(
            hard_evaluation,
            soft_evaluation,
            signal_evaluation,
            disqualifier_evaluation,
            adverse_evaluation,
            reversal_category_batch,
            reversal_evaluation,
            barrier_evaluation,
            zone_evaluation,
            add_evaluation,
            secondary_evaluation,
            scale_in_evaluation,
            lifecycle_evaluation,
            outlook_evaluation,
            resolver_evaluation,
        ),
        resolver_replay_inputs=ResolverReplayInputsV1(
            # 채점 모드 (schema 2): 선출 뒤의 억제까지 재현하려면 저장된 입력에 있어야 한다.
            manage_mode=manage_mode,
            degree_permits_alternate=degree_permits_alternate,
            risk_increase_conviction_permits=conviction_permits,
            time_axis_hold_permitted=time_axis_hold_permitted,
            realized_reduce_soften_permitted=realized_reduce_soften_permitted,
            p1_full_exit_overrides_protection_debt=True,
            manual_kill_overrides_degraded=frame.kill_exit_manual_origin,
            proposed_geometry=proposed_geometry,
            lifecycle_before=lifecycle.before,
            lifecycle_after=lifecycle_after,
        ),
        semantic_replay_input_json=semantic_replay_input_json,
        semantic_replay_code_digest=semantic_replay_code_digest,
    )


def _plan_has_ladder_rung(planned_add_leg: Optional[PlannedAddLeg]) -> bool:
    """True iff the plan carries a REAL fee-covered LADDER rung (a ``(low, high)`` band), NOT a
    permission-only PYRAMID plan (band None) that exists on every MOM/CONT tick (2026-07-23 #1-body).

    The two consumers that mean "a resting pullback rung exists" (the profit-stop cap ``scaling_cap_active``
    and the SCALE_IN_INVALIDATED rung-retirement) MUST use this — passing a raw ``is not None`` would treat
    the standing pyramid permission as a rung and (a) pin every stop at birth invalidation (defeat the #2
    breakeven/trail ratchet for 11/18 weapons — quant REFUTE S1) and (b) journal phantom CANCEL_RESTING
    no-ops (grok+quant). Consumers that mean "any add permission" (the classifier gate, the augmentation
    assembly) correctly keep the raw ``is not None``.
    """
    return planned_add_leg is not None and planned_add_leg.band is not None


def _planned_rung_is_live(
    planned_add_leg: Optional[PlannedAddLeg],
    frame: ManageFrame,
    max_favorable_r: Optional[float],
    giveback_cap_r: Optional[float],
) -> bool:
    """Is the planned pullback rung still a plan the market can reach, or has it been left behind?

    THE DEFECT (U15, 2026-09-14 원장 추적). ``payoff.scaling_cap_active`` phase 1 pins the stop at the
    birth invalidation for as long as a rung is PLANNED, and it had **no release condition other than
    the rung filling or expiring**. Measured cost: ``no_stop_candidate:rung_preserved`` was the single
    largest tighten blocker in the live give-back cohort — 18,605 of 24,109 ticks (77%) on one BNBUSDT
    short that peaked at **+6.47R** and closed **-0.31R** while ``breakeven_earned`` fired 11,492 times
    into a stop frozen at birth. Five of the six rung-dominated give-back losers had **zero** ADD fills,
    so phase 1 is the only thing that can have held them (with no fill, phase 2 returns False).

    WHY THE RELEASE IS NOT A PROFIT BAR. The first cut released on "the position proved itself"
    (peak >= ``min_proven_r``) and was refuted by this repo's own guard case
    (``test_a_tighten_is_capped_below_the_rung_so_the_2nd_entry_survives``): there the MARK SITS INSIDE
    the rung band (99, 101) at +1.2R, i.e. the 2nd entry is about to fill, and retiring the plan there
    re-creates the exact defect 대표님 flagged on 2026-07-22 — stopping out on the very dip the plan was
    waiting to buy. Profit alone does not make a rung dead; **distance from it** does.

    THE RULE. A pullback rung is dead when price can no longer RETURN to it without surrendering more
    of the peak than this position tolerates giving back. The tolerance is not a new number: it is the
    tick's own ``giveback_cap_r`` (the charter's LeBeau profit-milestone ladder, the same value
    ``EXHAUSTION_GIVEBACK`` fires on). So the condition is an internal-consistency one, not a threshold
    choice — if returning to the rung would cost more than the giveback cap, then by the time price got
    there EXHAUSTION_GIVEBACK would already be demanding a tighten, and the cap would be blocking the
    action the lattice has already decided to take.

    FAIL-SAFE: any missing input — no charter (so no R unit), no band, no peak, no cap — keeps the rung
    LIVE (returns True), i.e. the pre-U15 behaviour. A legacy/un-chartered position never retires a plan.
    """
    if planned_add_leg is None or planned_add_leg.band is None:
        return True
    charter = frame.position.charter
    if charter is None:
        return True
    band = planned_add_leg.band
    if len(band) != 2:
        return True
    stop_distance = getattr(charter, "stop_distance", None)
    entry_price = frame.position.entry_price
    values = (band[0], band[1], stop_distance, entry_price, max_favorable_r, giveback_cap_r)
    if any(
        value is None or not isinstance(value, (int, float)) or not math.isfinite(value)
        for value in values
    ):
        return True
    if stop_distance <= 0 or giveback_cap_r <= 0:
        return True
    # The band edge a retrace reaches FIRST (a LONG dip-buy is entered from above -> the band top;
    # a SHORT rally-sell from below -> the band bottom). Using the near edge is conservative: it is
    # the smallest retrace that fills the rung, so the rung stays live as long as possible.
    near_edge = max(band) if frame.position.side is Side.LONG else min(band)
    rung_favorable_r = (
        (near_edge - entry_price) if frame.position.side is Side.LONG else (entry_price - near_edge)
    ) / stop_distance
    return (max_favorable_r - rung_favorable_r) <= giveback_cap_r


def _secondary_no_attempt_reason(
    blocked_by_adverse_context: bool,
    latched: bool,
    consumed_secondary_ids: frozenset,
    config: AddConfig,
    unit_budget: "Optional[int]" = None,
    pullback_room_ok: bool = True,
    chase_beyond_band: bool = False,
) -> str:
    """Which typed reason a NON-attempted secondary add is journaled with (ADD-1).

    Ordered by precedence of cause: an adverse context blocks the lane outright, then the frame latch
    (this observation window already spent its unit), then the per-position unit cap (asked through
    the cap SSOT ``secondary_add_cap_reached``, never a second comparison here), then the B6 F-2 chase
    pin (asked through its own SSOT ``secondary.secondary_chase_beyond_band``), else the generic "no
    permission" — which after ADD-1 also covers the remaining trigger-quality refusals (no 확인봉, not a
    pullback zone, no fee-provable target) as well as a consumed rung / an unprovable band.
    """
    if blocked_by_adverse_context:
        return REASON_SECONDARY_ADD_BLOCKED_BY_CONTEXT
    if not pullback_room_ok:
        # S5 (grok S2 — 센서스 왜곡 방지): the room refusal is a DISTINCT cause; folding it into
        # the generic "no permission" would hide the P4 structure gate from the journal census
        # entirely. M2-2: the read behind this reason is now the PULLBACK room (structure BEHIND the
        # position), not the continuation runway — the reason STRING is deliberately unchanged so
        # the existing census keeps one continuous series across the fix (the bucket still means
        # "the structure gate refused this scale-in", only judged by the right yardstick).
        return REASON_SECONDARY_ADD_NO_BARRIER_ROOM
    if latched:
        return REASON_SECONDARY_ADD_FRAME_LATCHED
    if secondary_add_cap_reached(consumed_secondary_ids, config, unit_budget=unit_budget):
        return REASON_SECONDARY_ADD_CAP_REACHED
    if chase_beyond_band:
        return REASON_SECONDARY_ADD_CHASE_BEYOND_BAND
    return REASON_SECONDARY_ADD_NO_PERMISSION


def _scale_in_invalidation_facts(
    *,
    planned_add_leg_present: bool,
    firing_situations: frozenset[Situation],
    observed_at: datetime,
    frame_id: str,
) -> Tuple[SituationFact, ...]:
    """0-or-1 ``SCALE_IN_INVALIDATED`` fact (42j-b, pure).

    Fires only when an unconsumed planned add rung exists AND at least one P1/P2 thesis-invalidation
    fact (:data:`_SCALE_IN_INVALIDATION_TRIGGERS`) fired this tick. A martingale (no planned rung) or
    an intact thesis (no trigger) abstains. The fact is P2/CANCEL_RESTING; because every trigger
    out-ranks it, the resolver suppresses it and the companion lane retires the rung (never a main
    elected CANCEL_RESTING).
    """
    if not planned_add_leg_present:
        return ()
    fired = sorted(
        (s.value for s in firing_situations & _SCALE_IN_INVALIDATION_TRIGGERS)
    )
    if not fired:
        return ()
    return (
        SituationFact(
            situation=Situation.SCALE_IN_INVALIDATED,
            observed_at=observed_at,
            evidence_refs=(f"frame:{frame_id}", *(f"invalidated_by:{name}" for name in fired)),
        ),
    )


def _decision_journal(decision: ManageDecision, reason: str) -> ManageJournalEntry:
    return ManageJournalEntry(
        position_id=decision.position_id,
        decision_id=decision.decision_id,
        situation=decision.situation.value,
        action=decision.action.value,
        route=decision.required_downstream_route.value,
        reason=reason,
    )


def _augmentation_situation(add_facts: Tuple) -> Situation:
    """The elected P5 add situation among the add facts (for the augmentation journal label)."""
    add_decision = resolve_manage_action(
        "aug", "aug", 0, add_facts, degree_permits_alternate=False
    )
    return add_decision.situation


def _assemble_augmentation_add_intent(
    add_facts: Tuple,
    frame: ManageFrame,
    position,
    lifecycle: LifecycleTransition,
    *,
    cell_key: Optional[CellKey],
    planned_add_leg: Optional[PlannedAddLeg],
    candles: Sequence[CandleBar],
    config: AddConfig,
    pyramid_target_near_edge: Optional[float],
    now: datetime,
    directive_ttl_sec: float,
    max_add_quantity: Optional[float] = None,
    degree_permits_alternate: bool = False,
    risk_increase_conviction_permits: bool = False,
    secondary_read: Optional[FreshScenarioRead] = None,
    retest_level_band: Optional[Tuple[float, float]] = None,
) -> Optional[ManageIntent]:
    """Assemble the augmentation ManageIntent from the P5 add facts (parallel to a protective elect).

    ``degree_permits_alternate`` (P2-M6 #4) exists because the P5 families differ in HOW they
    reach ``ADD_PARTIAL``: LADDER/PYRAMID have it as their BASE action, while
    ``SECONDARY_SIGNAL_SUPPORTS`` has ``HOLD`` as its base and ADD only as the conviction alternate
    (``priority._POLICY``). Defaulting to ``False`` keeps every pre-#4 caller byte-identical; the
    secondary attempt threads the tick's real conviction verdict (S10: as the risk-increase
    co-judge beside the degree) so a support add still requires live
    conviction. ``secondary_read`` supplies that family's own band (never the ladder's).

    Resolves an ADD-only decision (only the P5 add facts are ranked, so ADD_PARTIAL is elected),
    stamps the add-band geometry, and builds the rung-stable :class:`ManageIntent`. Returns ``None``
    when no P5 add fact fired, the cell_key / planned leg is absent, the cell_key side mismatches, or
    no add band can be anchored — a visible no-op, never a fabricated add.

    Idempotency scope (quant REFUTE S2 — do not over-state): the intent is byte-identical in
    identity/digest to the ADD_PARTIAL-elected path for the SAME (position_id, planned_add_leg_id,
    position_version, add_band). For a ``PLANNED_LADDER_READY`` rung the band is the planned leg's
    verbatim ``LegSpec.band``, so a same-version re-assembly dedups at 07's exactly-once ledger. For a
    ``PYRAMID_PROOF_READY`` rung the band is the DYNAMIC ``pyramid_add_band`` (drifts as a new bar
    closes), so a later-bar re-fire yields a DIFFERENT digest / add_coid — its cross-fire guard is
    NOT 07 dedup but the 06 R4'' re-approval (blended ``no_addable_quantity`` / ``protection_debt`` /
    the ``position_version`` bump + ``leg_already_consumed`` after the fill marks the rung consumed).
    """
    if not add_facts or cell_key is None or planned_add_leg is None:
        return None
    if cell_key.side is not frame.position.side:
        return None
    if max_add_quantity is not None and max_add_quantity <= 0:
        return None  # PYR-1: the proof cushion affords no unit this tick (no add is assembled)
    add_decision = resolve_manage_action(
        position.position_id,
        frame.frame_id,
        position.position_version,
        add_facts,
        degree_permits_alternate=degree_permits_alternate,
        risk_increase_conviction_permits=risk_increase_conviction_permits,
        proposed_geometry=None,
        lifecycle_before=lifecycle.before,
        lifecycle_after=lifecycle.after,
    )
    if add_decision.action is not ManageAction.ADD_PARTIAL:
        return None
    add_band = _add_band_candidate(
        add_decision.situation,
        frame,
        planned_add_leg,
        candles,
        config,
        secondary_read=secondary_read,
        retest_level_band=retest_level_band,
    )
    if add_band is None:
        return None
    add_decision = resolve_manage_action(
        position.position_id,
        frame.frame_id,
        position.position_version,
        add_facts,
        degree_permits_alternate=degree_permits_alternate,
        risk_increase_conviction_permits=risk_increase_conviction_permits,
        proposed_geometry=ProposedGeometry(
            add_band=add_band,
            # ``planned_add_leg`` here is ALREADY the elected mode's permission (the caller selects it
            # via ``_elected_add_permission`` before invoking this assembler), so a SECONDARY attempt
            # reads its objective off the secondary rung — ADD-1 S3.
            take_profit_price=_add_target_candidate(
                add_decision.situation,
                planned_add_leg,
                pyramid_target_near_edge,
            ),
        ),
        lifecycle_before=lifecycle.before,
        lifecycle_after=lifecycle.after,
    )
    return build_add_intent(
        add_decision,
        frame,
        cell_key=cell_key,
        planned_add_leg_id=planned_add_leg.leg_id,
        ladder_entry_near_edge=planned_add_leg.ladder_entry_near_edge,
        # TTL bound to the EVIDENCE watermark (the frame's coherent observation instant), NOT wall
        # ``now``: a frame that was fresh at assembly but sat in the durable outbox must not keep a live
        # ADD intent measured from a later wall read — the expiry now counts from the evidence time, so
        # a stale-evidence ADD is born already-expired (or expires sooner) and the intent reaper drops
        # it rather than firing a risk increase on stale evidence.
        created_at=frame.observed_at,
        ttl_sec=directive_ttl_sec,
        max_add_quantity=max_add_quantity,
    )


def _assemble_cancel_resting_directive(
    scale_in_facts: Tuple[SituationFact, ...],
    frame: ManageFrame,
    position,
    lifecycle: LifecycleTransition,
    *,
    planned_add_leg: "PlannedAddLeg",
) -> Optional[CancelRestingDirective]:
    """Assemble the companion CancelRestingDirective from the lone SCALE_IN_INVALIDATED fact (42j-b).

    Resolves an ADD-free decision over ONLY the SCALE_IN_INVALIDATED fact — so CANCEL_RESTING is the
    elected action (no higher-ranked exit to suppress it here) — then builds the declarative
    planned-rung retirement directive keyed on the scenario's ``planned_add_leg_id``. Returns ``None``
    when no scale-in fact fired (defensive) or the resolved action is unexpectedly not CANCEL_RESTING.
    The rung retirement is a durable scenario-store state transition the app lands; this only names it.
    """
    if not scale_in_facts:
        return None
    cancel_decision = resolve_manage_action(
        position.position_id,
        frame.frame_id,
        position.position_version,
        scale_in_facts,
        degree_permits_alternate=False,
        proposed_geometry=None,
        lifecycle_before=lifecycle.before,
        lifecycle_after=lifecycle.after,
    )
    if cancel_decision.action is not ManageAction.CANCEL_RESTING:
        return None
    return build_cancel_resting_directive(
        cancel_decision,
        frame,
        planned_add_leg_id=planned_add_leg.leg_id,
        reason=REASON_CANCEL_RESTING_ASSEMBLED,
    )


def more_protective_stop(
    side: Side, a: Optional[float], b: Optional[float]
) -> Optional[float]:
    """The more protective of two candidate stops (the sole non-``None``, or ``None`` for neither).

    Side-aware in the no-retreat direction the CAS enforces: for a LONG a HIGHER stop locks more
    profit (``max``); for a SHORT a LOWER stop (``min``). So the elected candidate is always the
    tighter protection, never an alphabetical accident.
    """
    candidates = [c for c in (a, b) if c is not None]
    if not candidates:
        return None
    return max(candidates) if side is Side.LONG else min(candidates)


def _tighten_invades_add_band(
    side: Side, tighten_stop: float, add_band: Tuple[float, float]
) -> bool:
    """Whether a post-tighten protective stop invades the add band (42j-c #1) — mirrors 06 F3 exactly.

    Exact complement of ``risk.management`` F3 (``add_band_crosses_stop``): for a LONG the stop must
    clear the WHOLE band on the profit side (``stop < band_low``), for a SHORT (``stop > band_high``).
    An invasion (the stop NOT clearing the band) means an add filling anywhere in the band would already
    sit past the just-raised stop, so the augmentation add is suppressed here (and would be denied at 06
    anyway). The boundary is STRICT — a stop exactly at the near band edge invades (same strict
    ``<`` / ``>`` as F3), so the pure suppression and the 06 backstop can never disagree at the edge.
    """
    band_low, band_high = add_band
    if side is Side.LONG:
        return not tighten_stop < band_low
    return not tighten_stop > band_high


def _runner_slack_mult(
    firing_situations: frozenset[Situation],
    max_favorable_r: Optional[float],
    config: PayoffConfig,
    *,
    current_regime: Optional[MarketRegime] = None,
    continuation_intact: bool = False,
    proof_r: Optional[float] = None,
    barrier_rejection_observed: bool = False,
) -> float:
    """Winner-runner trail slack multiplier — a 3-tier trend-strength dial (1.0 = pre-S2 byte-identical).

    Loosen the structure-anchored trail's ATR buffer ONLY for a CONFIRMED live runner: TREND_ALIVE
    or HEALTHY_PULLBACK firing on a position already past ``min_proven_r`` (the system's existing
    "proven runner" bar). EXHAUSTION_GIVEBACK is mutually exclusive with TREND_ALIVE/HEALTHY_PULLBACK —
    all three derive from the single tri-state ``exhausted`` giveback flag — so a runner giving back its
    peak can never reach the confirm set and its trail stays tight.

    Three tiers (2026-07-25 missed_runner fix — the binary 1.0/1.5 cut winners on normal pullbacks):
      * **STRONG (``trail_runner_slack_strong``, wide)** — a proven runner in a TREND regime with
        continuation structure intact. This is the pullback-survival room a trending winner needs: the
        regime (not the instantaneous momentum) is the trend read, because a HEALTHY_PULLBACK has
        momentum<0 BY DEFINITION, so a momentum gate would deny room exactly when the pullback is cutting
        the winner. ``continuation_intact`` (the caller's B1 ``barrier_room_ok`` — same major-VPVR SSOT)
        withholds the wide tier when price is about to stall at an opposing barrier / the book is unusable.
      * **MID (``trail_runner_slack``, 1.5)** — a proven runner NOT in a strong-trend regime, or with
        structure caution (barrier ahead / rejection). The pre-fix behaviour, preserved.
      * **TIGHT (1.0)** — not a proven runner, or EXHAUSTION_GIVEBACK is handing back the peak.
    The dial is PURE WIDENING: a proven runner never gets a slack below the 1.5 mid tier (== pre-fix), so
    no case tightens vs today. Defaults are FAIL-CLOSED (3렌즈 §3-J): ``current_regime=None`` and
    ``continuation_intact=False`` both resolve to the pre-fix 1.5 mid tier, so a caller that omits the new
    reads is byte-identical to S2 AND never gets the wide upgrade by default (symmetric with the pyramid
    ``barrier_room_ok`` fail-closed read the live caller threads).

    ``proof_r`` (charter S2) is the position's own proven-runner bar; ``None`` = the book's
    ``min_proven_r``. It must be the SAME bar the trail's earned-progress gate uses, else a position
    could be granted runner slack the trail then refuses to apply (or vice versa).
    """
    # Defense-in-depth (safety-auditor §3-J): TREND_ALIVE/HEALTHY_PULLBACK and EXHAUSTION_GIVEBACK are
    # mutually exclusive TODAY (all derive from the single tri-state ``exhausted`` in soft_facts), so
    # a giving-back runner already cannot reach the confirm set below. Make that guarantee EXPLICIT so
    # a future classifier edit that let a giveback fact co-fire can never silently loosen the trail of
    # a runner that is handing back its peak. This is ALSO the wide tier's giveback governor (NOT a hard
    # 0.5R cap — 3렌즈 §3-N): once giveback exceeds the exhaustion cap the slack switches to 1.0 and the
    # trail STARTS re-tightening, so the wide tier only applies while a runner is not yet reversing; the
    # realized peak-to-exit giveback is ~0.5R + the still-standing wide buffer (paper-measured, not capped).
    if Situation.EXHAUSTION_GIVEBACK in firing_situations:
        return 1.0
    runner_confirmed = bool(
        firing_situations & {Situation.TREND_ALIVE, Situation.HEALTHY_PULLBACK}
    )
    proven_bar = config.min_proven_r if proof_r is None else proof_r
    is_proven_runner = (_finite(max_favorable_r) or 0.0) >= proven_bar
    if not (runner_confirmed and is_proven_runner):
        return 1.0
    # Structure caution: a barrier rejection was OBSERVED this bar (fired fact OR an S3
    # approach-suppressed bank — the observation survives the judgment), or there is no runway ahead
    # (barrier too close / unusable book). Withhold the WIDE tier — keep the pre-fix 1.5 mid tier
    # (never tighter). Keying only on the fact would let the S3 suppression widen the very trail
    # that the suppression's own risk argument assumes keeps governing (safety REFUTE S2).
    structure_caution = (
        Situation.PROFIT_BARRIER_REJECTION in firing_situations
        or barrier_rejection_observed
        or not continuation_intact
    )
    if current_regime is MarketRegime.TREND and not structure_caution:
        return config.trail_runner_slack_strong
    return config.trail_runner_slack


def _tighten_stop_candidate(
    situation: Situation,
    frame: ManageFrame,
    *,
    level_book: LevelBook,
    candles: Sequence[CandleBar],
    conviction: Conviction,
    config: PayoffConfig,
    bars_held: Optional[int],
    max_favorable_r: Optional[float],
    planned_add_leg=None,
    firing_situations: frozenset[Situation] = frozenset(),
    current_regime: Optional[MarketRegime] = None,
    continuation_intact: bool = False,
    barrier_rejection_observed: bool = False,
    giveback_cap_r: Optional[float] = None,
) -> StopCandidateOutcome:
    """The protective stop a TIGHTEN_STOP decision proposes, or an ATTRIBUTED abstain (F8).

    BREAKEVEN_EARNED -> :func:`~auto_trade.position.payoff.breakeven_stop` after its R gate.
    Elapsed bars are not an election condition. Every other
    profit-protect tighten -> :func:`~auto_trade.position.payoff.runner_trail_stop`, the structure-
    anchored volatility trail (EXHAUSTION_GIVEBACK and the now-authorized TREND_ALIVE P4 seam; the
    latter carries the S2 runner slack via ``_runner_slack_mult``). Both payoff producers already
    abstain (``None``) on a missing anchor / no-retreat
    non-improvement, so this is a thin dispatch, not a second policy.

    BE policy (S1 fix, not an alphabetical accident): BREAKEVEN_EARNED shares ``P3 + TIGHTEN_STOP``
    with EXHAUSTION_GIVEBACK, and the resolver's ``situation.value`` tiebreak always ELECTS
    BREAKEVEN_EARNED. But the net-BE stop is a FLOOR near entry, so on a runner it is routinely
    LOOSER (further from price) than the structure trail — electing BE's geometry alone would install
    the weaker protection. So on a BE elect we compute BOTH candidates and keep the MORE protective
    one (side-aware), the same protection the CAS would ratchet to.

    THE MERGE IS UNCONDITIONAL (2렌즈 S1, 2026-07-26). It used to be gated on EXHAUSTION_GIVEBACK
    co-firing, which meant a BE elect WITHOUT exhaustion never even computed the trail: a proven
    winner whose BE producer abstained (no survived-bar count, or the stop already at net-BE) got NO
    stop advance at all — frozen for as long as BE kept winning the P3 election — and the census
    blamed the BE producer's ``below_proof`` while a perfectly good trail level sat uncomputed. Always
    merging cannot loosen anything: ``more_protective_stop`` returns the lone non-``None`` candidate
    when only one exists, and whatever survives still passes the SAME earned-progress + noise floor,
    rung cap, and no-retreat CAS funnel.

    ABSTAIN ATTRIBUTION (F8 + the RUN-1 stage split): the returned :class:`StopCandidateOutcome`
    carries the stage that abstained, and each stage owns its OWN codes so they can never be confused
    in the census — producer (``no_anchor`` / ``below_proof`` / ``no_improvement``), earned-progress +
    noise floor (``below_proof`` / ``peak_unavailable`` / ``floor_no_improvement`` / ``floor_unusable``),
    rung cap (``rung_preserved`` / ``rung_cap_unavailable``). The caller journals it as
    ``no_stop_candidate:<code>``. On a BE∩EXHAUSTION co-fire where BOTH producers abstain, the reported
    reason is the BE producer's: BREAKEVEN_EARNED is the ELECTED situation and the trail is only its
    supplement here.

    WHY THE STAGE MATTERS (measured): a lone ``no_improvement`` used to mean either "the structure
    anchor never advanced past the recorded stop" (producer) or "it advanced and the noise-floor clamp
    took it back inside" (floor) — 25% of the live tighten census behind one string with two opposite
    remedies (loosen the trail vs. resize the floor). The three stages run in a fixed order here, so
    each ``None`` is attributable to exactly one of them.
    """
    # S2: this lane's proof bar is the POSITION's, not the runtime's — the charter normalizes the
    # book constant into the units of THIS position's stop.
    #
    # M1-1 (2026-09-03) split WHICH book constant each stage normalizes, so the older claim that
    # every consumer here shares one bar is no longer true and is corrected rather than left to
    # mislead: this ``proof_r`` is ``config.min_proven_r`` (0.5R — the shared proof SSOT) and it feeds
    # the runner SLACK tier and the exit-substitute floor below. The earned-progress gate inside
    # ``noise_floored_stop_outcome`` reads the TRAIL's own, lower bar (``config.trail_proof_r``, 0.2R)
    # off the same frame's charter — deliberately, because arming a risk-REDUCING trail must never be
    # gated as late as a risk-INCREASING pyramid (``PayoffConfig`` enforces
    # ``trail_proof_r <= min_proven_r``).
    proof_r = effective_proof_r(frame.position.charter, config.min_proven_r)
    runner_slack_mult = _runner_slack_mult(
        firing_situations,
        max_favorable_r,
        config,
        current_regime=current_regime,
        continuation_intact=continuation_intact,
        proof_r=proof_r,
        barrier_rejection_observed=barrier_rejection_observed,
    )
    charter = frame.position.charter
    if (
        charter is not None and charter.tp1_target is not None
        and frame.position.partial_budget_exhausted
        and situation in {Situation.TREND_ALIVE, Situation.HEALTHY_PULLBACK}
        and charter.runner_policy != "structure_trail"
    ):
        return StopCandidateOutcome(None, "runner_policy_no_structure_trail")
    trail = runner_trail_stop_outcome(
        frame, level_book, candles, conviction, config,
        runner_slack_mult=runner_slack_mult,
    )
    if situation is Situation.BREAKEVEN_EARNED:
        be = breakeven_stop_outcome(frame, bars_held, config)
        candidate = more_protective_stop(frame.position.side, be.stop, trail.stop)
        # Attribution on a DOUBLE abstain (grok S2, 2026-07-26): BOTH producers blocked, so recording
        # only the elected situation's producer would delete the trail's blocker from the census — the
        # very question this slice exists to answer ("BE was not earned AND there was no anchor" is a
        # different diagnosis from "BE was not earned"). The ELECTED producer's code stays FIRST so a
        # consumer bucketing on the primary code (prefix match) is unaffected; the trail's is appended
        # as ``+trail:<code>``. Identical codes collapse to one — a duplicated code carries no
        # information and would only split the census bucket. When only one producer abstained the
        # other supplied a candidate, so no abstain reason is emitted at all.
        candidate_reason = (
            be.reason
            if be.reason == trail.reason
            else f"{be.reason}+trail:{trail.reason}"
        )
    else:
        candidate = trail.stop
        candidate_reason = trail.reason
    peak_lock = None
    charter = frame.position.charter
    if (
        situation is Situation.EXHAUSTION_GIVEBACK
        and charter is not None
        and _finite(max_favorable_r) is not None
        and max_favorable_r >= proof_r
        and _finite(giveback_cap_r) is not None
        and giveback_cap_r > 0
        and math.isfinite(charter.stop_distance)
        and charter.stop_distance > 0
    ):
        side = frame.position.side
        lock = frame.position.entry_price + (
            (1 if side is Side.LONG else -1)
            * (max_favorable_r - giveback_cap_r) * charter.stop_distance
        )
        if math.isfinite(lock) and lock > 0 and stop_at_or_beyond(
            side, lock, net_breakeven_price(side, frame.position.entry_price, config)
        ):
            # A crossed peak lock can bank only while a partial has budget. Once spent,
            # keep the structure candidate flowing through the unchanged noise floor.
            if math.isfinite(frame.mark_price) and frame.mark_price > 0:
                if stop_at_or_beyond(side, lock, frame.mark_price):
                    floor = frame.position.partial_residual_floor
                    if not frame.position.partial_budget_exhausted and (
                        floor is None or frame.position.open_quantity - floor > 1e-12
                    ):
                        return StopCandidateOutcome(None, "peak_lock_crossed")
                else:
                    peak_lock = lock
                    candidate = more_protective_stop(side, candidate, peak_lock)
    if candidate is None:
        return StopCandidateOutcome(None, candidate_reason)
    # EXIT-SUBSTITUTE CARVE-OUT (2-lens review finding #2). SCENARIO_EXPIRED / TIME_BUDGET_EXHAUSTED
    # have a FULL_EXIT base that is SOFTENED to this tighten ("타임청산 전에 수익권이면 좀 더 홀드").
    # Here the trail is not an opportunistic profit-protect — it is the PROTECTION STANDING IN FOR A
    # FLATTEN. If the earned-progress gate abstained, the softened flatten would degrade to a plain
    # HOLD: the position keeps running past its own deadline with neither an exit nor a ratchet,
    # which is strictly worse than either branch the policy intended. The gate exists to stop a YOUNG
    # position being strangled, and a position past its deadline is by definition not young, so the
    # gate simply does not apply. The noise-floor CLAMP still does — a stop inside the fee band is
    # never acceptable, whatever elected it.
    proven = (
        max_favorable_r
        if not is_exit_substitute_tighten(situation)
        else max(proof_r, _finite(max_favorable_r) or proof_r)
    )
    # THE NOISE FLOOR (2026-07-22 실사고): every tighten candidate — trail, breakeven, and the
    # more-protective merge of both — leaves through here, so the floor is enforced ONCE for the
    # whole class rather than re-derived per producer. Without it the trail crushed a -1.027%
    # entry stop to -0.032% (inside the round-trip fee) and killed swing positions in 5-8 minutes.
    floored = noise_floored_stop_outcome(frame, candles, config, candidate, proven)
    if peak_lock is not None and floored.reason in (
        STOP_CANDIDATE_ACCEPTED, STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT,
    ):
        # U15's entry-relative net-BE exemption extends to the elected giveback's peak
        # lock (both cost and ATR), never to the unfloored structure candidate beyond it.
        current_stop = frame.position.current_stop
        if current_stop is None or not stop_at_or_beyond(
            frame.position.side, current_stop, peak_lock
        ):
            floored = StopCandidateOutcome(
                more_protective_stop(frame.position.side, floored.stop, peak_lock),
                STOP_CANDIDATE_ACCEPTED,
            )
    if floored.stop is None:
        return floored
    # RUNG 보존 (대표님 2026-07-22): 2차 진입이 아직 계획돼 있으면 스톱은 그 구간 바깥까지만
    # 올라간다. 이게 없으면 되돌림을 사려던 바로 그 딥에서 자기 스톱에 먼저 털려 2차가 영원히
    # 체결되지 못한다 — 사다리와 이익보호가 서로를 무효화하던 모순.
    # 2차 진입이 계획 중이거나, 방금 체결됐는데 확대된 포지션이 아직 자기 평단에서 증명되지
    # 않았으면 스톱은 무효화까지만 (대표님 "2차 체결하고나서 바로 0.001퍼만에 손절나가지 않도록").
    # rung_planned = a REAL fee-covered ladder rung, NOT a permission-only PYRAMID plan (which exists on
    # every MOM/CONT tick and would pin every stop at birth invalidation, defeating the #2 ratchet).
    # U15: the cap holds only while the rung is planned AND still LIVE. ``rung_preserved`` was the
    # largest tighten blocker in the live give-back cohort (one position held 77% of its ticks at
    # birth invalidation through a +6.47R peak, closing -0.31R) because phase 1 had no release at
    # all. ``_planned_rung_is_live`` supplies one, and it fails safe to "live" on any missing input,
    # so a rung the market is still near — the 2026-07-22 case — keeps capping exactly as before.
    # Phase 2 (a rung that actually filled) keeps its blended-average test inside ``scaling_cap_active``.
    cap_active = scaling_cap_active(
        frame,
        candles,
        config,
        _plan_has_ladder_rung(planned_add_leg)
        and _planned_rung_is_live(planned_add_leg, frame, max_favorable_r, giveback_cap_r),
    )
    return rung_preserving_stop_outcome(
        frame.position.side,
        floored.stop,
        frame.position.current_stop,
        cap_active,
        frame.position.invalidation_price,
    )


def _add_band_candidate(
    situation: Situation,
    frame: ManageFrame,
    planned_add_leg: Optional[PlannedAddLeg],
    candles: Sequence[CandleBar],
    config: AddConfig,
    secondary_read: Optional[FreshScenarioRead] = None,
    retest_level_band: Optional[Tuple[float, float]] = None,
) -> Optional[Tuple[float, float]]:
    """The add band a P5 ADD decision proposes, or ``None`` to abstain.

    Each P5 mode owns its OWN geometry — the selection is by ELECTED situation, never a shared
    fallback, so one mode can never silently borrow another's band:

    * PLANNED_LADDER_READY re-uses the planned rung's band verbatim (single source — the same
      ``LegSpec.band`` the fact fired on);
    * PYRAMID_PROOF_READY computes the structure-anchored dynamic pullback band
      (:func:`~auto_trade.position.adds.pyramid_add_band`);
    * SECONDARY_SIGNAL_SUPPORTS (P2-M6 ②) uses the FRESH SCENARIO's own declared entry band, clipped
      at the parent's protective stop (:func:`~auto_trade.position.secondary.secondary_add_band`).
      Re-using the ladder rung here is exactly what the contract forbids ("기존 ladder geometry를
      증거 없이 재사용"), which is why this branch reads the elected read and not ``planned_add_leg``.

    A missing plan / read, or no structural anchor, yields ``None`` (the caller journals a visible
    skip, never fabricates a band).
    """
    if situation is Situation.SECONDARY_SIGNAL_SUPPORTS:
        return None if secondary_read is None else secondary_add_band(frame, secondary_read)
    if planned_add_leg is None:
        return None
    if situation is Situation.PLANNED_LADDER_READY:
        return planned_add_leg.band
    if situation is Situation.PYRAMID_PROOF_READY:
        return pyramid_add_band(
            frame, candles, config, retest_level_band=retest_level_band
        )
    return None


def _add_target_candidate(
    situation: Situation,
    elected_add_leg: Optional[PlannedAddLeg],
    pyramid_target_near_edge: Optional[float],
) -> Optional[float]:
    """Fixed reward coordinate owned by the selected ADD mode, or None for open runway.

    ``elected_add_leg`` must be the permission the ELECTED mode owns (``_elected_add_permission``),
    not the ladder plan by default: a SECONDARY election carries its objective on ITS OWN permission.

    ADD-1 S3: ``SECONDARY_SIGNAL_SUPPORTS`` used to fall through to ``None`` here, which is what made
    06's ``target_reward_under_fee_floor`` inert for the whole family (the gate skips a ``None``
    target). The dead branch and the "economics are re-derived by 06" comment that justified it are
    both gone — the permission now carries the fresh scenario's own target.
    """
    if situation is Situation.PYRAMID_PROOF_READY:
        return pyramid_target_near_edge
    if situation in (
        Situation.PLANNED_LADDER_READY,
        Situation.SECONDARY_SIGNAL_SUPPORTS,
    ):
        return None if elected_add_leg is None else elected_add_leg.target_near_edge
    return None


def _elected_add_permission(
    situation: Situation,
    planned_add_leg: Optional[PlannedAddLeg],
    secondary_add_leg: Optional[PlannedAddLeg],
) -> Optional[PlannedAddLeg]:
    """The add PERMISSION owned by the elected P5 mode (P2-M6 ②).

    ``SECONDARY_SIGNAL_SUPPORTS`` consumes its OWN ``secondary:<scenario_id>`` rung; LADDER/PYRAMID
    consume the scenario rung / pyramid unit. Selecting by elected situation (rather than falling back
    to ``planned_add_leg``) is what keeps the three leg namespaces from consuming each other's rung —
    a secondary add must never mark a planned ladder leg as spent.
    """
    if situation is Situation.SECONDARY_SIGNAL_SUPPORTS:
        return secondary_add_leg
    return planned_add_leg


def _assemble_add_intent(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    cell_key: Optional[CellKey],
    planned_add_leg: Optional[PlannedAddLeg],
    now: datetime,
    directive_ttl_sec: float,
    max_add_quantity: Optional[float] = None,
) -> tuple[Optional[ManageIntent], str]:
    """RISK_INCREASE lane: assemble the quantity-free ManageIntent for an ADD_PARTIAL decision.

    Returns ``(intent, "add_intent_assembled")`` when the cell_key + planned add leg + add-band
    geometry are all present (and the cell_key side matches the position); otherwise
    ``(None, "add_lane_deferred_42i:<cause>")`` — a visible typed skip, never a crash. 07 submission
    is 42i-g; this only assembles the intent (exposed on the tick plan). ``planned_add_leg.leg_id`` is
    the SCENARIO add-leg id 06 keys ``leg_already_consumed`` on (judgment 2), distinct from the
    physical parent leg the intent's ``leg_id`` carries.

    M2-4: each refusal names its OWN cause (:func:`add_lane_deferred_reason`). The five were one
    string, so 366 live deferrals were unattributable even though "no learning cell", "no permission",
    "no band" and "no quantity" call for four different investigations.
    """
    if cell_key is None:
        return None, add_lane_deferred_reason(ADD_DEFER_NO_CELL_KEY)
    if planned_add_leg is None:
        return None, add_lane_deferred_reason(ADD_DEFER_NO_PERMISSION)
    if cell_key.side is not frame.position.side:
        return None, add_lane_deferred_reason(ADD_DEFER_CELL_KEY_SIDE_MISMATCH)
    geometry = decision.proposed_geometry
    if geometry is None or geometry.add_band is None:
        return None, add_lane_deferred_reason(ADD_DEFER_NO_ADD_BAND)
    if max_add_quantity is not None and max_add_quantity <= 0:
        # PYR-1: the proof cushion affords no unit (favorable_r sits exactly at the proof gate) — a
        # visible deferral, never an intent whose only possible 06 outcome is a denial.
        return None, add_lane_deferred_reason(ADD_DEFER_NO_QUANTITY)
    intent = build_add_intent(
        decision,
        frame,
        cell_key=cell_key,
        planned_add_leg_id=planned_add_leg.leg_id,
        ladder_entry_near_edge=planned_add_leg.ladder_entry_near_edge,
        max_add_quantity=max_add_quantity,
        # TTL bound to the EVIDENCE watermark (frame.observed_at = coherent watermark), NOT wall ``now``
        # — a stale-evidence ADD is born already-expired so the intent reaper drops it (see the sibling
        # assembler above; one TTL-binding rule, no dual standard).
        created_at=frame.observed_at,
        ttl_sec=directive_ttl_sec,
    )
    return intent, REASON_ADD_INTENT_ASSEMBLED


def _cap_partial_directive_to_runner_floor(
    directive: ReduceDirective,
    frame: ManageFrame,
) -> tuple[Optional[ReduceDirective], str]:
    """Make the durable runner-floor cap part of the pure, replayable plan.

    The app executor still rechecks the same floor immediately before its paper fill, but it must not
    be the first place that changes quantity: the decision journal and semantic replay digest are
    produced from this plan.  An exhausted floor is an attributed no-effect tick, not an executable
    REDUCE expectation.  A non-exhausted cap rewrites both quantity and residual together.
    """

    position = frame.position
    floor = position.partial_residual_floor
    if floor is None:
        return directive, REASON_ACCEPTED
    allowed = position.open_quantity - floor
    if allowed <= 1e-12:
        return None, REASON_PARTIAL_BUDGET_EXHAUSTED
    if directive.approval.quantity <= allowed + 1e-12:
        return directive, REASON_ACCEPTED
    approval = replace(directive.approval, quantity=allowed)
    return (
        replace(
            directive,
            approval=approval,
            supersede=replace(
                directive.supersede,
                residual_quantity=position.open_quantity - allowed,
                full_close=False,
            ),
        ),
        REASON_ACCEPTED,
    )


def _assemble_directive(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    now: datetime,
    directive_ttl_sec: float,
    tighten_abstain: Optional[str] = None,
) -> tuple[Optional[ManageProtectiveDirective], str]:
    """Route a NONE / RISK_REDUCE decision to the matching 42f assembler; return (directive, reason).

    The RISK_INCREASE (ADD) lane is handled separately by :func:`_assemble_add_intent` (it produces a
    ManageIntent, not a protective directive), so this only sees HOLD and the risk-reducing actions.

    ``tighten_abstain`` is the candidate lane's abstain code (F8) — the caller's
    :func:`_tighten_stop_candidate` result — used to journal WHICH of the four stop-advance blockers
    fired. ``None`` (the default) keeps the legacy bare ``no_stop_candidate`` reason.
    """
    route = decision.required_downstream_route
    if route is DownstreamRoute.NONE:
        return None, REASON_HOLD

    action = decision.action
    if action in (ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY):
        # EXIT_ONLY (a fired REVERSAL_EVIDENCE) is a TERMINAL flatten only. The opposite (reverse)
        # entry must re-enter through a fresh 03->07 pipeline in a NEW frame (Goal §1 REVERSE / §9 #5);
        # 08 never emits an opposite entry here, so "종결 전 반대 진입 0" holds — the reverse re-entry
        # is M6's (secondary/reverse) responsibility, not this flatten assembler's.
        directive = build_flatten_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        return directive, REASON_ACCEPTED
    if action is ManageAction.PARTIAL_EXIT:
        directive = build_reduce_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        return directive, REASON_ACCEPTED
    if action is ManageAction.TIGHTEN_STOP:
        geometry = decision.proposed_geometry
        if geometry is None or geometry.stop_price is None:
            # A profit-protect TIGHTEN fired but no protective stop candidate could be computed /
            # improved: journal a visible, ATTRIBUTED skip (never crash build_tighten_directive on a
            # None stop).
            return None, no_stop_candidate_reason(tighten_abstain)
        outcome = build_tighten_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        if outcome.directive is None:
            # ACCEPTED-then-REJECTED: the candidate lane produced a level and the CAS funnel refused
            # it. Its bare gate name (``stale_version`` / ``no_improvement``) collides verbatim with
            # the candidate lane's own abstain vocabulary and carries no ``no_stop_candidate`` prefix,
            # so a census reading either bucket would MISS it entirely. Name the class and the gate.
            return None, f"{REASON_STOP_CANDIDATE_REJECTED}:{outcome.reason}"
        return outcome.directive, outcome.reason
    if action is ManageAction.REARM_PROTECTION:
        outcome = build_rearm_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        return outcome.directive, outcome.reason
    if action is ManageAction.PROTECT_OR_EXIT:
        outcome = build_protect_or_exit_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        return outcome.directive, outcome.reason
    # CANCEL_RESTING (MF6, 42j-b) is BUILT — but it is a COMPANION action, never the MAIN elected
    # action: its SCALE_IN_INVALIDATED producer always co-fires a higher-ranked exit (P1 FULL_EXIT or
    # P2 FULL_EXIT/EXIT_ONLY) that the resolver elects, so CANCEL_RESTING is always suppressed and rides
    # the companion lane (``_assemble_cancel_resting_directive`` -> ``ManageTickPlan.cancel_resting``),
    # which needs the planned_add_leg id this main assembler does not carry. So reaching THIS assembler
    # with CANCEL_RESTING as the main elected action is a genuine wiring defect — fail closed (the seam
    # is built, but the main lane must never own it).
    raise ValueError(
        f"unsupported risk-reducing action for the hard-fact manage tick: {action.value}"
    )


__all__ = [
    "ADD_DEFER_CELL_KEY_SIDE_MISMATCH",
    "ADD_DEFER_NO_ADD_BAND",
    "ADD_DEFER_NO_CELL_KEY",
    "ADD_DEFER_NO_PERMISSION",
    "ADD_DEFER_NO_QUANTITY",
    "REASON_ADD_INTENT_ASSEMBLED",
    "REASON_ADD_LANE_DEFERRED",
    "REASON_ADD_SUPPRESSED_BY_TIGHTEN_GEOMETRY",
    "REASON_CANCEL_RESTING_ASSEMBLED",
    "REASON_HOLD",
    "REASON_MANUAL_ONLY_ADD_LANE_CLOSED",
    "REASON_MANUAL_ONLY_SUPPRESSED",
    "REASON_NO_STOP_CANDIDATE",
    "REASON_STOP_CANDIDATE_REJECTED",
    "ManageHoldContext",
    "ManageJournalEntry",
    "ManageTickPlan",
    "add_lane_deferred_reason",
    "more_protective_stop",
    "no_stop_candidate_reason",
    "run_manage_tick",
]
