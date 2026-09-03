"""Risk-reduction priority lattice for concurrent management facts."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import Iterable, Mapping, NamedTuple, Optional

from auto_trade.manage.lifecycle import LifecycleState
from auto_trade.manage.models import (
    ACTION_RISK_ORDER,
    ACTION_ROUTE,
    MANAGE_POLICY_VERSION,
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    Priority,
    ProposedGeometry,
    Situation,
    SituationFact,
    proposed_geometry_digest,
)


class _PolicyEntry(NamedTuple):
    """Default ``(priority, action)`` for a situation, plus an optional
    ``conviction_action`` that expresses a Goal-table ``X_OR_Y`` degree (the 42d
    conviction seam).

    The base ``action`` is the conservative default and always drives fact
    ranking. ``conviction_action`` is the alternate taken only when the resolver
    is told the conviction layer permits it. For ``EXIT_OR_REDUCE`` /
    ``TIGHTEN_OR_REDUCE`` / ``REDUCE_OR_HOLD`` it is a *softer* risk reduction;
    for ``HOLD_OR_ADD`` it is a risk-*increasing* upgrade. Which direction is
    allowed in which priority band is enforced at import by
    :func:`_validate_policy`.
    """

    priority: Priority
    action: ManageAction
    conviction_action: Optional[ManageAction] = None


_POLICY = {
    Situation.LIQUIDATION_IMMINENT: _PolicyEntry(Priority.P0_SAFETY, ManageAction.FULL_EXIT),
    Situation.EXCHANGE_DEGRADED_WITH_POSITION: _PolicyEntry(
        Priority.P0_SAFETY,
        ManageAction.PROTECT_OR_EXIT,
    ),
    Situation.PROTECTION_DEBT: _PolicyEntry(Priority.P0_SAFETY, ManageAction.REARM_PROTECTION),
    Situation.KILL_EXIT_REQUIRED: _PolicyEntry(
        Priority.P1_HARD_INVALIDATION, ManageAction.FULL_EXIT
    ),
    Situation.STRUCTURAL_INVALIDATION: _PolicyEntry(
        Priority.P1_HARD_INVALIDATION,
        ManageAction.FULL_EXIT,
    ),
    Situation.THESIS_DISQUALIFIER_FIRED: _PolicyEntry(
        Priority.P1_HARD_INVALIDATION,
        ManageAction.FULL_EXIT,
    ),
    # Goal 3 #7 SCENARIO_EXPIRED = EXIT_OR_REDUCE. Conservative default is FULL_EXIT.
    # TRAIL-AND-HOLD (대표님 2026-07-20 "타임청산 전에 수익권이면 좀 더 홀드"): SCENARIO_EXPIRED
    # is LATCHING (classifier ``observed_at >= expiry`` stays true every tick), so the pre-fix
    # conviction softening to PARTIAL_EXIT re-fired ``exit_fraction*residual`` each tick — a
    # geometric nibble that liquidated still-winning runners to dust (live: c527 BTC 0.083→7e-13,
    # 45 reduces; 5e12 BNB 48). The softened leg is now TIGHTEN_STOP: a conviction-alive runner past
    # its expiry TRAILS its stop (locks profit, keeps running) instead of being nibbled. The soften
    # is additionally gated by ``time_axis_hold_permitted`` (the profit gate, resolver arg): only a
    # STILL-WINNING (favorable_r>0) runner trail-and-holds — a losing/unevaluable expired scenario
    # takes the conservative FULL_EXIT base. A co-firing adverse same-band fact (REVERSAL EXIT_ONLY /
    # ADVERSE PARTIAL / SCALE_IN CANCEL) trips the same_priority_floor clamp below and reverts the
    # soften to FULL_EXIT, so trail-and-hold happens ONLY when expiry is the lone P2 fact.
    Situation.SCENARIO_EXPIRED: _PolicyEntry(
        Priority.P2_FORCED_REDUCE,
        ManageAction.FULL_EXIT,
        conviction_action=ManageAction.TIGHTEN_STOP,
    ),
    # S4 전담팀 (2026-07-27, 설계 §3.3 #4): the 2-of-3 flow deterioration keeps its conservative
    # PARTIAL base; when BOTH S4 gates hold (live conviction AND a proven winner —
    # _REALIZED_REDUCE_SOFTEN_SITUATIONS) it softens to the protective trail (rank 3 -> 6, still
    # risk-reducing — the EVENT_WINDOW/REGIME pattern with the time-axis-style profit gate added).
    # Pre-S4 this was the only realized P2/P3 action with ZERO mitigation path (판단층 부재).
    # HONEST FLOOR NOTE (safety REFUTE S2 — the old comment claimed an unreachable clamp): when a
    # stronger P2 peer (REVERSAL / a clock flatten) co-fires, THAT PEER WINS THE ELECTION — ADVERSE
    # is never the softening winner beside them, so the floor cannot be what reverts it. What the
    # mitigation floor DOES bind is the cross-band case: a suppressed unconditional P3 PARTIAL
    # (SIGNAL_DECAY / PROFIT_BARRIER_REJECTION) reverts this soften to the PARTIAL base, so a
    # decayed signal or a structure rejection still banks even while flow-conviction reads alive.
    Situation.ADVERSE_LIQUIDITY_SHIFT: _PolicyEntry(
        Priority.P2_FORCED_REDUCE,
        ManageAction.PARTIAL_EXIT,
        conviction_action=ManageAction.TIGHTEN_STOP,
    ),
    # Goal 3 #22 SCALE_IN_INVALIDATED = CANCEL_RESTING (42j-b MF6). P2 per the Goal §2 lattice
    # ("P2 FORCED REDUCE / FULL EXIT / CANCEL RESTING"), CANCEL rank 4 sits below FULL_EXIT (0) /
    # PARTIAL_EXIT (3) in the same band — so a co-firing SCENARIO_EXPIRED / REVERSAL always
    # out-ranks it and the resolver elects the exit while this rides the companion cancel lane.
    Situation.SCALE_IN_INVALIDATED: _PolicyEntry(
        Priority.P2_FORCED_REDUCE,
        ManageAction.CANCEL_RESTING,
    ),
    # S4 전담팀 (2026-07-27): the realized-action judgment layer (층1 봉합 2차 — 설계 §3.3 #5).
    # A 3-heterogeneous-category confluence stays the conservative EXIT_ONLY base; when BOTH S4
    # gates hold (live conviction AND a proven winner — _REALIZED_REDUCE_SOFTEN_SITUATIONS) it
    # softens to the protective TIGHTEN trail, the same alternate the P2 clock flattens use.
    # NOT a PARTIAL alternate (3채널 REFUTE S1): a softened partial re-fires into the Zeno episode
    # cap (one bank then permanent exhausted-HOLD with every P3/P4 trail suppressed under the P2
    # elect — the c527 frozen-SL class), and its single partial episode would permanently disable
    # the S3b barrier bank (partial_episode_consumed). The trail alternate ratchets every tick,
    # consumes nothing, and its no-retreat CAS keeps banking structurally. HONEST LIMIT: when
    # REVERSAL is elected alone, no floor peer exists and the only off-switches are the two S4
    # gates — the mitigation floor binds it only via co-firing unconditional peers (ADVERSE base
    # PARTIAL rank 3 < TIGHTEN 6 reverts the soften; a clock FULL_EXIT peer wins the election
    # outright, which is election ordering, not the floor). A softened (non-EXIT_ONLY) elect also
    # does NOT trigger any automatic opposite re-entry (자동 reverse 는 2026-07-29 기각·철거) —
    # switching semantics require an actual flatten. Live 발화 0회 today (flow_facts:48); S8's 4th
    # category is the ignition this seam pre-wires (§3-J — 점화 후 배선이 아니라 배선 후 점화).
    Situation.REVERSAL_EVIDENCE: _PolicyEntry(
        Priority.P2_FORCED_REDUCE,
        ManageAction.EXIT_ONLY,
        conviction_action=ManageAction.TIGHTEN_STOP,
    ),
    # S3 전담팀 (2026-07-27): DEMOTED P3 PARTIAL_EXIT -> P4 HOLD. The legacy price-touch partial was
    # the archetype of "어디 닿으면 딱" — a pure coordinate touch acting with zero judgment (설계 SSOT
    # §3.3 #1). All 18 weapons declare an ExitPolicy (frame assembly suppresses take_profit_1), so
    # only the exit_policy=None legacy path could still fire this; it is now a judgment-zone
    # OBSERVATION like TARGET_ZONE_REACHED (MF7): the touch opens judgment, and the existing P3
    # signal/structure exits, the trail, and the hard invalidation decide any actual reduction.
    Situation.TP1_REACHED: _PolicyEntry(Priority.P4_HOLD, ManageAction.HOLD),
    # S4 signal-driven partial (2026-07-22): a winner whose declared signal has decayed. Same
    # P3_PROFIT_PROTECT / PARTIAL_EXIT band. At P3 it out-ranks the P4 TREND_ALIVE /
    # HEALTHY_PULLBACK trail — the F2 resolver-precedence contract (a MOMENTUM stall must scale out,
    # not merely trail, even while momentum still reads slightly ≥0 = TREND_ALIVE). The fraction is
    # signal-based (signal_exit_fraction), not tp1_scaleout — the service geometry lane branches on it.
    Situation.SIGNAL_DECAY: _PolicyEntry(Priority.P3_PROFIT_PROTECT, ManageAction.PARTIAL_EXIT),
    # S3b (2026-07-25): a winning move REJECTED at its opposing profit barrier (structure stall /
    # reversal). Banks profit at the structure — same P3_PROFIT_PROTECT / PARTIAL_EXIT as SIGNAL_DECAY,
    # so it out-ranks the P4 TREND_ALIVE/HEALTHY_PULLBACK trail and the P3 REGIME_TRANSITION hold (by
    # the ``situation.value`` tiebreak within P3 it sits among the profit-protect partials). The
    # fraction reuses the tp1_scaleout path (service geometry), keeping a runner if the level later
    # breaks.
    Situation.PROFIT_BARRIER_REJECTION: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT, ManageAction.PARTIAL_EXIT
    ),
    Situation.BREAKEVEN_EARNED: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT, ManageAction.TIGHTEN_STOP
    ),
    Situation.EXHAUSTION_GIVEBACK: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT,
        ManageAction.TIGHTEN_STOP,
    ),
    # Goal 3 #13 TIME_BUDGET_EXHAUSTED = EXIT_OR_REDUCE. Conservative default is FULL_EXIT.
    # TRAIL-AND-HOLD (same latching class as SCENARIO_EXPIRED — deadline is a clock that stays past
    # once past): a conviction-alive runner whose thesis is merely DELAYED (not dead) TRAILS its stop
    # instead of the pre-fix per-tick PARTIAL nibble. Profit-gated by ``time_axis_hold_permitted`` —
    # a losing/unevaluable position past its time budget takes the FULL_EXIT base.
    Situation.TIME_BUDGET_EXHAUSTED: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT,
        ManageAction.FULL_EXIT,
        conviction_action=ManageAction.TIGHTEN_STOP,
    ),
    # TRAIL-AND-HOLD trail seam authorized (대표님 2026-07-20; service.py deferred-seam note lifted):
    # a healthy winner (both facts require favorable_r>0 AND proven-not-exhausting in the classifier)
    # now TIGHTEN_STOPs its runner stop every tick instead of a static HOLD — the trail ratchets the
    # SL up so a trending/pulling-back winner locks profit as it runs (fixes the frozen-SL live defect:
    # c527 protect stop stuck at 65127.08 across 45 re-arms). The stop candidate is the structure-
    # anchored ``runner_trail_stop`` (payoff.py), which ABSTAINS (→ no_stop_candidate, HOLD-equivalent)
    # when no anchor / no no-retreat gain exists — so the trail is self-gating and never loosens a stop.
    Situation.TREND_ALIVE: _PolicyEntry(Priority.P4_HOLD, ManageAction.TIGHTEN_STOP),
    Situation.HEALTHY_PULLBACK: _PolicyEntry(Priority.P4_HOLD, ManageAction.TIGHTEN_STOP),
    # Goal 3 #16 EVENT_WINDOW_APPROACHING = TIGHTEN_OR_REDUCE. The more
    # risk-reducing leg (PARTIAL_EXIT) is the conservative base; conviction that
    # the runner is healthy softens to merely TIGHTEN_STOP.
    Situation.EVENT_WINDOW_APPROACHING: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT,
        ManageAction.PARTIAL_EXIT,
        conviction_action=ManageAction.TIGHTEN_STOP,
    ),
    # Goal 3 #17 REGIME_TRANSITION = REDUCE_OR_HOLD. PARTIAL_EXIT is the conservative base.
    # TRAIL-AND-HOLD (§3-K latching-class consistency): conviction that the regime shift is benign
    # now softens to TIGHTEN_STOP rather than a static HOLD — a still-supported runner through a
    # regime change TRAILS its stop (locks profit as the macro backdrop shifts) instead of freezing
    # the SL. No profit gate is needed here (unlike SCENARIO_EXPIRED/TIME_BUDGET whose BASE is a
    # flatten): the base is already PARTIAL_EXIT, and TIGHTEN's ``runner_trail_stop`` self-abstains
    # to HOLD-equivalent on a non-winning position, so a losing regime-transition holds exactly as
    # the prior HOLD alternate did while a winner now trails.
    Situation.REGIME_TRANSITION: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT,
        ManageAction.PARTIAL_EXIT,
        conviction_action=ManageAction.TIGHTEN_STOP,
    ),
    # LADDER∩PYRAMID carve-out (42j-a load-bearing alphabetical tie): both are P5 + ADD_PARTIAL, so
    # the same-rank tie falls to the resolver's ``situation.value`` alphabetical order —
    # ``"planned_ladder_ready"`` < ``"pyramid_proof_ready"`` (l < y), so the PLANNED LADDER is elected.
    # This is the INTENDED policy, not an accident: a planned (declarative) rung out-ranks a dynamic
    # pyramid band, so the alphabetical order happens to encode it. The two CAN co-fire from the
    # classifier (grok REFUTE batch-2: a straddling rung band ``band_low <= entry <= band_high`` lets the
    # mark sit above entry with a high ``favorable_r`` while satisfying the LADDER pullback — adds.py has
    # no ``favorable_r<=0`` gate and documents them as "not mutually exclusive"). So this tie is REAL, and
    # ``test_conflict_matrix.py::test_ladder_wins_the_p5_add_tie_over_pyramid`` is its sole lock — a rename
    # can never silently flip PYRAMID ahead.
    Situation.PLANNED_LADDER_READY: _PolicyEntry(
        Priority.P5_PLANNED_ADD, ManageAction.ADD_PARTIAL
    ),
    Situation.PYRAMID_PROOF_READY: _PolicyEntry(
        Priority.P5_PLANNED_ADD, ManageAction.ADD_PARTIAL
    ),
    # Goal 3 #20 SECONDARY_SIGNAL_SUPPORTS = HOLD_OR_ADD. HOLD is the
    # conservative base (never collapse to a risk-increasing ADD by default);
    # conviction upgrades to ADD_PARTIAL. The risk-increasing alternate is only
    # legal in the P4/P5 bands (enforced by _validate_policy).
    Situation.SECONDARY_SIGNAL_SUPPORTS: _PolicyEntry(
        Priority.P5_PLANNED_ADD,
        ManageAction.HOLD,
        conviction_action=ManageAction.ADD_PARTIAL,
    ),
    # B4 macro-favorable hold (대표님 2026-07-20). A SOFT P4-HOLD observability fact for a winner
    # whose side is aligned with a favorable US-macro read. Its ACTION is a plain HOLD (never a
    # risk change): the real effect is the ManageHoldContext trail-and-hold seam, which service.py
    # derives from the SAME macro read to let a macro-favorable position hold past its time-stop
    # down to the bounded ``hold_floor_r``. As a P4 fact it never out-ranks the P2/P3 time-axis
    # flattens (they win by priority); it only surfaces the macro tailwind in the journal and, when
    # it is the lone fact, keeps the conservative HOLD. Never P0-P2 (soft-only lock, tested).
    Situation.MACRO_FAVORABLE_HOLD: _PolicyEntry(Priority.P4_HOLD, ManageAction.HOLD),
    # M1-2 (2026-09-03 라이브 실측 수술): P4 HOLD -> P3 PROFIT_PROTECT / PARTIAL_EXIT with a
    # TIGHTEN_STOP conviction alternate — the TP ladder's first rung, restored WITHOUT reviving
    # "어디 닿으면 딱".
    #
    # WHAT WAS MEASURED. 3,582 live manage decisions produced 13 actions (0.36%). Both winning
    # exit_reviews closed as ``missed_runner`` and 7 of 8 losses as ``premature_stop``, i.e. the
    # runner leg was never banked NOR ratcheted. ``TP1_REACHED`` fired ZERO times because every
    # weapon declares an ``ExitPolicy`` and ``manage_execution`` then suppresses ``take_profit_1``
    # (scenario/materializer moves that same ``payoff.targets[0].band`` onto
    # ``ExitPolicy.structural_ceiling`` — the coordinate did not disappear, it MOVED here). So the
    # only surviving consumer of a declared profit target was this P4 observation, and a P4 HOLD
    # cannot produce an action by construction.
    #
    # WHY THIS IS NOT THE PRE-S3 PRICE TOUCH. The S3 demotion (설계 §3.3 #1) was right about the
    # LEGACY fact: a raw ``take_profit_1`` touch carried no judgment input at all. This coordinate
    # does — it exists only for a scenario that declared thesis_kind / style / runner_fraction, so
    # the degree seam has something to judge. The touch OPENS the decision and the judgment picks
    # the branch: picture gone -> bank the declared target (fraction = ``tp1_scaleout_fraction``,
    # degree-modulated, keeping a runner); picture intact -> TIGHTEN_STOP, i.e. ratchet the runner's
    # SL at the target instead of selling it. That is the same ``(base, conviction_action)`` idiom
    # ``REGIME_TRANSITION`` / ``EVENT_WINDOW_APPROACHING`` already use.
    #
    # HONEST SCOPE (§3-N): what is MEASURED is that the declared target had no consumer that could
    # act. Whether either branch improves realized economics is NOT measured and must not be claimed
    # until the 09 cohort splits on ``MANAGE_POLICY_VERSION`` v3/v4. The trail branch in particular
    # is not new behaviour for a position that also fires TREND_ALIVE — it only guarantees the
    # ratchet gets the tick when that P4 fact does not fire.
    #
    # LATCHING. ``mark >= target_edge`` stays true for the rest of the position's life, so this fact
    # is in ``_PARTIAL_BUDGET_CAPPED_SITUATIONS`` below: it banks once against the durable runner
    # floor and then RELEASES the election so the P4 trail keeps ratcheting (the c527 frozen-SL
    # class). Without that membership a latching P3 partial freezes the SL — the exact defect the
    # 2026-08-11 slice fixed for REGIME/ADVERSE.
    Situation.TARGET_ZONE_REACHED: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT,
        ManageAction.PARTIAL_EXIT,
        conviction_action=ManageAction.TIGHTEN_STOP,
    ),
    # M1-3 (2026-09-03) 판정: STAYS P4 HOLD — a proposed promotion to a P3 PARTIAL (reduce when the
    # picture dies, hold when it lives) was REJECTED on the live evidence, and the reasoning is
    # recorded here so the same proposal is not re-litigated from the fire count alone.
    #
    # The trigger was real: 332 live fires, 0 actions — the largest pure-observation bucket in the
    # manage journal. But "fires without acting" is this fact's DESIGN (MF7: the coordinate opens
    # judgment), and three measurements say an earlier reduce here is the wrong consumer:
    #   1. The live loss distribution is already 7-of-8 ``premature_stop``. The system is exiting
    #      losers too EARLY, not too late; a reduce at the judgment line — which sits INSIDE the hard
    #      invalidation by the scenario's own noise buffer (ports.py) — moves every one of those
    #      exits earlier still.
    #   2. Three consecutive slices (2026-07-23 closed-bar confirm / 07-24 decisiveness / 07-25
    #      reclaim-hold) exist to STOP flattening at this boundary on a wick, after 4 measured cases
    #      of "-0.445R stop-out then +0.63R recovery". A partial at the judgment line re-opens that
    #      class one buffer-width earlier, and none of those three guards apply to it.
    #   3. It contradicts a co-firing planned rung. The declared ladder buys exactly this pullback,
    #      and the P3 band does not trip the <=P2 ``blocking_fact_present`` gate, so the tick would
    #      both SELL and BUY the same coordinate (concrete repro:
    #      ``test_ladder_fires_end_to_end.py::test_invalidation_judgment_zone_can_hold_and_still_
    #      assemble_confirmed_second_entry``).
    # The consumer this fact actually lacks is a risk-INCREASE block, not a reduce: it is absent from
    # ``service._PYRAMID_BLOCK_SITUATIONS``, so an add can still be assembled while price sits in the
    # invalidation judgment zone. That set is owned by ``manage/service.py`` (outside this slice).
    Situation.INVALIDATION_ZONE_APPROACHED: _PolicyEntry(Priority.P4_HOLD, ManageAction.HOLD),
    Situation.NO_MATERIAL_CHANGE: _PolicyEntry(Priority.P4_HOLD, ManageAction.HOLD),
}


def _validate_policy(policy: Mapping[Situation, _PolicyEntry]) -> None:
    """Fail-fast integrity guard for the conviction seam (run at import).

    1. ``conviction_action`` is forbidden in the hard bands P0/P1 — a soft
       conviction score must never soften a safety / hard-invalidation action
       (Goal §2, 54 · §4.1).
    2. A *risk-increasing* ``conviction_action`` (an ADD, ranked weaker than
       ``HOLD``) is only allowed in the low-precedence P4/P5 bands — conviction
       may never escalate risk inside a forced-reduce / profit-protect band.

    A violating table raises immediately so a corrupt policy can never ship.
    """
    hold_rank = ACTION_RISK_ORDER[ManageAction.HOLD]
    for situation, entry in policy.items():
        if entry.conviction_action is None:
            continue
        if int(entry.priority) < int(Priority.P2_FORCED_REDUCE):
            raise ValueError(
                f"_POLICY[{situation.value}]: conviction_action is forbidden in "
                "the hard P0/P1 bands"
            )
        if ACTION_RISK_ORDER[entry.conviction_action] > hold_rank and int(
            entry.priority
        ) < int(Priority.P4_HOLD):
            raise ValueError(
                f"_POLICY[{situation.value}]: a risk-increasing conviction_action "
                "is only allowed in the P4/P5 bands"
            )


_validate_policy(_POLICY)


# 42j-c batch-2 (grok MAJOR): the P1 hard-invalidation situations whose base action is FULL_EXIT
# (KILL_EXIT_REQUIRED / STRUCTURAL_INVALIDATION / THESIS_DISQUALIFIER_FIRED). Derived from _POLICY (not
# hand-listed) so a future P1 FULL_EXIT auto-joins the DEBT carve-out. These are exactly the "dead
# thesis / forced immediate exit" facts a co-firing PROTECTION_DEBT (P0 REARM) would otherwise out-rank
# into a needless REARM-then-flatten; the carve-out lets any of them flatten now (Goal §4.4). LIQUIDATION
# is P0 FULL_EXIT (rank 0) so it already out-ranks DEBT (P0 REARM rank 5) naturally — not in this set.
_P1_FULL_EXIT_SITUATIONS = frozenset(
    situation
    for situation, entry in _POLICY.items()
    if entry.priority is Priority.P1_HARD_INVALIDATION
    and entry.action is ManageAction.FULL_EXIT
)


# TRAIL-AND-HOLD profit gate scope (대표님 2026-07-20): the LATCHING time-axis situations whose
# lattice BASE is a flatten (FULL_EXIT) and whose conviction alternate is now the TIGHTEN_STOP trail.
# For these two ONLY, softening the flatten into a trail-and-hold requires the resolver's
# ``time_axis_hold_permitted`` profit gate — a still-winning runner trails past its clock; a
# losing/unevaluable one keeps the conservative flatten. Every OTHER conviction alternate
# (REGIME/EVENT trail, SECONDARY add) is ungated here (its base is already a reduce/hold, and the
# trail self-abstains on a non-winner), so they are unaffected by the gate.
_TIME_AXIS_HOLD_SITUATIONS = frozenset(
    {Situation.SCENARIO_EXPIRED, Situation.TIME_BUDGET_EXHAUSTED}
)

# S4 (2026-07-27, 3채널 REFUTE): the two REALIZED forced-reduce facts whose soften additionally
# requires the resolver's ``realized_reduce_soften_permitted`` gate (service: PROVEN winner —
# ``max_favorable_r >= the position's proof bar``). The time-axis analogue exists for the same
# reason its profit gate does: a soften whose TIGHTEN alternate cannot actually produce a stop
# (the trail's earned-progress gate abstains below proof) would degrade a FORCED REDUCE into a
# no-op HOLD — strictly worse than either branch the policy offers (safety REFUTE S1: "P2 강제
# 축소 발화 tick에 무동작"). Gating on the SAME proof bar the trail's own gate uses means the
# softened trail has a live earned-progress path by construction; a losing / unproven / peakless
# position keeps the unconditional base reduce.
_REALIZED_REDUCE_SOFTEN_SITUATIONS = frozenset(
    {Situation.ADVERSE_LIQUIDITY_SHIFT, Situation.REVERSAL_EVIDENCE}
)

# PARTIAL facts whose reduction is bounded by the durable runner floor (``tp1_residual_floor``), and
# which PERSIST for many ticks rather than firing once (2026-08-11).
#
# The ZENO guard (2026-07-20) pinned that floor on the FIRST partial of any situation so a latching
# fact could not mint one dust fill per tick. Its comment concluded the second tick "exhausts to
# HOLD, leaving the runner on its protective stop" — but exhausting to HOLD does not release the
# ELECTION. The spent fact keeps winning its band every tick, and geometry is computed for the
# elected action only, so the P4 ``TREND_ALIVE`` / ``HEALTHY_PULLBACK`` trail never gets to propose a
# stop: the runner's SL FREEZES for the rest of the position's life. That is the c527 class this
# lattice exists to prevent, and ``manage/barrier_facts.py:242`` already names it — it fixed
# ``PROFIT_BARRIER_REJECTION`` by self-latching the PRODUCER on ``partial_episode_consumed``.
#
# The producer-latch is the WRONG remedy for these two. Both are also members of the ADD-blocking
# sets (``service._PYRAMID_BLOCK_SITUATIONS``; ADVERSE is P2, so it also feeds the <=P2
# ``blocking_fact_present`` gate), so removing the fact would silently UNBLOCK pyramid ADDs into a
# regime-shifted / adverse-flow tape — 대표님 실패① "끝물 불타기", a risk-INCREASING side effect of a
# profit-protection fix. The fact must stay in the set; only its claim on the ELECTION is released.
#
# SIGNAL_DECAY is deliberately absent: it bypasses the cap entirely (``manage_execution`` skips
# ``_cap_partial_reduce`` for it) and self-limits at ``runner_fraction``, so it is never a no-op.
# PROFIT_BARRIER_REJECTION is absent because its producer already self-latches — it cannot reach
# here spent. EVENT_WINDOW_APPROACHING has no producer today; it is listed so that adding one cannot
# reintroduce the freeze silently.
# 이 집합의 소비자는 아래 ``resolve_manage_action`` 의 SPENT-PARTIAL RELEASE 하나다(선출 양보
# 의미론). 캡 **적용** 범위는 2026-09-02 부터 service 의 조립 지점이 소유하며(SIGNAL_DECAY 제외
# 격자 partial 전체 — 예전의 predicate ``is_partial_budget_capped_situation`` 은 그 게이트가
# 유일한 소비자여서 함께 은퇴), 이 집합은 캡 범위가 아니라 "latch 하는 3종의 선출 해제"만 정한다.
# M1-2 (2026-09-03): ``TARGET_ZONE_REACHED`` joins for exactly the reason above, and it is the
# archetype of this set rather than an exception. It is a LATCHING coordinate read (``mark >=
# target_edge`` stays true for the rest of the position's life — zone_facts.py) with NO producer-side
# self-latch to fall back on, so a spent partial would hold the P3 election forever and starve the P4
# trail (the c527 frozen-SL class). Membership is also why the promotion needs no new durable
# "already banked" flag: the durable runner floor (``tp1_residual_floor``) bounds the reduction and
# the release hands the tick back to the ratchet once that floor is reached.
_PARTIAL_BUDGET_CAPPED_SITUATIONS = frozenset(
    {
        Situation.REGIME_TRANSITION,
        Situation.ADVERSE_LIQUIDITY_SHIFT,
        Situation.EVENT_WINDOW_APPROACHING,
        Situation.TARGET_ZONE_REACHED,
    }
)


def _alternate_permitted(
    situation: Situation,
    entry: "_PolicyEntry",
    *,
    degree_permits_alternate: bool,
    time_axis_hold_permitted: bool,
    realized_reduce_soften_permitted: bool,
    risk_increase_conviction_permits: bool,
) -> bool:
    """Whether this situation's ``conviction_action`` alternate may replace its base action.

    Extracted so the election filter and the action resolution below cannot drift into two answers
    (the filter must know whether a spent PARTIAL would have softened into an ACTIONABLE tighten).
    """
    if situation in _TIME_AXIS_HOLD_SITUATIONS:
        return time_axis_hold_permitted
    if situation in _REALIZED_REDUCE_SOFTEN_SITUATIONS:
        return degree_permits_alternate and realized_reduce_soften_permitted
    if (
        entry.conviction_action is not None
        and ACTION_ROUTE[entry.conviction_action] is DownstreamRoute.RISK_INCREASE
    ):
        return degree_permits_alternate and risk_increase_conviction_permits
    return degree_permits_alternate


def is_exit_substitute_tighten(situation: Situation) -> bool:
    """True when a TIGHTEN_STOP for this situation is STANDING IN FOR A FLATTEN, not protecting profit.

    These are the time-axis situations whose conservative base is ``FULL_EXIT`` and which the
    trail-and-hold policy softens to a tighten. A consumer that can ABSTAIN from producing a stop
    must know the difference: abstaining on an opportunistic profit-trail is a harmless HOLD, but
    abstaining here degrades a deliberate flatten into "run past the deadline with no ratchet
    either" — weaker than both branches the policy offers.
    """
    return situation in _TIME_AXIS_HOLD_SITUATIONS


# ── 매뉴얼-only 채점 모드의 **상황** 분류 (Goal.md §1-B [확정] "동적 관리 폐기") ─────────────
#
# 분류 축은 액션의 *모양*이 아니라 그 상황이 **어디서 왔는가**다(안전 REFUTE 채택, 2026-08-17):
# 선언된 좌표(시나리오·매뉴얼·안전 불변식)에서 온 것인가, 아니면 런타임 판정(흐름·conviction·
# 구조 읽기)에서 온 것인가. 액션-타입 분류는 "flatten 이면 무조건 KEEP" 이라 **흐름이 만든 조기
# 청산(REVERSAL_EVIDENCE → EXIT_ONLY)까지 통과**시켰는데, 그것이야말로 대표님이 폐기한 클래스다
# ("너무 동적인거 조기청산 조기익절 이딴거 다 가져다 버리고" — Goal.md:21).
#
#: 억제 = 런타임 판정이 만든 개입. 선언된 도면 어디에도 없는 좌표에서 포지션을 건드린다.
#: * 흐름/구조 판정 청산·축소: ADVERSE_LIQUIDITY_SHIFT · REVERSAL_EVIDENCE · SIGNAL_DECAY ·
#:   PROFIT_BARRIER_REJECTION · EVENT_WINDOW_APPROACHING · REGIME_TRANSITION
#: * 동적 스톱 이동(트레일): BREAKEVEN_EARNED · EXHAUSTION_GIVEBACK · TREND_ALIVE · HEALTHY_PULLBACK
#: * 리스크 증가(불타기): PLANNED_LADDER_READY · PYRAMID_PROOF_READY
#:
#: 어휘 모순 해소(안전 REFUTE): ``ADVERSE_LIQUIDITY_SHIFT`` 는 격자 라벨이 ``P2_FORCED_REDUCE``
#: ("강제" 축소)인데도 여기서 억제된다 — 모순이 아니다. 그 밴드 이름은 *격자 내부의 우선순위*를
#: 뜻할 뿐이고, 발화 근거는 OI/테이커 흐름이라는 **런타임 판정**이지 도면이 선언한 좌표가 아니다.
#: 선언되지 않은 개입은 밴드 이름과 무관하게 이 모드의 억제 대상이다. 대표님이 이 축을 되살리고
#: 싶으면 방법은 격자 부활이 아니라 **매뉴얼에 그 좌표를 선언**하는 것이다(그때는 KEEP 이 된다).
_MANUAL_ONLY_SUPPRESS_SITUATIONS = frozenset(
    {
        Situation.ADVERSE_LIQUIDITY_SHIFT,
        Situation.REVERSAL_EVIDENCE,
        Situation.SIGNAL_DECAY,
        Situation.PROFIT_BARRIER_REJECTION,
        Situation.BREAKEVEN_EARNED,
        Situation.EXHAUSTION_GIVEBACK,
        Situation.EVENT_WINDOW_APPROACHING,
        Situation.REGIME_TRANSITION,
        Situation.TREND_ALIVE,
        Situation.HEALTHY_PULLBACK,
        Situation.PLANNED_LADDER_READY,
        Situation.PYRAMID_PROOF_READY,
    }
)
#: KEEP = 선언된 좌표 + 안전 불변식 + 무행동 관측.
#: * 안전(P0): LIQUIDATION_IMMINENT · EXCHANGE_DEGRADED_WITH_POSITION · PROTECTION_DEBT
#: * 하드 무효화(P1): KILL_EXIT_REQUIRED · STRUCTURAL_INVALIDATION · THESIS_DISQUALIFIER_FIRED
#:   (무효화·기각조건은 **무기가 진입 시점에 선언한** 사망 조건이다)
#: * 선언된 시계 좌표: SCENARIO_EXPIRED · TIME_BUDGET_EXHAUSTED (도면/차터가 선언한 만료 — 종결)
#: * 계획 rung 회수: SCALE_IN_INVALIDATED (선언된 사다리의 은퇴; 노출을 늘리지 않는다)
#: * 선언된 목표 좌표: TARGET_ZONE_REACHED — M1-2 로 액션을 갖게 됐지만 **분류 축은 그대로**다
#:   (액션의 모양이 아니라 출처가 축이다): 이 좌표는 무기가 진입 시점에 선언한 도면
#:   (``ExitPolicy.structural_ceiling`` = 시나리오의 첫 목표 밴드)에서 오고, 이 모드에서는 완화
#:   권한이 닫히므로(``degree_permits_alternate=False``) 격자는 **선언된 좌표에서 선언된 축소**만
#:   집행한다 = 매뉴얼-only 의 정의 그대로. ⚠️ 채점 영향: 이 모드의 리플레이는 이제 목표대에서
#:   부분청산을 집행한다(이전엔 HOLD) — ``MANAGE_POLICY_VERSION`` v4 가 구/신 코호트를 가른다.
#: * 무행동 관측(HOLD 선출): TP1_REACHED · SECONDARY_SIGNAL_SUPPORTS · MACRO_FAVORABLE_HOLD ·
#:   INVALIDATION_ZONE_APPROACHED · NO_MATERIAL_CHANGE
_MANUAL_ONLY_KEEP_SITUATIONS = frozenset(
    {
        Situation.LIQUIDATION_IMMINENT,
        Situation.EXCHANGE_DEGRADED_WITH_POSITION,
        Situation.PROTECTION_DEBT,
        Situation.KILL_EXIT_REQUIRED,
        Situation.STRUCTURAL_INVALIDATION,
        Situation.THESIS_DISQUALIFIER_FIRED,
        Situation.SCENARIO_EXPIRED,
        Situation.TIME_BUDGET_EXHAUSTED,
        Situation.SCALE_IN_INVALIDATED,
        Situation.TP1_REACHED,
        Situation.SECONDARY_SIGNAL_SUPPORTS,
        Situation.MACRO_FAVORABLE_HOLD,
        Situation.TARGET_ZONE_REACHED,
        Situation.INVALIDATION_ZONE_APPROACHED,
        Situation.NO_MATERIAL_CHANGE,
    }
)


def _validate_manual_only_totality() -> None:
    """모든 Situation 이 정확히 한쪽으로 분류되는지 import 시 검사한다 (+ 두 파생 불변식).

    ``_validate_route_totality`` / ``_validate_policy`` 와 같은 규율이며, 여기서 실패하면 새 상황이
    조용히 한쪽으로 흘러가는 대신 부팅이 멈춘다. 두 사람이 손으로 적은 집합이 아니라 **정책표에서
    파생되는 두 규칙**도 함께 강제한다:

    1. P0/P1 밴드(안전·하드 무효화)는 전부 KEEP — 채점 모드가 안전 불변식을 건드릴 수 없다.
    2. 기저 액션이 ``HOLD`` 인 상황은 전부 KEEP — 무행동을 "억제"로 기록하면 원장이 거짓 사유로
       오염된다(억제 사유는 실제로 막힌 개입에만 붙는다).
    """
    keep = _MANUAL_ONLY_KEEP_SITUATIONS
    suppress = _MANUAL_ONLY_SUPPRESS_SITUATIONS
    missing = set(Situation) - (keep | suppress)
    overlap = keep & suppress
    if missing or overlap:
        raise ValueError(
            "every Situation must be classified exactly once for PLAYBOOK_ONLY "
            f"(missing={sorted(item.value for item in missing)}, "
            f"overlap={sorted(item.value for item in overlap)})"
        )
    for situation, entry in _POLICY.items():
        if int(entry.priority) <= int(Priority.P1_HARD_INVALIDATION) and situation not in keep:
            raise ValueError(
                f"_MANUAL_ONLY_KEEP_SITUATIONS must contain every P0/P1 row: {situation.value}"
            )
        if entry.action is ManageAction.HOLD and situation not in keep:
            raise ValueError(
                f"a HOLD-electing situation must be KEEP: {situation.value}"
            )


_validate_manual_only_totality()


def is_manual_only_suppressed(situation: Situation, action: ManageAction) -> bool:
    """이 (상황, 액션)이 매뉴얼-only 모드에서 **집행되지 않고 기록되는가**.

    1차 판정은 **상황**이다(:data:`_MANUAL_ONLY_SUPPRESS_SITUATIONS` — 런타임 판정이 만든 개입).
    2차는 안전벨트: KEEP 상황이라도 그 선출이 **리스크 증가**(ADD 라우트)라면 억제한다. 선언된
    좌표는 포지션을 줄이거나 끝낼 수는 있어도 키울 권한이 없기 때문이며, 오늘의 표에서 그런
    조합은 conviction 대안이 닫혀 도달 불가지만(게이트 ①) 미래 편집이 그것을 조용히 열지 못하게
    구조로 막는다.

    억제가 더 강한 구조적 액션을 가릴 수는 없다: 격자는 밴드 순으로 **먼저 선출**하므로, KEEP
    상황(P0/P1 등)이 함께 발화하면 그쪽이 이미 당선돼 이 함수에 들어오지 않는다.
    """
    if situation in _MANUAL_ONLY_SUPPRESS_SITUATIONS:
        return True
    return ACTION_ROUTE[action] is DownstreamRoute.RISK_INCREASE


def suppress_manual_only_decision(decision: ManageDecision) -> ManageDecision:
    """억제 대상 결정을 **HOLD 로 강등**한다 — 조용한 삭제가 아니라 무행동으로의 강등이다.

    보존: ``situation`` / ``priority`` / ``evidence_refs`` / ``suppressed_situations`` — 즉 "격자가
    무엇을 보고 무엇을 하려 했는가"는 전부 그대로 남고(호출자가 원 액션을 사유 문자열로 저널에
    적는다), 바뀌는 것은 **집행되는 것**뿐이다: 액션 HOLD · 라우트 NONE · 기하 제거.

    ``decision_id`` / ``idempotency_key`` 는 최종 액션 위에서 **같은 공식으로 재계산**한다
    (:func:`_decision_id` / :func:`_idempotency_key` — 격자와 공유하는 하나의 공식). 재계산하지
    않으면 id 는 tighten 을, 내용은 hold 를 가리키는 결정이 원장에 남는다(§3-J 잠재 결합).

    정직한 범위(재검수 지적, 선행 결함): "같은 공식"은 **공식 자체**를 뜻하지, 이 결정의 id 가
    격자가 스스로 HOLD 를 뽑았을 때의 id 와 항상 같다는 뜻은 아니다. 상황 집합은 여기서
    ``situation + suppressed_situations`` 로 재구성되는데, spent-partial 해제 경로
    (:func:`resolve_manage_action` 의 release loop)는 **해제된 사실을 suppressed 에 다시 넣어**
    돌려주므로 그 경로에서는 집합이 일치하고, 그 밖의 경로에서도 오늘은 일치한다. 이 집합 방언의
    차이가 생기는 순간 id 는 갈라지지만 — 그 경우에도 id 는 여전히 **결정론적이고 내용과 정합**
    하므로(멱등 재기록·충돌 없음) 계약은 유지된다.
    """
    situations = {decision.situation, *decision.suppressed_situations}
    decision_id = _decision_id(
        decision.position_id,
        decision.frame_id,
        decision.position_version,
        situations,
        decision.situation,
        ManageAction.HOLD,
    )
    route = ACTION_ROUTE[ManageAction.HOLD]
    return replace(
        decision,
        decision_id=decision_id,
        action=ManageAction.HOLD,
        required_downstream_route=route,
        proposed_geometry=None,
        idempotency_key=_idempotency_key(decision_id, ManageAction.HOLD, route, None),
    )


def situation_priority(situation: Situation) -> Priority:
    """The lattice priority of a situation (public accessor over the ``_POLICY`` SSOT).

    Used by the service's P5-add suppression gate (grok S1-2): an add is not even PRODUCED when any
    fact of priority <= ``P2_FORCED_REDUCE`` fired this tick — a hard fact, a P1 thesis disqualifier,
    or any future adverse producer — rather than enumerating individual situations.
    """
    return _POLICY[situation].priority


def _decision_id(
    position_id: str,
    frame_id: str,
    position_version: int,
    situations: Iterable[Situation],
    selected: Situation,
    action: ManageAction,
) -> str:
    """The invariant logical identity of a decision (Goal §2) — ONE formula.

    Extracted so the resolver and :func:`suppress_manual_only_decision` cannot drift into two
    identity dialects (a suppressed decision must be identified exactly the way the lattice would
    identify a HOLD it elected itself).
    """
    identity = "|".join(
        (
            position_id,
            frame_id,
            str(position_version),
            ",".join(sorted(item.value for item in situations)),
            selected.value,
            action.value,
        )
    )
    return f"manage-{hashlib.sha256(identity.encode()).hexdigest()[:24]}"


def _idempotency_key(
    decision_id: str,
    action: ManageAction,
    route: DownstreamRoute,
    proposed_geometry: Optional[ProposedGeometry],
) -> str:
    """The exactly-once key over ``decision_id|action|route|geometry``.

    ``decision_id`` is the invariant logical identity; this additionally folds the proposed geometry
    digest so an economically different effect (moved stop, changed fraction/band) is a distinct
    exactly-once key even at the same ``decision_id``.
    """
    identity = "|".join(
        (decision_id, action.value, route.value, proposed_geometry_digest(proposed_geometry))
    )
    return f"mng-{hashlib.sha256(identity.encode()).hexdigest()[:24]}"


def _resolve_once(
    position_id: str,
    frame_id: str,
    position_version: int,
    facts: tuple[SituationFact, ...],
    *,
    degree_permits_alternate: bool = False,
    risk_increase_conviction_permits: bool = False,
    time_axis_hold_permitted: bool = False,
    realized_reduce_soften_permitted: bool = False,
    p1_full_exit_overrides_protection_debt: bool = False,
    manual_kill_overrides_degraded: bool = False,
    proposed_geometry: Optional[ProposedGeometry] = None,
    lifecycle_before: Optional[LifecycleState] = None,
    lifecycle_after: Optional[LifecycleState] = None,
) -> ManageDecision:
    """Select the single management action for one tick.

    ``degree_permits_alternate`` is the 42d conviction-degree seam: when the
    selected situation declares a ``conviction_action`` and this flag is set, the
    resolver takes that alternate instead of the conservative base — a softer
    risk reduction for the ``*_OR_REDUCE`` situations, or a planned ADD upgrade
    for ``HOLD_OR_ADD``. The alternate is clamped so it can never fall below the
    strongest risk reduction demanded by a co-firing same-priority fact
    (Goal §2, 55): if it would, the softening is abandoned and the conservative
    base is kept. Unsupplied (the default) keeps the conservative base action.

    ``time_axis_hold_permitted`` is the trail-and-hold PROFIT GATE (대표님 2026-07-20). It scopes
    ONLY the two LATCHING time-axis flatten situations (:data:`_TIME_AXIS_HOLD_SITUATIONS` —
    SCENARIO_EXPIRED / TIME_BUDGET_EXHAUSTED, whose base is FULL_EXIT and whose conviction alternate is
    now the TIGHTEN_STOP runner trail): their flatten converts to a trail-and-hold only when this flag
    is set (the service derives it from ``favorable_r > 0`` plus the ManageHoldContext index/news seam),
    so a still-WINNING runner trails past its clock while a losing/unevaluable expired scenario keeps the
    conservative FULL_EXIT. Every other conviction alternate is ungated by this flag. Unsupplied (the
    default) keeps those two flattens as FULL_EXIT even under conviction, so an existing caller that does
    not thread the gate never trail-holds an expired position.

    ``p1_full_exit_overrides_protection_debt`` is the 42j-d #1 co-fire carve-out
    (lead judgment, 42j-c batch-2 generalized from KILL-only per grok MAJOR): the
    base lattice elects ``PROTECTION_DEBT`` (P0 REARM) over any co-firing P1 FULL_EXIT
    fact (``KILL_EXIT_REQUIRED`` / ``STRUCTURAL_INVALIDATION`` /
    ``THESIS_DISQUALIFIER_FIRED`` — :data:`_P1_FULL_EXIT_SITUATIONS`) by band, but
    that flatten ELIMINATES the debt (it closes the position on its real residual and
    reaps its brackets), so re-arming protection first is a needless 1-tick delay +
    protective-order churn — and Goal §4.4 already promises a P0/P1 flatten does not
    wait on a residual match. When this flag is set AND the base election is
    ``PROTECTION_DEBT`` while a P1 FULL_EXIT fact co-fires, the resolver re-elects the
    highest-ranked such fact (flatten) and demotes ``PROTECTION_DEBT`` (and the rest)
    to ``suppressed_situations``. The base ``_POLICY`` band order is UNCHANGED — this
    is an opt-in the manage service turns on, never a global re-rank — and it is
    scoped to a ``PROTECTION_DEBT`` election: it never fires for ``EXCHANGE_DEGRADED``
    (PROTECT_OR_EXIT, P0 rank 2), so a DEGRADED∩KILL (or a 3-way DEBT∩DEGRADED∩KILL,
    where the P0 risk-rank already elects DEGRADED) keeps DEGRADED winning (cell #4 —
    a blind flatten mid-degradation is more dangerous). ``LIQUIDATION_IMMINENT`` (P0
    FULL_EXIT rank 0) already out-ranks DEBT naturally, so it is never DEBT-elected and
    needs no carve-out. Unsupplied (the default) keeps the base lattice, so every
    existing caller is byte-identical.

    ``manual_kill_overrides_degraded`` is the G co-fire carve-out (대표님 2026-07-20): when set AND the
    base lattice elected ``EXCHANGE_DEGRADED_WITH_POSITION`` (P0 PROTECT_OR_EXIT) while a co-firing
    ``KILL_EXIT_REQUIRED`` (an operator ``manual:`` flatten) fired, the resolver re-elects the kill
    flatten — an explicit operator command out-ranks degraded's conservative protect-or-exit. Scoped to
    a DEGRADED election only (non-kill P1 flattens still yield to degraded); an opt-in, never a global
    re-rank. Unsupplied (the default) keeps the base lattice.

    The MF5 downstream-routing fields (42f) are stamped from the *final* action:
    ``required_downstream_route = ACTION_ROUTE[action]`` (so a conviction-softened
    action routes on its final form, never its base), a deterministic
    ``idempotency_key`` over ``decision_id|action|route``, the module policy version,
    and the caller-supplied ``proposed_geometry`` / ``lifecycle_before`` /
    ``lifecycle_after`` passed through unchanged. The positional signature and the
    base action selection are unchanged.
    """
    position_id = position_id.strip()
    frame_id = frame_id.strip()
    if not position_id or not frame_id or position_version < 0:
        raise ValueError("position/frame identity and version are required")
    facts = tuple(facts)
    if not facts:
        raise ValueError("at least one management fact is required")
    situations = [fact.situation for fact in facts]
    if len(set(situations)) != len(situations):
        raise ValueError("duplicate management situation")

    ranked = sorted(
        facts,
        key=lambda fact: (
            int(_POLICY[fact.situation].priority),
            ACTION_RISK_ORDER[_POLICY[fact.situation].action],
            # S6 go-live fix (quant REFUTE S1): a signal-driven exit OWNS its scale-out, so among
            # co-firing SAME-(priority, action) P3 PARTIAL_EXIT peers SIGNAL_DECAY must win the tiebreak.
            # Otherwise the LEVEL-triggered REGIME_TRANSITION (fires EVERY tick while current≠birth
            # regime — the normal death of a range fade) out-sorts it alphabetically each tick, banks one
            # capped tp1_scaleout partial, then _cap_partial_reduce exhausts it to HOLD: the signal
            # ratchet never runs and the runner SL freezes (the c527 frozen-SL class this lattice exists
            # to prevent). SIGNAL_DECAY winning is safe — it bypasses the cap, self-latches (open<=desired),
            # then REGIME_TRANSITION resumes and its trail can run. Only affects P3 PARTIAL ties (a P2
            # forced-reduce still out-ranks SIGNAL_DECAY by priority; TP1_REACHED is P4 HOLD since S3).
            0 if fact.situation is Situation.SIGNAL_DECAY else 1,
            fact.situation.value,
        ),
    )
    selected = ranked[0]
    # 42j-d #1 carve-out (lead judgment, opt-in; 42j-c batch-2 generalized to every P1 FULL_EXIT per
    # grok MAJOR): when the service permits it and the base lattice elected PROTECTION_DEBT (P0 REARM)
    # while any P1 FULL_EXIT fact (kill / structural / disqualifier) co-fired, re-elect that flatten — it
    # eliminates the debt in one action on the real residual, so a REARM-then-flatten is a needless delay
    # + churn + 1-tick exposure of a dead thesis. ``ranked`` is already sorted, so the FIRST P1 FULL_EXIT
    # in it is the one the resolver would elect among them (its own tiebreak). Scoped to a PROTECTION_DEBT
    # election only (EXCHANGE_DEGRADED, P0 rank 2, keeps winning — cell #4). ``others`` is then every
    # non-selected fact (== ranked[1:] on the default path), so suppressed telemetry stays complete.
    if (
        p1_full_exit_overrides_protection_debt
        and selected.situation is Situation.PROTECTION_DEBT
    ):
        flatten_fact = next(
            (fact for fact in ranked if fact.situation in _P1_FULL_EXIT_SITUATIONS),
            None,
        )
        if flatten_fact is not None:
            selected = flatten_fact
    # G co-fire carve-out (대표님 2026-07-20: 운영자 명시 명령 > degraded 보수 정책): the base lattice
    # elects EXCHANGE_DEGRADED (P0 PROTECT_OR_EXIT, risk-rank 2) over a co-firing KILL_EXIT_REQUIRED
    # (P1 FULL_EXIT) by band. This carve-out re-elects the kill flatten, but ONLY for an OPERATOR
    # MANUAL-origin flatten — Slice-9 (S2) gates the flag at the caller (the frame threads the flatten
    # reason's axis origin), so a metric-origin flatten (an operator-allowlisted metric prefix) does
    # NOT set it and keeps yielding to degraded. Under the default flatten allowlist ({``manual:``})
    # every KILL_EXIT is manual-origin, so the flag is set exactly as before (byte-identical default).
    # The kill contract is "manual = flatten EVERY position unconditionally". An operator's explicit
    # flatten command must therefore win even mid-degradation — degraded's conservative protect-or-exit
    # is the right default for the NON-kill P1 flattens (STRUCTURAL / DISQUALIFIER still yield to
    # degraded), but not for a manual kill. When this flag is set AND the base election is
    # EXCHANGE_DEGRADED while KILL_EXIT_REQUIRED co-fired, re-elect the kill flatten (and demote
    # DEGRADED + the rest to suppressed). Scoped to a DEGRADED election only; an opt-in the manage
    # service turns on, never a global re-rank (every existing caller is byte-identical). This composes
    # with the PROTECTION_DEBT carve-out above: a 3-way DEBT∩DEGRADED∩KILL elects DEGRADED at the base
    # (P0 rank 2 < DEBT rank 5), then this re-elects the operator kill flatten.
    if (
        manual_kill_overrides_degraded
        and selected.situation is Situation.EXCHANGE_DEGRADED_WITH_POSITION
    ):
        kill_fact = next(
            (
                fact
                for fact in ranked
                if fact.situation is Situation.KILL_EXIT_REQUIRED
            ),
            None,
        )
        if kill_fact is not None:
            selected = kill_fact
    entry = _POLICY[selected.situation]
    priority = entry.priority
    action = entry.action
    others = [fact for fact in ranked if fact is not selected]
    # TRAIL-AND-HOLD profit gate (대표님 2026-07-20): a time-axis flatten (SCENARIO_EXPIRED /
    # TIME_BUDGET_EXHAUSTED, base FULL_EXIT) softens to the TIGHTEN_STOP trail ONLY when the runner is
    # still winning (``time_axis_hold_permitted`` — service derives it from favorable_r>0 + the
    # ManageHoldContext seam). When not permitted the conservative FULL_EXIT base is kept so a losing /
    # unevaluable expired scenario flattens rather than holding forever on a trail that can't improve.
    # Every non-time-axis alternate is ungated (its base is already a reduce/hold).
    # The softer conviction_action is permitted when:
    #  • a TIME-AXIS flatten (SCENARIO_EXPIRED / TIME_BUDGET_EXHAUSTED): by ``time_axis_hold_permitted``
    #    ALONE — the S3 thesis-state / profit / macro hold is conviction-INDEPENDENT (대표님 2026-07-25
    #    A: a structurally-ALIVE runner holds to its invalidation regardless of the soft conviction
    #    delta). Decoupled from ``degree_permits_alternate`` (quant REFUTE S2-a): the old AND-gate
    #    silently flattened a thesis-alive-but-conviction-neutral/negative runner despite the hold seam.
    #    Safe: the alternate is the risk-REDUCING TIGHTEN_STOP trail, and the same_priority_floor clamp
    #    below still forces FULL_EXIT on any co-firing reversal/adverse peer (a dying thesis exits).
    #  • every OTHER situation: by ``degree_permits_alternate`` (unchanged — a risk-increasing ADD
    #    upgrade / a non-time reduce-vs-hold must still have live conviction).
    # The three-way rule lives in ``_alternate_permitted`` so the election filter above and this
    # resolution share ONE definition (S4 realized-reduce double gate; S10 risk-increase double gate).
    alternate_permitted = _alternate_permitted(
        selected.situation,
        entry,
        degree_permits_alternate=degree_permits_alternate,
        time_axis_hold_permitted=time_axis_hold_permitted,
        realized_reduce_soften_permitted=realized_reduce_soften_permitted,
        risk_increase_conviction_permits=risk_increase_conviction_permits,
    )
    if alternate_permitted and entry.conviction_action is not None:
        alt = entry.conviction_action
        # Suppressed-peer mitigation floor: the strongest POSITION risk reduction any suppressed fact
        # UNCONDITIONALLY demands (Goal §2, 55 lattice · 설계 §6.4 "완화 하한 = 동시 발화한 suppressed
        # fact 가 요구하는 최강 risk-reduction rank" — 원문에 밴드 한정이 없다). The conviction
        # alternate must never fall *below* this floor, otherwise the rank-then-soften step would
        # silently invert the lattice — a suppressed peer would have required more risk reduction
        # than the softened winner. If it would, abandon the softening and keep the base.
        #
        # TWO exclusions, each because the peer's demand is NOT an unconditional reduce:
        # * CANCEL_RESTING (대표님 2026-07-20 trail-and-hold): not a position-risk action but the
        #   COMPANION rung-retirement, executed on its own cancel_resting lane — its rank-4 slot must
        #   not force a WINNING expired runner to FULL_EXIT instead of trail+retire.
        # * A peer that itself carries a ``conviction_action`` (REGIME/EVENT_WINDOW/…): under the
        #   SAME permit that is softening the winner, that peer would have softened too — its base
        #   rank is not what it "demands" this tick. Counting it would resurrect the 07-22 churn
        #   class (a level-triggered REGIME_TRANSITION forcing every expired winner to flatten).
        #
        # S4 (3채널 REFUTE, cross-band swallow): the floor ALSO spans suppressed peers of OTHER
        # bands up to P3, but for those it counts ONLY unconditional demands — peers with no
        # ``conviction_action`` of their own (SIGNAL_DECAY / PROFIT_BARRIER_REJECTION partials). A
        # conditional peer (REGIME/EVENT trail) would have softened under a permit of its own, so
        # its base rank is not what it "demands" this tick; counting it would resurrect the 07-22
        # churn class (a level-triggered REGIME_TRANSITION forcing every softened elect to reduce).
        # SAME-band peers keep the pre-S4 rule unchanged (base rank regardless of their own
        # alternate — every locked co-fire verdict is preserved byte-identically); the cross-band
        # extension can only make the floor STRICTER, never looser. Pre-S4 every conviction_action
        # row was P3 so "same band" was accidentally sufficient; once P2 rows soften, a suppressed
        # unconditional P3 PARTIAL must still clamp a softened P2 TIGHTEN — the elected band being
        # HIGHER priority makes its soften MORE dangerous to that demand, not exempt.
        mitigation_floor = min(
            (
                ACTION_RISK_ORDER[_POLICY[fact.situation].action]
                for fact in others
                if _POLICY[fact.situation].action is not ManageAction.CANCEL_RESTING
                and (
                    _POLICY[fact.situation].priority == priority
                    or (
                        _POLICY[fact.situation].priority <= Priority.P3_PROFIT_PROTECT
                        and _POLICY[fact.situation].conviction_action is None
                    )
                )
            ),
            default=None,
        )
        if mitigation_floor is None or ACTION_RISK_ORDER[alt] <= mitigation_floor:
            action = alt
    suppressed = tuple(sorted((fact.situation for fact in others), key=lambda item: item.value))
    decision_id = _decision_id(
        position_id, frame_id, position_version, situations, selected.situation, action
    )
    route = ACTION_ROUTE[action]
    idempotency_key = _idempotency_key(decision_id, action, route, proposed_geometry)
    return ManageDecision(
        decision_id=decision_id,
        position_id=position_id,
        frame_id=frame_id,
        position_version=position_version,
        situation=selected.situation,
        action=action,
        priority=priority,
        evidence_refs=selected.evidence_refs,
        suppressed_situations=suppressed,
        required_downstream_route=route,
        proposed_geometry=proposed_geometry,
        idempotency_key=idempotency_key,
        policy_version=MANAGE_POLICY_VERSION,
        lifecycle_before=lifecycle_before,
        lifecycle_after=lifecycle_after,
    )


def resolve_manage_action(
    position_id: str,
    frame_id: str,
    position_version: int,
    facts: tuple[SituationFact, ...],
    *,
    partial_budget_exhausted: bool = False,
    **options,
) -> ManageDecision:
    """The lattice election, plus the SPENT-PARTIAL RELEASE.

    ``partial_budget_exhausted`` says the durable runner floor is already reached, so a CAPPED
    ``PARTIAL_EXIT`` can no longer reduce anything (``_cap_partial_reduce`` -> ``_HOLD``). Left
    elected it starves the P4 trail — geometry is computed for the elected action only — and the
    runner SL freezes for the rest of the position's life (the c527 class; see
    ``_PARTIAL_BUDGET_CAPPED_SITUATIONS``).

    The release runs AFTER a full resolution, never as a pre-selection filter. Two 2026-08-11 review
    findings are why:

      * the ELECTED ACTION is what tells us the election is a no-op, and it is only known after the
        conviction alternate AND the suppressed-peer mitigation floor have both been applied — a
        pre-filter that consulted ``_alternate_permitted`` alone still left a spent
        ``ADVERSE_LIQUIDITY_SHIFT`` elected as ``PARTIAL_EXIT`` (the floor reinstates the base
        because ``TIGHTEN_STOP`` outranks it), i.e. the fix was a no-op exactly where it was needed.
      * dropping a risk-REDUCING fact can promote a risk-INCREASING one. Measured: releasing a spent
        ``REGIME_TRANSITION`` handed the election to P5 ``PLANNED_LADDER_READY`` (ADD_PARTIAL), and
        the LADDER branch carries no adverse-context term while ``blocking_fact_present`` is <=P2 —
        so the lattice WAS the only thing holding that rung. Releasing the trail must never buy an
        ADD; the retry is therefore rejected whenever it routes RISK_INCREASE, and the original
        conservative election stands.

    The released fact stays in ``suppressed_situations`` (and never leaves the caller's fact set),
    so ADD-blocking consumers and attribution see exactly what fired.
    """
    decision = _resolve_once(
        position_id, frame_id, position_version, facts, **options
    )
    if not partial_budget_exhausted:
        return decision
    remaining = tuple(facts)
    released: set = set()
    while (
        decision.situation in _PARTIAL_BUDGET_CAPPED_SITUATIONS
        and decision.action is ManageAction.PARTIAL_EXIT
        and len(remaining) > 1
    ):
        candidates = tuple(
            fact for fact in remaining if fact.situation is not decision.situation
        )
        retry = _resolve_once(
            position_id, frame_id, position_version, candidates, **options
        )
        if retry.required_downstream_route is DownstreamRoute.RISK_INCREASE:
            break
        released.add(decision.situation)
        remaining = candidates
        decision = retry
    if not released:
        return decision
    return replace(
        decision,
        suppressed_situations=tuple(
            sorted(set(decision.suppressed_situations) | released, key=lambda s: s.value)
        ),
    )


__all__ = [
    "is_manual_only_suppressed",
    "resolve_manage_action",
    "situation_priority",
    "suppress_manual_only_decision",
]
