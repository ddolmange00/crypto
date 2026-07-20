"""Risk-reduction priority lattice for concurrent management facts."""

from __future__ import annotations

import hashlib
from typing import Mapping, NamedTuple, Optional

from auto_trade.manage.lifecycle import LifecycleState
from auto_trade.manage.models import (
    ACTION_RISK_ORDER,
    ACTION_ROUTE,
    MANAGE_POLICY_VERSION,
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
    # Goal 3 #7 SCENARIO_EXPIRED = EXIT_OR_REDUCE. Conservative default is
    # FULL_EXIT; when 42d supplies conviction that the runner is still valid the
    # resolver softens to PARTIAL_EXIT via conviction_action.
    Situation.SCENARIO_EXPIRED: _PolicyEntry(
        Priority.P2_FORCED_REDUCE,
        ManageAction.FULL_EXIT,
        conviction_action=ManageAction.PARTIAL_EXIT,
    ),
    Situation.ADVERSE_LIQUIDITY_SHIFT: _PolicyEntry(
        Priority.P2_FORCED_REDUCE,
        ManageAction.PARTIAL_EXIT,
    ),
    # Goal 3 #22 SCALE_IN_INVALIDATED = CANCEL_RESTING (42j-b MF6). P2 per the Goal §2 lattice
    # ("P2 FORCED REDUCE / FULL EXIT / CANCEL RESTING"), CANCEL rank 4 sits below FULL_EXIT (0) /
    # PARTIAL_EXIT (3) in the same band — so a co-firing SCENARIO_EXPIRED / REVERSAL always
    # out-ranks it and the resolver elects the exit while this rides the companion cancel lane.
    Situation.SCALE_IN_INVALIDATED: _PolicyEntry(
        Priority.P2_FORCED_REDUCE,
        ManageAction.CANCEL_RESTING,
    ),
    Situation.REVERSAL_EVIDENCE: _PolicyEntry(
        Priority.P2_FORCED_REDUCE, ManageAction.EXIT_ONLY
    ),
    Situation.TP1_REACHED: _PolicyEntry(Priority.P3_PROFIT_PROTECT, ManageAction.PARTIAL_EXIT),
    Situation.BREAKEVEN_EARNED: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT, ManageAction.TIGHTEN_STOP
    ),
    Situation.EXHAUSTION_GIVEBACK: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT,
        ManageAction.TIGHTEN_STOP,
    ),
    # Goal 3 #13 TIME_BUDGET_EXHAUSTED = EXIT_OR_REDUCE. Conservative default is
    # FULL_EXIT; conviction that the thesis path is merely delayed (not dead)
    # softens to PARTIAL_EXIT.
    Situation.TIME_BUDGET_EXHAUSTED: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT,
        ManageAction.FULL_EXIT,
        conviction_action=ManageAction.PARTIAL_EXIT,
    ),
    Situation.TREND_ALIVE: _PolicyEntry(Priority.P4_HOLD, ManageAction.HOLD),
    Situation.HEALTHY_PULLBACK: _PolicyEntry(Priority.P4_HOLD, ManageAction.HOLD),
    # Goal 3 #16 EVENT_WINDOW_APPROACHING = TIGHTEN_OR_REDUCE. The more
    # risk-reducing leg (PARTIAL_EXIT) is the conservative base; conviction that
    # the runner is healthy softens to merely TIGHTEN_STOP.
    Situation.EVENT_WINDOW_APPROACHING: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT,
        ManageAction.PARTIAL_EXIT,
        conviction_action=ManageAction.TIGHTEN_STOP,
    ),
    # Goal 3 #17 REGIME_TRANSITION = REDUCE_OR_HOLD. PARTIAL_EXIT is the
    # conservative base; conviction that the regime shift is benign softens to
    # HOLD.
    Situation.REGIME_TRANSITION: _PolicyEntry(
        Priority.P3_PROFIT_PROTECT,
        ManageAction.PARTIAL_EXIT,
        conviction_action=ManageAction.HOLD,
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


def situation_priority(situation: Situation) -> Priority:
    """The lattice priority of a situation (public accessor over the ``_POLICY`` SSOT).

    Used by the service's P5-add suppression gate (grok S1-2): an add is not even PRODUCED when any
    fact of priority <= ``P2_FORCED_REDUCE`` fired this tick — a hard fact, a P1 thesis disqualifier,
    or any future adverse producer — rather than enumerating individual situations.
    """
    return _POLICY[situation].priority


def resolve_manage_action(
    position_id: str,
    frame_id: str,
    position_version: int,
    facts: tuple[SituationFact, ...],
    *,
    conviction_permits_alternate: bool = False,
    p1_full_exit_overrides_protection_debt: bool = False,
    manual_kill_overrides_degraded: bool = False,
    proposed_geometry: Optional[ProposedGeometry] = None,
    lifecycle_before: Optional[LifecycleState] = None,
    lifecycle_after: Optional[LifecycleState] = None,
) -> ManageDecision:
    """Select the single management action for one tick.

    ``conviction_permits_alternate`` is the 42d conviction-degree seam: when the
    selected situation declares a ``conviction_action`` and this flag is set, the
    resolver takes that alternate instead of the conservative base — a softer
    risk reduction for the ``*_OR_REDUCE`` situations, or a planned ADD upgrade
    for ``HOLD_OR_ADD``. The alternate is clamped so it can never fall below the
    strongest risk reduction demanded by a co-firing same-priority fact
    (Goal §2, 55): if it would, the softening is abandoned and the conservative
    base is kept. Unsupplied (the default) keeps the conservative base action.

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
    if conviction_permits_alternate and entry.conviction_action is not None:
        alt = entry.conviction_action
        # Same-priority co-firing floor: the strongest risk reduction any other
        # fact in the SAME priority band demands (Goal §2, 55 lattice). The
        # conviction alternate must never fall *below* this floor, otherwise the
        # rank-then-soften step would silently invert the lattice — a suppressed
        # peer would have required more risk reduction than the softened winner.
        # If it would, abandon the softening and keep the conservative base.
        same_priority_floor = min(
            (
                ACTION_RISK_ORDER[_POLICY[fact.situation].action]
                for fact in others
                if _POLICY[fact.situation].priority == priority
            ),
            default=None,
        )
        if same_priority_floor is None or ACTION_RISK_ORDER[alt] <= same_priority_floor:
            action = alt
    suppressed = tuple(sorted((fact.situation for fact in others), key=lambda item: item.value))
    identity = "|".join(
        (
            position_id,
            frame_id,
            str(position_version),
            ",".join(sorted(item.value for item in situations)),
            selected.situation.value,
            action.value,
        )
    )
    decision_id = f"manage-{hashlib.sha256(identity.encode()).hexdigest()[:24]}"
    route = ACTION_ROUTE[action]
    # decision_id is the invariant logical identity (Goal §2); idempotency_key additionally
    # folds the proposed geometry digest so an economically different effect (moved stop,
    # changed fraction/band) is a distinct exactly-once key even at the same decision_id.
    idempotency_identity = "|".join(
        (decision_id, action.value, route.value, proposed_geometry_digest(proposed_geometry))
    )
    idempotency_key = (
        f"mng-{hashlib.sha256(idempotency_identity.encode()).hexdigest()[:24]}"
    )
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


__all__ = ["resolve_manage_action", "situation_priority"]
